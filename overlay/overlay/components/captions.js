const MAX_LINE_CHARS = 42;
const MAX_LINES = 2;
const FALLBACK_COLOR = "#f4f1ea";

/**
 * Wrap `text` into at most `maxLines` lines of at most `maxChars` characters,
 * splitting on word boundaries.
 */
export function wrapCaptionLines(
  text,
  maxChars = MAX_LINE_CHARS,
  maxLines = MAX_LINES,
) {
  const normalized = String(text ?? "")
    .replace(/\s+/g, " ")
    .trim();
  if (!normalized) {
    return [];
  }
  const words = normalized.split(" ");
  const lines = [];
  let current = "";
  let index = 0;

  while (index < words.length && lines.length < maxLines) {
    const word = words[index];
    const candidate = current ? `${current} ${word}` : word;
    if (candidate.length <= maxChars) {
      current = candidate;
      index += 1;
      continue;
    }
    if (!current) {
      const ellipsis = "...";
      const truncated =
        maxChars > ellipsis.length
          ? `${word.slice(0, maxChars - ellipsis.length)}${ellipsis}`
          : word.slice(0, maxChars);
      lines.push(truncated);
      index += 1;
      continue;
    }
    lines.push(current);
    current = "";
  }

  if (current && lines.length < maxLines) {
    lines.push(current);
  }

  if (index < words.length && lines.length > 0) {
    const last = lines[lines.length - 1];
    const ellipsis = "...";
    if (last.length + ellipsis.length <= maxChars) {
      lines[lines.length - 1] = `${last}${ellipsis}`;
    } else {
      lines[lines.length - 1] = `${last.slice(0, Math.max(0, maxChars - ellipsis.length)).trimEnd()}${ellipsis}`;
    }
  }

  return lines.slice(0, maxLines);
}

function createLineElement(text, speakerPrefix, speakerColor) {
  const lineEl = document.createElement("div");
  lineEl.className = "caption-line";
  if (speakerPrefix && text.startsWith(speakerPrefix)) {
    const speakerEl = document.createElement("span");
    speakerEl.className = "caption-speaker";
    speakerEl.style.color = speakerColor || FALLBACK_COLOR;
    speakerEl.textContent = speakerPrefix;
    lineEl.appendChild(speakerEl);
    lineEl.appendChild(document.createTextNode(text.slice(speakerPrefix.length)));
  } else {
    lineEl.textContent = text;
  }
  return lineEl;
}

export function mount(layer, ws) {
  const box = document.createElement("div");
  box.className = "caption-box";
  box.setAttribute("aria-live", "polite");
  layer.appendChild(box);

  const godsById = new Map();
  let activeCueId = null;
  let hideTimer = null;

  function clearTimer() {
    if (hideTimer !== null) {
      clearTimeout(hideTimer);
      hideTimer = null;
    }
  }

  function hide() {
    clearTimer();
    activeCueId = null;
    box.classList.remove("is-visible");
  }

  function renderLines(lines, speakerPrefix, speakerColor) {
    box.replaceChildren();
    if (lines.length === 0) {
      box.classList.remove("is-visible");
      return;
    }
    lines.forEach((line, index) => {
      const prefix = index === 0 ? speakerPrefix : "";
      box.appendChild(createLineElement(line, prefix, speakerColor));
    });
    box.classList.add("is-visible");
  }

  ws.on("god_state", (message) => {
    const gods = Array.isArray(message?.gods) ? message.gods : [];
    godsById.clear();
    for (const god of gods) {
      if (god && typeof god.god_id === "string") {
        godsById.set(god.god_id, {
          name: typeof god.name === "string" && god.name ? god.name : god.god_id,
          color_hex:
            typeof god.color_hex === "string" && god.color_hex
              ? god.color_hex
              : FALLBACK_COLOR,
        });
      }
    }
  });

  ws.on("speak_start", (message) => {
    if (!message || typeof message.text !== "string") {
      return;
    }
    clearTimer();
    activeCueId = typeof message.cue_id === "string" ? message.cue_id : null;
    const god = godsById.get(message.god_id);
    const speakerName = god?.name || message.god_id || "God";
    const speakerColor = god?.color_hex || FALLBACK_COLOR;
    const prefix = `${speakerName}:`;
    const lines = wrapCaptionLines(`${prefix} ${message.text}`);
    renderLines(lines, prefix, speakerColor);
    const durationS =
      typeof message.duration_s === "number" && message.duration_s > 0
        ? message.duration_s
        : 3;
    hideTimer = setTimeout(hide, (durationS + 1) * 1000);
  });

  ws.on("speak_end", (message) => {
    if (!message || activeCueId === null || message.cue_id !== activeCueId) {
      return;
    }
    hide();
  });

  ws.on("subtitle", (message) => {
    if (!message || typeof message.text !== "string") {
      return;
    }
    clearTimer();
    activeCueId = null;
    const speaker =
      typeof message.speaker === "string" && message.speaker.trim()
        ? message.speaker.trim()
        : "";
    const fullText = speaker ? `${speaker}: ${message.text}` : message.text;
    const lines = wrapCaptionLines(fullText);
    renderLines(lines, "", FALLBACK_COLOR);
    const durationMs =
      typeof message.duration_s === "number" && message.duration_s > 0
        ? message.duration_s * 1000
        : 3000;
    hideTimer = setTimeout(hide, durationMs);
  });

  ws.on("clear", (message) => {
    if (!message) {
      return;
    }
    if (message.what === "all" || message.what === "subtitle") {
      hide();
    }
  });
}
