import { layoutFamilyTree } from "./layout.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const STAGE_WIDTH = 1920;
const STAGE_HEIGHT = 1080;
const CARD_WIDTH = 184;
const CARD_HEIGHT = 76;
const CARD_RADIUS = 12;
const VIEWBOX_PAD_X = 96;
const VIEWBOX_PAD_Y = 72;
const MIN_VIEWBOX_WIDTH = 1280;
const MIN_VIEWBOX_HEIGHT = 720;
const DEFAULT_REFRESH_S = 30;
const MIN_REFRESH_S = 5;
const FETCH_TIMEOUT_MS = 15000;
const ROW_STAGGER_MS = 150;
const EXIT_DURATION_MS = 320;
const MAX_NAME_CHARS = 17;
const TOKEN_STORAGE_KEY = "aigod.tree.token";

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
    }
  } catch {
    // Ignore storage restrictions.
  }
}

function readToken(params) {
  if (!params.has("token")) {
    return readStoredToken();
  }
  const token = (params.get("token") || "").trim();
  if (token) {
    writeStoredToken(token);
  }
  params.delete("token");
  const query = params.toString();
  const next = `${location.pathname}${query ? `?${query}` : ""}${location.hash}`;
  history.replaceState(null, "", next);
  return token || readStoredToken();
}

function parseRefreshSeconds(raw) {
  if (raw === null || raw.trim() === "") {
    return DEFAULT_REFRESH_S;
  }
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0) {
    return DEFAULT_REFRESH_S;
  }
  if (value === 0) {
    return 0;
  }
  return Math.max(MIN_REFRESH_S, value);
}

function updateStageScale() {
  const stage = document.getElementById("stage");
  if (!stage) {
    return;
  }
  const scale = Math.min(window.innerWidth / STAGE_WIDTH, window.innerHeight / STAGE_HEIGHT);
  stage.style.transform = Number.isFinite(scale) && scale > 0 ? `scale(${scale})` : "scale(1)";
}

function svgElement(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    el.setAttribute(key, String(value));
  }
  return el;
}

function truncateName(name) {
  const text = String(name || "").trim();
  if (text.length <= MAX_NAME_CHARS) {
    return text;
  }
  return `${text.slice(0, MAX_NAME_CHARS - 1).trimEnd()}…`;
}

function sanitizeErrorText(text, token) {
  const raw = String(text || "").trim();
  if (!token) {
    return raw;
  }
  return raw.split(token).join("[redacted]");
}

function createCrownIcon() {
  return svgElement("path", {
    class: "tree-crown",
    d: "M -9 4 L -11 -6 L -4 -1 L 0 -8 L 4 -1 L 11 -6 L 9 4 Z",
    transform: `translate(0, ${-CARD_HEIGHT / 2 + 16})`,
  });
}

function createDeadMark() {
  const mark = svgElement("text", {
    class: "tree-dead-mark",
    x: CARD_WIDTH / 2 - 18,
    y: -CARD_HEIGHT / 2 + 16,
  });
  mark.textContent = "†";
  return mark;
}

function buildElbowPath(parentNode, childNode) {
  const startX = parentNode.x;
  const startY = parentNode.y + CARD_HEIGHT / 2;
  const endX = childNode.x;
  const endY = childNode.y - CARD_HEIGHT / 2;
  const midY = parentNode.y + (childNode.y - parentNode.y) / 2;
  return `M ${startX} ${startY} V ${midY} H ${endX} V ${endY}`;
}

function computeViewBox(nodes) {
  if (!nodes.length) {
    return `${-MIN_VIEWBOX_WIDTH / 2} ${-MIN_VIEWBOX_HEIGHT / 2} ${MIN_VIEWBOX_WIDTH} ${MIN_VIEWBOX_HEIGHT}`;
  }
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const node of nodes) {
    minX = Math.min(minX, node.x - CARD_WIDTH / 2);
    maxX = Math.max(maxX, node.x + CARD_WIDTH / 2);
    minY = Math.min(minY, node.y - CARD_HEIGHT / 2);
    maxY = Math.max(maxY, node.y + CARD_HEIGHT / 2);
  }
  let width = maxX - minX + VIEWBOX_PAD_X * 2;
  let height = maxY - minY + VIEWBOX_PAD_Y * 2;
  const centerX = (minX + maxX) / 2;
  const centerY = (minY + maxY) / 2;

  width = Math.max(width, MIN_VIEWBOX_WIDTH);
  height = Math.max(height, MIN_VIEWBOX_HEIGHT);

  const stageRatio = STAGE_WIDTH / STAGE_HEIGHT;
  if (width / height > stageRatio) {
    height = width / stageRatio;
  } else {
    width = height * stageRatio;
  }

  return `${centerX - width / 2} ${centerY - height / 2} ${width} ${height}`;
}

function createTreeRenderer() {
  const svg = document.getElementById("tree-svg");
  const edgesLayer = document.getElementById("tree-edges");
  const nodesLayer = document.getElementById("tree-nodes");
  const overflowEl = document.getElementById("tree-overflow");
  const errorEl = document.getElementById("tree-error");
  const stageEl = document.getElementById("stage");
  const staleEl = document.createElement("div");
  staleEl.id = "tree-stale";
  staleEl.textContent = "stale";
  staleEl.hidden = true;
  Object.assign(staleEl.style, {
    position: "absolute",
    left: "48px",
    bottom: "36px",
    padding: "6px 14px",
    borderRadius: "999px",
    background: "rgba(20, 23, 32, 0.82)",
    border: "1px solid rgba(255, 255, 255, 0.16)",
    color: "#e4e1d8",
    fontSize: "14px",
    fontWeight: "600",
    letterSpacing: "0.04em",
    textTransform: "uppercase",
    pointerEvents: "none",
  });
  if (stageEl) {
    stageEl.appendChild(staleEl);
  }

  const renderedNodes = new Map();
  const renderedEdges = new Map();
  let hasRenderedOnce = false;

  function showError(message) {
    if (hasRenderedOnce) {
      staleEl.textContent = "stale";
      staleEl.title = message;
      staleEl.hidden = false;
      errorEl.hidden = true;
      return;
    }
    clear();
    errorEl.textContent = message;
    errorEl.hidden = false;
  }

  function hideError() {
    errorEl.textContent = "";
    errorEl.hidden = true;
    staleEl.hidden = true;
  }

  function clear() {
    for (const entry of renderedNodes.values()) {
      entry.outer.remove();
    }
    for (const entry of renderedEdges.values()) {
      entry.path.remove();
    }
    renderedNodes.clear();
    renderedEdges.clear();
    overflowEl.textContent = "";
    overflowEl.hidden = true;
    staleEl.hidden = true;
    hasRenderedOnce = false;
  }

  function updateNodeVisuals(entry, node, rootId) {
    entry.outer.setAttribute("transform", `translate(${node.x}, ${node.y})`);
    entry.outer.classList.toggle("is-king", node.is_king);
    entry.outer.classList.toggle("is-dead", !node.alive);
    entry.outer.classList.toggle("is-root", node.actor_id === rootId);
    entry.nameText.textContent = truncateName(node.name);
    entry.nameText.setAttribute("y", node.is_king ? "8" : "2");
    entry.crown.toggleAttribute("hidden", !node.is_king);
    entry.deadMark.toggleAttribute("hidden", node.alive);
  }

  function createNodeEntry(node, rootId, delayMs) {
    const outer = svgElement("g", {
      class: "tree-node",
      transform: `translate(${node.x}, ${node.y})`,
    });
    const inner = svgElement("g", { class: "tree-node-body is-entering" });
    inner.style.setProperty("--row-delay", `${delayMs}ms`);
    inner.addEventListener(
      "animationend",
      () => {
        inner.classList.remove("is-entering");
      },
      { once: true },
    );

    const card = svgElement("rect", {
      class: "tree-card",
      x: -CARD_WIDTH / 2,
      y: -CARD_HEIGHT / 2,
      width: CARD_WIDTH,
      height: CARD_HEIGHT,
      rx: CARD_RADIUS,
      ry: CARD_RADIUS,
    });
    const crown = createCrownIcon();
    const deadMark = createDeadMark();
    const nameText = svgElement("text", {
      class: "tree-name",
      x: 0,
      y: node.is_king ? 8 : 2,
    });

    inner.append(card, crown, deadMark, nameText);
    outer.appendChild(inner);

    const entry = { outer, inner, card, crown, deadMark, nameText };
    updateNodeVisuals(entry, node, rootId);
    return entry;
  }

  function removeAnimated(element, targetClassElement = element) {
    targetClassElement.classList.remove("is-entering");
    targetClassElement.classList.add("is-exiting");
    setTimeout(() => {
      element.remove();
    }, EXIT_DURATION_MS);
  }

  function render(data) {
    hideError();
    const layout = layoutFamilyTree(data.nodes || [], data.edges || [], data.root_id);
    svg.setAttribute("viewBox", computeViewBox(layout.nodes));

    const genDelayByNumber = new Map();
    layout.generations.forEach((gen, index) => {
      genDelayByNumber.set(gen, index * ROW_STAGGER_MS);
    });

    const nodeById = new Map();
    const nextNodeIds = new Set();
    for (const node of layout.nodes) {
      nodeById.set(node.actor_id, node);
      nextNodeIds.add(node.actor_id);
    }

    for (const [actorId, entry] of Array.from(renderedNodes.entries())) {
      if (!nextNodeIds.has(actorId)) {
        renderedNodes.delete(actorId);
        removeAnimated(entry.outer, entry.inner);
      }
    }

    for (const node of layout.nodes) {
      const existing = renderedNodes.get(node.actor_id);
      if (existing) {
        updateNodeVisuals(existing, node, layout.root_id);
      } else {
        const delayMs = hasRenderedOnce ? 0 : genDelayByNumber.get(node.generation) || 0;
        const created = createNodeEntry(node, layout.root_id, delayMs);
        renderedNodes.set(node.actor_id, created);
        nodesLayer.appendChild(created.outer);
      }
    }

    const nextEdgeKeys = new Set();
    for (const edge of layout.edges) {
      const key = `${edge.parent_id}->${edge.child_id}`;
      nextEdgeKeys.add(key);
    }

    for (const [key, entry] of Array.from(renderedEdges.entries())) {
      if (!nextEdgeKeys.has(key)) {
        renderedEdges.delete(key);
        removeAnimated(entry.path);
      }
    }

    for (const edge of layout.edges) {
      const parentNode = nodeById.get(edge.parent_id);
      const childNode = nodeById.get(edge.child_id);
      if (!parentNode || !childNode) {
        continue;
      }
      const key = `${edge.parent_id}->${edge.child_id}`;
      const d = buildElbowPath(parentNode, childNode);
      const existing = renderedEdges.get(key);
      if (existing) {
        existing.path.setAttribute("d", d);
      } else {
        const path = svgElement("path", { class: "tree-edge is-entering", d });
        const delayMs = hasRenderedOnce
          ? 0
          : genDelayByNumber.get(childNode.generation) || 0;
        path.style.setProperty("--row-delay", `${delayMs}ms`);
        path.addEventListener(
          "animationend",
          () => {
            path.classList.remove("is-entering");
          },
          { once: true },
        );
        renderedEdges.set(key, { path });
        edgesLayer.appendChild(path);
      }
    }

    if (layout.hidden_count > 0) {
      overflowEl.textContent = `+${layout.hidden_count} more`;
      overflowEl.hidden = false;
    } else {
      overflowEl.textContent = "";
      overflowEl.hidden = true;
    }

    hasRenderedOnce = true;
  }

  return { render, showError };
}

function buildApiQuery(params) {
  const actorId = (params.get("actor_id") || "").trim();
  const kingdomId = (params.get("kingdom_id") || "").trim();
  if (actorId && kingdomId) {
    return { error: "Specify only one of actor_id or kingdom_id in the URL." };
  }
  if (!actorId && !kingdomId) {
    return { error: "Specify actor_id or kingdom_id in the URL." };
  }
  const apiParams = new URLSearchParams();
  if (actorId) {
    apiParams.set("actor_id", actorId);
  } else {
    apiParams.set("kingdom_id", kingdomId);
  }
  const up = (params.get("up") || "").trim();
  const down = (params.get("down") || "").trim();
  if (up) {
    apiParams.set("up", up);
  }
  if (down) {
    apiParams.set("down", down);
  }
  return { query: apiParams.toString() };
}

async function fetchAndRender(renderer, apiQuery, token) {
  let response;
  try {
    response = await fetch(`/api/family_tree?${apiQuery}`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      // A hung request would keep refreshInFlight set and freeze the tree silently.
      signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
    });
  } catch {
    renderer.showError("Unable to reach hub server.");
    return;
  }

  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }

  if (!response.ok) {
    if (response.status === 401) {
      renderer.showError("Unauthorized: check your overlay or dashboard token.");
      return;
    }
    const rawMsg =
      body && body.error && typeof body.error.message === "string"
        ? body.error.message
        : `Request failed (HTTP ${response.status}).`;
    renderer.showError(sanitizeErrorText(rawMsg, token));
    return;
  }

  if (!body || typeof body !== "object") {
    renderer.showError("Invalid family tree response.");
    return;
  }

  renderer.render(body);
}

function main() {
  updateStageScale();
  window.addEventListener("resize", updateStageScale);

  const params = new URLSearchParams(location.search);
  const token = readToken(params);
  const refreshS = parseRefreshSeconds(params.get("refresh"));
  const renderer = createTreeRenderer();

  if (!token) {
    renderer.showError("Missing access token.");
    return;
  }

  const target = buildApiQuery(params);
  if (target.error) {
    renderer.showError(target.error);
    return;
  }

  let refreshInFlight = false;

  async function runFetch() {
    if (refreshInFlight) {
      return;
    }
    refreshInFlight = true;
    try {
      await fetchAndRender(renderer, target.query, token);
    } finally {
      refreshInFlight = false;
    }
  }

  runFetch();
  if (refreshS > 0) {
    setInterval(runFetch, refreshS * 1000);
  }
}

main();
