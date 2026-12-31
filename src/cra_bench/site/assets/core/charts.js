import { badge, contenderColor, contenderLabel, el, emptyState, fmtPct } from "./ui.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const finite = Number.isFinite;
const clamp = (value, lo, hi) => Math.max(lo, Math.min(hi, value));
const number = value => finite(value) ? String(Number(value.toPrecision(5))) : "—";

function svg(tag, attrs = {}, content) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [name, value] of Object.entries(attrs)) if (value != null) node.setAttribute(name, value);
  if (content != null) node.textContent = content;
  return node;
}

const line = (x1, y1, x2, y2, attrs) => svg("line", { x1, y1, x2, y2, ...attrs });
const text = (x, y, value, className = "chart-label", anchor = "start") =>
  svg("text", { x, y, class: className, "text-anchor": anchor, "dominant-baseline": "middle" }, value);

function chart(container, label, width, height, minWidth, legend) {
  const plot = svg("svg", { class: "chart-svg", viewBox: `0 0 ${width} ${height}`, role: "group", "aria-label": label });
  plot.style.minWidth = `${minWidth}px`;
  container.replaceChildren(...(legend ? [legend] : []), el("div", { class: "chart-scroll" }, plot));
  return plot;
}

function noData(container) {
  container.replaceChildren(emptyState("No chart data", "There are no measured values to plot."));
}

let activeTooltip;
function hideTooltip(owner) {
  if (!activeTooltip || (owner && activeTooltip.owner !== owner)) return;
  activeTooltip.node.remove();
  activeTooltip = null;
}

function showTooltip(owner, event, title, rows, status) {
  if (activeTooltip?.owner !== owner || activeTooltip.title !== title) {
    hideTooltip();
    const node = el("div", { class: "tooltip-float", role: "tooltip" }, el("strong", null, title),
      rows.map(([name, value]) => el("div", { class: "chart-tooltip-row" }, el("span", null, name), el("span", null, value))), status);
    (owner.closest("dialog[open]") ?? document.body).append(node);
    activeTooltip = { owner, node, title };
  }
  const { node } = activeTooltip;
  const anchor = owner.getBoundingClientRect();
  const x = event?.clientX ?? (anchor.left + anchor.right) / 2;
  const y = event?.clientY ?? anchor.top;
  const viewport = document.documentElement;
  node.style.maxHeight = `${Math.max(0, viewport.clientHeight - 16)}px`;
  node.style.overflow = "auto";
  const { width, height } = node.getBoundingClientRect();
  const left = x + width + 20 <= viewport.clientWidth ? x + 12 : x - width - 12;
  const top = y + height + 20 <= viewport.clientHeight ? y + 12 : y - height - 12;
  node.style.left = `${clamp(left, 8, viewport.clientWidth - width - 8)}px`;
  node.style.top = `${clamp(top, 8, viewport.clientHeight - height - 8)}px`;
}

window.addEventListener("resize", () => hideTooltip());
window.addEventListener("hashchange", () => hideTooltip());
window.addEventListener("scroll", () => hideTooltip(), { capture: true, passive: true });
document.addEventListener("pointermove", () => {
  if (activeTooltip && !activeTooltip.owner.isConnected) hideTooltip();
});

function target(node, title, rows, { activate, status, onEnter, onLeave } = {}) {
  node.classList.add("chart-target");
  node.setAttribute("tabindex", "0");
  node.setAttribute("role", activate ? "button" : "img");
  node.setAttribute("aria-label", [title, ...rows.map(([key, value]) => `${key}: ${value}`), status?.textContent].filter(Boolean).join(". "));
  const enter = event => {
    onEnter?.();
    showTooltip(node, event, title, rows, status?.cloneNode(true));
  };
  const leave = () => { hideTooltip(node); onLeave?.(); };
  node.addEventListener("pointerenter", enter);
  node.addEventListener("pointermove", enter);
  node.addEventListener("pointerleave", leave);
  node.addEventListener("focus", () => enter());
  node.addEventListener("blur", leave);
  node.addEventListener("keydown", event => {
    if (event.key === "Escape") leave();
    if (activate && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      hideTooltip(node);
      activate();
    }
  });
  if (activate) node.addEventListener("click", () => { hideTooltip(node); activate(); });
  return node;
}

function domain(values, { min = -Infinity, max = Infinity } = {}) {
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const pad = (hi - lo || Math.abs(hi) || 1) * .13;
  return [Math.max(min, lo - pad), Math.min(max, hi + pad)];
}

function scale([a, b], c, d) {
  return value => a === b ? (c + d) / 2 : c + (value - a) / (b - a) * (d - c);
}

function ticks([lo, hi], count = 5) {
  const rough = (hi - lo) / Math.max(1, count - 1);
  if (!(rough > 0)) return [lo];
  const base = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].find(n => n * base >= rough) * base;
  const result = [];
  for (let i = Math.ceil(lo / step); i <= Math.floor(hi / step); i++) result.push(i * step);
  return result.length > 1 ? result : [lo, (lo + hi) / 2, hi];
}

// Round outwards to keep every observation and its padding in view.
function zoomAxis(values, { percent = false, fiveTicks = false } = {}) {
  const min = Math.min(...values), max = Math.max(...values);
  const pad = percent ? Math.max(.02, (max - min) * .13) : (max - min || Math.abs(max) || 1) * .13;
  const lo = min >= 0 ? Math.max(0, min - pad) : min - pad;
  const hi = percent ? Math.min(1, max + pad) : max + pad;
  const base = 10 ** Math.floor(Math.log10((hi - lo) / 5));
  const steps = percent ? [.01, .02, .025, .05, .1, .2, .25] : [1, 2, 2.5, 5, 10, 20].map(m => m * base);
  const [step, start, end] = steps.map(step => [step, Math.floor(lo / step + 1e-9), Math.ceil(hi / step - 1e-9)])
    .find(([, start, end]) => end - start <= 5);
  let first = start, last = end;
  while (last - first < (fiveTicks ? 4 : 3)) {
    const canExpandLeft = min < 0 || first > 0;
    const canExpandRight = !percent || (last + 1) * step <= 1 + 1e-9;
    if (canExpandLeft && (!canExpandRight || min - first * step < last * step - max)) first--;
    else if (canExpandRight) last++;
    else break;
  }
  const bounds = [first * step, last * step];
  if (fiveTicks && last - first === 5) {
    // Leave the rounded domain intact and omit the furthest boundary grid line.
    if (min - bounds[0] > bounds[1] - max) first++;
    else last--;
  }
  return { bounds, marks: Array.from({ length: last - first + 1 }, (_, i) => (first + i) * step) };
}

function percentTickFormatter(marks) {
  const wholePercent = marks.every(mark => Math.abs(mark * 100 - Math.round(mark * 100)) < 1e-8);
  return value => fmtPct(value, wholePercent ? 0 : 1);
}

function tickFormatter(marks, formatter) {
  return new Set(marks.map(value => formatter(value))).size === marks.length ? formatter : number;
}

function plotGrid(plot, { l, r, t, b }, x, xTicks, y, yTicks, xFormat, yFormat, xLabel, yLabel) {
  if (yLabel) plot.append(text(l, t - 19, yLabel, "chart-axis-title"));
  for (const tick of yTicks) {
    plot.append(line(l, y(tick), r, y(tick), { class: "chart-grid" }), text(l - 9, y(tick), yFormat(tick), "chart-tick", "end"));
  }
  for (const tick of xTicks) {
    plot.append(line(x(tick), t, x(tick), b, { class: "chart-grid" }), text(x(tick), b + 15, xFormat(tick), "chart-tick", "middle"));
  }
  plot.append(line(l, b, r, b, { class: "chart-axis" }), line(l, t, l, b, { class: "chart-axis" }));
  if (xLabel) plot.append(text((l + r) / 2, b + 39, xLabel, "chart-axis-title", "middle"));
}

function marker(x, y, mode, color, size = 5, fill = color, className) {
  const attrs = { fill, stroke: color, "stroke-width": 1.5, class: className };
  return mode === "repl"
    ? svg("path", { d: `M${x},${y - size - 1}L${x + size + 1},${y} ${x},${y + size + 1} ${x - size - 1},${y}Z`, ...attrs })
    : svg("circle", { cx: x, cy: y, r: size, ...attrs });
}

function pill(plot, left, top, width, label, color) {
  const group = svg("g", { "pointer-events": "none" });
  group.append(svg("rect", { x: left, y: top, width, height: 20, rx: 10, class: "chart-pill" }),
    svg("circle", { cx: left + 9, cy: top + 10, r: 2.8, fill: color }),
    text(left + 16, top + 10.5, label));
  plot.append(group);
}

function layoutPills(entries, { l, r, t, b }, measure) {
  const overlap = (a, b) => a.x < b.x + b.w + 3 && a.x + a.w + 3 > b.x && a.y < b.y + b.h + 3 && a.y + a.h + 3 > b.y;
  const reserved = entries.map(({ cx, cy }) => ({ x: cx - 9, y: cy - 9, w: 18, h: 18 }));
  const placed = [];
  for (const entry of entries) {
    const { cx, cy, label } = entry;
    const w = measure(label), h = 20;
    const left = l + 6, right = r - w - 6;
    let spot, distance = Infinity;
    const candidate = (x, y) => {
      const box = { x: clamp(x, left, right), y: clamp(y, t + 3, b - h - 3), w, h };
      const dx = cx - clamp(cx, box.x, box.x + w);
      const dy = cy - clamp(cy, box.y, box.y + h);
      const score = dx ** 2 + dy ** 2;
      if (score >= distance || reserved.some(other => overlap(other, box))) return;
      spot = box;
      distance = score;
    };
    for (const offset of [0, -24, 24, -48, 48]) {
      candidate(cx + 13, cy - h / 2 + offset);
      candidate(cx - w - 13, cy - h / 2 + offset);
    }
    candidate(cx - w / 2, cy - h - 13);
    candidate(cx - w / 2, cy + 13);
    if (!spot) {
      for (let y = t + 3; y <= b - h; y += 8) {
        candidate(left, y);
        candidate(right, y);
        for (let x = left + 12; x < right; x += 12) candidate(x, y);
      }
    }
    if (!spot) return null;
    reserved.push(spot);
    placed.push({ ...entry, spot });
  }
  return placed;
}

function paretoLegend() {
  const keys = [["circle", "●", "std (circle)"], ["diamond", "◆", "repl (diamond)"],
    ["frontier", null, "Pareto Frontier"], ["gate", "○", "Below eligibility gate"]];
  return el("div", { class: "pareto-legend", role: "group", "aria-label": "Pareto chart legend" }, keys.map(([kind, symbol, title]) =>
    el("span", null, el("span", { class: `pareto-key pareto-key--${kind}`, "aria-hidden": "true" }, symbol), title)));
}

export function renderParetoChart(container, {
  points, xLabel = "Cost per pass", yLabel = "Clean pass rate", xFormatter = number, highlightContender, onSelectContender,
}) {
  const valid = points.filter(point => finite(point.x) && finite(point.pass_rate));
  if (!valid.length) return noData(container);
  const width = 960;
  let height = 370;
  const xd = domain(valid.map(point => point.x), { min: 0 });
  const { bounds: yd, marks } = zoomAxis(valid.map(point => point.pass_rate), { percent: true });
  const bounds = { l: 66, r: width - 43, t: 40, b: height - 57 };
  const { l, r, t } = bounds;
  const x = scale(xd, l, r);
  let y = scale(yd, bounds.b, t);
  const canvas = document.createElement("canvas").getContext("2d");
  if (canvas) canvas.font = `12px ${getComputedStyle(container).fontFamily}`;
  const measure = label => Math.ceil((canvas?.measureText(label).width ?? label.length * 7) + 28);
  const entries = valid.map(point => {
    const name = contenderLabel(point.contender);
    const label = measure(name) <= 250 ? name : shortLabel(name, 24);
    return { point, name, label, color: contenderColor(point.contender), cx: x(point.x) };
  });
  const place = () => layoutPills(entries.map(entry => ({ ...entry, cy: y(entry.point.pass_rate) })), bounds, measure);
  let placed = place();
  // If all points are tightly clustered, give the labels more room rather than hiding a contender.
  while (!placed) {
    height += 80;
    bounds.b = height - 57;
    y = scale(yd, bounds.b, t);
    placed = place();
  }
  const plot = chart(container, `${yLabel} by ${xLabel}`, width, height, 690, paretoLegend());
  plot.classList.add("pareto-plot");
  const path = valid.filter(point => point.on_frontier && point.efficiency_eligible).sort((a, b) => a.x - b.x || a.pass_rate - b.pass_rate)
    .filter((point, i, points) => !i || point.x !== points[i - 1].x || point.pass_rate !== points[i - 1].pass_rate);
  if (path.length > 1) {
    const first = path[0], last = path.at(-1);
    const vertices = path.map(point => `${x(point.x)},${y(point.pass_rate)}`).join(" ");
    plot.append(svg("polygon", { points: `${l},${t} ${l},${y(first.pass_rate)} ${vertices} ${x(last.x)},${t}`, class: "pareto-shade" }));
  }
  const xMarks = ticks(xd, 6);
  plotGrid(plot, bounds, x, xMarks, y, marks, tickFormatter(xMarks, xFormatter), percentTickFormatter(marks), xLabel, yLabel);
  if (path.length > 1) plot.append(svg("polyline", {
    points: path.map(point => `${x(point.x)},${y(point.pass_rate)}`).join(" "), class: "pareto-frontier",
  }));
  const champion = path.length === 1 ? path[0] : null;
  if (champion && valid.every(point => point === champion || champion.x <= point.x && champion.pass_rate >= point.pass_rate &&
      (champion.x < point.x || champion.pass_rate > point.pass_rate))) {
    const cx = x(champion.x), cy = y(champion.pass_rate);
    plot.append(svg("path", { d: `M${l},${cy}H${cx}V${bounds.b}`, class: "pareto-guide" }),
      svg("circle", { cx, cy, r: 12, class: "pareto-halo" }));
  }
  for (const { cx, cy, color, spot } of placed) {
    plot.append(line(cx, cy, clamp(cx, spot.x, spot.x + spot.w), clamp(cy, spot.y, spot.y + spot.h),
      { stroke: color, "stroke-opacity": .55, "stroke-dasharray": "2 3", "pointer-events": "none" }));
  }
  for (const { point, cx, cy, name, label, color, spot } of placed.sort((a, b) =>
    Number(a.point.contender === highlightContender) - Number(b.point.contender === highlightContender))) {
    const { contender, execution_mode: mode, efficiency_eligible: eligible, on_frontier: frontier } = point;
    const highlighted = contender === highlightContender;
    const group = svg("g", { opacity: highlightContender && !highlighted ? .58 : 1 });
    if (highlighted) group.append(svg("circle", { cx, cy, r: 12, fill: color, "fill-opacity": .15 }));
    pill(group, spot.x, spot.y, spot.w, label, color);
    group.append(svg("circle", { cx, cy, r: 11, fill: "transparent" }),
      marker(cx, cy, mode, color, 5.8, eligible ? color : "var(--surface)", "chart-focus"));
    target(group, name, [["Mode", mode ?? "—"], [yLabel, fmtPct(point.pass_rate)], [xLabel, xFormatter(point.x)]], {
      activate: onSelectContender && (() => onSelectContender(contender)),
      status: frontier ? badge("On frontier", "pass") : badge(eligible ? "Off frontier" : "Not eligible", "neutral"),
      onEnter: () => group.setAttribute("opacity", 1),
      onLeave: () => group.setAttribute("opacity", highlightContender && !highlighted ? .58 : 1),
    });
    plot.append(group);
  }
}

function legendButtons(entries, { onToggle, onSpotlight } = {}) {
  const legend = el("div", { class: "chart-legend", role: "group", "aria-label": "Chart legend" });
  for (const entry of entries) {
    const swatch = el("span", { class: `chart-legend-swatch${entry.mode === "repl" ? " is-diamond" : ""}`,
      style: { background: entry.color }, "aria-hidden": "true" });
    const button = el("button", { type: "button", class: "chart-legend-item", "aria-pressed": "true",
      onclick: () => button.setAttribute("aria-pressed", String(onToggle(entry.id))),
      onpointerenter: () => onSpotlight?.(entry.id), onpointerleave: () => onSpotlight?.(null),
      onfocus: () => onSpotlight?.(entry.id), onblur: () => onSpotlight?.(null),
    }, swatch, entry.label);
    legend.append(button);
  }
  return legend;
}

const shortLabel = (label, limit) => label.length <= limit ? label : `${label.slice(0, limit - 1).trimEnd()}…`;

function positions(runs, l, r) {
  return scale([0, runs.length - 1], l, r);
}

const runDate = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });

function labeledRuns(plot, runs, x, y, showQualifier = false) {
  runs.forEach((run, i) => {
    const full = run.label || run.slug;
    const primary = full.split(/\s+[·(—]\s*/)[0].replace(/[_-]+/g, " ");
    const words = primary.split(/\s+/);
    while (words.length > 1 && words.join(" ").length > 20) words.pop();
    const label = words.join(" ");
    const qualifier = showQualifier ? full.match(/\s+(\([^()]+\))\s*$/)?.[1] : null;
    const date = new Date(run.timestamp ?? NaN);
    const version = run.version && !label.toLowerCase().split(" ").includes(run.version.toLowerCase()) ? run.version : null;
    const secondary = [version, finite(date.getTime()) ? runDate.format(date) : null].filter(Boolean).join(" · ");
    const heading = text(x(i), y, label.length <= 20 ? label : `Run ${i + 1}`, "chart-run-label", "middle");
    heading.append(svg("title", {}, full));
    plot.append(heading);
    if (qualifier) plot.append(text(x(i), y + 16, shortLabel(qualifier, 23), "chart-run-date", "middle"));
    if (secondary) plot.append(text(x(i), y + (qualifier ? 32 : 16), secondary, "chart-run-date", "middle"));
  });
}

function seriesPath(values, x, y, curved = false) {
  let path = "";
  values.forEach((value, i) => {
    if (!finite(value)) return;
    const next = `${x(i)},${y(value)}`;
    if (!finite(values[i - 1])) path += `M${next}`;
    else if (curved) {
      const mid = (x(i) + x(i - 1)) / 2;
      path += `C${mid},${y(values[i - 1])} ${mid},${y(value)} ${next}`;
    } else path += `L${next}`;
  });
  return path;
}

export function renderTrendChart(container, { runs, series, yLabel = "Value", yFormatter = number, percent = false, onPointClick }) {
  const values = series.flatMap(entry => entry.values.filter(finite));
  if (!runs.length || !values.length) return noData(container);
  const width = Math.max(840, 145 * runs.length + 70);
  const height = 352;
  const bounds = { l: 92, r: width - 92, t: 39, b: height - 82 };
  const { l, r, t, b } = bounds;
  const { bounds: yd, marks } = zoomAxis(values, { percent, fiveTicks: true });
  const y = scale(yd, b, t);
  const x = positions(runs, l, r);
  const groups = new Map();
  const hidden = new Set();
  let spotlight = null;
  const legend = legendButtons(series, {
    onToggle(id) {
      if (hidden.has(id)) hidden.delete(id);
      else hidden.add(id);
      clearCrosshair();
      syncSeries();
      return !hidden.has(id);
    },
    onSpotlight(id) { spotlight = id; syncSeries(); },
  });
  const plot = chart(container, `${yLabel} over benchmark runs`, width, height, width, legend);
  plotGrid(plot, bounds, x, [], y, marks, number,
    percent ? percentTickFormatter(marks) : tickFormatter(marks, yFormatter), null, yLabel);
  labeledRuns(plot, runs, x, b + 20, true);
  const crosshair = line(0, t, 0, b, { stroke: "var(--text-muted)", "stroke-dasharray": "4 4", visibility: "hidden", "pointer-events": "none" });
  plot.append(crosshair);
  function clearCrosshair() {
    crosshair.setAttribute("visibility", "hidden");
    hideTooltip(plot);
  }
  function syncSeries() {
    for (const [id, group] of groups) {
      group.style.display = hidden.has(id) ? "none" : "";
      group.style.opacity = spotlight && !hidden.has(spotlight) && id !== spotlight ? ".2" : "1";
    }
  }
  for (const entry of series) {
    const group = svg("g");
    const color = entry.color ?? contenderColor(entry.id);
    const samples = entry.values.slice(0, runs.length);
    group.append(svg("path", { d: seriesPath(samples, x, y), fill: "none", stroke: color,
      "stroke-width": 2, "stroke-dasharray": entry.mode === "repl" ? "5 3" : null, "stroke-linecap": "round" }));
    samples.forEach((value, i) => {
      if (!finite(value)) return;
      const dot = marker(x(i), y(value), entry.mode, color, 4.5, color, "chart-focus");
      dot.classList.add("chart-target");
      dot.setAttribute("tabindex", "0");
      dot.setAttribute("role", onPointClick ? "button" : "img");
      dot.setAttribute("aria-label", `${entry.label}, ${runs[i].label}: ${yFormatter(value)}`);
      dot.addEventListener("focus", () => showRun(i, undefined, dot));
      dot.addEventListener("blur", clearCrosshair);
      if (onPointClick) {
        const activate = () => { clearCrosshair(); onPointClick(runs[i].slug, entry.id); };
        dot.addEventListener("click", activate);
        dot.addEventListener("keydown", event => {
          if (event.key === " " || event.key === "Enter") { event.preventDefault(); activate(); }
        });
      }
      dot.addEventListener("keydown", event => { if (event.key === "Escape") clearCrosshair(); });
      group.append(dot);
    });
    plot.append(group);
    groups.set(entry.id, group);
  }
  function showRun(index, event, anchor) {
    if (hidden.size === series.length) return clearCrosshair();
    const run = runs[index];
    const rows = series.filter(entry => !hidden.has(entry.id)).map(entry => [entry.label,
      finite(entry.values[index]) ? yFormatter(entry.values[index]) : "—"]);
    crosshair.setAttribute("x1", x(index));
    crosshair.setAttribute("x2", x(index));
    crosshair.setAttribute("visibility", "visible");
    if (anchor) {
      const rect = anchor.getBoundingClientRect();
      event = { clientX: (rect.left + rect.right) / 2, clientY: rect.top };
    }
    showTooltip(plot, event, run.label || run.slug, rows);
  }
  plot.addEventListener("pointermove", event => {
    const rect = plot.getBoundingClientRect();
    const px = (event.clientX - rect.left) * width / rect.width;
    const py = (event.clientY - rect.top) * height / rect.height;
    if (px < l - 10 || px > r + 10 || py < t || py > b + 10) return clearCrosshair();
    const index = runs.length === 1 ? 0 : clamp(Math.round((px - l) * (runs.length - 1) / (r - l)), 0, runs.length - 1);
    showRun(index, event);
  });
  plot.addEventListener("pointerleave", clearCrosshair);
}

export function renderRankBumpChart(container, { runs, series }) {
  const ranks = series.flatMap(entry => entry.ranks.filter(finite));
  if (!runs.length || !ranks.length) return noData(container);
  const maxRank = Math.max(...ranks);
  const width = Math.max(960, 485 + 140 * runs.length);
  const height = Math.max(260, Math.max(maxRank, series.length) * 31 + 62);
  const l = 230;
  const r = width - 285;
  const t = 66;
  const b = height - 33;
  const x = positions(runs, l, r);
  const y = scale([1, maxRank], t, b);
  const plot = chart(container, "Rank by benchmark run", width, height, width);
  labeledRuns(plot, runs, x, 19);
  for (let rank = 1; rank <= maxRank; rank++) {
    plot.append(line(x(0), y(rank), x(runs.length - 1), y(rank), { class: "chart-grid" }));
  }
  const groups = new Map();
  const orderedEndpoints = index => series.filter(entry => finite(entry.ranks[index]))
    .sort((a, b) => a.ranks[index] - b.ranks[index]);
  const placeEndpoints = index => {
    const entries = orderedEndpoints(index);
    const positions = entries.map(entry => y(entry.ranks[index]));
    const spacing = 23;
    for (let i = 1; i < positions.length; i++) positions[i] = Math.max(positions[i], positions[i - 1] + spacing);
    if (positions.at(-1) > b) {
      positions[positions.length - 1] = b;
      for (let i = positions.length - 2; i >= 0; i--) positions[i] = Math.min(positions[i], positions[i + 1] - spacing);
    }
    return new Map(entries.map((entry, i) => [entry.id, positions[i]]));
  };
  const first = placeEndpoints(0);
  const lastIndex = runs.length - 1;
  const last = placeEndpoints(lastIndex);
  function spotlight(id) {
    for (const [key, group] of groups) group.style.opacity = id && id !== key ? ".23" : "1";
  }
  for (const entry of series) {
    const group = svg("g");
    const color = entry.color ?? contenderColor(entry.id);
    const label = shortLabel(entry.label, 27);
    const samples = entry.ranks.slice(0, runs.length);
    const from = samples[0];
    const to = samples[lastIndex];
    const delta = finite(from) && finite(to) ? from - to : null;
    const movement = delta > 0 ? `▲+${delta}` : delta < 0 ? `▼${delta}` : delta === 0 ? "0" : "—";
    const path = seriesPath(samples, x, y, true);
    group.append(svg("path", { d: path, fill: "none", stroke: "transparent", "stroke-width": 14 }),
      svg("path", { d: path, fill: "none", stroke: color, "stroke-width": 2.6, class: "chart-focus",
        "pointer-events": "none", "stroke-linecap": "round", "stroke-dasharray": entry.mode === "repl" ? "6 4" : null }));
    samples.forEach((rank, i) => {
      if (finite(rank)) group.append(marker(x(i), y(rank), entry.mode, color, 4.3));
    });
    function endpoint(index, at, label, left, side) {
      const cy = y(samples[index]);
      const w = side === "start" ? 196 : 204;
      group.append(line(x(index), cy, side === "start" ? left + w : left, at, { stroke: color, "stroke-opacity": .55 }));
      const pillGroup = svg("g");
      pill(pillGroup, left, at - 10, w, label, color);
      pillGroup.prepend(svg("rect", { x: left, y: at - 10, width: w, height: 20, rx: 10, fill: "transparent" }));
      group.append(pillGroup);
      if (side === "end" && runs.length > 1) {
        const center = left + w + 25;
        const state = delta > 0 ? "up" : delta < 0 ? "down" : "flat";
        const chip = svg("g", { class: `rank-movement rank-movement--${state}` });
        chip.append(svg("rect", { x: center - 20, y: at - 9, width: 40, height: 18, rx: 9 }),
          text(center, at + .5, movement, "rank-movement-label", "middle"));
        group.append(chip);
      }
    }
    if (first.has(entry.id) && runs.length > 1) endpoint(0, first.get(entry.id), `${label} · #${from}`, l - 216, "start");
    if (last.has(entry.id)) endpoint(lastIndex, last.get(entry.id), `${label} · #${to}`,
      x(lastIndex) + 14, "end");
    target(group, entry.label, runs.map((run, i) => [run.label || run.slug, finite(samples[i]) ? `#${samples[i]}` : "—"]),
      { onEnter: () => spotlight(entry.id), onLeave: () => spotlight(null) });
    groups.set(entry.id, group);
    plot.append(group);
  }
}

export function renderDeltaBarChart(container, { items, unitLabel = "Change", formatter = number, higherIsBetter = true }) {
  if (!items.some(item => finite(item.delta))) return noData(container);
  const width = 770;
  const height = 62 + items.length * 32;
  const l = 273;
  const r = width - 83;
  const t = 39;
  const b = height - 20;
  const max = Math.max(...items.filter(item => finite(item.delta)).map(item => Math.abs(item.delta))) || 1;
  const x = scale([-max * 1.1, max * 1.1], l, r);
  const zero = x(0);
  const plot = chart(container, unitLabel, width, height, 550);
  plot.append(text(l, 16, unitLabel, "chart-axis-title"));
  for (const tick of [-max, 0, max]) {
    plot.append(line(x(tick), t, x(tick), b, { class: tick === 0 ? "chart-axis" : "chart-grid" }));
  }
  items.forEach(({ id, label, delta, from, to, color }, i) => {
    const cy = t + i * 32 + 13;
    const end = finite(delta) ? x(delta) : zero;
    const difference = finite(delta) ? formatter(delta) : "—";
    const passed = higherIsBetter ? delta > 0 : delta < 0;
    const sentiment = !finite(delta) || delta === 0 ? "var(--text-muted)" : passed ? "var(--pass)" : "var(--fail)";
    const group = svg("g");
    const labelText = label || contenderLabel(id);
    group.append(svg("rect", { x: 4, y: cy - 13, width: width - 8, height: 26, fill: "transparent", rx: 3, class: "chart-focus" }),
      svg("circle", { cx: 9, cy, r: 3.5, fill: color ?? contenderColor(id) }),
      text(19, cy, shortLabel(labelText, 28)));
    if (finite(delta)) group.append(svg("rect", { x: Math.min(zero, end), y: cy - 7, width: Math.max(1.5, Math.abs(end - zero)),
      height: 14, rx: 2, fill: sentiment }));
    group.append(text(end + (delta < 0 ? -7 : 7), cy, difference, "chart-tick", delta < 0 ? "end" : "start"));
    plot.append(target(group, labelText, [["From", number(from)], ["To", number(to)], ["Change", difference]]));
  });
}

export function renderStackedBarChart(container, { rows, segments, unitFormatter = number }) {
  if (!rows.length || !segments.length || !rows.some(row => segments.some(segment => finite(row.values[segment.key])))) return noData(container);
  const width = 780;
  const height = 24 + rows.length * 36;
  const l = 200;
  const r = width - 100;
  const hidden = new Set();
  const legend = legendButtons(segments.map(segment => ({ ...segment, id: segment.key })), {
    onToggle(id) {
      if (hidden.has(id)) hidden.delete(id);
      else hidden.add(id);
      drawRows();
      return !hidden.has(id);
    },
  });
  const plot = chart(container, "Metric breakdown by contender", width, height, 550, legend);
  function drawRows() {
    hideTooltip();
    plot.replaceChildren();
    const sum = (row, series) => series.reduce((total, { key }) => total + (finite(row.values[key]) ? Math.max(0, row.values[key]) : 0), 0);
    const max = Math.max(...rows.map(row => sum(row, segments))) || 1;
    const x = scale([0, max], l, r);
    rows.forEach((row, i) => {
      const label = row.label || contenderLabel(row.id);
      const active = segments.filter(segment => !hidden.has(segment.key));
      const cy = 24 + i * 36;
      const full = finite(row.total) ? row.total : sum(row, segments);
      const measured = segments.some(({ key }) => finite(row.values[key]));
      plot.append(text(6, cy, shortLabel(label, 28)),
        svg("rect", { x: l, y: cy - 8, width: r - l, height: 16, rx: 2, fill: "var(--bg-subtle)" }),
        text(width - 6, cy, finite(row.total) || measured ? unitFormatter(full) : "—", "chart-tick", "end"));
      let start = 0;
      for (const segment of active) {
        const value = row.values[segment.key];
        if (!finite(value) || value <= 0) continue;
        const end = start + value;
        const rect = svg("rect", { x: x(start), y: cy - 8, width: x(end) - x(start), height: 16,
          fill: segment.color, stroke: "var(--surface)", "stroke-width": .5, class: "chart-focus" });
        const detail = [[segment.label, unitFormatter(value)], ["Share of total", full > 0 ? fmtPct(value / full) : "—"]];
        if (row.note) detail.push(["Note", row.note]);
        plot.append(target(rect, label, detail));
        start = end;
      }
    });
  }
  drawRows();
}

export function renderStepBarChart(container, { values, label = "Step value", unit = "", color = "var(--accent)" }) {
  const valid = values.filter(finite);
  if (!valid.length) return noData(container);
  const width = Math.max(460, 96 + values.length * 15);
  const height = 175;
  const bounds = { l: 57, r: width - 16, t: 36, b: height - 30 };
  const { l, r, t, b } = bounds;
  const span = (r - l) / values.length;
  const x = i => l + (i + .5) * span;
  const yd = [0, (Math.max(...valid) || 1) * 1.12];
  const y = scale(yd, b, t);
  const format = value => `${number(value)}${unit ? ` ${unit}` : ""}`;
  const average = valid.reduce((sum, value) => sum + value, 0) / valid.length;
  const plot = chart(container, label, width, height, Math.max(345, 70 + values.length * 13));
  plotGrid(plot, bounds, x, [], y, ticks(yd, 4), number, number, null, label);
  const stride = Math.max(1, Math.ceil(26 / span));
  values.forEach((value, i) => {
    if (i % stride === 0) plot.append(text(x(i), b + 15, i + 1, "chart-tick", "middle"));
    if (!finite(value)) return;
    const barWidth = Math.min(span * .67, 27);
    const bar = svg("rect", { x: x(i) - barWidth / 2, y: Math.min(y(value), b - 1), width: barWidth,
      height: Math.max(1, b - y(value)), rx: 2, fill: color, class: "chart-focus" });
    plot.append(target(bar, `Step ${i + 1}`, [[label, format(value)], ["Average", format(average)]]));
  });
  plot.append(line(l, y(average), r, y(average), { stroke: "var(--text)", "stroke-opacity": .75, "stroke-dasharray": "4 4", "pointer-events": "none" }),
    text(r, 15, `Avg ${format(average)}`, "chart-tick", "end"));
}

export function renderMiniBar(value, max, color = "var(--accent)") {
  const fill = finite(value) && finite(max) && max > 0 ? clamp(value / max, 0, 1) : 0;
  return el("span", { class: "mini-bar", "aria-hidden": "true" }, el("span", { style: { width: `${fill * 100}%`, background: color } }));
}
