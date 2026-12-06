import assert from "node:assert/strict";
import path from "node:path";
import { pathToFileURL } from "node:url";

const overlayRoot = process.argv[2];
if (!overlayRoot) {
  throw new Error("Expected overlay root path as argv[2]");
}

const thoughtSeenUrl = pathToFileURL(
  path.join(overlayRoot, "overlay", "components", "thoughtSeen.js"),
).href;
const wsUrl = pathToFileURL(path.join(overlayRoot, "shared", "ws.js")).href;
const headsUrl = pathToFileURL(path.join(overlayRoot, "overlay", "components", "heads.js")).href;

const { createThoughtTracker, parseThought } = await import(thoughtSeenUrl);

// 1. Pure tracker rules (seq bookkeeping).
{
  assert.equal(parseThought(null), null);
  assert.equal(parseThought({ seq: 0, text: "zero" }), null);
  assert.equal(parseThought({ seq: Number.NaN, text: "nan" }), null);
  assert.equal(parseThought({ seq: 1, text: "   " }), null);
  assert.deepEqual(parseThought({ seq: 3.9, text: "  Strike east.  " }), {
    seq: 3,
    text: "Strike east.",
  });

  const tracker = createThoughtTracker();
  assert.equal(tracker.isAwaitingInitial(), true);

  // First god_state after connect shows nothing.
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: { seq: 4, text: "Stale thought" } },
      { god_id: "mira", thought: null },
    ]),
    [],
  );
  assert.equal(tracker.isAwaitingInitial(), false);
  assert.equal(tracker.seenSeq("ignis"), 4);
  assert.equal(tracker.seenSeq("mira"), null);

  // Same seq does not show.
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: { seq: 4, text: "Stale thought" } },
      { god_id: "mira", thought: null },
    ]),
    [],
  );

  // A new seq shows.
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: { seq: 5, text: "Burn the bridge!" } },
      { god_id: "mira", thought: null },
    ]),
    [{ godId: "ignis", type: "show", text: "Burn the bridge!", seq: 5 }],
  );

  // Same seq again does not show again.
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: { seq: 5, text: "Burn the bridge!" } },
      { god_id: "mira", thought: null },
    ]),
    [],
  );

  // After connected, the next god_state shows nothing even with a changed seq.
  tracker.markConnected();
  assert.equal(tracker.isAwaitingInitial(), true);
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: { seq: 8, text: "Thought while disconnected" } },
      { god_id: "mira", thought: { seq: 2, text: "Mira offline thought" } },
    ]),
    [],
  );
  assert.equal(tracker.isAwaitingInitial(), false);
  assert.equal(tracker.seenSeq("ignis"), 8);
  assert.equal(tracker.seenSeq("mira"), 2);

  // Same replayed seqs still show nothing.
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: { seq: 8, text: "Thought while disconnected" } },
      { god_id: "mira", thought: { seq: 2, text: "Mira offline thought" } },
    ]),
    [],
  );

  // A later new seq shows again.
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: { seq: 9, text: "Fresh after reconnect" } },
      { god_id: "mira", thought: { seq: 2, text: "Mira offline thought" } },
    ]),
    [{ godId: "ignis", type: "show", text: "Fresh after reconnect", seq: 9 }],
  );

  // Clearing a seen thought emits hide once.
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: null },
      { god_id: "mira", thought: { seq: 2, text: "Mira offline thought" } },
    ]),
    [{ godId: "ignis", type: "hide" }],
  );
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: null },
      { god_id: "mira", thought: { seq: 2, text: "Mira offline thought" } },
    ]),
    [],
  );

  // Missing from current god_state (e.g. bumped out of 4-card dock) preserves seen seq.
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: { seq: 9, text: "Before bump" } },
      { god_id: "mira", thought: { seq: 2, text: "Mira offline thought" } },
    ]),
    [{ godId: "ignis", type: "show", text: "Before bump", seq: 9 }],
  );
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "mira", thought: { seq: 2, text: "Mira offline thought" } },
    ]),
    [],
  );
  assert.equal(tracker.seenSeq("ignis"), 9);
  // Returning with same seq does not re-show.
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: { seq: 9, text: "Before bump" } },
      { god_id: "mira", thought: { seq: 2, text: "Mira offline thought" } },
    ]),
    [],
  );
  // Returning with a new seq shows.
  assert.deepEqual(
    tracker.applyGodState([
      { god_id: "ignis", thought: { seq: 10, text: "After bump" } },
      { god_id: "mira", thought: { seq: 2, text: "Mira offline thought" } },
    ]),
    [{ godId: "ignis", type: "show", text: "After bump", seq: 10 }],
  );
}

// 2. End-to-end ws.js + heads.js wiring with a fake WebSocket and minimal DOM stub.
function installDomAndWsStubs() {
  const sockets = [];
  const consoleLogs = [];
  const consoleErrors = [];

  class FakeClassList {
    constructor() {
      this._set = new Set();
    }
    add(...names) {
      for (const n of names) this._set.add(n);
    }
    remove(...names) {
      for (const n of names) this._set.delete(n);
    }
    toggle(name, force) {
      if (force === undefined) {
        if (this._set.has(name)) {
          this._set.delete(name);
          return false;
        }
        this._set.add(name);
        return true;
      }
      if (force) {
        this._set.add(name);
      } else {
        this._set.delete(name);
      }
      return Boolean(force);
    }
    contains(name) {
      return this._set.has(name);
    }
  }

  class FakeElement {
    constructor(tagName) {
      this.tagName = tagName;
      this.children = [];
      this.parentNode = null;
      this.dataset = {};
      this.attributes = new Map();
      this.classList = new FakeClassList();
      this.hidden = false;
      this.textContent = "";
      this.title = "";
      this.alt = "";
      this.listeners = new Map();
      this.style = {
        props: new Map(),
        setProperty(k, v) {
          this.props.set(k, v);
        },
        removeProperty(k) {
          this.props.delete(k);
        },
      };
    }
    set className(val) {
      this.classList = new FakeClassList();
      for (const part of String(val).split(/\s+/).filter(Boolean)) {
        this.classList.add(part);
      }
    }
    get className() {
      return [...this.classList._set].join(" ");
    }
    get childElementCount() {
      return this.children.length;
    }
    setAttribute(k, v) {
      this.attributes.set(k, String(v));
      if (k === "class") {
        this.className = v;
      }
    }
    getAttribute(k) {
      return this.attributes.get(k) ?? null;
    }
    removeAttribute(k) {
      this.attributes.delete(k);
    }
    append(...nodes) {
      for (const node of nodes) {
        node.parentNode = this;
        this.children.push(node);
      }
    }
    appendChild(node) {
      this.append(node);
      return node;
    }
    insertBefore(node, refNode) {
      if (node.parentNode === this) {
        const prevIdx = this.children.indexOf(node);
        if (prevIdx !== -1) this.children.splice(prevIdx, 1);
      }
      node.parentNode = this;
      if (!refNode) {
        this.children.push(node);
      } else {
        const idx = this.children.indexOf(refNode);
        if (idx === -1) this.children.push(node);
        else this.children.splice(idx, 0, node);
      }
      return node;
    }
    replaceChildren(...nodes) {
      this.children = [];
      this.append(...nodes);
    }
    remove() {
      if (this.parentNode) {
        const idx = this.parentNode.children.indexOf(this);
        if (idx !== -1) this.parentNode.children.splice(idx, 1);
        this.parentNode = null;
      }
    }
    addEventListener(type, fn) {
      const list = this.listeners.get(type) || [];
      list.push(fn);
      this.listeners.set(type, list);
    }
    findByClass(cls) {
      if (this.classList.contains(cls)) return this;
      for (const child of this.children) {
        const hit = child.findByClass(cls);
        if (hit) return hit;
      }
      return null;
    }
  }

  class FakeWebSocket {
    constructor(url) {
      this.url = url;
      this.sent = [];
      this.listeners = new Map();
      sockets.push(this);
    }
    addEventListener(type, fn) {
      const list = this.listeners.get(type) || [];
      list.push(fn);
      this.listeners.set(type, list);
    }
    send(data) {
      this.sent.push(JSON.parse(data));
    }
    dispatch(type, event = {}) {
      for (const fn of this.listeners.get(type) || []) {
        fn(event);
      }
    }
  }

  const origConsoleLog = console.log;
  const origConsoleError = console.error;
  console.log = (...args) => consoleLogs.push(args.join(" "));
  console.error = (...args) => consoleErrors.push(args.join(" "));

  globalThis.location = { protocol: "http:", host: "127.0.0.1:8765" };
  globalThis.document = {
    documentElement: new FakeElement("html"),
    createElement: (tag) => new FakeElement(tag),
    createElementNS: (_ns, tag) => new FakeElement(tag),
  };
  globalThis.getComputedStyle = () => ({ getPropertyValue: () => "" });
  globalThis.WebSocket = FakeWebSocket;
  globalThis.Image = class FakeImage {};

  const timers = [];
  const origSetTimeout = globalThis.setTimeout;
  const origClearTimeout = globalThis.clearTimeout;
  globalThis.setTimeout = (fn, ms) => {
    const id = timers.length + 1;
    timers.push({ id, fn, ms, cleared: false });
    return id;
  };
  globalThis.clearTimeout = (id) => {
    const entry = timers.find((t) => t.id === id);
    if (entry) entry.cleared = true;
  };

  function godStatePayload(seq, text, mana = 100) {
    return JSON.stringify({
      type: "god_state",
      gods: [
        {
          god_id: "ignis",
          role: "god",
          name: "Ignis",
          color_hex: "#E8572A",
          mana,
          mana_max: 300,
          portrait_urls: {},
          thought: seq === null ? null : { seq, tool: "cast", text, year: 140 },
        },
      ],
    });
  }

  return {
    sockets,
    timers,
    consoleLogs,
    consoleErrors,
    FakeElement,
    godStatePayload,
    restore() {
      console.log = origConsoleLog;
      console.error = origConsoleError;
      globalThis.setTimeout = origSetTimeout;
      globalThis.clearTimeout = origClearTimeout;
    },
  };
}

const env = installDomAndWsStubs();
try {
  const { connect } = await import(wsUrl);
  const { mount } = await import(headsUrl);

  const connectedEvents = [];
  const ws = connect({ page: "overlay", token: "test-token", handlers: {} });
  ws.on("connected", (msg) => connectedEvents.push(msg));

  const layer = new env.FakeElement("div");
  mount(layer, ws);

  // First socket open sends hello and emits local {type: "connected"}.
  assert.equal(env.sockets.length, 1);
  env.sockets[0].dispatch("open");
  assert.equal(connectedEvents.length, 1);
  assert.deepEqual(connectedEvents[0], { type: "connected" });
  assert.equal(env.sockets[0].sent[0].type, "hello");

  // First god_state after connect marks seq=10 seen without showing it.
  env.sockets[0].dispatch("message", { data: env.godStatePayload(10, "Stale on connect") });
  const card = layer.findByClass("god-card");
  assert.ok(card);
  const thoughtEl = card.findByClass("god-thought");
  const thoughtTextEl = card.findByClass("god-thought-text");
  assert.equal(thoughtEl.classList.contains("is-visible"), false);

  // New seq=11 shows.
  env.sockets[0].dispatch("message", { data: env.godStatePayload(11, "Live thought") });
  assert.equal(thoughtEl.classList.contains("is-visible"), true);
  assert.equal(thoughtTextEl.textContent, "Live thought");

  // Same seq=11 (with mana change) does not reset/re-show.
  const timersBeforeSameSeq = env.timers.filter((t) => t.ms === 30000).length;
  env.sockets[0].dispatch("message", { data: env.godStatePayload(11, "Live thought", 95) });
  assert.equal(env.timers.filter((t) => t.ms === 30000).length, timersBeforeSameSeq);

  // Simulate fade timer completing before disconnect.
  const activeThoughtTimer = env.timers.findLast((t) => t.ms === 30000 && !t.cleared);
  activeThoughtTimer.fn();
  assert.equal(thoughtEl.classList.contains("is-visible"), false);

  // Simulate websocket disconnect and reconnect.
  env.sockets[0].dispatch("close", { code: 1006 });
  assert.equal(env.consoleLogs.length, 1);
  assert.equal(env.consoleLogs[0], "overlay socket closed");
  const reconnectTimer = env.timers.findLast((t) => t.ms === 1000 && !t.cleared);
  reconnectTimer.fn();
  assert.equal(env.sockets.length, 2);

  // Reconnect open emits a second {type: "connected"} local message.
  env.sockets[1].dispatch("open");
  assert.equal(connectedEvents.length, 2);

  // Replayed god_state with changed seq=15 (happened while offline) does NOT show.
  env.sockets[1].dispatch("message", { data: env.godStatePayload(15, "Missed offline") });
  assert.equal(thoughtEl.classList.contains("is-visible"), false);

  // Same seq=15 again still does not show.
  env.sockets[1].dispatch("message", { data: env.godStatePayload(15, "Missed offline") });
  assert.equal(thoughtEl.classList.contains("is-visible"), false);

  // A later new seq=16 shows again!
  env.sockets[1].dispatch("message", { data: env.godStatePayload(16, "Back online thought") });
  assert.equal(thoughtEl.classList.contains("is-visible"), true);
  assert.equal(thoughtTextEl.textContent, "Back online thought");

  // Also test reconnect when the replayed god_state is byte-identical (lastState === state).
  env.sockets[1].dispatch("close", { code: 1006 });
  const reconnectTimer2 = env.timers.findLast((t) => !t.cleared && t.ms >= 1000 && t.ms !== 30000);
  reconnectTimer2.fn();
  assert.equal(env.sockets.length, 3);
  env.sockets[2].dispatch("open");
  assert.equal(connectedEvents.length, 3);
  // Replay exact same seq=16: already-visible thought finishes its fade, nothing new triggered.
  const timersBeforeReplay = env.timers.filter((t) => t.ms === 30000).length;
  env.sockets[2].dispatch("message", { data: env.godStatePayload(16, "Back online thought") });
  assert.equal(env.timers.filter((t) => t.ms === 30000).length, timersBeforeReplay);
  assert.equal(thoughtEl.classList.contains("is-visible"), true);
  // Next new seq=17 after identical replay STILL shows!
  env.sockets[2].dispatch("message", { data: env.godStatePayload(17, "After identical replay") });
  assert.equal(thoughtTextEl.textContent, "After identical replay");
  assert.equal(thoughtEl.classList.contains("is-visible"), true);

  // Bumping ignis out of the 4-card dock and back must not re-show seq=17.
  const fourOtherGods = ["god_a", "god_b", "god_c", "god_d"].map((id) => ({
    god_id: id,
    role: "god",
    name: id,
    color_hex: "#44AAFF",
    mana: 100,
    mana_max: 300,
    portrait_urls: {},
    thought: null,
  }));
  env.sockets[2].dispatch("message", {
    data: JSON.stringify({ type: "god_state", gods: fourOtherGods }),
  });
  assert.equal(
    layer.children.some((el) => el.dataset.godId === "ignis"),
    false,
  );
  env.sockets[2].dispatch("message", { data: env.godStatePayload(17, "After identical replay") });
  const returnedCard = layer.findByClass("god-card");
  assert.ok(returnedCard);
  assert.equal(returnedCard.dataset.godId, "ignis");
  assert.equal(returnedCard.findByClass("god-thought").classList.contains("is-visible"), false);

  // A new seq=18 after returning DOES show.
  env.sockets[2].dispatch("message", { data: env.godStatePayload(18, "Back in dock") });
  assert.equal(returnedCard.findByClass("god-thought").classList.contains("is-visible"), true);
  assert.equal(returnedCard.findByClass("god-thought-text").textContent, "Back in dock");

  assert.deepEqual(env.consoleErrors, []);
} finally {
  env.restore();
}
