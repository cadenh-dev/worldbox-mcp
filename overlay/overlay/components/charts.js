const SVG_NS = "http://www.w3.org/2000/svg";

const DEFAULT_DURATION_S = 8.0;
const FADE_OUT_MS = 400;
const MAX_DIRECT_LABEL_SERIES = 4;
const DEFAULT_END_LABEL_GAP = 16;
const NICE_FACTORS = [1, 2, 2.5, 5, 10];
const YEAR_STEPS = [
  1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 2500, 5000, 10000,
];

function cleanFloat(value) {
  return Number(value.toPrecision(12));
}

/**
 * Compute 4 to 5 "nice" tick values for an axis.
 * When `minValue === 0` (the y-axis default), ticks always start at 0.
 */
export function niceTicks(minValue, maxValue, targetCount = 5) {
  const low = Number.isFinite(minValue) ? minValue : 0;
  const high = Number.isFinite(maxValue) ? maxValue : 0;
  const intervals = Math.max(3, Math.min(4, Math.round(targetCount) - 1));

  if (low === 0) {
    if (high <= 0) {
      return [0, 1, 2, 3, 4];
    }
    const rawStep = high / intervals;
    const exponent = Math.floor(Math.log10(rawStep));
    const magnitude = 10 ** exponent;
    let step = 10 * magnitude;
    for (const factor of NICE_FACTORS) {
      const candidate = cleanFloat(factor * magnitude);
      if (candidate >= rawStep) {
        step = candidate;
        break;
      }
    }
    const topIndex = Math.max(3, Math.ceil(high / step));
    const ticks = [];
    for (let i = 0; i <= topIndex; i += 1) {
      ticks.push(cleanFloat(i * step));
    }
    return ticks;
  }

  if (high <= low) {
    return [low, low + 1, low + 2, low + 3];
  }
  const span = high - low;
  const rawStep = span / intervals;
  const exponent = Math.floor(Math.log10(rawStep));
  const magnitude = 10 ** exponent;
  let step = 10 * magnitude;
  for (const factor of NICE_FACTORS) {
    const candidate = cleanFloat(factor * magnitude);
    if (candidate >= rawStep) {
      step = candidate;
      break;
    }
  }
  const start = cleanFloat(Math.floor(low / step) * step);
  const end = cleanFloat(Math.ceil(high / step) * step);
  const ticks = [];
  for (let current = start; current <= end + step * 1e-9; current += step) {
    ticks.push(cleanFloat(current));
  }
  return ticks;
}

/**
 * Compute 4 to 6 integer year ticks for the x-axis (or fewer when span < 3).
 */
export function niceYearTicks(minYear, maxYear) {
  const start = Math.round(minYear);
  const end = Math.round(maxYear);
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    return [0];
  }
  if (end <= start) {
    return [start];
  }
  const span = end - start;
  if (span < 3) {
    const ticks = [];
    for (let year = start; year <= end; year += 1) {
      ticks.push(year);
    }
    return ticks;
  }

  for (const step of YEAR_STEPS) {
    const first = Math.ceil(start / step) * step;
    const ticks = [];
    for (let year = first; year <= end; year += step) {
      ticks.push(year);
    }
    if (ticks.length >= 4 && ticks.length <= 6) {
      return ticks;
    }
  }

  // Fallback for spans where multiples jump past 6 or below 4: 5 evenly spaced integers.
  const ticks = [];
  for (let i = 0; i < 5; i += 1) {
    const year = Math.round(start + (span * i) / 4);
    if (ticks.length === 0 || ticks[ticks.length - 1] !== year) {
      ticks.push(year);
    }
  }
  return ticks;
}

/**
 * Format a numeric tick label compactly (for example 1.2k, 3.4M).
 */
export function compactNumber(value) {
  if (!Number.isFinite(value)) {
    return "";
  }
  if (value === 0) {
    return "0";
  }
  const sign = value < 0 ? "-" : "";
  const abs = Math.abs(value);

  if (abs >= 999_950_000) {
    const billions = (abs / 1_000_000_000).toFixed(1).replace(/\.0$/, "");
    return `${sign}${billions}B`;
  }
  if (abs >= 999_950) {
    const millions = (abs / 1_000_000).toFixed(1).replace(/\.0$/, "");
    return `${sign}${millions}M`;
  }
  if (abs >= 1_000) {
    const thousands = (abs / 1_000).toFixed(1).replace(/\.0$/, "");
    return `${sign}${thousands}k`;
  }
  if (Number.isInteger(abs)) {
    return `${sign}${abs}`;
  }
  return `${sign}${Number(abs.toFixed(2))}`;
}

/**
 * Nudge vertical label positions apart so no two adjacent labels are closer
 * than `minGap` while keeping all positions within `[minY, maxY]`.
 *
 * Accepts items with `{ y, ... }` and returns a new array in input order.
 */
export function deoverlapLabels(labels, minY, maxY, minGap = DEFAULT_END_LABEL_GAP) {
  if (!Array.isArray(labels) || labels.length === 0) {
    return [];
  }
  const low = Math.min(minY, maxY);
  const high = Math.max(minY, maxY);
  const gap = Math.max(0, minGap);

  const items = labels.map((item, index) => ({
    item,
    index,
    y: Math.min(high, Math.max(low, Number.isFinite(item.y) ? item.y : low)),
  }));
  items.sort((a, b) => a.y - b.y || a.index - b.index);

  for (let i = 1; i < items.length; i += 1) {
    if (items[i].y < items[i - 1].y + gap) {
      items[i].y = items[i - 1].y + gap;
    }
  }

  const last = items.length - 1;
  if (items[last].y > high) {
    items[last].y = high;
    for (let i = last - 1; i >= 0; i -= 1) {
      if (items[i].y > items[i + 1].y - gap) {
        items[i].y = items[i + 1].y - gap;
      }
    }
    if (items[0].y < low) {
      items[0].y = low;
      for (let i = 1; i < items.length; i += 1) {
        items[i].y = Math.min(high, Math.max(items[i].y, items[i - 1].y + gap));
      }
    }
  }

  const output = new Array(labels.length);
  for (const placed of items) {
    output[placed.index] = { ...placed.item, y: placed.y };
  }
  return output;
}

function svgEl(tag, attrs = {}, text = null) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    node.setAttribute(key, String(value));
  }
  if (text !== null) {
    node.textContent = text;
  }
  return node;
}

function buildLegend(legendEl, seriesList) {
  legendEl.replaceChildren();
  if (seriesList.length <= 1) {
    legendEl.hidden = true;
    return;
  }
  legendEl.hidden = false;
  for (const series of seriesList) {
    const item = document.createElement("div");
    item.className = "chart-legend-item";

    const swatch = document.createElement("span");
    swatch.className = "chart-legend-swatch";
    swatch.style.backgroundColor = series.color_hex;

    const name = document.createElement("span");
    name.className = "chart-legend-name";
    name.textContent = series.name;

    item.appendChild(swatch);
    item.appendChild(name);
    legendEl.appendChild(item);
  }
}

function renderSvgChart(svgWrap, seriesList) {
  svgWrap.replaceChildren();

  const measuredWidth = svgWrap.clientWidth;
  const measuredHeight = svgWrap.clientHeight;
  const svgWidth = measuredWidth > 0 ? measuredWidth : 672;
  const svgHeight = measuredHeight > 0 ? measuredHeight : seriesList.length > 1 ? 286 : 316;

  const showEndLabels = seriesList.length <= MAX_DIRECT_LABEL_SERIES;
  const margin = {
    top: 14,
    right: showEndLabels ? 168 : 16,
    bottom: 28,
    left: 56,
  };
  const plotLeft = margin.left;
  const plotRight = Math.max(plotLeft + 40, svgWidth - margin.right);
  const plotTop = margin.top;
  const plotBottom = Math.max(plotTop + 40, svgHeight - margin.bottom);
  const plotWidth = plotRight - plotLeft;
  const plotHeight = plotBottom - plotTop;

  let minYear = Infinity;
  let maxYear = -Infinity;
  let maxVal = 0;
  for (const series of seriesList) {
    for (const [year, val] of series.points) {
      if (year < minYear) {
        minYear = year;
      }
      if (year > maxYear) {
        maxYear = year;
      }
      if (val > maxVal) {
        maxVal = val;
      }
    }
  }
  if (!Number.isFinite(minYear) || !Number.isFinite(maxYear)) {
    return;
  }

  const yTicks = niceTicks(0, maxVal, 5);
  const yMax = yTicks[yTicks.length - 1] || 1;
  const xTicks = niceYearTicks(minYear, maxYear);

  const mapX = (year) => {
    if (maxYear === minYear) {
      return plotLeft + plotWidth / 2;
    }
    return plotLeft + ((year - minYear) / (maxYear - minYear)) * plotWidth;
  };
  const mapY = (value) => {
    const clamped = Math.max(0, value);
    return plotBottom - (clamped / yMax) * plotHeight;
  };

  const svg = svgEl("svg", {
    class: "chart-svg",
    viewBox: `0 0 ${svgWidth} ${svgHeight}`,
    role: "img",
  });

  // Gridlines, baseline, and y-axis ticks.
  for (const tick of yTicks) {
    const y = mapY(tick);
    svg.appendChild(
      svgEl("line", {
        class: tick === 0 ? "chart-baseline" : "chart-gridline",
        x1: plotLeft,
        y1: y,
        x2: plotRight,
        y2: y,
      }),
    );
    svg.appendChild(
      svgEl(
        "text",
        {
          class: "chart-tick-label",
          x: plotLeft - 10,
          y: y + 4,
          "text-anchor": "end",
        },
        compactNumber(tick),
      ),
    );
  }

  // X-axis year ticks.
  for (const year of xTicks) {
    const x = mapX(year);
    svg.appendChild(
      svgEl(
        "text",
        {
          class: "chart-tick-label",
          x,
          y: plotBottom + 20,
          "text-anchor": "middle",
        },
        String(year),
      ),
    );
  }

  svgWrap.appendChild(svg);

  // Series lines and end markers.
  const animatedLines = [];
  const animatedMarkers = [];
  const rawEndLabels = [];

  for (const series of seriesList) {
    const coords = series.points.map(([year, val]) => [mapX(year), mapY(val)]);
    if (coords.length >= 2) {
      const pathData = coords
        .map(([x, y], index) => `${index === 0 ? "M" : "L"} ${x.toFixed(2)} ${y.toFixed(2)}`)
        .join(" ");
      const path = svgEl("path", {
        class: "chart-line",
        d: pathData,
        stroke: series.color_hex,
      });
      svg.appendChild(path);
      const totalLength = typeof path.getTotalLength === "function" ? path.getTotalLength() : 0;
      if (totalLength > 0) {
        path.style.strokeDasharray = `${totalLength}`;
        path.style.strokeDashoffset = `${totalLength}`;
        animatedLines.push(path);
      }
    }

    const [lastX, lastY] = coords[coords.length - 1];
    const dot = svgEl("circle", {
      class: "chart-dot",
      cx: lastX.toFixed(2),
      cy: lastY.toFixed(2),
      r: 4,
      fill: series.color_hex,
    });
    svg.appendChild(dot);
    animatedMarkers.push(dot);

    if (showEndLabels) {
      rawEndLabels.push({ x: lastX + 10, y: lastY, name: series.name });
    }
  }

  if (showEndLabels && rawEndLabels.length > 0) {
    const placedLabels = deoverlapLabels(
      rawEndLabels,
      plotTop + 6,
      plotBottom - 6,
      DEFAULT_END_LABEL_GAP,
    );
    for (const label of placedLabels) {
      const textNode = svgEl(
        "text",
        {
          class: "chart-end-label",
          x: label.x.toFixed(2),
          y: (label.y + 4).toFixed(2),
          "text-anchor": "start",
        },
        label.name,
      );
      svg.appendChild(textNode);
      animatedMarkers.push(textNode);
    }
  }

  // Flush initial dashoffset before triggering transitions.
  if (animatedLines.length > 0) {
    svg.getBoundingClientRect();
  }
  for (const path of animatedLines) {
    path.classList.add("is-drawn");
    path.style.strokeDashoffset = "0";
  }
  for (const marker of animatedMarkers) {
    marker.classList.add("is-drawn");
  }
}

function validSeries(seriesList) {
  if (!Array.isArray(seriesList)) {
    return [];
  }
  return seriesList
    .filter(
      (series) =>
        series &&
        typeof series.name === "string" &&
        series.name &&
        typeof series.color_hex === "string" &&
        Array.isArray(series.points) &&
        series.points.length > 0,
    )
    .map((series) => ({
      name: series.name,
      color_hex: series.color_hex,
      points: series.points.filter(
        (point) =>
          Array.isArray(point) &&
          point.length >= 2 &&
          Number.isFinite(Number(point[0])) &&
          Number.isFinite(Number(point[1])),
      ),
    }))
    .filter((series) => series.points.length > 0);
}

export function mount(layer, ws) {
  const panel = document.createElement("div");
  panel.className = "chart-panel";

  const titleEl = document.createElement("div");
  titleEl.className = "chart-title";

  const legendEl = document.createElement("div");
  legendEl.className = "chart-legend";
  legendEl.hidden = true;

  const svgWrap = document.createElement("div");
  svgWrap.className = "chart-svg-wrap";

  panel.appendChild(titleEl);
  panel.appendChild(legendEl);
  panel.appendChild(svgWrap);
  layer.appendChild(panel);

  let fadeOutTimer = null;
  let cleanupTimer = null;

  function clearTimers() {
    if (fadeOutTimer !== null) {
      clearTimeout(fadeOutTimer);
      fadeOutTimer = null;
    }
    if (cleanupTimer !== null) {
      clearTimeout(cleanupTimer);
      cleanupTimer = null;
    }
  }

  function clearContent() {
    panel.classList.remove("is-visible", "is-fading-out");
    titleEl.textContent = "";
    legendEl.replaceChildren();
    legendEl.hidden = true;
    svgWrap.replaceChildren();
  }

  function hide() {
    clearTimers();
    if (!panel.classList.contains("is-visible")) {
      clearContent();
      return;
    }
    panel.classList.remove("is-visible");
    panel.classList.add("is-fading-out");
    cleanupTimer = setTimeout(clearContent, FADE_OUT_MS);
  }

  function show(message) {
    if (!message || typeof message.title !== "string" || !message.title) {
      return;
    }
    const seriesList = validSeries(message.series);
    if (seriesList.length === 0) {
      return;
    }

    clearTimers();
    panel.classList.remove("is-visible", "is-fading-out");
    void panel.offsetWidth;

    titleEl.textContent = message.title;
    buildLegend(legendEl, seriesList);
    panel.classList.add("is-visible");
    renderSvgChart(svgWrap, seriesList);

    const durationS =
      typeof message.duration_s === "number" &&
      Number.isFinite(message.duration_s) &&
      message.duration_s > 0
        ? message.duration_s
        : DEFAULT_DURATION_S;
    const totalMs = Math.max(FADE_OUT_MS, durationS * 1000);
    const fadeStartMs = Math.max(0, totalMs - FADE_OUT_MS);

    fadeOutTimer = setTimeout(() => {
      panel.classList.remove("is-visible");
      panel.classList.add("is-fading-out");
    }, fadeStartMs);
    cleanupTimer = setTimeout(clearContent, totalMs);
  }

  ws.on("chart", show);

  ws.on("clear", (message) => {
    if (!message) {
      return;
    }
    if (message.what === "all" || message.what === "chart") {
      hide();
    }
  });
}
