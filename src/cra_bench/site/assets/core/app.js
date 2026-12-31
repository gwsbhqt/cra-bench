import { loadManifest, loadBundle, loadTaskShard } from "./data.js";
import * as ui from "./ui.js";
import * as charts from "./charts.js";

const { el, badge, fmtDate, fmtInt, emptyState, skeletonBlock, showToast } = ui;
const data = { loadManifest, loadBundle, loadTaskShard };
const pages = {
  overview: ["Overview", () => import("../pages/overview.js")],
  history: ["History", () => import("../pages/history.js")],
  compare: ["Compare", () => import("../pages/compare.js")],
  efficiency: ["Efficiency", () => import("../pages/efficiency.js")],
  matrix: ["Task Matrix", () => import("../pages/matrix.js")],
  methodology: ["Methodology", () => import("../pages/methodology.js")],
};
const topbar = document.querySelector("#topbar");
const root = document.querySelector("#app-root");
const preview = document.querySelector("#preview-banner");
const footer = document.querySelector("#site-footer");
const systemTheme = matchMedia("(prefers-color-scheme: dark)");
const themeKey = "cra-bench-theme";
let themeChoice;
let manifest;
let renderId = 0;
let drawerPromise;
let drawerRequest = 0;
let drawer;

try {
  themeChoice = localStorage.getItem(themeKey);
} catch {
  themeChoice = null;
}
if (themeChoice !== "light" && themeChoice !== "dark") themeChoice = null;

const themeToggle = el("button", { type: "button", class: "btn btn-ghost theme-toggle", onclick: () => {
  themeChoice = currentTheme() === "dark" ? "light" : "dark";
  try {
    localStorage.setItem(themeKey, themeChoice);
  } catch {
    // Keep the choice for this session when storage is unavailable.
  }
  syncTheme();
} });

function currentTheme() {
  return themeChoice ?? (systemTheme.matches ? "dark" : "light");
}

function syncTheme() {
  const theme = currentTheme();
  const next = theme === "dark" ? "Light" : "Dark";
  document.documentElement.dataset.theme = theme;
  themeToggle.textContent = next;
  themeToggle.setAttribute("aria-label", `Switch to ${next.toLowerCase()} theme`);
}

function readRoute() {
  const hash = location.hash.slice(1);
  const divider = hash.indexOf("?");
  const route = (divider < 0 ? hash : hash.slice(0, divider)).replace(/^\//, "");
  return {
    route: Object.hasOwn(pages, route) ? route : "overview",
    params: new URLSearchParams(divider < 0 ? "" : hash.slice(divider + 1)),
  };
}

function routeHash(route, params) {
  const query = params.toString();
  return `#/${route}${query ? `?${query}` : ""}`;
}

function activeRun(params) {
  const runs = manifest?.runs ?? [];
  return runs.find(run => run.slug === params.get("run"))
    ?? runs.find(run => run.slug === manifest?.default_run) ?? runs[0] ?? null;
}

function navigate(route, params = {}) {
  const target = route.replace(/^#?\//, "");
  const query = new URLSearchParams(params);
  const run = query.get("run") ?? activeRun(readRoute().params)?.slug;
  if (run) query.set("run", run);
  location.hash = routeHash(target, query);
}

function setActiveRun(slug) {
  if (!manifest.runs.some(run => run.slug === slug)) return;
  const { route, params } = readRoute();
  params.set("run", slug);
  navigate(route, params);
}

function syncShell(route, runMeta) {
  const title = manifest?.site_title || "Cra-Bench";
  const params = runMeta ? new URLSearchParams({ run: runMeta.slug }) : new URLSearchParams();
  const brand = el("a", { class: "brand", href: routeHash("overview", params) },
    el("span", { class: "brand-mark", "aria-hidden": "true" }, "CB"), el("span", null, title));
  const nav = el("nav", { class: "nav-tabs", "aria-label": "Benchmark pages" },
    Object.entries(pages).map(([key, [label]]) => el("a", {
      class: `nav-tab${route === key ? " is-active" : ""}`,
      href: routeHash(key, params), "aria-current": route === key ? "page" : null,
    }, label)));
  const actions = el("div", { class: "shell-actions" });
  if (runMeta) {
    const select = el("select", { class: "select", "aria-label": "Benchmark run",
      onchange: event => setActiveRun(event.currentTarget.value) }, manifest.runs.map(run => {
      const date = fmtDate(run.timestamp);
      const count = run.counts?.tasks;
      const details = [run.label, run.version, Number.isFinite(count) ? `${fmtInt(count)} tasks` : null,
        date === "—" ? null : date].filter(Boolean).join(" · ");
      return el("option", { value: run.slug }, details);
    }));
    select.value = runMeta.slug;
    actions.append(el("div", { class: "run-picker" },
      el("span", { class: "run-picker-label", "aria-hidden": "true" }, "Run"), select,
      runMeta.version ? badge(runMeta.version, "info") : null));
  }
  actions.append(themeToggle);
  topbar.replaceChildren(el("div", { class: "topbar-inner" }, brand, nav, actions));
  document.title = `${pages[route][0]} · ${title}`;

  preview.hidden = manifest?.mode !== "preview";
  if (!preview.hidden) preview.replaceChildren(el("div", { class: "preview-banner-inner" },
    badge("Preview", "preview"), el("span", null, "These results are preliminary and are not an official release.")));
  const generatedAt = fmtDate(manifest?.generated_at);
  footer.replaceChildren(el("div", { class: "site-footer-inner" },
    el("span", { class: "footer-brand" }, title), el("span", null, "Browser agent benchmark results"),
    generatedAt === "—" ? null : el("time", { datetime: manifest.generated_at }, `Built ${generatedAt}`)));
}

function loadingState() {
  return el("div", { class: "shell-loading", role: "status" },
    el("span", { class: "sr-only" }, "Loading benchmark results…"),
    skeletonBlock(94), el("div", { class: "kpi-grid" }, [1, 2, 3].map(() => skeletonBlock(112))),
    skeletonBlock(280));
}

function renderError(error, retry) {
  const button = el("button", { class: "btn btn-primary", type: "button", onclick: retry }, "Try again");
  root.replaceChildren(emptyState("Could not load benchmark results", error.message || String(error), button));
}

async function openTrialDrawer(options) {
  const request = ++drawerRequest;
  try {
    drawerPromise ??= import("../pages/drawer.js")
      .then(module => module.createDrawerController({ data, ui, charts }))
      .catch(error => { drawerPromise = null; throw error; });
    drawer = await drawerPromise;
    if (request === drawerRequest) return await drawer.open(options);
  } catch (error) {
    if (request === drawerRequest) showToast(`Could not open trial details: ${error.message}`, "fail");
  }
}

async function renderRoute() {
  const id = ++renderId;
  ++drawerRequest;
  if (drawer?.isOpen()) drawer.close();
  const { route, params } = readRoute();
  const runMeta = activeRun(params);
  const runSlug = runMeta?.slug ?? null;
  if (runSlug) params.set("run", runSlug);
  else params.delete("run");
  const canonical = routeHash(route, params);
  if (location.hash !== canonical) history.replaceState(history.state, "", canonical);
  syncShell(route, runMeta);
  root.dataset.page = route;
  root.setAttribute("aria-busy", "true");
  root.replaceChildren(loadingState());
  try {
    const [page, bundle] = await Promise.all([pages[route][1](), runSlug ? loadBundle(runSlug) : null]);
    if (id !== renderId) return;
    // An older page may finish a fetch after navigation; its mount is no longer visible.
    const outlet = el("div", { class: "page-outlet" });
    root.append(outlet);
    outlet.hidden = true;
    await page.render(outlet, {
      manifest, runSlug, runMeta, bundle, params, data, ui, charts,
      navigate, setActiveRun, openTrialDrawer,
    });
    if (id === renderId) {
      outlet.hidden = false;
      root.firstElementChild.remove();
    }
  } catch (error) {
    if (id === renderId) renderError(error, renderRoute);
  } finally {
    if (id === renderId) root.removeAttribute("aria-busy");
  }
}

async function start() {
  syncShell(readRoute().route, null);
  root.setAttribute("aria-busy", "true");
  root.replaceChildren(loadingState());
  try {
    manifest = await loadManifest();
  } catch (error) {
    root.removeAttribute("aria-busy");
    renderError(error, start);
    return;
  }
  await renderRoute();
}

syncTheme();
systemTheme.addEventListener("change", syncTheme);
window.addEventListener("hashchange", () => { if (manifest) void renderRoute(); });
document.querySelector(".skip-link").addEventListener("click", event => {
  event.preventDefault();
  root.focus();
});
document.addEventListener("keydown", event => {
  if (event.key !== "/" || event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey
      || drawer?.isOpen() || event.target.closest?.("input, textarea, select, [contenteditable]:not([contenteditable='false'])")) return;
  const input = root.querySelector("input[type='search']:not(:disabled), input[role='searchbox']:not(:disabled), input[data-search]:not(:disabled)");
  if (input?.getClientRects().length) {
    event.preventDefault();
    input.focus();
  }
});
void start();
