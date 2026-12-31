import { button, card, chips, intro, table } from './overview.js';

const roster = [
  ['cra_mcp_std', 'os_core_5', 'Main · default baseline', 'std', 'MCP'],
  ['playwright_mcp_std', 'os_core_5', 'Main', 'std', 'MCP'],
  ['chrome_devtools_mcp_std', 'os_core_5', 'Main', 'std', 'MCP'],
  ['browser_use_mcp_repl', 'os_core_5', 'Main', 'repl', 'MCP'],
  ['agent_browser_std', 'os_core_5', 'Main', 'std', 'CLI'],
  ['ardia_repl', 'local_ext_2', 'Main', 'repl', 'CLI'],
  ['egolite_repl', 'local_ext_2', 'Main', 'repl', 'CLI'],
  ['cra_mcp_repl', 'os_core_5', 'Ablation', 'repl', 'MCP'],
  ['cra_cli_std', 'os_core_5', 'Ablation', 'std', 'CLI'],
  ['cra_cli_repl', 'os_core_5', 'Ablation', 'repl', 'CLI'],
];
const protocol = { MCP: '[MCP Native Image Block]', CLI: '[CLI Image Read +1 Turn]' };

export async function render(root, ctx) {
  const { ui } = ctx;
  const p = (...text) => ui.el('p', {}, ...text);
  const code = text => ui.el('code', {}, text);
  const figure = (label, steps) => ui.el('ol', { class: 'pg-diagram', 'aria-label': label }, ...steps.map(([id, name, copy, variant]) =>
    ui.el('li', {}, ui.badge(id, variant ?? 'info'), ui.el('h3', {}, name), p(copy))));
  const sections = [
    ['grading', 'Grading', card(ui, '1. Three-Track Fail-Closed Grading', p('A clean pass requires the task to succeed and all applicable integrity and review gates to clear.'),
      figure('Grading and review pipeline', [
        ['Track A', 'Verify local state', 'Deterministic checks inspect local task state. Match counts and expected versus actual values make the decision inspectable.', 'info'],
        ['Track A2', 'Audit the attempt', 'Static rules inspect tool and code activity. Red violations veto the attempt; yellow codes escalate for review rather than automatically failing.', 'warn'],
        ['Track B', 'Review blind', 'A tiered LLM judge reviews anonymized evidence when triggered and can escalate ambiguous cases. Calibration status is reported with the run.', 'info'],
      ]), p('A raw verifier pass is not a clean pass if the attempt times out, is vetoed, or applicable review fails closed. Broken tasks and infrastructure errors affect the valid denominator; they are not ordinary model failures. A circuit breaker warning identifies a run with unresolved P0 issues.'))],
    ['contenders', 'Contenders', card(ui, '2. Canonical Contender Taxonomy', p(code('std'), ' uses single-step actions; ', code('repl'), ' uses a persistent script or REPL interface. The Main 7 combines the five ', code('os_core_5'), ' seats with two ', code('local_ext_2'), ' seats. The three Cra ablation seats join the Cra baseline on a separate board.'),
      table(ui, ['Contender ID', 'Tier', 'Seat', 'Mode', 'Image channel in native parity'], roster.map(([id, tier, seat, mode, transport]) => [code(id), code(tier), seat, ui.badge(mode, mode), ui.badge(protocol[transport], 'info')]), 'Canonical roster'),
      p('Upstream browser-use exposes a persistent Python REPL in its current native interfaces. ', code('browser_use_mcp_repl'), ' is benchmarked as shipped; there is no fabricated single-step shim. Image badges distinguish native MCP image blocks from CLI workflows that need an extra read turn.'))],
    ['metrics', 'Metrics', card(ui, '3. Fair Efficiency Metrics', figure('From valid attempts to efficiency metrics', [
      ['Denominator', 'Clean passes on valid tasks', 'Valid task sets are shared. Repeated trials are averaged per task; a single successful repeat does not stand for the whole task.'],
      ['Time', 'Cold end-to-end wall time', 'Includes browser startup and execution. A failure contributes at least that task’s timeout, so fast failures cannot improve time per pass.'],
      ['Tokens', 'Frozen failure cap', 'A failed trial contributes at least its fixed task token_budget. That floor does not move with other contenders’ usage.'],
    ]), ui.el('ul', {},
      ui.el('li', {}, code('usage_missing'), ' prevents incomplete telemetry from showing up as free or zero-token efficiency. Cost per pass uses actual billed usage, not the failure token penalty.'),
      ui.el('li', {}, 'The dynamic efficiency gate combines a rate threshold tied to the leading pass rate with a minimum clean-pass count. Ineligible rows remain visible; they do not define the frontier.'),
      ui.el('li', {}, 'Paired efficiency uses tasks both contenders passed and reports a bootstrap 95% confidence interval for time and token ratios. Small matched samples are flagged.'),
      ui.el('li', {}, 'Common-task comparisons align task sets. The match label distinguishes task-ID matching from verified content hashes. Full-suite comparisons describe what each run covered and can reflect suite changes.')))],
    ['sandbox', 'Sandbox', card(ui, '4. Pure-Local Sandbox Architecture', p('Phase 1 tasks and target apps run locally with no external web dependencies. Model inference is separate: the agent contacts a loopback proxy, and only the host proxy can forward to the configured model endpoint.'),
      figure('Runtime isolation boundaries', [
        ['Agent', 'Ephemeral identity', 'A clean process starts with a per-run session token, not a provider key or the user’s browser profile.'],
        ['Browser', 'Isolated local targets', 'macOS Seatbelt restricts access to private files, sibling runs, and evaluation control ports. Chromium-based seats use pinned static Chromium where configured.'],
        ['Host', 'Proxy and verifier', 'The loopback proxy holds upstream credentials. The host retrieves final task state over an isolated control port.'],
      ]), p(code('TZ=UTC'), ' is applied through the child-process environment. The reported rate counts only processes where it was actually applied. Hosts without OS sandbox support disclose unsandboxed mode when explicitly enabled.'))],
    ['publication', 'Suite & Publication', card(ui, '5. Phase 1 Evolution & Publication', figure('Phase 1 suite evolution', [
      ['v1 · 88 tasks', 'Core baseline', 'General Web and DevTools Debug evaluate distinct capabilities on local target apps.'],
      ['+30 tasks', 'Apex-30', 'Apex extends the suite with harder interactions designed to separate contenders that solve the easier tasks.'],
      ['v2 · 118 tasks', 'Expanded core', 'Core results keep development and fixed public-seeded tasks separate and exclude experimental live-web tasks by default.'],
    ]), chips(ui, ['Vision / Spatial / Layout', 'High DOM Density', 'Widget Hell', 'Multitab / Long Horizon'], 'info'),
    p('The public-seeded split is fixed and published, not a cryptographically hidden test set. Site data is sanitized before writing, including the JSON shown in trial details. Public builds enforce publication gates; preview builds can show blocked or uncalibrated runs for diagnosis. The SSOT SHA-256 identifies the run input behind the reported results.'))],
  ];
  root.append(intro(ui, 'Benchmark Methodology', 'How Cra-Bench keeps task outcomes auditable, comparisons fair, and benchmark artifacts safe to publish.'));
  const nav = ui.el('nav', { class: 'pg-toolbar pg-controls', 'aria-label': 'Jump to a methodology section' });
  const body = ui.el('div', { class: 'pg-method pg-flow' });
  for (const [id, label, section] of sections) {
    section.id = `method-${id}`;
    section.setAttribute('tabindex', '-1');
    nav.append(button(ui, label, () => { section.focus({ preventScroll: true }); section.scrollIntoView({ block: 'start' }); }));
    body.append(section);
  }
  root.append(nav, body);
}
