const roster = {
  cra_mcp_std: ["Cra MCP (std)", "#3267dc"],
  playwright_mcp_std: ["Playwright MCP (std)", "#188363"],
  chrome_devtools_mcp_std: ["Chrome DevTools MCP (std)", "#aa6614"],
  browser_use_mcp_repl: ["browser-use MCP (repl)", "#8953b8"],
  agent_browser_std: ["agent-browser CLI (std)", "#c44556"],
  ardia_repl: ["Ardia CLI (repl)", "#007f9e"],
  egolite_repl: ["EgoLite CLI (repl)", "#767719"],
  cra_mcp_repl: ["Cra MCP (repl)", "#b14789"],
  cra_cli_std: ["Cra CLI (std)", "#b4532b"],
  cra_cli_repl: ["Cra CLI (repl)", "#5b72a4"],
};

const suites = {
  l1a_ardia_anchor: "Ardia Anchor",
  l1a_cra_ui_hell: "Cra UI Hell",
  l1a_xinglan_workspace: "Xinglan",
  l1a_vault_flow: "Vault Flow",
  l1a_devlab_debug: "DevLab Debug",
  l1a_boss: "Boss Tasks",
  l1a_apex: "Apex-30",
  l2c_hybrid_dev: "Hybrid Dev",
  l1b_webarena: "WebArena",
  l1c_real_v2: "Real Web v2",
  l2a_live_web: "Live Web",
  l2b_live_cn: "Live Web (CN)",
  vision_spatial: "Vision / Spatial / Layout",
  high_dom_density: "High DOM Density",
  widget_hell: "Widget Hell",
  multitab_long_horizon: "Multi-tab / Long Horizon",
  track1_general_web: "General Web",
  track2_devtools_debug: "DevTools Debug",
  combined_core: "Combined Core",
  general_web: "General Web",
  devtools_debug: "DevTools Debug",
  ablation: "Ablation",
  dev: "Development",
  public_seeded: "Public Seeded",
};

export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs ?? {})) {
    if (value == null || value === false) continue;
    if (key === "class" || key === "className") node.className = value;
    else if (key === "text" || key === "textContent") node.textContent = value;
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key === "style" && typeof value === "object") {
      for (const [property, setting] of Object.entries(value)) {
        if (property.includes("-")) node.style.setProperty(property, setting);
        else node.style[property] = setting;
      }
    } else if (key.toLowerCase().startsWith("on")) {
      if (typeof value === "function") node.addEventListener(key.slice(2).toLowerCase(), value);
    } else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child == null || typeof child === "boolean") continue;
    node.append(child instanceof Node ? child : String(child));
  }
  return node;
}

export function clear(node) {
  node.replaceChildren();
}

const missing = "—";
const integer = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
function fixed(value, digits, defaultDigits, suffix = "", prefix = "") {
  if (!Number.isFinite(value)) return missing;
  const precision = Number.isInteger(digits) && digits >= 0 && digits <= 100 ? digits : defaultDigits;
  return `${prefix}${value.toFixed(precision)}${suffix}`;
}

export const fmtPct = (v, digits) => Number.isFinite(v) ? fixed(v * 100, digits, 1, "%") : missing;
export function fmtDeltaPp(v) {
  if (!Number.isFinite(v)) return missing;
  const magnitude = Math.abs(v).toFixed(1);
  const sign = magnitude === "0.0" ? "" : v > 0 ? "+" : "-";
  return `${sign}${magnitude} pp`;
}
export const fmtSeconds = (v, digits) => fixed(v, digits, 1, "s");
export const fmtUsd = (v, digits) => fixed(v, digits, 4, "", "$");
export const fmtInt = v => Number.isFinite(v) ? integer.format(v) : missing;

export function fmtTokens(v) {
  if (!Number.isFinite(v)) return missing;
  const magnitude = Math.abs(v);
  if (magnitude >= 1e9) return `${(v / 1e9).toFixed(1)}B`;
  if (magnitude >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
  return magnitude >= 1e3 ? `${(v / 1e3).toFixed(1)}k` : fmtInt(v);
}

export function fmtDate(iso) {
  if (!iso) return missing;
  const date = new Date(iso);
  if (!Number.isFinite(date.getTime())) return missing;
  return `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

const humanize = id => id ? String(id).replace(/[_-]+/g, " ").replace(/\b\w/g, c => c.toUpperCase()) : missing;
export const contenderLabel = id => Object.hasOwn(roster, id) ? roster[id][0] : humanize(id);
export const contenderColor = id => Object.hasOwn(roster, id) ? roster[id][1] : "var(--text-secondary)";
export const suiteLabel = id => Object.hasOwn(suites, id) ? suites[id] : humanize(id);

export function badge(text, variant = "neutral") {
  return el("span", { class: `badge badge--${variant}` }, text);
}

export function downloadText(filename, text, mime = "text/plain;charset=utf-8") {
  const url = URL.createObjectURL(new Blob([text], { type: mime }));
  const link = el("a", { href: url, download: filename });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function toCsv(headers, rows) {
  return [headers, ...rows].map(row => row.map(value => {
    const text = String(value ?? "");
    return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
  }).join(",")).join("\r\n");
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export function showToast(message, variant = "info") {
  const region = document.getElementById("toast-region");
  if (!region) return;
  const toast = el("div", { class: `toast toast--${variant}`, role: "status" }, message);
  region.append(toast);
  setTimeout(() => toast.remove(), 4200);
}

export function emptyState(title, message, actionEl) {
  return el("div", { class: "card empty-state" }, el("h2", null, title), el("p", null, message), actionEl);
}

export function skeletonBlock(heightPx = 96) {
  return el("div", { class: "skeleton", style: { height: `${heightPx}px` }, "aria-hidden": "true" });
}
