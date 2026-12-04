const STAGE_WIDTH = 1920;
const SCROLL_SPEED_PX_PER_S = 120;
const NEUTRAL_DOT_COLOR = "#888888";

export function mount(layer, ws) {
  const band = document.createElement("div");
  band.className = "ticker-band";

  const track = document.createElement("div");
  track.className = "ticker-track";

  band.appendChild(track);
  layer.appendChild(band);

  const godColors = new Map();
  let currentItems = [];
  let pendingItems = null;
  let isScrolling = false;

  function dotColorFor(godId) {
    if (typeof godId === "string" && godId && godColors.has(godId)) {
      return godColors.get(godId);
    }
    return NEUTRAL_DOT_COLOR;
  }

  function renderItems(items) {
    track.replaceChildren();
    for (const item of items) {
      if (!item || typeof item.text !== "string" || !item.text) {
        continue;
      }
      const entry = document.createElement("span");
      entry.className = "ticker-item";

      const dot = document.createElement("span");
      dot.className = "ticker-dot";
      dot.setAttribute("aria-hidden", "true");
      const godId = typeof item.god_id === "string" && item.god_id ? item.god_id : "";
      if (godId) {
        dot.dataset.godId = godId;
      }
      dot.style.backgroundColor = dotColorFor(godId);
      entry.appendChild(dot);

      if (typeof item.year === "number" && Number.isFinite(item.year) && item.year > 0) {
        const yearEl = document.createElement("span");
        yearEl.className = "ticker-year";
        yearEl.textContent = `Y${Math.floor(item.year)}`;
        entry.appendChild(yearEl);
      }

      const textEl = document.createElement("span");
      textEl.className = "ticker-text";
      textEl.textContent = item.text;
      entry.appendChild(textEl);

      track.appendChild(entry);
    }
  }

  function startScroll(items) {
    currentItems = items.slice();
    renderItems(currentItems);

    if (track.childElementCount === 0) {
      hide();
      return;
    }

    band.classList.add("is-visible");
    track.classList.remove("is-scrolling");
    // Flush layout so scrollWidth reflects the new items before restarting.
    const trackWidth = Math.ceil(track.scrollWidth);
    const totalDistance = STAGE_WIDTH + trackWidth;
    const durationS = Math.max(1, totalDistance / SCROLL_SPEED_PX_PER_S);

    track.style.setProperty("--ticker-start", `${STAGE_WIDTH}px`);
    track.style.setProperty("--ticker-end", `${-trackWidth}px`);
    track.style.setProperty("--ticker-duration", `${durationS.toFixed(2)}s`);

    void track.offsetWidth;
    track.classList.add("is-scrolling");
    isScrolling = true;
  }

  function hide() {
    pendingItems = null;
    currentItems = [];
    isScrolling = false;
    band.classList.remove("is-visible");
    track.classList.remove("is-scrolling");
    track.replaceChildren();
  }

  track.addEventListener("animationiteration", () => {
    if (pendingItems === null) {
      return;
    }
    const next = pendingItems;
    pendingItems = null;
    if (next.length === 0) {
      hide();
      return;
    }
    startScroll(next);
  });

  ws.on("god_state", (message) => {
    if (!message || !Array.isArray(message.gods)) {
      return;
    }
    godColors.clear();
    for (const god of message.gods) {
      if (god && typeof god.god_id === "string" && typeof god.color_hex === "string") {
        godColors.set(god.god_id, god.color_hex);
      }
    }
    for (const dot of track.querySelectorAll(".ticker-dot")) {
      dot.style.backgroundColor = dotColorFor(dot.dataset.godId || "");
    }
  });

  ws.on("ticker", (message) => {
    const items = message && Array.isArray(message.items) ? message.items : [];
    if (items.length === 0) {
      hide();
      return;
    }
    if (!isScrolling || currentItems.length === 0) {
      startScroll(items);
    } else {
      pendingItems = items.slice();
    }
  });

  ws.on("clear", (message) => {
    if (message && message.what === "all") {
      hide();
    }
  });
}
