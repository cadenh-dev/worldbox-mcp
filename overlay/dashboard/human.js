const TOKEN_STORAGE_KEY = "aigod.dashboard.token";

const state = {
  token: "",
  loadedToken: "",
  tools: [],
  toolsByName: new Map(),
  loadingTools: false,
  inFlight: false,
};

const dom = {
  toolsMeta: document.getElementById("human-tools-meta"),
  form: document.getElementById("human-form"),
  toolSelect: document.getElementById("human-tool-select"),
  toolKind: document.getElementById("human-tool-kind"),
  toolPrice: document.getElementById("human-tool-price"),
  toolDesc: document.getElementById("human-tool-desc"),
  argsInput: document.getElementById("human-args-input"),
  argsError: document.getElementById("human-args-error"),
  intentField: document.getElementById("human-intent-field"),
  intentInput: document.getElementById("human-intent-input"),
  runBtn: document.getElementById("human-run-btn"),
  resultBadge: document.getElementById("human-result-badge"),
  output: document.getElementById("human-output"),
  tokenForm: document.getElementById("token-form"),
  tokenInput: document.getElementById("token-input"),
};

function readStoredToken() {
  try {
    return sessionStorage.getItem(TOKEN_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

function readInitialToken() {
  const stored = readStoredToken();
  if (stored) {
    return stored;
  }
  const params = new URLSearchParams(location.search);
  return (params.get("token") || "").trim();
}

class ApiError extends Error {
  constructor(code, message, status) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (state.token) {
    headers.set("Authorization", `Bearer ${state.token}`);
  }
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, {
    ...options,
    headers,
    cache: "no-store",
  });
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const code = payload?.error?.code || `HTTP_${response.status}`;
    const message = payload?.error?.message || response.statusText || "Request failed";
    throw new ApiError(code, message, response.status);
  }
  return payload;
}

function buildArgsSkeleton(inputSchema) {
  const skeleton = {};
  const required = Array.isArray(inputSchema?.required) ? inputSchema.required : [];
  for (const key of required) {
    if (typeof key === "string") {
      skeleton[key] = null;
    }
  }
  return JSON.stringify(skeleton, null, 2);
}

function showInlineError(message) {
  if (!message) {
    dom.argsError.hidden = true;
    dom.argsError.textContent = "";
    return;
  }
  dom.argsError.textContent = message;
  dom.argsError.hidden = false;
}

function renderSuccess(payload) {
  dom.resultBadge.textContent = `OK · ${payload?.image_count ?? 0} img`;
  dom.resultBadge.className = "badge badge-ok";
  dom.resultBadge.hidden = false;
  dom.output.className = "human-output is-ok";
  dom.output.textContent = JSON.stringify(payload, null, 2);
}

function renderError(code, message) {
  dom.resultBadge.textContent = code;
  dom.resultBadge.className = "badge badge-danger";
  dom.resultBadge.hidden = false;

  dom.output.className = "human-output is-error";
  const codeSpan = document.createElement("span");
  codeSpan.className = "human-error-code";
  codeSpan.textContent = code;
  const detailText = document.createTextNode(message);
  dom.output.replaceChildren(codeSpan, detailText);
}

function syncRunDisabled() {
  const hasTool = Boolean(dom.toolSelect.value && state.toolsByName.has(dom.toolSelect.value));
  dom.runBtn.disabled = state.inFlight || state.loadingTools || !hasTool;
}

function updateSelectedTool() {
  showInlineError("");
  const tool = state.toolsByName.get(dom.toolSelect.value);
  if (!tool) {
    dom.toolKind.hidden = true;
    dom.toolPrice.hidden = true;
    dom.intentField.hidden = true;
    dom.toolDesc.textContent = state.tools.length === 0 ? "No tools available." : "Select a tool.";
    dom.argsInput.value = "{}";
    syncRunDisabled();
    return;
  }

  dom.toolKind.textContent = tool.acting ? "acting" : "read-only";
  dom.toolKind.className = `badge ${tool.acting ? "badge-warn" : "badge-muted"}`;
  dom.toolKind.hidden = false;

  if (tool.price_key) {
    dom.toolPrice.textContent = `price: ${tool.price_key}`;
    dom.toolPrice.hidden = false;
  } else {
    dom.toolPrice.hidden = true;
  }

  dom.toolDesc.textContent = tool.description || "";
  dom.argsInput.value = buildArgsSkeleton(tool.input_schema);
  dom.intentField.hidden = !tool.acting;
  dom.intentInput.value = "";
  syncRunDisabled();
}

function renderToolSelect(tools) {
  const previous = dom.toolSelect.value;
  dom.toolSelect.replaceChildren();
  state.toolsByName.clear();

  if (tools.length === 0) {
    const emptyOpt = document.createElement("option");
    emptyOpt.value = "";
    emptyOpt.textContent = "No tools available";
    dom.toolSelect.appendChild(emptyOpt);
    dom.toolSelect.disabled = true;
    updateSelectedTool();
    return;
  }

  const groups = new Map();
  for (const tool of tools) {
    state.toolsByName.set(tool.name, tool);
    const groupName = tool.group || "other";
    if (!groups.has(groupName)) {
      groups.set(groupName, []);
    }
    groups.get(groupName).push(tool);
  }

  for (const [groupName, groupTools] of groups.entries()) {
    const optgroup = document.createElement("optgroup");
    optgroup.label = groupName;
    for (const tool of groupTools) {
      const option = document.createElement("option");
      option.value = tool.name;
      option.textContent = tool.name;
      optgroup.appendChild(option);
    }
    dom.toolSelect.appendChild(optgroup);
  }

  dom.toolSelect.disabled = false;
  if (previous && state.toolsByName.has(previous)) {
    dom.toolSelect.value = previous;
  }
  updateSelectedTool();
}

async function loadTools(token) {
  if (!token || state.loadingTools) {
    return;
  }
  state.token = token;
  state.loadingTools = true;
  dom.toolsMeta.textContent = "Loading…";
  syncRunDisabled();
  try {
    const payload = await apiFetch("/api/human/tools");
    const tools = Array.isArray(payload?.tools) ? payload.tools : [];
    state.tools = tools;
    state.loadedToken = token;
    dom.toolsMeta.textContent = `${tools.length} tools`;
    renderToolSelect(tools);
  } catch (err) {
    state.loadedToken = "";
    state.tools = [];
    renderToolSelect([]);
    const code = err instanceof ApiError ? err.code : "ERROR";
    const msg = err instanceof Error ? err.message : String(err);
    dom.toolsMeta.textContent = "Unavailable";
    dom.toolDesc.textContent = "Could not load human tools.";
    renderError(code, msg);
  } finally {
    state.loadingTools = false;
    syncRunDisabled();
  }
}

async function handleSubmit(event) {
  event.preventDefault();
  if (state.inFlight) {
    return;
  }
  const tool = state.toolsByName.get(dom.toolSelect.value);
  if (!tool) {
    return;
  }

  let parsedArgs;
  try {
    parsedArgs = JSON.parse(dom.argsInput.value);
  } catch (err) {
    const detail = err instanceof Error ? err.message : String(err);
    showInlineError(`Invalid JSON: ${detail}`);
    return;
  }
  if (parsedArgs === null || typeof parsedArgs !== "object" || Array.isArray(parsedArgs)) {
    showInlineError("Args must be a JSON object.");
    return;
  }
  showInlineError("");

  const bodyArgs = { ...parsedArgs };
  if (tool.acting) {
    const intent = dom.intentInput.value.trim();
    if (intent) {
      bodyArgs.intent = intent;
    }
  }

  state.inFlight = true;
  dom.runBtn.textContent = "Running…";
  syncRunDisabled();
  try {
    const payload = await apiFetch("/api/human/act", {
      method: "POST",
      body: JSON.stringify({ tool: tool.name, args: bodyArgs }),
    });
    renderSuccess(payload);
  } catch (err) {
    const code = err instanceof ApiError ? err.code : "ERROR";
    const msg = err instanceof Error ? err.message : String(err);
    renderError(code, msg);
  } finally {
    state.inFlight = false;
    dom.runBtn.textContent = "Run";
    syncRunDisabled();
  }
}

function wireEvents() {
  if (!dom.form) {
    return;
  }
  dom.toolSelect.addEventListener("change", updateSelectedTool);
  dom.argsInput.addEventListener("input", () => showInlineError(""));
  dom.form.addEventListener("submit", handleSubmit);

  if (dom.tokenForm) {
    // Capture phase: dashboard.js clears the input in its own submit handler,
    // which is registered first. Fall back to the token it just stored.
    dom.tokenForm.addEventListener(
      "submit",
      () => {
        const typed = dom.tokenInput ? dom.tokenInput.value.trim() : "";
        const entered = typed || readStoredToken();
        if (entered && entered !== state.loadedToken) {
          loadTools(entered);
        }
      },
      { capture: true },
    );
  }
}

function boot() {
  if (!dom.form) {
    return;
  }
  wireEvents();
  const initialToken = readInitialToken();
  if (initialToken) {
    loadTools(initialToken);
  } else {
    syncRunDisabled();
  }
}

boot();
