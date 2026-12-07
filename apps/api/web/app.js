"use strict";

const get = (id) => document.getElementById(id);
const sessionsURL = "/v1/chat/sessions";
const state = { session: null, tools: new Map(), busy: false, epoch: 0 };

class APIError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function api(path, { body, token, method = body === undefined ? "GET" : "POST" } = {}) {
  const headers = new Headers();
  if (token) headers.set("Authorization", "Bearer " + token);
  if (method !== "GET") headers.set("X-DataOps-Request", "browser");
  if (body !== undefined) headers.set("Content-Type", "application/json");
  const response = await fetch(path, {
    headers, method,
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store", redirect: "error", credentials: "same-origin",
  });
  const result = response.status === 204 ? {} : await response.json();
  if (!response.ok) {
    throw new APIError(
      typeof result.detail === "string" ? result.detail : "Request failed.",
      response.status,
    );
  }
  return result;
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function notice(text) {
  get("notice").textContent = text;
  get("notice").hidden = !text;
}

function lock() {
  state.epoch++;
  state.session = null;
  state.tools.clear();
  get("workspace").hidden = true;
  get("lock").hidden = true;
  get("login").hidden = false;
  for (const id of ["messages", "sessions", "status-values", "tool-list", "playground-pipelines", "playground-run", "investigation-list", "investigation-report", "memory-incidents", "memory-timeline"]) {
    get(id).replaceChildren();
  }
  get("prompt").value = "";
  get("token").value = "";
  get("token").focus();
}

async function action(work) {
  if (state.busy) return;
  state.busy = true;
  const buttons = [...document.querySelectorAll("button")];
  buttons.forEach((button) => { button.disabled = true; });
  notice("");
  try {
    await work();
  } catch (error) {
    if (error.status === 401) {
      lock();
      notice("Enter a valid API token to continue.");
    } else {
      notice(error instanceof APIError ? error.message : "Could not reach DataOps AI.");
    }
  } finally {
    state.busy = false;
    buttons.forEach((button) => { button.disabled = false; });
  }
}

async function loadStatus() {
  const status = await api("/v1/status");
  try {
    const resilience = await api("/v1/resilience");
    status.storage_circuit = resilience.circuit;
  } catch (error) {
    if (error.status !== 404) throw error;
  }
  return status;
}

function renderStatus(status) {
  const labels = {
    api: "DataOps API", database: "PostgreSQL", llm: "LLM provider",
    model: "Model", hostname: "Host", architecture: "Architecture",
  };
  if (status.storage_circuit) labels.storage_circuit = "Storage circuit";
  get("status-values").replaceChildren(...Object.entries(labels).map(([key, label]) => {
    const row = element("div");
    row.append(element("dt", label), element("dd", status[key] ?? "Unconfigured"));
    return row;
  }));
}

function renderTools(tools) {
  state.tools = new Map(tools.map((tool) => [tool.name, tool]));
  get("tool-list").replaceChildren(...tools.map((tool) => {
    const item = element("li");
    item.append(element("strong", tool.name), element("p", tool.risk_level, "risk"),
      element("p", tool.description, "muted"));
    return item;
  }));
}

function renderMessages(session) {
  state.session = session?.id ?? null;
  get("thread-title").textContent = session?.title ?? "New conversation";
  const items = (session?.messages ?? []).map((message) => {
    const item = element("article", "", "message " + message.role);
    const date = new Date(message.created_at);
    item.append(element("strong", message.role === "user" ? "You" : "DataOps AI"),
      element("p", message.content, "content"));
    if (message.investigation) {
      item.append(investigationEvidence(message.investigation, message.tools_called),
        historicalEvidence(message.investigation));
    }
    const meta = message.role === "assistant"
      ? [message.model ?? "Tool response", message.latency_ms + " ms", date.toLocaleString()]
      : [date.toLocaleString()];
    item.append(element("p", meta.join(" · "), "meta"));
    for (const name of message.investigation ? [] : message.tools_called) {
      const risk = state.tools.get(name)?.risk_level;
      item.append(element("p", risk ? name + " · " + risk : name, "risk"));
    }
    return item;
  });
  const messages = get("messages");
  messages.replaceChildren(...(items.length ? items : [
    element("p", "Ask about this host or start a new conversation.", "muted"),
  ]));
  messages.scrollTop = messages.scrollHeight;
}

async function loadSessions() {
  const sessions = await api(sessionsURL);
  get("sessions").replaceChildren(...sessions.map((session) => {
    const item = element("li");
    const button = element("button", session.title);
    button.type = "button";
    if (session.id === state.session) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => action(async () => {
      renderMessages(await api(sessionsURL + "/" + session.id));
      await loadSessions();
    }));
    item.append(button);
    return item;
  }));
}

async function unlock() {
  const epoch = state.epoch;
  const mode = await api("/v1/auth/session");
  const [status, tools] = await Promise.all([loadStatus(), api("/v1/tools")]);
  if (epoch !== state.epoch) return;
  renderStatus(status);
  renderTools(tools);
  renderMessages(null);
  get("login").hidden = true;
  get("lock").hidden = !mode.enabled;
  get("workspace").hidden = false;
  try {
    await loadSessions();
  } catch (error) {
    if (error.status !== 503) throw error;
    notice("Conversation storage is unavailable.");
  }
}

get("login-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(async () => {
    const token = get("token").value;
    get("token").value = "";
    await api("/v1/auth/session", { method: "POST", token });
    await unlock();
  });
});
get("lock").addEventListener("click", () => action(async () => {
  await api("/v1/auth/session", { method: "DELETE" });
  lock();
}));
get("new").addEventListener("click", () => action(async () => {
  renderMessages(null);
  await loadSessions();
  get("prompt").focus();
}));
get("refresh").addEventListener("click", () => action(async () => renderStatus(await loadStatus())));
async function loadPlayground() {
  const list = get("playground-pipelines");
  const detail = get("playground-run");
  list.replaceChildren();
  detail.replaceChildren();
  const root = "/v1/playground/dags";
  const dags = await api(root);
  for (const dag of dags) {
    const row = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = dag.dag_id;
    row.append(button);
    list.append(row);
    const load = async () => api(root + "/" + encodeURIComponent(dag.dag_id) + "/latest");
    const status = element("span", "", "muted");
    row.append(status);
    const showStatus = (run) => { status.textContent = " " + (run.state ?? "No runs yet"); };
    button.addEventListener("click", () => action(async () => {
      const run = await load();
      showStatus(run);
      const failed = run.tasks.filter(task => task.state === "failed");
      detail.replaceChildren();
      for (const [label, value] of [
        ["Pipeline", run.dag_id],
        ["Latest run", run.run_id ?? "No runs yet"],
        ["State", run.state ?? "—"],
        ["Duration", run.duration == null ? "—" : run.duration.toFixed(1) + " s"],
        ["Failed tasks", failed.map(task => task.task_id).join(", ") || "—"],
      ]) {
        const term = document.createElement("dt");
        const description = document.createElement("dd");
        term.textContent = label;
        description.textContent = value;
        detail.append(term, description);
      }
    }));
    load().then(showStatus)
      .catch(() => { status.textContent = " Status unavailable"; });
  }
}
function investigationEvidence(presentation, tools = []) {
  const drawer = element("details");
  const portuguese = presentation.language === "pt";
  drawer.append(element("summary", portuguese ? "Ver evidências" : "View evidence"));
  const content = element("div");
  drawer.append(content);
  drawer.addEventListener("toggle", async () => {
    if (!drawer.open || content.childNodes.length) return;
    try {
      const report = await api("/v1/investigations/" +
        encodeURIComponent(presentation.investigation_id));
      const usedTools = tools.length ? tools : [...new Set(report.steps.map(step => step.tool))];
      content.replaceChildren(
        element("p", report.dag_id + " · " + (report.run_id ?? "—"), "meta"),
        ...usedTools.map(name => element("p", name + " · READ_ONLY", "risk")),
        ...report.evidence.filter(entry => entry.tool === "airflow_get_task_logs").map(entry =>
          element("pre", entry.summary, "content")),
      );
      const technical = element("details");
      technical.append(element("summary", portuguese ? "Detalhes técnicos" : "Technical details"));
      for (const entry of report.evidence) {
        technical.append(element("p", entry.tool + " · " + entry.observed_at, "meta"),
          element("pre", entry.summary, "content"));
      }
      content.append(technical);
    } catch {
      content.replaceChildren(element("p", portuguese ? "Evidências indisponíveis." : "Evidence unavailable."));
    }
  });
  return drawer;
}

function incidentSummary(item) {
  return item.dag_id + " / " + item.task_id + " · " + item.category
    + " · " + item.occurrence_count + " occurrence(s)";
}

function historicalEvidence(presentation) {
  const drawer = element("details");
  drawer.append(element("summary", presentation.language === "pt"
    ? "Incidentes históricos relacionados" : "Related historical incidents"));
  const body = element("ul");
  drawer.append(body);
  drawer.addEventListener("toggle", async () => {
    if (!drawer.open || body.childNodes.length) return;
    try {
      const id = encodeURIComponent(presentation.investigation_id);
      const entries = await api("/v1/memory/investigations/" + id);
      for (const entry of entries) {
        body.append(element("li", incidentSummary(entry) + " · " +
          (entry.reason === "exact_signature" ? "Exact signature" : "Shared failure details") +
          " · " + new Date(entry.last_seen).toLocaleString()));
      }
      if (!entries.length) body.append(element("li", "No related historical incident found."));
    } catch {
      body.append(element("li", "Incident memory unavailable."));
    }
  });
  return drawer;
}

async function loadIncidentMemory() {
  const list = get("memory-incidents");
  const detail = get("memory-timeline");
  list.replaceChildren();
  detail.replaceChildren();
  const root = "/v1/memory/incidents";
  const entries = await api(root);
  for (const entry of entries) {
    const row = element("li");
    const button = element("button", incidentSummary(entry));
    button.type = "button";
    row.append(button);
    list.append(row);
    button.addEventListener("click", () => action(async () => {
      const timeline = await api(root + "/" + encodeURIComponent(entry.incident_id) + "/timeline");
      detail.replaceChildren(
        element("h3", entry.dag_id + " / " + entry.task_id),
        element("p", "First occurrence " + new Date(entry.first_seen).toLocaleString()),
        element("p", "Last occurrence " + new Date(entry.last_seen).toLocaleString()),
        element("p", entry.confirmed_cause ? "Confirmed cause " + entry.confirmed_cause
          : "Unconfirmed cause " + entry.category),
        element("p", entry.resolution ? "Confirmed resolution " + entry.resolution
          : "Resolution unconfirmed"),
        element("h4", "Investigation timeline"),
        ...timeline.map(row => {
          const item = element("div");
          item.append(element("p", row.run_id + " · " + new Date(row.observed_at).toLocaleString()
            + " · " + row.status));
          if (row.investigation_id) {
            item.append(investigationEvidence({investigation_id: row.investigation_id}));
          }
          return item;
        }),
      );
    }));
  }
  if (!entries.length) list.append(element("li", "No incidents recorded yet."));
}

async function renderInvestigation(report) {
  const language = navigator.language.toLowerCase().startsWith("pt") ? "pt" : "en";
  const presentation = await api("/v1/investigations/" +
    encodeURIComponent(report.investigation_id) + "/presentation?language=" + language);
  get("investigation-report").replaceChildren(
    element("h3", report.dag_id),
    element("p", presentation.answer, "content"),
    investigationEvidence(presentation),
    historicalEvidence(presentation),
  );
}

async function loadInvestigations() {
  const list = get("investigation-list");
  get("investigation-report").replaceChildren();
  const reports = await api("/v1/investigations");
  list.replaceChildren(...reports.map(report => {
    const row = element("li");
    const button = element("button", report.dag_id + " · " + report.status);
    button.type = "button";
    button.addEventListener("click", () => action(() => renderInvestigation(report)));
    row.append(button);
    return row;
  }));
  if (reports.length === 0) list.append(element("li", "No investigations yet."));
}
for (const button of document.querySelectorAll("[data-view]")) {
  button.addEventListener("click", () => {
    for (const nav of document.querySelectorAll("[data-view]")) {
      const selected = nav === button;
      get(nav.dataset.view).hidden = !selected;
      if (selected) nav.setAttribute("aria-current", "page");
      else nav.removeAttribute("aria-current");
    }
    if (button.dataset.view === "playground") action(loadPlayground);
    if (button.dataset.view === "investigations") action(loadInvestigations);
    if (button.dataset.view === "memory") action(loadIncidentMemory);
  });
}
get("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  action(async () => {
    const message = get("prompt").value.trim();
    if (!message) return;
    if (!state.session) {
      const title = [...message].slice(0, 72).join("");
      const session = await api(sessionsURL, { body: { title } });
      renderMessages(session);
      await loadSessions();
    }
    notice("Waiting for DataOps AI…");
    await api(sessionsURL + "/" + state.session + "/messages", { body: { message } });
    get("prompt").value = "";
    renderMessages(await api(sessionsURL + "/" + state.session));
    await loadSessions();
    notice("");
  });
});
action(unlock);
