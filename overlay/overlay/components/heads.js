const MAX_GODS = 4;
const MAX_RECENT_ACTIONS = 3;
const NEUTRAL_RETURN_MS = 300;
const RELIGION_FLASH_MS = 600;
const THOUGHT_DURATION_MS = 30000;
const PORTRAIT_RETRY_MS = 60000;
const SINE_HZ = 3;
const MAX_BOUNCE_PX = 8;
const RMS_FULL_SCALE = 0.2;
const SVG_NS = "http://www.w3.org/2000/svg";
const EMOTIONS = ["neutral", "angry", "pleased", "shocked"];
const TIER_ORDER = ["cataclysm", "major", "moderate", "minor", "free"];
const FALLBACK_COLOR_VARS = [
  "--god-fallback-1",
  "--god-fallback-2",
  "--god-fallback-3",
  "--god-fallback-4",
];

const PIXEL_ICONS = {
  patron: [
    [1, 1, 1, 1, "--gold-bright"],
    [6, 1, 1, 1, "--gold-bright"],
    [3, 0, 2, 2, "--gold-bright"],
    [1, 2, 1, 3, "--gold-bright"],
    [6, 2, 1, 3, "--gold-bright"],
    [2, 3, 4, 2, "--gold-bright"],
    [1, 5, 6, 2, "--gold-mid"],
    [3, 3, 2, 1, "--status-fail"],
  ],
  cataclysm: [
    [3, 0, 2, 1, "--gold-bright"],
    [2, 1, 4, 2, "--status-fail"],
    [1, 3, 6, 3, "--tier-cataclysm-core"],
    [2, 4, 4, 3, "--gold-bright"],
    [3, 5, 2, 2, "--tier-cataclysm-spark"],
  ],
  major: [
    [4, 0, 2, 2, "--gold-bright"],
    [3, 2, 2, 1, "--gold-bright"],
    [1, 3, 5, 2, "--tier-major-glow"],
    [3, 5, 2, 1, "--gold-bright"],
    [2, 6, 2, 2, "--gold-mid"],
  ],
  moderate: [
    [2, 0, 4, 1, "--tier-moderate-light"],
    [1, 1, 6, 4, "--tier-moderate"],
    [2, 2, 2, 2, "--tier-moderate-bright"],
    [2, 5, 4, 2, "--tier-moderate-dark"],
    [3, 7, 2, 1, "--tier-moderate-dark"],
  ],
  minor: [
    [3, 0, 2, 8, "--status-ok"],
    [0, 3, 8, 2, "--status-ok"],
    [2, 2, 4, 4, "--tier-minor-light"],
    [3, 3, 2, 2, "--ink-primary"],
  ],
  free: [
    [1, 0, 6, 1, "--ink-secondary"],
    [2, 1, 4, 2, "--ink-muted"],
    [3, 3, 2, 2, "--gold-bright"],
    [2, 5, 4, 2, "--ink-muted"],
    [1, 7, 6, 1, "--ink-secondary"],
  ],
};

function readThemeColor(varName) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(varName).trim();
  return value || `var(${varName})`;
}

function createPixelIcon(kind, className) {
  const rects = PIXEL_ICONS[kind] || PIXEL_ICONS.free;
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", className);
  svg.setAttribute("viewBox", "0 0 8 8");
  svg.setAttribute("width", "16");
  svg.setAttribute("height", "16");
  svg.setAttribute("shape-rendering", "crispEdges");
  svg.setAttribute("aria-hidden", "true");
  for (const [x, y, w, h, colorVar] of rects) {
    const rect = document.createElementNS(SVG_NS, "rect");
    rect.setAttribute("x", String(x));
    rect.setAttribute("y", String(y));
    rect.setAttribute("width", String(w));
    rect.setAttribute("height", String(h));
    rect.setAttribute("fill", readThemeColor(colorVar));
    svg.appendChild(rect);
  }
  return svg;
}

function createReligionShieldSvg() {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", "god-religion-shield");
  svg.setAttribute("viewBox", "0 0 12 12");
  svg.setAttribute("width", "24");
  svg.setAttribute("height", "24");
  svg.setAttribute("shape-rendering", "crispEdges");
  svg.setAttribute("aria-hidden", "true");

  const borderColor = readThemeColor("--stone-border-dark");
  const highlightColor = readThemeColor("--pixel-highlight-frame");

  const borderRects = [
    [1, 0, 10, 7],
    [2, 7, 8, 2],
    [3, 9, 6, 1],
    [4, 10, 4, 1],
    [5, 11, 2, 1],
  ];
  for (const [x, y, w, h] of borderRects) {
    const rect = document.createElementNS(SVG_NS, "rect");
    rect.setAttribute("x", String(x));
    rect.setAttribute("y", String(y));
    rect.setAttribute("width", String(w));
    rect.setAttribute("height", String(h));
    rect.setAttribute("fill", borderColor);
    svg.appendChild(rect);
  }

  const fillRects = [
    [2, 1, 8, 6],
    [3, 7, 6, 2],
    [4, 9, 4, 1],
    [5, 10, 2, 1],
  ];
  for (const [x, y, w, h] of fillRects) {
    const rect = document.createElementNS(SVG_NS, "rect");
    rect.setAttribute("class", "god-religion-shield-fill");
    rect.setAttribute("x", String(x));
    rect.setAttribute("y", String(y));
    rect.setAttribute("width", String(w));
    rect.setAttribute("height", String(h));
    svg.appendChild(rect);
  }

  const highlightRects = [
    [2, 1, 8, 1],
    [2, 2, 1, 4],
  ];
  for (const [x, y, w, h] of highlightRects) {
    const rect = document.createElementNS(SVG_NS, "rect");
    rect.setAttribute("x", String(x));
    rect.setAttribute("y", String(y));
    rect.setAttribute("width", String(w));
    rect.setAttribute("height", String(h));
    rect.setAttribute("fill", highlightColor);
    svg.appendChild(rect);
  }

  return svg;
}

function orderedCooldownEntries(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return [];
  }
  const entries = [];
  for (const [tier, seconds] of Object.entries(raw)) {
    if (typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 1) {
      continue;
    }
    entries.push([tier, Math.floor(seconds)]);
  }
  entries.sort((a, b) => {
    const ia = TIER_ORDER.indexOf(a[0]);
    const ib = TIER_ORDER.indexOf(b[0]);
    if (ia !== -1 && ib !== -1) return ia - ib;
    if (ia !== -1) return -1;
    if (ib !== -1) return 1;
    return a[0].localeCompare(b[0]);
  });
  return entries;
}

function formatGodName(godId) {
  if (!godId) {
    return "God";
  }
  return godId.charAt(0).toUpperCase() + godId.slice(1);
}

function defaultPortraitUrls(godId) {
  const urls = {};
  for (const emotion of EMOTIONS) {
    urls[emotion] = `/portraits/${encodeURIComponent(godId)}/${emotion}.png`;
  }
  return urls;
}

function isUrlFailed(failedUrls, url, now = Date.now()) {
  const failedAt = failedUrls.get(url);
  if (failedAt === undefined) {
    return false;
  }
  if (now - failedAt >= PORTRAIT_RETRY_MS) {
    failedUrls.delete(url);
    return false;
  }
  return true;
}

function resolvePortraitUrl(god, emotion, failedUrls) {
  const urls = god?.portrait_urls;
  const now = Date.now();
  return [urls?.[emotion], urls?.neutral].find(
    url => typeof url === "string" && url && !isUrlFailed(failedUrls, url, now)
  ) || "";
}

function dockPriority(god) {
  // The websocket omits role. Recognize the standard narrator and director ids.
  const role = god.role ?? god.god_id;
  if (role === "narrator") return 1;
  if (role === "director") return 2;
  return 0;
}

function clampManaPercent(mana, manaMax) {
  if (typeof mana !== "number" || typeof manaMax !== "number" || manaMax <= 0) {
    return 0;
  }
  return Math.max(0, Math.min(100, (mana / manaMax) * 100));
}

function isValidColor(value) {
  return typeof value === "string" && /^#[0-9A-Fa-f]{6}$/.test(value);
}

function relativeLuminance(hex) {
  if (!isValidColor(hex)) {
    return 0;
  }
  const channels = [1, 3, 5].map((i) => {
    const srgb = parseInt(hex.slice(i, i + 2), 16) / 255;
    return srgb <= 0.03928 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
}

function firstLetter(name) {
  const c = Array.from(name)[0] ?? "";
  const u = c.toUpperCase();
  return Array.from(u).length === 1 ? u : c;
}

export function mount(layer, ws) {
  const dock = document.createElement("div");
  dock.className = "heads-dock";
  layer.replaceChildren(dock);

  let lastState = "";
  let hasGodState = false;
  let godsOrder = [];
  const godsById = new Map();
  const cardsById = new Map();
  const seenThoughtSeqByGod = new Map();

  let activeSpeech = null;
  let returnTimer = null;
  let sineTimer = null;
  let audioCtx = null;
  let activeAudio = null;

  function createCard(godId) {
    const root = document.createElement("div");
    root.className = "god-card";
    root.dataset.godId = godId;

    const thoughtEl = document.createElement("div");
    thoughtEl.className = "god-thought";
    thoughtEl.setAttribute("aria-hidden", "true");
    const thoughtTextEl = document.createElement("div");
    thoughtTextEl.className = "god-thought-text";
    const thoughtTailEl = document.createElement("div");
    thoughtTailEl.className = "god-thought-tail";
    const thoughtDotLgEl = document.createElement("span");
    thoughtDotLgEl.className = "god-thought-dot god-thought-dot--lg";
    const thoughtDotSmEl = document.createElement("span");
    thoughtDotSmEl.className = "god-thought-dot god-thought-dot--sm";
    thoughtTailEl.append(thoughtDotLgEl, thoughtDotSmEl);
    thoughtEl.append(thoughtTextEl, thoughtTailEl);

    const bounceEl = document.createElement("div");
    bounceEl.className = "god-portrait-bounce";

    const frameEl = document.createElement("div");
    frameEl.className = "god-frame";

    const imgEl = document.createElement("img");
    imgEl.className = "god-portrait";
    imgEl.alt = "";
    imgEl.hidden = true;

    const discEl = document.createElement("div");
    discEl.className = "god-disc";
    const discCircleEl = document.createElement("div");
    discCircleEl.className = "god-disc-circle";
    discEl.appendChild(discCircleEl);

    const religionBadgeEl = document.createElement("div");
    religionBadgeEl.className = "god-religion-badge";
    religionBadgeEl.hidden = true;
    const religionShieldEl = createReligionShieldSvg();
    const religionLetterEl = document.createElement("span");
    religionLetterEl.className = "god-religion-letter";
    religionBadgeEl.append(religionShieldEl, religionLetterEl);

    frameEl.append(imgEl, discEl, religionBadgeEl);
    bounceEl.appendChild(frameEl);

    const plateEl = document.createElement("div");
    plateEl.className = "god-plate";
    const nameEl = document.createElement("div");
    nameEl.className = "god-name";
    const titleEl = document.createElement("div");
    titleEl.className = "god-title";
    titleEl.hidden = true;
    const patronEl = document.createElement("div");
    patronEl.className = "god-patron";
    patronEl.hidden = true;
    const patronIconEl = createPixelIcon("patron", "god-patron-icon");
    const patronTextEl = document.createElement("span");
    patronTextEl.className = "god-patron-name";
    patronEl.append(patronIconEl, patronTextEl);
    plateEl.append(nameEl, titleEl, patronEl);

    const manaBarEl = document.createElement("div");
    manaBarEl.className = "god-mana";
    const manaFillEl = document.createElement("div");
    manaFillEl.className = "god-mana-fill";
    manaBarEl.appendChild(manaFillEl);

    const cooldownsEl = document.createElement("div");
    cooldownsEl.className = "god-cooldowns";
    cooldownsEl.hidden = true;

    const actionsEl = document.createElement("div");
    actionsEl.className = "god-actions";
    actionsEl.hidden = true;

    root.append(thoughtEl, bounceEl, plateEl, manaBarEl, cooldownsEl, actionsEl);

    const card = {
      root,
      thoughtEl,
      thoughtTextEl,
      thoughtTimer: null,
      bounceEl,
      imgEl,
      discEl,
      discCircleEl,
      nameEl,
      titleEl,
      patronEl,
      patronTextEl,
      manaFillEl,
      cooldownsEl,
      actionsEl,
      religionBadgeEl,
      religionLetterEl,
      religionId: undefined,
      religionFlashTimer: null,
      currentSrc: "",
      failedUrls: new Map(),
      preloadedUrls: new Set(),
      details: "",
    };

    imgEl.addEventListener("load", () => {
      if (!card.currentSrc) {
        return;
      }
      card.failedUrls.delete(card.currentSrc);
      imgEl.hidden = false;
      discEl.hidden = true;
    });

    imgEl.addEventListener("error", () => {
      if (!card.currentSrc) return;
      card.failedUrls.set(card.currentSrc, Date.now());
      imgEl.hidden = true;
      discEl.hidden = false;
      const emotion = activeSpeech?.godId === godId ? activeSpeech.emotion : "neutral";
      updateCardImage(card, godsById.get(godId), emotion);
    });

    return card;
  }

  function clearThoughtTimer(card) {
    if (card.thoughtTimer !== null) {
      clearTimeout(card.thoughtTimer);
      card.thoughtTimer = null;
    }
  }

  function hideThought(card) {
    clearThoughtTimer(card);
    card.thoughtEl.classList.remove("is-visible");
    card.thoughtEl.setAttribute("aria-hidden", "true");
  }

  function showThought(card, text) {
    clearThoughtTimer(card);
    card.thoughtTextEl.textContent = text;
    card.thoughtEl.classList.add("is-visible");
    card.thoughtEl.setAttribute("aria-hidden", "false");
    card.thoughtTimer = setTimeout(() => {
      card.thoughtTimer = null;
      card.thoughtEl.classList.remove("is-visible");
      card.thoughtEl.setAttribute("aria-hidden", "true");
    }, THOUGHT_DURATION_MS);
  }

  function updateCardThought(card, god, isInitialState) {
    const raw = god?.thought;
    const text =
      raw &&
      typeof raw === "object" &&
      typeof raw.seq === "number" &&
      Number.isFinite(raw.seq) &&
      raw.seq >= 1 &&
      typeof raw.text === "string"
        ? raw.text.trim()
        : "";
    const seq = text ? Math.floor(raw.seq) : null;

    if (isInitialState) {
      seenThoughtSeqByGod.set(god.god_id, seq);
      hideThought(card);
      return;
    }

    if (seq === null) {
      seenThoughtSeqByGod.set(god.god_id, null);
      hideThought(card);
      return;
    }

    const prevSeq = seenThoughtSeqByGod.get(god.god_id);
    if (seq !== prevSeq) {
      seenThoughtSeqByGod.set(god.god_id, seq);
      showThought(card, text);
    }
  }

  function updateCardImage(card, god, emotion) {
    const targetSrc = resolvePortraitUrl(god, emotion, card.failedUrls);
    if (!targetSrc) {
      if (card.currentSrc) {
        card.currentSrc = "";
        card.imgEl.removeAttribute("src");
      }
      card.imgEl.hidden = true;
      card.discEl.hidden = false;
      return;
    }
    if (card.currentSrc !== targetSrc) {
      card.currentSrc = targetSrc;
      card.imgEl.src = targetSrc;
    }
  }

  function updateCardDetails(card, god) {
    const displayName = god.name || formatGodName(god.god_id);
    const title = typeof god.title === "string" ? god.title.trim() : "";

    if (isValidColor(god.color_hex)) {
      card.root.style.setProperty("--god-color", god.color_hex);
    } else {
      card.root.style.removeProperty("--god-color");
    }
    card.nameEl.textContent = displayName;
    card.imgEl.alt = displayName;
    card.discCircleEl.textContent = displayName.charAt(0).toUpperCase();

    if (title) {
      card.titleEl.textContent = title;
      card.titleEl.hidden = false;
    } else {
      card.titleEl.textContent = "";
      card.titleEl.hidden = true;
    }

    const patronName =
      typeof god.patron_kingdom_name === "string" ? god.patron_kingdom_name.trim() : "";
    if (patronName) {
      card.patronTextEl.textContent = patronName;
      card.patronEl.hidden = false;
    } else {
      card.patronTextEl.textContent = "";
      card.patronEl.hidden = true;
    }

    const religion =
      god.patron_religion &&
      typeof god.patron_religion === "object" &&
      typeof god.patron_religion.id === "number" &&
      Number.isFinite(god.patron_religion.id) &&
      typeof god.patron_religion.name === "string" &&
      god.patron_religion.name.trim()
        ? god.patron_religion
        : null;
    const nextReligionId = religion ? religion.id : null;
    const prevReligionId = card.religionId;
    card.religionId = nextReligionId;

    if (religion) {
      const religionName = religion.name.trim();
      const religionColor = isValidColor(religion.color_hex)
        ? religion.color_hex
        : readThemeColor("--religion-badge-fallback");
      const religionInk = readThemeColor(
        relativeLuminance(religionColor) > 0.179 ? "--stone-border-dark" : "--ink-primary",
      );
      card.root.classList.add("has-religion");
      card.root.style.setProperty("--religion-color", religionColor);
      card.religionBadgeEl.style.setProperty("--religion-ink", religionInk);
      card.religionLetterEl.textContent = firstLetter(religionName);
      card.religionBadgeEl.title = religionName;
      card.religionBadgeEl.hidden = false;

      if (prevReligionId !== undefined && prevReligionId !== nextReligionId) {
        if (card.religionFlashTimer !== null) {
          clearTimeout(card.religionFlashTimer);
        }
        card.religionBadgeEl.classList.remove("is-flashing");
        void card.religionBadgeEl.offsetWidth;
        card.religionBadgeEl.classList.add("is-flashing");
        card.religionFlashTimer = setTimeout(() => {
          card.religionBadgeEl.classList.remove("is-flashing");
          card.religionFlashTimer = null;
        }, RELIGION_FLASH_MS);
      }
    } else {
      card.root.classList.remove("has-religion");
      card.root.style.removeProperty("--religion-color");
      card.religionBadgeEl.style.removeProperty("--religion-ink");
      card.religionLetterEl.textContent = "";
      card.religionBadgeEl.removeAttribute("title");
      card.religionBadgeEl.hidden = true;
      card.religionBadgeEl.classList.remove("is-flashing");
      if (card.religionFlashTimer !== null) {
        clearTimeout(card.religionFlashTimer);
        card.religionFlashTimer = null;
      }
    }

    const manaPct = clampManaPercent(god.mana, god.mana_max);
    card.manaFillEl.style.width = `${manaPct.toFixed(1)}%`;

    const cooldownEntries = orderedCooldownEntries(god.cooldowns);
    card.cooldownsEl.replaceChildren();
    if (cooldownEntries.length > 0) {
      for (const [tier, seconds] of cooldownEntries) {
        const chip = document.createElement("span");
        chip.className = `god-cooldown-chip god-cooldown-chip--${tier}`;
        chip.title = `${tier} cooldown`;
        const icon = createPixelIcon(tier, "god-cooldown-icon");
        const secsEl = document.createElement("span");
        secsEl.className = "god-cooldown-secs";
        secsEl.textContent = `${seconds}s`;
        chip.append(icon, secsEl);
        card.cooldownsEl.appendChild(chip);
      }
      card.cooldownsEl.hidden = false;
    } else {
      card.cooldownsEl.hidden = true;
    }

    const actions = Array.isArray(god.recent_actions)
      ? god.recent_actions.slice(0, MAX_RECENT_ACTIONS)
      : [];
    card.actionsEl.replaceChildren();
    for (const action of actions) {
      if (!action || typeof action.tool !== "string" || !action.tool) {
        continue;
      }
      const row = document.createElement("div");
      row.className = "god-action-row";

      const dot = document.createElement("span");
      dot.className = action.ok ? "god-action-dot is-ok" : "god-action-dot is-fail";
      dot.setAttribute("aria-hidden", "true");

      const toolEl = document.createElement("span");
      toolEl.className = "god-action-tool";
      toolEl.textContent = action.tool;

      row.append(dot, toolEl);
      if (typeof action.year === "number" && Number.isFinite(action.year) && action.year > 0) {
        const yearEl = document.createElement("span");
        yearEl.className = "god-action-year";
        yearEl.textContent = `Y${Math.floor(action.year)}`;
        row.appendChild(yearEl);
      }
      card.actionsEl.appendChild(row);
    }
    card.actionsEl.hidden = card.actionsEl.childElementCount === 0;
  }

  function applySpeechState() {
    const speakerId = activeSpeech ? activeSpeech.godId : null;
    const speakerEmotion = activeSpeech ? activeSpeech.emotion : "neutral";

    for (const godId of godsOrder) {
      const god = godsById.get(godId);
      const card = cardsById.get(godId);
      if (!god || !card) {
        continue;
      }
      const isSpeaker = speakerId !== null && godId === speakerId;
      const isDimmed = cardsById.has(speakerId) && !isSpeaker;
      card.root.classList.toggle("is-speaking", isSpeaker);
      card.root.classList.toggle("is-dimmed", isDimmed);
      updateCardImage(card, god, isSpeaker ? speakerEmotion : "neutral");
    }
  }

  function renderDock(isInitialState = false) {
    const activeSet = new Set(godsOrder);
    for (const [godId, card] of cardsById.entries()) {
      if (!activeSet.has(godId)) {
        if (card.religionFlashTimer !== null) {
          clearTimeout(card.religionFlashTimer);
          card.religionFlashTimer = null;
        }
        clearThoughtTimer(card);
        card.root.remove();
        cardsById.delete(godId);
      }
    }

    for (const [index, godId] of godsOrder.entries()) {
      const god = godsById.get(godId);
      if (!god) {
        continue;
      }
      let card = cardsById.get(godId);
      if (!card) {
        card = createCard(godId);
        cardsById.set(godId, card);
      }
      const details = JSON.stringify(god);
      if (card.details !== details) {
        card.details = details;
        const nextUrls = new Set(
          EMOTIONS.map(emotion => god.portrait_urls?.[emotion]).filter(
            url => typeof url === "string" && url
          )
        );
        for (const failedUrl of Array.from(card.failedUrls.keys())) {
          if (!nextUrls.has(failedUrl)) {
            card.failedUrls.delete(failedUrl);
          }
        }
        updateCardDetails(card, god);
        if (hasGodState) {
          updateCardThought(card, god, isInitialState);
        }
        for (const emotion of EMOTIONS) {
          const url = god.portrait_urls?.[emotion];
          if (typeof url !== "string" || !url || card.preloadedUrls.has(url)) continue;
          card.preloadedUrls.add(url);
          const image = new Image();
          image.onload = () => card.failedUrls.delete(url);
          image.onerror = () => card.failedUrls.set(url, Date.now());
          image.src = url;
        }
      }
      const current = dock.children[index];
      if (current !== card.root) dock.insertBefore(card.root, current || null);
    }
    applySpeechState();
  }

  function stopBounce() {
    if (sineTimer !== null) {
      clearTimeout(sineTimer);
      sineTimer = null;
    }
    if (activeAudio) {
      if (activeAudio.rafId) {
        cancelAnimationFrame(activeAudio.rafId);
      }
      activeAudio.abort.abort();
      for (const node of [activeAudio.source, activeAudio.analyser, activeAudio.gain]) {
        if (!node) {
          continue;
        }
        try {
          if (typeof node.stop === "function") {
            node.stop();
          }
        } catch {
          // Node may already have stopped.
        }
        try {
          node.disconnect();
        } catch {
          // Node may already be disconnected.
        }
      }
      activeAudio = null;
    }
    for (const card of cardsById.values()) {
      card.bounceEl.classList.remove("is-sine");
      card.bounceEl.style.animationIterationCount = "";
      card.bounceEl.style.setProperty("--bounce-y", "0px");
    }
  }

  function startSineBounce(godId, durationS) {
    stopBounce();
    const card = cardsById.get(godId);
    if (!card) {
      return;
    }
    const secs = typeof durationS === "number" && Number.isFinite(durationS) && durationS > 0
      ? durationS
      : 1;
    const cycles = Math.max(0.5, secs * SINE_HZ);
    card.bounceEl.classList.remove("is-sine");
    void card.bounceEl.offsetWidth;
    card.bounceEl.style.animationIterationCount = String(cycles);
    card.bounceEl.classList.add("is-sine");
    sineTimer = setTimeout(() => {
      card.bounceEl.classList.remove("is-sine");
      card.bounceEl.style.animationIterationCount = "";
      sineTimer = null;
    }, Math.ceil(secs * 1000) + 50);
  }

  async function ensureAudioRunning(ctx) {
    if (ctx.state === "running") {
      return true;
    }
    try {
      await Promise.race([
        ctx.resume(),
        new Promise((resolve) => setTimeout(resolve, 80)),
      ]);
    } catch {
      return false;
    }
    return ctx.state === "running";
  }

  async function startAudioBounce(godId, audioUrl, durationS) {
    stopBounce();
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (typeof AudioCtx !== "function") {
      startSineBounce(godId, durationS);
      return;
    }

    const abort = new AbortController();
    const session = { abort, rafId: 0, source: null, analyser: null, gain: null };
    activeAudio = session;

    try {
      const url = new URL(audioUrl, window.location.href);
      if (url.origin !== window.location.origin || !["http:", "https:"].includes(url.protocol)) {
        startSineBounce(godId, durationS);
        return;
      }
      const response = await fetch(url, { mode: "same-origin", signal: abort.signal });
      if (!response.ok) {
        throw new Error(`audio fetch failed: ${response.status}`);
      }
      const rawBuffer = await response.arrayBuffer();
      if (activeAudio !== session || abort.signal.aborted) {
        return;
      }

      if (!audioCtx) {
        audioCtx = new AudioCtx();
      }
      const running = await ensureAudioRunning(audioCtx);
      if (!running || activeAudio !== session || abort.signal.aborted) {
        throw new Error("audio context not running");
      }

      const decoded = await audioCtx.decodeAudioData(rawBuffer);
      if (activeAudio !== session || abort.signal.aborted) {
        return;
      }

      const card = cardsById.get(godId);
      if (!card) {
        return;
      }

      const source = audioCtx.createBufferSource();
      source.buffer = decoded;
      const analyser = audioCtx.createAnalyser();
      analyser.fftSize = 256;
      const gain = audioCtx.createGain();
      gain.gain.value = 0;

      source.connect(analyser);
      analyser.connect(gain);
      gain.connect(audioCtx.destination);

      session.source = source;
      session.analyser = analyser;
      session.gain = gain;

      const samples = new Float32Array(analyser.fftSize);
      let smoothedPx = 0;

      const tick = () => {
        if (activeAudio !== session || abort.signal.aborted) {
          return;
        }
        analyser.getFloatTimeDomainData(samples);
        let sumSq = 0;
        for (let i = 0; i < samples.length; i += 1) {
          const sample = samples[i];
          sumSq += sample * sample;
        }
        const rms = Math.sqrt(sumSq / samples.length);
        const targetPx = Math.min(MAX_BOUNCE_PX, (rms / RMS_FULL_SCALE) * MAX_BOUNCE_PX);
        smoothedPx = smoothedPx * 0.45 + targetPx * 0.55;
        card.bounceEl.style.setProperty("--bounce-y", `${(-smoothedPx).toFixed(2)}px`);
        session.rafId = requestAnimationFrame(tick);
      };

      source.addEventListener("ended", () => {
        if (activeAudio !== session) {
          return;
        }
        if (session.rafId) {
          cancelAnimationFrame(session.rafId);
        }
        card.bounceEl.style.setProperty("--bounce-y", "0px");
        activeAudio = null;
      });

      source.start(0);
      session.rafId = requestAnimationFrame(tick);
    } catch {
      if (activeAudio !== session || abort.signal.aborted) {
        return;
      }
      startSineBounce(godId, durationS);
    }
  }

  function ensureFallbackGod(godId) {
    if (godsById.has(godId) || hasGodState || godsOrder.length >= MAX_GODS) {
      return;
    }
    const colorVar = FALLBACK_COLOR_VARS[godsOrder.length % FALLBACK_COLOR_VARS.length];
    const color = readThemeColor(colorVar);
    godsOrder.push(godId);
    godsById.set(godId, {
      god_id: godId,
      name: formatGodName(godId),
      title: "",
      color_hex: color,
      mana: 0,
      mana_max: 0,
      portrait_urls: defaultPortraitUrls(godId),
    });
    renderDock();
  }

  ws.on("god_state", (msg) => {
    if (!msg || !Array.isArray(msg.gods)) {
      return;
    }
    const isInitialState = !hasGodState;
    hasGodState = true;
    const valid = new Map();
    for (const god of msg.gods) {
      if (typeof god?.god_id === "string" && /^[a-z][a-z0-9_]{1,31}$/.test(god.god_id)) {
        valid.set(god.god_id, god);
      }
    }
    const nextGods = [...valid.values()]
      .sort((a, b) => dockPriority(a) - dockPriority(b))
      .slice(0, MAX_GODS);
    const state = JSON.stringify(nextGods);
    if (state === lastState) return;
    lastState = state;
    godsOrder = [];
    godsById.clear();
    for (const god of nextGods) {
      godsOrder.push(god.god_id);
      godsById.set(god.god_id, god);
    }
    renderDock(isInitialState);
  });

  function endSpeech() {
    returnTimer = null;
    stopBounce();
    activeSpeech = null;
    applySpeechState();
  }

  ws.on("speak_start", (msg) => {
    if (!msg || typeof msg.god_id !== "string" || !msg.god_id) {
      return;
    }
    if (returnTimer !== null) {
      clearTimeout(returnTimer);
      returnTimer = null;
    }
    stopBounce();
    ensureFallbackGod(msg.god_id);

    const emotion = EMOTIONS.includes(msg.emotion) ? msg.emotion : "neutral";
    activeSpeech = {
      cueId: typeof msg.cue_id === "string" ? msg.cue_id : "",
      godId: msg.god_id,
      emotion,
    };
    applySpeechState();

    const duration = Number.isFinite(msg.duration_s) ? Math.max(0, msg.duration_s) : 1;
    returnTimer = setTimeout(endSpeech, (duration + 2) * 1000);
    if (!cardsById.has(msg.god_id)) return;
    if (typeof msg.audio_url === "string" && msg.audio_url) {
      startAudioBounce(msg.god_id, msg.audio_url, msg.duration_s);
    } else {
      startSineBounce(msg.god_id, msg.duration_s);
    }
  });

  ws.on("speak_end", (msg) => {
    if (!activeSpeech) {
      return;
    }
    if (msg && typeof msg.cue_id === "string" && activeSpeech.cueId && msg.cue_id !== activeSpeech.cueId) {
      return;
    }
    if (msg && typeof msg.god_id === "string" && msg.god_id && msg.god_id !== activeSpeech.godId) {
      return;
    }
    stopBounce();
    if (returnTimer !== null) {
      clearTimeout(returnTimer);
    }
    returnTimer = setTimeout(endSpeech, NEUTRAL_RETURN_MS);
  });

  ws.on("clear", (msg) => {
    if (!msg || msg.what !== "all") {
      return;
    }
    if (returnTimer !== null) {
      clearTimeout(returnTimer);
      returnTimer = null;
    }
    stopBounce();
    activeSpeech = null;
    for (const card of cardsById.values()) {
      hideThought(card);
    }
    applySpeechState();
  });
}
