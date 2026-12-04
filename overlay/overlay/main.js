import { connect } from "../shared/ws.js";

const LAYER_IDS = ["heads", "captions", "titles", "ticker", "charts"];
const COMPONENT_FILE = /^[A-Za-z0-9_-]+\.js$/;
const STAGE_WIDTH = 1920;
const STAGE_HEIGHT = 1080;
const TOKEN_STORAGE_KEY = "aigod.overlay.token";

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

function readToken() {
  const params = new URLSearchParams(location.search);
  if (!params.has("token")) {
    return readStoredToken();
  }
  const token = params.get("token") || "";
  if (token) {
    writeStoredToken(token);
  }
  params.delete("token");
  const query = params.toString();
  const next = `${location.pathname}${query ? `?${query}` : ""}${location.hash}`;
  history.replaceState(null, "", next);
  return token || readStoredToken();
}

function updateStageScale() {
  const stage = document.getElementById("stage");
  if (!stage) {
    return;
  }
  const scale = Math.min(window.innerWidth / STAGE_WIDTH, window.innerHeight / STAGE_HEIGHT);
  stage.style.transform = Number.isFinite(scale) && scale > 0 ? `scale(${scale})` : "scale(1)";
}

function ensureLayers() {
  const stage = document.getElementById("stage");
  for (const id of LAYER_IDS) {
    if (document.getElementById(id)) {
      continue;
    }
    const layer = document.createElement("div");
    layer.id = id;
    stage.appendChild(layer);
  }
}

async function mountComponents(ws) {
  const response = await fetch("/overlay/components/");
  if (!response.ok) {
    console.error("component list failed", response.status);
    return;
  }
  const files = await response.json();
  if (!Array.isArray(files)) {
    console.error("component list was not a list");
    return;
  }
  const stage = document.getElementById("stage");
  for (const file of files) {
    if (typeof file !== "string" || !COMPONENT_FILE.test(file)) {
      continue;
    }
    const stem = file.slice(0, -3);
    let layer = document.getElementById(stem);
    if (!layer) {
      layer = document.createElement("div");
      layer.id = stem;
      stage.appendChild(layer);
    }
    try {
      const css = await fetch(`/overlay/components/${stem}.css`);
      if (css.ok) {
        const link = document.createElement("link");
        link.rel = "stylesheet";
        link.href = `/overlay/components/${stem}.css`;
        document.head.appendChild(link);
      }
    } catch (error) {
      console.error(`overlay component css (${stem})`, error);
    }
    try {
      const mod = await import(`/overlay/components/${file}`);
      if (typeof mod.mount === "function") {
        mod.mount(layer, ws);
      }
    } catch (error) {
      console.error(`overlay component (${file})`, error);
    }
  }
}

function main() {
  ensureLayers();
  updateStageScale();
  window.addEventListener("resize", updateStageScale);
  const token = readToken();
  const ws = token
    ? connect({ page: "overlay", token, handlers: {} })
    : { on() {} };
  if (!token) {
    console.log("overlay token is missing");
  }
  mountComponents(ws).catch((error) => {
    console.error("overlay components", error);
  });
}

main();
