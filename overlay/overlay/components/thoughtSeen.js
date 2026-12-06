/**
 * Pure thought-visibility state machine for god cards.
 *
 * The first `god_state` after mount or a `(re)connect` marks every current
 * thought as seen without showing it. Afterwards, only a new positive integer
 * `seq` shows a thought; clearing a valid thought emits `"hide"`.
 */
export function parseThought(raw) {
  if (
    !raw ||
    typeof raw !== "object" ||
    typeof raw.seq !== "number" ||
    !Number.isFinite(raw.seq) ||
    raw.seq < 1 ||
    typeof raw.text !== "string"
  ) {
    return null;
  }
  const text = raw.text.trim();
  if (!text) {
    return null;
  }
  return { seq: Math.floor(raw.seq), text };
}

export function createThoughtTracker() {
  let awaitingInitial = true;
  const seenSeqByGod = new Map();

  function markConnected() {
    awaitingInitial = true;
    seenSeqByGod.clear();
  }

  function applyGodState(gods) {
    const list = Array.isArray(gods) ? gods : [];
    const actions = [];

    if (awaitingInitial) {
      awaitingInitial = false;
      seenSeqByGod.clear();
      for (const god of list) {
        if (!god || typeof god.god_id !== "string") {
          continue;
        }
        const parsed = parseThought(god.thought);
        seenSeqByGod.set(god.god_id, parsed ? parsed.seq : null);
      }
      return actions;
    }

    const activeIds = new Set();
    for (const god of list) {
      if (!god || typeof god.god_id !== "string") {
        continue;
      }
      activeIds.add(god.god_id);
      const parsed = parseThought(god.thought);
      const nextSeq = parsed ? parsed.seq : null;
      const prevSeq = seenSeqByGod.get(god.god_id);
      if (nextSeq === null) {
        seenSeqByGod.set(god.god_id, null);
        if (prevSeq !== null && prevSeq !== undefined) {
          actions.push({ godId: god.god_id, type: "hide" });
        }
        continue;
      }
      if (nextSeq !== prevSeq) {
        seenSeqByGod.set(god.god_id, nextSeq);
        actions.push({ godId: god.god_id, type: "show", text: parsed.text, seq: nextSeq });
      }
    }

    for (const godId of Array.from(seenSeqByGod.keys())) {
      if (!activeIds.has(godId)) {
        seenSeqByGod.delete(godId);
      }
    }

    return actions;
  }

  return {
    markConnected,
    applyGodState,
    isAwaitingInitial: () => awaitingInitial,
    seenSeq: (godId) => seenSeqByGod.get(godId) ?? null,
  };
}
