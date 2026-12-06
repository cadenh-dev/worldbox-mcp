import { connect } from "../shared/ws.js";

const TOKEN_STORAGE_KEY = "aigod.dashboard.token";
const POLL_INTERVAL_MS = 2000;
const MAX_EVENTS = 200;
const MAX_GOD_ACTIONS = 5;
const FALLBACK_COLOR = "#888888";

const state = {
  token: "",
  apiState: null,
  wsGods: new Map(),
  decisionsByGod: new Map(),
  lastDecisionSeq: 0,
  costs: [],
  timeRequests: [],
  events: [],
  seenEventSeqs: new Set(),
  pollTimer: null,
  pollingInFlight: false,
  wsStartedToken: null,
  authRequired: false,
};

const dom = {
  episodeBadge: document.getElementById("episode-badge"),
  wsBadge: document.getElementById("ws-badge"),
  timeYear: document.getElementById("time-year"),
  timeAge: document.getElementById("time-age"),
  timePaused: document.getElementById("time-paused"),
  btnPause: document.getElementById("btn-pause"),
  btnResume: document.getElementById("btn-resume"),
  speedSelect: document.getElementById("speed-select"),
  btnToken: document.getElementById("btn-token"),
  statusBanner: document.getElementById("status-banner"),
  godsCount: document.getElementById("gods-count"),
  godsList: document.getElementById("gods-list"),
  requestsCount: document.getElementById("requests-count"),
  requestsList: document.getElementById("requests-list"),
  costsTotal: document.getElementById("costs-total"),
  costsBody: document.getElementById("costs-body"),
  filterImportance: document.getElementById("filter-importance"),
  filterType: document.getElementById("filter-type"),
  filterGod: document.getElementById("filter-god"),
  eventsList: document.getElementById("events-list"),
  tokenModal: document.getElementById("token-modal"),
  tokenForm: document.getElementById("token-form"),
  tokenModalMessage: document.getElementById("token-modal-message"),
  tokenInput: document.getElementById("token-input"),
  tokenCancel: document.getElementById("token-cancel"),
  confirmModal: document.getElementById("confirm-modal"),
  confirmMessage: document.getElementById("confirm-modal-message"),
  confirmCancel: document.getElementById("confirm-cancel"),
  confirmOk: document.getElementById("confirm-ok"),
};

function readStoredToken() {
  try {
    return sessionStorage.getItem(TOKEN_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

function writeStoredToken(token) {
  try {
    if (token) {
      sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage restrictions.
  }
}

function extractInitialToken() {
  const params = new URLSearchParams(location.search);
  if (!params.has("token")) {
    return readStoredToken();
  }
  const fromQuery = (params.get("token") || "").trim();
  if (fromQuery) {
    writeStoredToken(fromQuery);
  }
  params.delete("token");
  const query = params.toString();
  const cleanUrl = `${location.pathname}${query ? `?${query}` : ""}${location.hash}`;
  history.replaceState(null, "", cleanUrl);
  return fromQuery || readStoredToken();
}

function showBanner(message) {
  if (!message) {
    dom.statusBanner.hidden = true;
    dom.statusBanner.textContent = "";
    return;
  }
  dom.statusBanner.textContent = message;
  dom.statusBanner.hidden = false;
}

function showTokenPrompt(message, { allowCancel = true } = {}) {
  dom.tokenModalMessage.textContent = message;
  dom.tokenInput.value = "";
  dom.tokenCancel.hidden = !allowCancel;
  dom.tokenModal.hidden = false;
  dom.tokenInput.focus();
}

function hideTokenPrompt() {
  dom.tokenModal.hidden = true;
  dom.tokenInput.value = "";
}

function askConfirm(message) {
  return new Promise((resolve) => {
    dom.confirmMessage.textContent = message;
    dom.confirmModal.hidden = false;

    function finish(accepted) {
      dom.confirmModal.hidden = true;
      dom.confirmCancel.removeEventListener("click", onCancel);
      dom.confirmOk.removeEventListener("click", onConfirm);
      resolve(accepted);
    }

    function onCancel() {
      finish(false);
    }

    function onConfirm() {
      finish(true);
    }

    dom.confirmCancel.addEventListener("click", onCancel);
    dom.confirmOk.addEventListener("click", onConfirm);
  });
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
  if (response.status === 401) {
    state.authRequired = true;
    stopPolling();
    showTokenPrompt("Dashboard token was rejected (401). Enter a valid token.", {
      allowCancel: false,
    });
    const errorMessage = payload?.error?.message || "Unauthorized";
    throw new Error(errorMessage);
  }
  if (!response.ok) {
    const code = payload?.error?.code || `HTTP_${response.status}`;
    const msg = payload?.error?.message || response.statusText || "Request failed";
    throw new Error(`${code}: ${msg}`);
  }
  state.authRequired = false;
  return payload;
}

function safePortraitUrl(url) {
  if (typeof url !== "string" || url.trim() === "") {
    return null;
  }
  const trimmed = url.trim();
  if (trimmed.startsWith("/") && !trimmed.startsWith("//")) {
    return trimmed;
  }
  return null;
}

function pickPortraitUrl(wsGod) {
  if (!wsGod || !wsGod.portrait_urls || typeof wsGod.portrait_urls !== "object") {
    return null;
  }
  const order = ["neutral", "pleased", "angry", "shocked"];
  for (const emotion of order) {
    const candidate = safePortraitUrl(wsGod.portrait_urls[emotion]);
    if (candidate) {
      return candidate;
    }
  }
  for (const value of Object.values(wsGod.portrait_urls)) {
    const candidate = safePortraitUrl(value);
    if (candidate) {
      return candidate;
    }
  }
  return null;
}

function safeColor(hex) {
  return typeof hex === "string" && /^#[0-9A-Fa-f]{6}$/.test(hex) ? hex : FALLBACK_COLOR;
}

function godColor(godId) {
  const apiGod = state.apiState?.gods?.find((g) => g.god_id === godId);
  if (apiGod) {
    return safeColor(apiGod.color_hex);
  }
  const wsGod = state.wsGods.get(godId);
  if (wsGod) {
    return safeColor(wsGod.color_hex);
  }
  return FALLBACK_COLOR;
}

function renderTopbar() {
  const apiState = state.apiState;
  if (!apiState) {
    return;
  }
  const episode = apiState.episode;
  if (episode && episode.episode_id) {
    const scenario = episode.scenario_id ? ` (${episode.scenario_id})` : "";
    dom.episodeBadge.textContent = `${episode.episode_id}${scenario}`;
  } else {
    dom.episodeBadge.textContent = "No episode";
  }

  const time = apiState.time;
  dom.timeYear.textContent = time.year > 0 ? `Year ${time.year}` : "Year —";
  if (time.age_id) {
    dom.timeAge.textContent = time.age_id;
    dom.timeAge.hidden = false;
  } else {
    dom.timeAge.hidden = true;
  }
  dom.timePaused.textContent = time.paused ? "Paused" : "Running";
  dom.timePaused.className = `badge ${time.paused ? "badge-paused" : "badge-running"}`;
  dom.btnPause.classList.toggle("is-active", Boolean(time.paused));
  dom.btnResume.classList.toggle("is-active", !time.paused);

  const desiredSpeed = time.speed_id || "";
  if (document.activeElement !== dom.speedSelect) {
    const hasOption = Array.from(dom.speedSelect.options).some((opt) => opt.value === desiredSpeed);
    dom.speedSelect.value = hasOption ? desiredSpeed : "";
  }
}

function renderGods() {
  const gods = state.apiState?.gods || [];
  dom.godsCount.textContent = String(gods.length);
  dom.godsList.replaceChildren();

  if (gods.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty-note";
    empty.textContent = "No gods configured.";
    dom.godsList.appendChild(empty);
    return;
  }

  for (const god of gods) {
    const wsGod = state.wsGods.get(god.god_id);
    const color = safeColor(god.color_hex);
    const card = document.createElement("article");
    card.className = `god-card${god.enabled ? "" : " is-disabled"}`;
    card.style.setProperty("--god-color", color);

    const head = document.createElement("div");
    head.className = "god-head";

    const avatar = document.createElement("div");
    avatar.className = "god-avatar";
    const portraitUrl = pickPortraitUrl(wsGod);
    if (portraitUrl) {
      const img = document.createElement("img");
      img.src = portraitUrl;
      img.alt = `${god.name} portrait`;
      img.addEventListener("error", () => {
        avatar.replaceChildren(makeColorDisc(god.name, color));
      });
      avatar.appendChild(img);
    } else {
      avatar.appendChild(makeColorDisc(god.name, color));
    }

    const titleBlock = document.createElement("div");
    titleBlock.className = "god-title-block";

    const nameRow = document.createElement("div");
    nameRow.className = "god-name-row";
    const nameEl = document.createElement("span");
    nameEl.className = "god-name";
    nameEl.textContent = god.name;
    nameRow.appendChild(nameEl);
    if (god.name !== god.god_id) {
      const idEl = document.createElement("span");
      idEl.className = "god-id";
      idEl.textContent = `(${god.god_id})`;
      nameRow.appendChild(idEl);
    }

    const badges = document.createElement("div");
    badges.className = "god-badges";

    const roleBadge = document.createElement("span");
    roleBadge.className = "badge badge-muted";
    roleBadge.textContent = god.role;
    badges.appendChild(roleBadge);

    const enabledBadge = document.createElement("span");
    enabledBadge.className = `badge ${god.enabled ? "badge-ok" : "badge-danger"}`;
    enabledBadge.textContent = god.enabled ? "Enabled" : "Disabled";
    badges.appendChild(enabledBadge);

    if (god.patron_kingdom_id != null) {
      const patronBadge = document.createElement("span");
      patronBadge.className = "badge badge-muted";
      patronBadge.textContent = `Patron #${god.patron_kingdom_id}`;
      badges.appendChild(patronBadge);
    }

    titleBlock.append(nameRow, badges);

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    if (god.enabled) {
      toggleBtn.className = "btn btn-sm btn-danger";
      toggleBtn.textContent = "Kill";
      toggleBtn.addEventListener("click", () => handleGodToggle(god, "kill_god"));
    } else {
      toggleBtn.className = "btn btn-sm btn-ok";
      toggleBtn.textContent = "Revive";
      toggleBtn.addEventListener("click", () => handleGodToggle(god, "revive_god"));
    }

    head.append(avatar, titleBlock, toggleBtn);
    card.appendChild(head);

    const manaBlock = document.createElement("div");
    manaBlock.className = "mana-block";
    const manaRow = document.createElement("div");
    manaRow.className = "mana-row";
    const manaLabel = document.createElement("span");
    manaLabel.textContent = "Mana";
    const manaValue = document.createElement("span");
    manaValue.className = "mana-value";
    if (god.role === "god" && god.mana_max > 0) {
      manaValue.textContent = `${god.mana} / ${god.mana_max}`;
      const track = document.createElement("div");
      track.className = "progress-track";
      const fill = document.createElement("div");
      fill.className = "progress-fill";
      const pct = Math.max(0, Math.min(100, (god.mana / god.mana_max) * 100));
      fill.style.width = `${pct.toFixed(1)}%`;
      track.appendChild(fill);
      manaRow.append(manaLabel, manaValue);
      manaBlock.append(manaRow, track);
    } else {
      manaValue.textContent = "—";
      manaRow.append(manaLabel, manaValue);
      manaBlock.appendChild(manaRow);
    }
    card.appendChild(manaBlock);

    const actionsSection = document.createElement("div");
    actionsSection.className = "god-actions-section";
    const actionsTitle = document.createElement("div");
    actionsTitle.className = "god-actions-title";
    actionsTitle.textContent = "Recent Actions";
    actionsSection.appendChild(actionsTitle);

    const recent = state.decisionsByGod.get(god.god_id) || [];
    if (recent.length === 0) {
      const none = document.createElement("div");
      none.className = "empty-note";
      none.textContent = "No actions recorded yet.";
      actionsSection.appendChild(none);
    } else {
      const list = document.createElement("ul");
      list.className = "god-actions-list";
      for (const action of recent) {
        const item = document.createElement("li");
        item.className = "god-action-row";
        const toolSpan = document.createElement("span");
        toolSpan.className = `god-action-tool${action.ok ? "" : " god-action-fail"}`;
        toolSpan.textContent = action.ok
          ? action.tool
          : `${action.tool} (${action.error_code || "err"})`;
        if (action.intent) {
          toolSpan.title = action.intent;
        }
        const metaSpan = document.createElement("span");
        metaSpan.className = "god-action-meta";
        const yearText = action.year ? `Y${action.year} · ` : "";
        metaSpan.textContent = `${yearText}${action.cost}m`;
        item.append(toolSpan, metaSpan);
        list.appendChild(item);
      }
      actionsSection.appendChild(list);
    }

    card.appendChild(actionsSection);
    dom.godsList.appendChild(card);
  }
}

function makeColorDisc(name, color) {
  const disc = document.createElement("div");
  disc.className = "god-disc";
  disc.style.background = color;
  disc.textContent = (name || "?").slice(0, 1).toUpperCase();
  return disc;
}

function renderTimeRequests() {
  const items = state.timeRequests || [];
  dom.requestsCount.textContent = String(items.length);
  dom.requestsList.replaceChildren();

  if (items.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty-note";
    empty.textContent = "No pending time requests.";
    dom.requestsList.appendChild(empty);
    return;
  }

  for (const req of items) {
    const row = document.createElement("div");
    row.className = "request-item";

    const info = document.createElement("div");
    info.className = "request-info";

    const title = document.createElement("div");
    title.className = "request-title";
    const actionLabel = req.speed_id ? `${req.action} (${req.speed_id})` : req.action;
    title.textContent = `${req.god_id} → ${actionLabel}`;
    info.appendChild(title);

    if (req.reason) {
      const reason = document.createElement("div");
      reason.className = "request-reason";
      reason.textContent = req.reason;
      info.appendChild(reason);
    }

    const time = document.createElement("div");
    time.className = "request-time";
    time.textContent = formatWallTime(req.wall_time);
    info.appendChild(time);

    const buttons = document.createElement("div");
    buttons.className = "request-buttons";

    const approveBtn = document.createElement("button");
    approveBtn.type = "button";
    approveBtn.className = "btn btn-sm btn-ok";
    approveBtn.textContent = "Approve";
    approveBtn.addEventListener("click", () => handleTimeRequest(req.request_id, "approve"));

    const rejectBtn = document.createElement("button");
    rejectBtn.type = "button";
    rejectBtn.className = "btn btn-sm btn-danger";
    rejectBtn.textContent = "Reject";
    rejectBtn.addEventListener("click", () => handleTimeRequest(req.request_id, "reject"));

    buttons.append(approveBtn, rejectBtn);
    row.append(info, buttons);
    dom.requestsList.appendChild(row);
  }
}

function renderCosts() {
  const costs = state.costs || [];
  const billingLabels = { api: "API", subscription: "subscription", external: "external", none: "—" };
  dom.costsBody.replaceChildren();

  let totalUsd = 0;
  let totalIn = 0;
  let totalOut = 0;
  let totalCacheRead = 0;
  let totalCacheWrite = 0;
  let totalNotional = 0;
  let hasNotional = false;

  if (costs.length === 0) {
    dom.costsTotal.textContent = "$0.00";
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 8;
    td.className = "empty-note";
    td.textContent = "No spend recorded yet.";
    tr.appendChild(td);
    dom.costsBody.appendChild(tr);
    return;
  }

  for (const row of costs) {
    const billing = Object.hasOwn(billingLabels, row.billing) ? row.billing : "api";
    const usd = Number(row.usd) || 0;
    const tokensIn = Number(row.tokens_in) || 0;
    const tokensOut = Number(row.tokens_out) || 0;
    const cacheRead = Number(row.tokens_cache_read) || 0;
    const cacheWrite = Number(row.tokens_cache_write) || 0;
    const notional = row.notional_usd == null ? null : Number(row.notional_usd);
    totalUsd += usd;
    totalIn += tokensIn;
    totalOut += tokensOut;
    totalCacheRead += cacheRead;
    totalCacheWrite += cacheWrite;
    if (notional != null) {
      hasNotional = true;
      totalNotional += notional;
    }

    const tr = document.createElement("tr");

    const godCell = document.createElement("td");
    const godWrap = document.createElement("span");
    godWrap.className = "event-god";
    const dot = document.createElement("span");
    dot.className = "dot";
    dot.style.background = godColor(row.god_id);
    const label = document.createElement("span");
    label.textContent = row.god_id;
    godWrap.append(dot, label);
    godCell.appendChild(godWrap);

    const billingCell = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = `billing-badge billing-${billing}`;
    badge.textContent = billingLabels[billing];
    billingCell.appendChild(badge);

    const inCell = document.createElement("td");
    inCell.className = "num";
    inCell.textContent = tokensIn.toLocaleString();

    const outCell = document.createElement("td");
    outCell.className = "num";
    outCell.textContent = tokensOut.toLocaleString();

    const cacheCell = document.createElement("td");
    cacheCell.className = "num";
    cacheCell.textContent = `${cacheRead.toLocaleString()} / ${cacheWrite.toLocaleString()}`;

    const wakesCell = document.createElement("td");
    wakesCell.className = "num";
    if (row.wakes == null) {
      wakesCell.textContent = "—";
    } else {
      const unreported = Number(row.wakes_unreported) || 0;
      wakesCell.textContent =
        unreported > 0 ? `${row.wakes} (${unreported} without usage)` : String(row.wakes);
    }

    const usdCell = document.createElement("td");
    usdCell.className = "num";
    if (billing === "external") {
      usdCell.textContent = "—";
      usdCell.title = "usage is not visible to the hub";
    } else if (billing === "subscription" || notional != null) {
      // A disabled or killed subscription god keeps its notional history.
      const billed = document.createElement("div");
      billed.textContent = `$${usd.toFixed(4)}`;
      usdCell.appendChild(billed);
      if (notional != null) {
        const note = document.createElement("div");
        note.className = "cost-notional";
        note.textContent = `~$${notional.toFixed(4)} notional · not billed`;
        usdCell.appendChild(note);
      }
    } else {
      usdCell.textContent = `$${usd.toFixed(4)}`;
    }

    const budgetCell = document.createElement("td");
    budgetCell.className = "budget-cell";
    if (row.budget_usd != null && row.budget_usd > 0) {
      const ratio = usd / row.budget_usd;
      const pct = Math.max(0, Math.min(100, ratio * 100));
      const labelEl = document.createElement("div");
      labelEl.className = "budget-label";
      labelEl.textContent = `$${usd.toFixed(2)} / $${row.budget_usd.toFixed(2)} (${Math.round(ratio * 100)}%)`;
      const track = document.createElement("div");
      track.className = "progress-track";
      const fill = document.createElement("div");
      fill.className = `progress-fill ${budgetClass(ratio)}`;
      fill.style.width = `${pct.toFixed(1)}%`;
      track.appendChild(fill);
      budgetCell.append(labelEl, track);
    } else {
      const labelEl = document.createElement("div");
      labelEl.className = "budget-label";
      labelEl.textContent = row.budget_usd === 0 ? "$0.00 cap" : "—";
      budgetCell.appendChild(labelEl);
    }

    tr.append(godCell, billingCell, inCell, outCell, cacheCell, wakesCell, usdCell, budgetCell);
    dom.costsBody.appendChild(tr);
  }

  dom.costsTotal.replaceChildren();
  const billedTotal = document.createElement("span");
  billedTotal.textContent = `$${totalUsd.toFixed(4)}`;
  dom.costsTotal.appendChild(billedTotal);
  if (hasNotional) {
    const notionalTotal = document.createElement("span");
    notionalTotal.className = "cost-notional";
    notionalTotal.textContent = ` · ~$${totalNotional.toFixed(4)} notional`;
    dom.costsTotal.appendChild(notionalTotal);
  }

  const totalRow = document.createElement("tr");
  totalRow.className = "total-row";
  const tLabel = document.createElement("td");
  tLabel.textContent = "Total";
  const tBilling = document.createElement("td");
  tBilling.textContent = "";
  const tIn = document.createElement("td");
  tIn.className = "num";
  tIn.textContent = totalIn.toLocaleString();
  const tOut = document.createElement("td");
  tOut.className = "num";
  tOut.textContent = totalOut.toLocaleString();
  const tCache = document.createElement("td");
  tCache.className = "num";
  tCache.textContent = `${totalCacheRead.toLocaleString()} / ${totalCacheWrite.toLocaleString()}`;
  const tWakes = document.createElement("td");
  tWakes.textContent = "";
  const tUsd = document.createElement("td");
  tUsd.className = "num";
  tUsd.textContent = `$${totalUsd.toFixed(4)}`;
  const tBudget = document.createElement("td");
  tBudget.textContent = "";
  totalRow.append(tLabel, tBilling, tIn, tOut, tCache, tWakes, tUsd, tBudget);
  dom.costsBody.appendChild(totalRow);
}

function budgetClass(ratio) {
  if (ratio >= 0.95) {
    return "budget-fill-danger";
  }
  if (ratio >= 0.75) {
    return "budget-fill-warn";
  }
  return "budget-fill-ok";
}

function syncGodFilterOptions() {
  const current = dom.filterGod.value;
  const known = new Set(["nature"]);
  for (const god of state.apiState?.gods || []) {
    known.add(god.god_id);
  }
  for (const ev of state.events) {
    if (ev.caused_by) {
      known.add(ev.caused_by);
    }
  }
  const sorted = Array.from(known).sort();
  dom.filterGod.replaceChildren();
  const allOption = document.createElement("option");
  allOption.value = "";
  allOption.textContent = "All";
  dom.filterGod.appendChild(allOption);
  for (const id of sorted) {
    const opt = document.createElement("option");
    opt.value = id;
    opt.textContent = id;
    dom.filterGod.appendChild(opt);
  }
  if (known.has(current)) {
    dom.filterGod.value = current;
  }
}

function renderEvents() {
  const minImportance = Math.max(0, Math.min(100, Number(dom.filterImportance.value) || 0));
  const typeNeedle = (dom.filterType.value || "").trim().toLowerCase();
  const godFilter = dom.filterGod.value;

  const filtered = state.events.filter((ev) => {
    if (ev.importance < minImportance) {
      return false;
    }
    if (typeNeedle && !String(ev.type || "").toLowerCase().includes(typeNeedle)) {
      return false;
    }
    if (godFilter && ev.caused_by !== godFilter) {
      return false;
    }
    return true;
  });

  dom.eventsList.replaceChildren();
  if (filtered.length === 0) {
    const empty = document.createElement("div");
    empty.className = "empty-note";
    empty.textContent = state.events.length === 0 ? "Waiting for live events…" : "No events match current filters.";
    dom.eventsList.appendChild(empty);
    return;
  }

  for (const ev of filtered) {
    const row = document.createElement("div");
    row.className = "event-row";

    const seq = document.createElement("span");
    seq.className = "event-seq";
    seq.textContent = `#${ev.seq}`;

    const year = document.createElement("span");
    year.className = "event-year";
    year.textContent = ev.year > 0 ? `Y${ev.year}` : "Y—";

    const imp = document.createElement("span");
    imp.className = `badge ${ev.importance >= 70 ? "badge-warn" : "badge-muted"}`;
    imp.textContent = String(ev.importance);

    const typeEl = document.createElement("span");
    typeEl.className = "event-type";
    typeEl.textContent = ev.type;
    typeEl.title = ev.type;

    const godEl = document.createElement("span");
    godEl.className = "event-god";
    const dot = document.createElement("span");
    dot.className = "dot";
    dot.style.background = ev.caused_by && ev.caused_by !== "nature" ? godColor(ev.caused_by) : "#888888";
    const godName = document.createElement("span");
    godName.textContent = ev.caused_by || "—";
    godEl.append(dot, godName);

    const textEl = document.createElement("span");
    textEl.className = "event-text";
    textEl.textContent = ev.text;

    row.append(seq, year, imp, typeEl, godEl, textEl);
    dom.eventsList.appendChild(row);
  }
}

function pushEvent(ev) {
  if (!ev || typeof ev.seq !== "number") {
    return;
  }
  if (state.seenEventSeqs.has(ev.seq)) {
    return;
  }
  state.seenEventSeqs.add(ev.seq);
  state.events.unshift(ev);
  state.events.sort((a, b) => b.seq - a.seq);
  if (state.events.length > MAX_EVENTS) {
    const dropped = state.events.splice(MAX_EVENTS);
    for (const item of dropped) {
      state.seenEventSeqs.delete(item.seq);
    }
  }
  syncGodFilterOptions();
  renderEvents();
}

function recordDecisions(records) {
  for (const record of records) {
    if (typeof record.seq === "number" && record.seq > state.lastDecisionSeq) {
      state.lastDecisionSeq = record.seq;
    }
    const existing = state.decisionsByGod.get(record.god_id) || [];
    if (existing.some((item) => item.seq === record.seq)) {
      continue;
    }
    existing.unshift(record);
    existing.sort((a, b) => b.seq - a.seq);
    if (existing.length > MAX_GOD_ACTIONS) {
      existing.length = MAX_GOD_ACTIONS;
    }
    state.decisionsByGod.set(record.god_id, existing);
  }
}

async function fetchNewDecisions() {
  let hasMore = true;
  let pages = 0;
  while (hasMore && pages < 20) {
    const data = await apiFetch(
      `/api/decisions?after=${encodeURIComponent(state.lastDecisionSeq)}&limit=500`,
    );
    const items = Array.isArray(data.decisions) ? data.decisions : [];
    if (items.length > 0) {
      recordDecisions(items);
    }
    hasMore = Boolean(data.has_more) && items.length > 0;
    pages += 1;
  }
}

async function pollOnce() {
  if (!state.token || state.authRequired || state.pollingInFlight || document.hidden) {
    return;
  }
  state.pollingInFlight = true;
  try {
    const [apiState, costsPayload, requestsPayload] = await Promise.all([
      apiFetch("/api/state"),
      apiFetch("/api/costs"),
      apiFetch("/api/time_requests"),
      fetchNewDecisions(),
    ]);
    state.apiState = apiState;
    state.costs = Array.isArray(costsPayload.costs) ? costsPayload.costs : [];
    state.timeRequests = Array.isArray(requestsPayload.requests) ? requestsPayload.requests : [];
    showBanner("");
    renderTopbar();
    renderGods();
    renderTimeRequests();
    renderCosts();
    syncGodFilterOptions();
  } catch (error) {
    if (!state.authRequired) {
      showBanner(error instanceof Error ? error.message : String(error));
    }
  } finally {
    state.pollingInFlight = false;
  }
}

function startPolling() {
  stopPolling();
  if (!state.token || state.authRequired || document.hidden) {
    return;
  }
  pollOnce();
  state.pollTimer = setInterval(pollOnce, POLL_INTERVAL_MS);
}

function stopPolling() {
  if (state.pollTimer !== null) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function ensureWebSocket() {
  if (!state.token || state.wsStartedToken === state.token) {
    return;
  }
  state.wsStartedToken = state.token;
  dom.wsBadge.textContent = "WS: connecting";
  dom.wsBadge.className = "badge badge-muted";

  connect({
    page: "dashboard",
    token: state.token,
    handlers: {
      god_state(msg) {
        dom.wsBadge.textContent = "WS: live";
        dom.wsBadge.className = "badge badge-ok";
        state.wsGods.clear();
        for (const god of msg.gods || []) {
          state.wsGods.set(god.god_id, god);
        }
        renderGods();
      },
      event(msg) {
        dom.wsBadge.textContent = "WS: live";
        dom.wsBadge.className = "badge badge-ok";
        pushEvent(msg.event);
      },
    },
  });
}

async function sendControl(body) {
  try {
    await apiFetch("/api/control", {
      method: "POST",
      body: JSON.stringify(body),
    });
    showBanner("");
    await pollOnce();
  } catch (error) {
    showBanner(error instanceof Error ? error.message : String(error));
  }
}

async function handleGodToggle(god, action) {
  const verb = action === "kill_god" ? "Kill" : "Revive";
  const ok = await askConfirm(`${verb} ${god.name} (${god.god_id})?`);
  if (!ok) {
    return;
  }
  await sendControl({ action, god_id: god.god_id });
}

async function handleTimeRequest(requestId, action) {
  await sendControl({ action, request_id: requestId });
}

function formatWallTime(iso) {
  if (typeof iso !== "string" || !iso) {
    return "";
  }
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return parsed.toLocaleTimeString();
}

function wireEvents() {
  dom.btnPause.addEventListener("click", () => sendControl({ action: "pause" }));
  dom.btnResume.addEventListener("click", () => sendControl({ action: "resume" }));
  dom.speedSelect.addEventListener("change", () => {
    const speedId = dom.speedSelect.value;
    if (speedId) {
      sendControl({ action: "speed", speed_id: speedId });
    }
  });

  dom.btnToken.addEventListener("click", () => {
    showTokenPrompt("Update the dashboard bearer token.", { allowCancel: true });
  });

  dom.tokenCancel.addEventListener("click", () => {
    hideTokenPrompt();
  });

  dom.tokenForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const entered = dom.tokenInput.value.trim();
    if (!entered) {
      return;
    }
    state.token = entered;
    state.authRequired = false;
    writeStoredToken(entered);
    hideTokenPrompt();
    ensureWebSocket();
    startPolling();
  });

  dom.filterImportance.addEventListener("input", renderEvents);
  dom.filterType.addEventListener("input", renderEvents);
  dom.filterGod.addEventListener("change", renderEvents);

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopPolling();
    } else {
      startPolling();
    }
  });
}

function boot() {
  wireEvents();
  renderTimeRequests();
  renderCosts();
  renderEvents();
  state.token = extractInitialToken();
  if (!state.token) {
    showTokenPrompt("Enter the dashboard bearer token (`AIGOD_DASHBOARD_TOKEN`).", {
      allowCancel: false,
    });
    return;
  }
  ensureWebSocket();
  startPolling();
}

boot();
