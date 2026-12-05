import logging
import os
import threading
import time
from contextlib import contextmanager
from datetime import date

import psycopg2
from flask import Flask, g, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://taskpulse:taskpulse@localhost:5432/taskpulse")
PRIORITIES = ("low", "medium", "high")
STATUSES = ("todo", "in_progress", "done")
UNTRACKED_ENDPOINTS = ("/metrics", "/healthz", "/readyz")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("taskpulse")

REQUESTS = Counter("taskpulse_http_requests_total", "Total HTTP requests", ["method", "endpoint", "status"])
LATENCY = Histogram("taskpulse_http_request_duration_seconds", "HTTP request latency in seconds", ["endpoint"])
TASKS = Gauge("taskpulse_tasks", "Number of tasks by status", ["status"])
DB_ERRORS = Counter("taskpulse_db_errors_total", "Database errors raised while serving requests")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id          SERIAL PRIMARY KEY,
    title       VARCHAR(120) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    priority    VARCHAR(10) NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high')),
    status      VARCHAR(12) NOT NULL DEFAULT 'todo' CHECK (status IN ('todo', 'in_progress', 'done')),
    due_date    DATE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

app = Flask(__name__)
_pool = None
_pool_lock = threading.Lock()


def get_pool():
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ThreadedConnectionPool(1, 10, DATABASE_URL)
        return _pool


def reset_pool():
    global _pool
    with _pool_lock:
        _pool = None


@contextmanager
def cursor():
    pool = get_pool()
    conn = pool.getconn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        DB_ERRORS.inc()
        raise
    finally:
        pool.putconn(conn)


def init_db(retries=30, delay=2):
    """Create the schema, waiting for the database to accept connections."""
    for attempt in range(1, retries + 1):
        try:
            with cursor() as cur:
                cur.execute(SCHEMA)
            log.info("Database schema is ready")
            return
        except psycopg2.Error as exc:
            log.warning("Database not ready (attempt %d/%d): %s", attempt, retries, str(exc).strip())
            reset_pool()
            time.sleep(delay)
    raise RuntimeError("Database did not become available")


def serialize(row):
    row = dict(row)
    row["due_date"] = row["due_date"].isoformat() if row["due_date"] else None
    row["created_at"] = row["created_at"].isoformat()
    return row


def parse_payload(data, partial=False):
    """Validate a task payload. Returns (clean_fields, errors)."""
    if not isinstance(data, dict):
        return {}, {"body": "A JSON object is required"}
    clean, errors = {}, {}

    if "title" in data or not partial:
        title = str(data.get("title") or "").strip()
        if not title or len(title) > 120:
            errors["title"] = "Title is required and must be at most 120 characters"
        else:
            clean["title"] = title
    if "description" in data:
        description = str(data.get("description") or "").strip()
        if len(description) > 1000:
            errors["description"] = "Description must be at most 1000 characters"
        else:
            clean["description"] = description
    if "priority" in data:
        if data["priority"] in PRIORITIES:
            clean["priority"] = data["priority"]
        else:
            errors["priority"] = "Priority must be one of: " + ", ".join(PRIORITIES)
    if "status" in data:
        if data["status"] in STATUSES:
            clean["status"] = data["status"]
        else:
            errors["status"] = "Status must be one of: " + ", ".join(STATUSES)
    if "due_date" in data:
        value = data["due_date"]
        if value in (None, ""):
            clean["due_date"] = None
        else:
            try:
                clean["due_date"] = date.fromisoformat(value).isoformat()
            except (ValueError, TypeError):
                errors["due_date"] = "Due date must be formatted as YYYY-MM-DD"
    return clean, errors


def invalid(errors):
    return jsonify({"error": "Validation failed", "details": errors}), 400


@app.before_request
def start_timer():
    g.start = time.perf_counter()


@app.after_request
def record_metrics(response):
    endpoint = request.url_rule.rule if request.url_rule else "unmatched"
    if endpoint not in UNTRACKED_ENDPOINTS:
        REQUESTS.labels(request.method, endpoint, str(response.status_code)).inc()
        LATENCY.labels(endpoint).observe(time.perf_counter() - g.start)
    return response


@app.errorhandler(psycopg2.Error)
def database_error(exc):
    log.error("Database error: %s", exc)
    return jsonify({"error": "The database is currently unavailable"}), 503


@app.errorhandler(404)
def not_found(_exc):
    return jsonify({"error": "Resource not found"}), 404


@app.get("/api/tasks")
def list_tasks():
    clauses, params = [], []
    status, priority = request.args.get("status"), request.args.get("priority")
    if status in STATUSES:
        clauses.append("status = %s")
        params.append(status)
    if priority in PRIORITIES:
        clauses.append("priority = %s")
        params.append(priority)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    query = "SELECT * FROM tasks " + where + " ORDER BY (status = 'done'), due_date NULLS LAST, id DESC"
    with cursor() as cur:
        cur.execute(query, params)
        rows = cur.fetchall()
    return jsonify([serialize(r) for r in rows])


@app.post("/api/tasks")
def create_task():
    clean, errors = parse_payload(request.get_json(silent=True))
    if errors:
        return invalid(errors)
    with cursor() as cur:
        cur.execute(
            """INSERT INTO tasks (title, description, priority, status, due_date)
               VALUES (%s, %s, %s, %s, %s) RETURNING *""",
            (
                clean["title"],
                clean.get("description", ""),
                clean.get("priority", "medium"),
                clean.get("status", "todo"),
                clean.get("due_date"),
            ),
        )
        row = cur.fetchone()
    return jsonify(serialize(row)), 201


@app.put("/api/tasks/<int:task_id>")
def update_task(task_id):
    clean, errors = parse_payload(request.get_json(silent=True), partial=True)
    if errors:
        return invalid(errors)
    if not clean:
        return invalid({"body": "No updatable fields were supplied"})
    assignments = ", ".join(f"{field} = %s" for field in clean)
    with cursor() as cur:
        cur.execute(f"UPDATE tasks SET {assignments} WHERE id = %s RETURNING *", [*clean.values(), task_id])
        row = cur.fetchone()
    if row is None:
        return not_found(None)
    return jsonify(serialize(row))


@app.delete("/api/tasks/<int:task_id>")
def delete_task(task_id):
    with cursor() as cur:
        cur.execute("DELETE FROM tasks WHERE id = %s", (task_id,))
        deleted = cur.rowcount
    if not deleted:
        return not_found(None)
    return "", 204


@app.get("/api/stats")
def stats():
    with cursor() as cur:
        cur.execute(
            """SELECT
                 COUNT(*) AS total,
                 COUNT(*) FILTER (WHERE status = 'todo') AS todo,
                 COUNT(*) FILTER (WHERE status = 'in_progress') AS in_progress,
                 COUNT(*) FILTER (WHERE status = 'done') AS done,
                 COUNT(*) FILTER (WHERE status <> 'done' AND due_date < CURRENT_DATE) AS overdue
               FROM tasks"""
        )
        row = dict(cur.fetchone())
    row["completion_rate"] = round(100 * row["done"] / row["total"]) if row["total"] else 0
    return jsonify(row)


@app.get("/healthz")
def healthz():
    return jsonify({"status": "alive"})


@app.get("/readyz")
def readyz():
    with cursor() as cur:
        cur.execute("SELECT 1")
    return jsonify({"status": "ready"})


@app.get("/metrics")
def metrics():
    with cursor() as cur:
        cur.execute("SELECT status, COUNT(*) AS n FROM tasks GROUP BY status")
        counts = {r["status"]: r["n"] for r in cur.fetchall()}
    for status in STATUSES:
        TASKS.labels(status).set(counts.get(status, 0))
    return generate_latest(), 200, {"Content-Type": CONTENT_TYPE_LATEST}


init_db()
