import pytest

from app import app, cursor


@pytest.fixture()
def client():
    with cursor() as cur:
        cur.execute("TRUNCATE tasks RESTART IDENTITY")
    return app.test_client()


def make(client, **overrides):
    payload = {"title": "Prepare sprint review", "priority": "high", "due_date": "2030-01-15"}
    payload.update(overrides)
    return client.post("/api/tasks", json=payload)


def test_create_and_list(client):
    res = make(client)
    assert res.status_code == 201
    created = res.get_json()
    assert created["title"] == "Prepare sprint review"
    assert created["status"] == "todo"
    listing = client.get("/api/tasks").get_json()
    assert [t["id"] for t in listing] == [created["id"]]


def test_validation_rejects_bad_input(client):
    assert make(client, title="   ").status_code == 400
    assert make(client, priority="urgent").status_code == 400
    assert make(client, due_date="15-01-2030").status_code == 400


def test_update_status(client):
    task_id = make(client).get_json()["id"]
    res = client.put(f"/api/tasks/{task_id}", json={"status": "done"})
    assert res.status_code == 200
    assert res.get_json()["status"] == "done"


def test_update_missing_task_returns_404(client):
    assert client.put("/api/tasks/999", json={"status": "done"}).status_code == 404


def test_delete(client):
    task_id = make(client).get_json()["id"]
    assert client.delete(f"/api/tasks/{task_id}").status_code == 204
    assert client.delete(f"/api/tasks/{task_id}").status_code == 404


def test_filter_by_status(client):
    make(client, title="One")
    done_id = make(client, title="Two").get_json()["id"]
    client.put(f"/api/tasks/{done_id}", json={"status": "done"})
    done = client.get("/api/tasks?status=done").get_json()
    assert [t["title"] for t in done] == ["Two"]


def test_stats_counts_overdue_and_completion(client):
    make(client, title="Late", due_date="2020-01-01")
    done_id = make(client, title="Finished").get_json()["id"]
    client.put(f"/api/tasks/{done_id}", json={"status": "done"})
    stats = client.get("/api/stats").get_json()
    assert stats["total"] == 2
    assert stats["overdue"] == 1
    assert stats["completion_rate"] == 50


def test_health_and_readiness(client):
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 200


def test_metrics_exposed(client):
    make(client)
    body = client.get("/metrics").get_data(as_text=True)
    assert "taskpulse_http_requests_total" in body
    assert 'taskpulse_tasks{status="todo"} 1.0' in body
