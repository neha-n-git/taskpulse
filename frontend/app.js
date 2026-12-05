const STATUS_LABELS = { todo: "To do", in_progress: "In progress", done: "Done" };
const $ = (id) => document.getElementById(id);

async function request(path, options = {}) {
  const res = await fetch("/api" + path, { headers: { "Content-Type": "application/json" }, ...options });
  if (res.status === 204) return null;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const details = body.details ? Object.values(body.details).join(" ") : "";
    throw new Error(details || body.error || "The request failed");
  }
  return body;
}

function todayISO() {
  const d = new Date();
  const month = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${month}-${day}`;
}

function renderStats(stats) {
  for (const key of ["total", "todo", "in_progress", "done", "overdue"]) {
    $("stat-" + key).textContent = stats[key];
  }
  $("stat-completion_rate").textContent = stats.completion_rate + "%";
}

function renderTask(task) {
  const li = document.createElement("li");
  li.className = "task" + (task.status === "done" ? " done" : "");

  const info = document.createElement("div");
  const title = document.createElement("div");
  title.className = "title";
  title.textContent = task.title;
  info.appendChild(title);

  const meta = document.createElement("div");
  meta.className = "meta";
  const badge = document.createElement("span");
  badge.className = "badge " + task.priority;
  badge.textContent = task.priority;
  meta.appendChild(badge);
  if (task.due_date) {
    const due = document.createElement("span");
    const late = task.status !== "done" && task.due_date < todayISO();
    due.textContent = "Due " + task.due_date + (late ? " (overdue)" : "");
    if (late) due.className = "overdue";
    meta.appendChild(due);
  }
  info.appendChild(meta);

  if (task.description) {
    const desc = document.createElement("p");
    desc.className = "desc";
    desc.textContent = task.description;
    info.appendChild(desc);
  }

  const actions = document.createElement("div");
  actions.className = "actions";
  const select = document.createElement("select");
  select.setAttribute("aria-label", "Change status");
  for (const [value, label] of Object.entries(STATUS_LABELS)) {
    const option = new Option(label, value, false, value === task.status);
    select.appendChild(option);
  }
  select.addEventListener("change", () => mutate(() => request("/tasks/" + task.id, {
    method: "PUT", body: JSON.stringify({ status: select.value }),
  })));
  const remove = document.createElement("button");
  remove.className = "danger";
  remove.textContent = "Delete";
  remove.addEventListener("click", () => mutate(() => request("/tasks/" + task.id, { method: "DELETE" })));
  actions.append(select, remove);

  li.append(info, actions);
  return li;
}

async function refresh() {
  const params = new URLSearchParams();
  if ($("filter-status").value) params.set("status", $("filter-status").value);
  if ($("filter-priority").value) params.set("priority", $("filter-priority").value);
  try {
    const [tasks, stats] = await Promise.all([request("/tasks?" + params), request("/stats")]);
    const list = $("task-list");
    list.replaceChildren(...tasks.map(renderTask));
    $("empty").hidden = tasks.length > 0;
    renderStats(stats);
    $("load-error").textContent = "";
  } catch (err) {
    $("load-error").textContent = "Unable to load data: " + err.message;
  }
}

async function mutate(action) {
  try {
    await action();
  } catch (err) {
    $("load-error").textContent = err.message;
    return;
  }
  refresh();
}

$("task-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  $("form-error").textContent = "";
  const payload = {
    title: form.title.value,
    description: form.description.value,
    priority: form.priority.value,
    due_date: form.due_date.value || null,
  };
  try {
    await request("/tasks", { method: "POST", body: JSON.stringify(payload) });
    form.reset();
    refresh();
  } catch (err) {
    $("form-error").textContent = err.message;
  }
});

$("filter-status").addEventListener("change", refresh);
$("filter-priority").addEventListener("change", refresh);
refresh();
setInterval(refresh, 15000);
