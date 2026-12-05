const VALID_STYLES = ["era", "chapter", "ending"];
const VALID_STYLE_SET = new Set(VALID_STYLES);
const DEFAULT_DURATION_S = 4.0;
const FADE_OUT_MS = 600;
const MAX_QUEUED_PER_STYLE = 5;

function createSlot(layer, style) {
  const card = document.createElement("div");
  card.className = `title-card title-card--${style}`;

  const inner = document.createElement("div");
  inner.className = "title-card-inner";

  const titleEl = document.createElement("div");
  titleEl.className = "title-card-title";

  const subtitleEl = document.createElement("div");
  subtitleEl.className = "title-card-subtitle";

  inner.appendChild(titleEl);
  inner.appendChild(subtitleEl);
  card.appendChild(inner);
  layer.appendChild(card);

  return {
    card,
    titleEl,
    subtitleEl,
    queue: [],
    showing: false,
    fadingOut: false,
    hideTimer: null,
    fadeTimer: null,
  };
}

export function mount(layer, ws) {
  // Keep one card element per style (era, chapter, ending); within a style,
  // queue incoming cards and show the next after the 0.6 s fade-out.
  const slots = new Map(VALID_STYLES.map((style) => [style, createSlot(layer, style)]));

  function clearSlotTimers(slot) {
    if (slot.hideTimer !== null) {
      clearTimeout(slot.hideTimer);
      slot.hideTimer = null;
    }
    if (slot.fadeTimer !== null) {
      clearTimeout(slot.fadeTimer);
      slot.fadeTimer = null;
    }
  }

  function showNow(slot, message) {
    clearSlotTimers(slot);
    slot.showing = true;
    slot.fadingOut = false;

    slot.titleEl.textContent = message.title;
    if (typeof message.subtitle === "string" && message.subtitle.trim()) {
      slot.subtitleEl.textContent = message.subtitle;
      slot.subtitleEl.hidden = false;
    } else {
      slot.subtitleEl.textContent = "";
      slot.subtitleEl.hidden = true;
    }

    // Force style/layout flush so re-showing restarts the fade cleanly.
    void slot.card.offsetWidth;
    slot.card.classList.add("is-visible");

    const durationMs =
      typeof message.duration_s === "number" && message.duration_s > 0
        ? message.duration_s * 1000
        : DEFAULT_DURATION_S * 1000;
    slot.hideTimer = setTimeout(() => startFadeOut(slot), durationMs);
  }

  function startFadeOut(slot) {
    slot.hideTimer = null;
    slot.showing = false;
    slot.fadingOut = true;
    slot.card.classList.remove("is-visible");
    slot.fadeTimer = setTimeout(() => {
      slot.fadeTimer = null;
      slot.fadingOut = false;
      const next = slot.queue.shift();
      if (next) {
        showNow(slot, next);
      }
    }, FADE_OUT_MS);
  }

  function hideAll() {
    for (const slot of slots.values()) {
      clearSlotTimers(slot);
      slot.queue.length = 0;
      slot.showing = false;
      slot.fadingOut = false;
      slot.card.classList.remove("is-visible");
    }
  }

  function enqueue(message) {
    if (!message || typeof message.title !== "string" || !message.title) {
      return;
    }
    const style = VALID_STYLE_SET.has(message.style) ? message.style : "era";
    const slot = slots.get(style);
    if (!slot) {
      return;
    }
    if (slot.showing || slot.fadingOut) {
      if (slot.queue.length >= MAX_QUEUED_PER_STYLE) {
        slot.queue.shift();
        console.warn(`title_card queue full for style "${style}"; dropped oldest queued card`);
      }
      slot.queue.push(message);
      return;
    }
    showNow(slot, message);
  }

  ws.on("title_card", enqueue);

  ws.on("clear", (message) => {
    if (!message) {
      return;
    }
    if (message.what === "all" || message.what === "title_card") {
      hideAll();
    }
  });
}
