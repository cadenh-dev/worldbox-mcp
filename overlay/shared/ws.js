// Overlay websocket. Logs go to the console only. The token is never logged.

const RETRY_START_MS = 1000;
const RETRY_MAX_MS = 10000;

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
 * `on(type, handler)` so a component can listen after it mounts. A listener
 * added late receives the latest message of that type.
 */
export function connect({ page, token, handlers }) {
  const byType = handlers && typeof handlers === "object" ? handlers : {};
  const listeners = new Map();
  const latest = new Map();
  let stopped = false;
  let retry = 0;
  let current = null;

  function emit(message) {
    if (!message || typeof message.type !== "string") {
      console.log("overlay message ignored");
      return;
    }
    latest.set(message.type, message);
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
    const previous = latest.get(type);
    if (previous) {
      callHandler(handler, previous);
    }
  }

  function openSocket() {
    if (stopped) {
      return;
    }
    const socket = new WebSocket(socketUrl());
    current = socket;
    socket.addEventListener("open", () => {
      retry = 0;
      socket.send(JSON.stringify({ type: "hello", page, token }));
    });
    socket.addEventListener("message", (event) => {
      let message;
      try {
        message = JSON.parse(event.data);
      } catch (error) {
        console.error("overlay message", error);
        return;
      }
      emit(message);
    });
    socket.addEventListener("close", () => {
      if (stopped || socket !== current) {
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
