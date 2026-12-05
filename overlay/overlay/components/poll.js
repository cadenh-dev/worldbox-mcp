const CLOSE_HIDE_DELAY_MS = 5000;
const COUNTDOWN_TICK_MS = 250;

export function mount(layer, ws) {
  const card = document.createElement("section");
  card.className = "poll-card";
  card.setAttribute("aria-live", "polite");

  const header = document.createElement("div");
  header.className = "poll-header";

  const badge = document.createElement("span");
  badge.className = "poll-badge";
  badge.textContent = "VIEWER POLL";

  const timer = document.createElement("span");
  timer.className = "poll-timer";

  header.appendChild(badge);
  header.appendChild(timer);

  const question = document.createElement("h2");
  question.className = "poll-question";

  const optionsList = document.createElement("div");
  optionsList.className = "poll-options";

  const footer = document.createElement("div");
  footer.className = "poll-footer";

  const totalEl = document.createElement("span");
  totalEl.className = "poll-total";

  const hintEl = document.createElement("span");
  hintEl.className = "poll-hint";

  footer.appendChild(totalEl);
  footer.appendChild(hintEl);

  card.appendChild(header);
  card.appendChild(question);
  card.appendChild(optionsList);
  card.appendChild(footer);
  layer.appendChild(card);

  let hideTimeoutId = null;
  let countdownIntervalId = null;
  let deadlineAtMs = 0;

  function clearTimers() {
    if (hideTimeoutId !== null) {
      clearTimeout(hideTimeoutId);
      hideTimeoutId = null;
    }
    if (countdownIntervalId !== null) {
      clearInterval(countdownIntervalId);
      countdownIntervalId = null;
    }
  }

  function hide() {
    clearTimers();
    card.classList.remove("is-visible", "is-closed");
    optionsList.replaceChildren();
    question.textContent = "";
    timer.textContent = "";
    totalEl.textContent = "";
    hintEl.textContent = "";
  }

  function updateCountdown() {
    const remainingMs = Math.max(0, deadlineAtMs - Date.now());
    const seconds = Math.ceil(remainingMs / 1000);
    timer.textContent = `${seconds}s`;
  }

  function formatVoteTotal(total) {
    const count = Number.isFinite(total) && total >= 0 ? Math.floor(total) : 0;
    return count === 1 ? "1 vote" : `${count} votes`;
  }

  function renderPoll(message) {
    if (!message || typeof message.poll_id !== "string") {
      return;
    }

    clearTimers();

    const isClosed = message.state === "closed";
    const totalVotes =
      typeof message.total_votes === "number" && Number.isFinite(message.total_votes)
        ? Math.max(0, Math.floor(message.total_votes))
        : 0;
    const winnerIndex =
      typeof message.winner_index === "number" && Number.isFinite(message.winner_index)
        ? message.winner_index
        : null;

    card.classList.toggle("is-closed", isClosed);
    badge.textContent = isClosed ? "POLL CLOSED" : "VIEWER POLL";
    question.textContent = typeof message.question === "string" ? message.question : "";

    const options = Array.isArray(message.options) ? message.options : [];
    optionsList.replaceChildren();

    for (const option of options) {
      if (!option || typeof option.index !== "number") {
        continue;
      }
      const votes =
        typeof option.votes === "number" && Number.isFinite(option.votes)
          ? Math.max(0, Math.floor(option.votes))
          : 0;
      const pct = totalVotes > 0 ? Math.round((votes / totalVotes) * 100) : 0;

      const item = document.createElement("div");
      item.className = "poll-option";
      if (isClosed) {
        if (winnerIndex !== null && option.index === winnerIndex) {
          item.classList.add("is-winner");
        } else {
          item.classList.add("is-dimmed");
        }
      }

      const bar = document.createElement("div");
      bar.className = "poll-option-bar";
      bar.style.width = `${pct}%`;

      const row = document.createElement("div");
      row.className = "poll-option-row";

      const num = document.createElement("span");
      num.className = "poll-option-num";
      num.textContent = String(option.index);

      const label = document.createElement("span");
      label.className = "poll-option-label";
      label.textContent = typeof option.label === "string" ? option.label : "";

      const stats = document.createElement("span");
      stats.className = "poll-option-votes";
      stats.textContent = totalVotes > 0 ? `${votes} (${pct}%)` : String(votes);

      row.appendChild(num);
      row.appendChild(label);
      row.appendChild(stats);

      item.appendChild(bar);
      item.appendChild(row);
      optionsList.appendChild(item);
    }

    totalEl.textContent = formatVoteTotal(totalVotes);

    if (isClosed) {
      timer.textContent = "0s";
      if (winnerIndex === null) {
        hintEl.textContent = "No votes";
      } else if (message.executed === false) {
        hintEl.textContent = "Winner refused";
      } else {
        hintEl.textContent = `Winner: #${winnerIndex}`;
      }
      hideTimeoutId = setTimeout(hide, CLOSE_HIDE_DELAY_MS);
    } else {
      const secondsLeft =
        typeof message.seconds_left === "number" && Number.isFinite(message.seconds_left)
          ? Math.max(0, message.seconds_left)
          : 0;
      deadlineAtMs = Date.now() + secondsLeft * 1000;
      updateCountdown();
      countdownIntervalId = setInterval(updateCountdown, COUNTDOWN_TICK_MS);
      hintEl.textContent = "Vote: !vote <n>";
    }

    card.classList.add("is-visible");
  }

  ws.on("poll", (message) => {
    renderPoll(message);
  });

  ws.on("clear", (message) => {
    if (message && (message.what === "poll" || message.what === "all")) {
      hide();
    }
  });
}
