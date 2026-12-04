// Overlay websocket. Logs go to the console only. The token is never logged.

const RETRY_START_MS = 1000;
const RETRY_MAX_MS = 10000;
const STABLE_OPEN_MS = 5000;
const UNAUTHORIZED_CLOSE = 4401;

function socketUrl() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.host}/ws`;
}

function callHandler(handler, message) {
  try {
    handler(message);
  } catch (error) {
    console.error("overlay handler", error);
  }
}

/**
 * Open `/ws`, send hello, and reconnect with a delay that grows from 1s to 10s.
 *
 * `handlers` maps a message type to a function. The return value has
 * `on(type, handler)` so a component can listen after it mounts. A late
 * `god_state` listener receives the latest cached `god_state`.
 */
export function connect({ page, token, handlers }) {
  const byType = handlers && typeof handlers === "object" ? handlers : {};
  const listeners = new Map();
  let latestGodState = null;
  let stopped = false;
  let retry = 0;
  let current = null;

  function emit(message) {
    if (!message || typeof message.type !== "string") {
      console.log("overlay message ignored");
      return;
    }
    if (message.type === "god_state") {
      latestGodState = message;
    }
    const named = byType[message.type];
    if (typeof named === "function") {
      callHandler(named, message);
    }
    const list = listeners.get(message.type) || [];
    for (const handler of list) {
      callHandler(handler, message);
    }
  }

  function on(type, handler) {
    const list = listeners.get(type) || [];
    list.push(handler);
    listeners.set(type, list);
    if (type === "god_state" && latestGodState) {
      callHandler(handler, latestGodState);
    }
  }

  function openSocket() {
    if (stopped) {
      return;
    }
    const socket = new WebSocket(socketUrl());
    current = socket;
    let resetTimer = null;

    function clearResetTimer() {
      if (resetTimer !== null) {
        clearTimeout(resetTimer);
        resetTimer = null;
      }
    }

    socket.addEventListener("open", () => {
      socket.send(JSON.stringify({ type: "hello", page, token }));
      clearResetTimer();
      resetTimer = setTimeout(() => {
        resetTimer = null;
        if (!stopped && socket === current) {
          retry = 0;
        }
      }, STABLE_OPEN_MS);
    });

    socket.addEventListener("message", (event) => {
      let message;
      try {
        message = JSON.parse(event.data);
      } catch (error) {
        console.error("overlay message", error);
        return;
      }
      retry = 0;
      clearResetTimer();
      emit(message);
    });

    socket.addEventListener("close", (event) => {
      clearResetTimer();
      if (stopped || socket !== current) {
        return;
      }
      if (event && event.code === UNAUTHORIZED_CLOSE) {
        stopped = true;
        console.error("overlay token was rejected (4401); not reconnecting");
        return;
      }
      console.log("overlay socket closed");
      const delay = Math.min(RETRY_MAX_MS, RETRY_START_MS * 2 ** retry);
      retry += 1;
      setTimeout(openSocket, delay);
    });
  }

  openSocket();
  return { on };
}
