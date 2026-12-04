import { connect } from "../shared/ws.js";

const LAYER_IDS = ["heads", "captions", "titles", "ticker", "charts"];
const COMPONENT_FILE = /^[A-Za-z0-9_-]+\.js$/;

function readToken() {
  const params = new URLSearchParams(location.search);
  const token = params.get("token") || "";
  if (!params.has("token")) {
    return token;
  }
  params.delete("token");
  const query = params.toString();
  const next = `${location.pathname}${query ? `?${query}` : ""}${location.hash}`;
  history.replaceState(null, "", next);
  return token;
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
    const css = await fetch(`/overlay/components/${stem}.css`);
    if (css.ok) {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = `/overlay/components/${stem}.css`;
      document.head.appendChild(link);
    }
    const mod = await import(`/overlay/components/${file}`);
    if (typeof mod.mount === "function") {
      mod.mount(layer, ws);
    }
  }
}

function main() {
  ensureLayers();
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
