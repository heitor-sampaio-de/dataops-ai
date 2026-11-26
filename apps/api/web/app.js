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
  for (const id of ["messages", "sessions", "status-values", "tool-list"]) {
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

function renderStatus(status) {
  const labels = {
    api: "DataOps API", database: "PostgreSQL", llm: "LLM provider",
    model: "Model", hostname: "Host", architecture: "Architecture",
  };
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
    const meta = message.role === "assistant"
      ? [message.model ?? "Tool response", message.latency_ms + " ms", date.toLocaleString()]
      : [date.toLocaleString()];
    item.append(element("p", meta.join(" · "), "meta"));
    for (const name of message.tools_called) {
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
  const [status, tools] = await Promise.all([api("/v1/status"), api("/v1/tools")]);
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
get("refresh").addEventListener("click", () => action(async () => renderStatus(await api("/v1/status"))));
for (const button of document.querySelectorAll("[data-view]")) {
  button.addEventListener("click", () => {
    for (const nav of document.querySelectorAll("[data-view]")) {
      const selected = nav === button;
      get(nav.dataset.view).hidden = !selected;
      if (selected) nav.setAttribute("aria-current", "page");
      else nav.removeAttribute("aria-current");
    }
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
