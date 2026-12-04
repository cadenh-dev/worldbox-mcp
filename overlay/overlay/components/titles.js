const VALID_STYLES = new Set(["era", "chapter", "ending"]);
const DEFAULT_DURATION_S = 4.0;

export function mount(layer, ws) {
  const card = document.createElement("div");
  card.className = "title-card title-card--era";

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

  let hideTimer = null;

  function clearTimer() {
    if (hideTimer !== null) {
      clearTimeout(hideTimer);
      hideTimer = null;
    }
  }

  function hide() {
    clearTimer();
    card.classList.remove("is-visible");
  }

  function show(message) {
    if (!message || typeof message.title !== "string" || !message.title) {
      return;
    }
    clearTimer();

    const style = VALID_STYLES.has(message.style) ? message.style : "era";
    card.classList.remove("title-card--era", "title-card--chapter", "title-card--ending");
    card.classList.add(`title-card--${style}`);

    titleEl.textContent = message.title;
    if (typeof message.subtitle === "string" && message.subtitle.trim()) {
      subtitleEl.textContent = message.subtitle;
      subtitleEl.hidden = false;
    } else {
      subtitleEl.textContent = "";
      subtitleEl.hidden = true;
    }

    // Force style/layout flush so re-showing restarts the fade cleanly.
    void card.offsetWidth;
    card.classList.add("is-visible");

    const durationMs =
      typeof message.duration_s === "number" && message.duration_s > 0
        ? message.duration_s * 1000
        : DEFAULT_DURATION_S * 1000;
    hideTimer = setTimeout(hide, durationMs);
  }

  ws.on("title_card", show);

  ws.on("clear", (message) => {
    if (!message) {
      return;
    }
    if (message.what === "all" || message.what === "title_card") {
      hide();
    }
  });
}
