export const boards = {
  track1_general_web: 'Track 1: General Web (Main 7)',
  track2_devtools_debug: 'Track 2: DevTools Debug (Main 7)',
  combined_core: 'Combined Core',
  ablation: 'Ablation (Cra 4-Way)',
};
export const track1 = 'track1_general_web';
export const track2 = 'track2_devtools_debug';
export const dash = '—';
export const number = Number.isFinite;
export const ratio = (a, b) => number(a) && number(b) && b > 0 ? a / b : null;
export const change = (a, b, scale = 1) => number(a) && number(b) ? (b - a) * scale : null;
export const entries = Object.entries;
export const asText = value => value == null ? dash : typeof value === 'object' ? JSON.stringify(value) : String(value);

export function control(ui, label, options, initial, onChange) {
  const input = ui.el('select', {}, ...options.map(([value, text]) => ui.el('option', { value }, text)));
  input.value = initial;
  input.addEventListener('change', () => onChange(input.value));
  return ui.el('label', { class: 'pg-field' }, label, input);
}
export function searchBox(ui, label, onInput) {
  const input = ui.el('input', { type: 'search' });
  input.addEventListener('input', () => onInput(input.value.trim().toLowerCase()));
  return ui.el('label', { class: 'pg-field' }, label, input);
}
export function button(ui, label, action, primary = false) {
  const node = ui.el('button', { class: primary ? 'pg-button pg-primary' : 'pg-button', type: 'button' }, label);
  node.addEventListener('click', action);
  return node;
}
export function tabs(ui, label, options, selected, action) {
  const group = ui.el('div', { class: 'pg-tabs', role: 'group', 'aria-label': label });
  for (const [id, text] of options) {
    const tab = button(ui, text, () => {
      for (const item of group.children) item.setAttribute('aria-pressed', String(item === tab));
      action(id);
    });
    tab.setAttribute('aria-pressed', String(id === selected));
    group.append(tab);
  }
  return group;
}
export function card(ui, title, ...children) {
  return ui.el('section', { class: 'pg-card' }, ui.el('h2', {}, title), ...children);
}
export function intro(ui, title, copy) {
  return ui.el('header', { class: 'pg-intro' }, ui.el('h1', {}, title), ui.el('p', {}, copy));
}
export function link(ui, text, page, params = {}) {
  const query = new URLSearchParams(params).toString();
  return ui.el('a', { class: 'pg-button', href: `#/${page}${query ? `?${query}` : ''}` }, text);
}
export function csv(ui, name, headers, rows) {
  const safe = value => typeof value === 'string' && /^[\s]*[=+@-]|^[\t\r\n]/.test(value) ? `'${value}` : value;
  ui.downloadText(`${name}.csv`, ui.toCsv(headers.map(safe), rows.map(row => row.map(safe))), 'text/csv;charset=utf-8');
}
export function table(ui, headers, rows, caption, rowClass = () => '', onSort, active) {
  const head = headers.map((text, index) => {
    const attrs = { scope: 'col' };
    if (onSort && active?.index === index) attrs['aria-sort'] = active.direction === 1 ? 'ascending' : 'descending';
    return ui.el('th', attrs, onSort ? button(ui, text, () => onSort(index)) : text);
  });
  const body = rows.map((values, index) => ui.el('tr', { class: rowClass(index) },
    ...values.map((value, col) => col === 0 ? ui.el('th', { scope: 'row' }, value ?? dash) : ui.el('td', {}, value ?? dash))));
  return ui.el('div', { class: 'pg-table-wrap', role: 'region', 'aria-label': caption, tabindex: '0' },
    ui.el('table', { class: 'pg-table' }, ui.el('thead', {}, ui.el('tr', {}, ...head)), ui.el('tbody', {}, ...body)));
}
export function sortRows(rows, get, direction) {
  return [...rows].sort((a, b) => {
    const x = get(a), y = get(b);
    if (x == null) return y == null ? 0 : 1;
    if (y == null) return -1;
    return direction * (number(x) && number(y) ? x - y : String(x).localeCompare(String(y), 'en', { numeric: true }));
  });
}
export function contender(ui, id, tier) {
  if (!id) return dash;
  const dot = ui.el('span', { class: 'contender-dot', 'aria-hidden': 'true' });
  dot.style.backgroundColor = ui.contenderColor(id);
  const name = ui.el('span', {}, ui.contenderLabel(id));
  return ui.el('span', {}, ui.el('span', { class: 'contender-name' }, dot, name), tier ? ui.el('small', {}, tier) : null);
}
export function chips(ui, values, variant = 'neutral') {
  return ui.el('div', { class: 'pg-chips' }, ...values.map(value => ui.badge(asText(value), variant)));
}
export function chartPareto(ctx, target, board, axis, highlightContender, onSelectContender) {
  const view = ctx.bundle?.pareto?.find(item => item.board === board && item.axis === axis);
  ctx.ui.clear(target);
  const points = (view?.points ?? []).filter(point => number(point.x) && number(point.pass_rate));
  if (!points.length) target.append(ctx.ui.emptyState('No efficiency data', 'There are no observed values for this board and axis.'));
  else ctx.charts.renderParetoChart(target, { points, xLabel: view.x_label, yLabel: 'Clean Pass Rate',
    xFormatter: { time: ctx.ui.fmtSeconds, cost: ctx.ui.fmtUsd, tokens: ctx.ui.fmtTokens }[axis], highlightContender, onSelectContender });
  return points;
}

function circuitAlert(ui, alert) {
  const runs = (alert.affected_runs ?? []).filter(Boolean);
  const count = `${ui.fmtInt(runs.length)} affected ${runs.length === 1 ? 'run' : 'runs'}`;
  const task = alert.task_id ?? alert.contender;
  return ui.el('div', { class: 'pg-circuit-alert' },
    ui.el('code', { class: 'badge pg-alert-code' }, alert.code ?? 'P0_BLOCKER'),
    task ? ui.el('code', { class: 'pg-task-chip' }, task) : null,
    ui.el('span', { class: 'pg-alert-reason' }, alert.reason ?? 'No reason recorded.'),
    runs.length ? ui.el('details', { class: 'pg-alert-runs' }, ui.el('summary', {}, count),
      ui.el('ul', {}, ...runs.map(id => ui.el('li', {}, ui.el('code', {}, id))))) : ui.badge(count));
}

export async function render(root, ctx) {
  const { ui, bundle, runMeta: run, manifest, runSlug } = ctx;
  if (!bundle || !run) {
    root.append(ui.emptyState('No benchmark runs', 'Build the site with a run to see the leaderboard.'));
    return;
  }
  const suite = { v1: 'v1 · 88 Tasks', v2: 'v2 · 118 Tasks' }[run.detected_suite] ?? 'Custom';
  const env = run.environment ?? {};
  let copy;
  if (run.ssot_input_sha256) {
    copy = button(ui, `SSOT SHA-256 · ${run.ssot_input_sha256.slice(0, 12)}…`, async () => {
      const ok = await ui.copyText(run.ssot_input_sha256);
      ui.showToast(ok ? 'SHA-256 copied' : 'Could not copy SHA-256', ok ? 'pass' : 'warn');
    });
    copy.classList.add('pg-hero-copy');
    copy.title = run.ssot_input_sha256;
  }
  root.append(ui.el('header', { class: 'pg-hero' }, ui.el('p', { class: 'pg-kicker' }, 'BENCHMARK RESULTS'),
    ui.el('h1', {}, run.label ?? dash), ui.el('p', { class: 'pg-meta' },
      [run.model_display_name ?? dash, run.timestamp == null ? dash : ui.fmtDate(run.timestamp), `Git ${run.git_sha ?? dash}`, `Profile: ${run.profile ?? dash}`].join(' · ')),
    ui.el('div', { class: 'pg-hero-footer' }, ui.el('div', { class: 'pg-chips' }, ui.badge(suite, 'info'),
      ui.badge(run.flags?.judge_calibrated === true ? 'Calibrated' : 'Uncalibrated', run.flags?.judge_calibrated === true ? 'pass' : 'warn'),
      ...[`Harness: ${env.harness_modes?.join(', ') || dash}`, `Sandbox: ${env.sandbox_modes?.join(', ') || dash}`, `TZ applied: ${ui.fmtPct(env.tz_applied_rate)}`, `Judge: ${env.judge_mode ?? dash}`].map(x => ui.badge(x, 'neutral'))), copy)));
  const circuit = bundle.p0_circuit_breaker;
  if (circuit?.circuit_open) {
    const [firstAlert, ...otherAlerts] = circuit.alerts ?? [];
    root.append(ui.el('aside', { class: 'pg-callout pg-warning pg-circuit', 'aria-label': 'P0 circuit breaker' },
      ui.el('strong', {}, 'P0 circuit breaker open'),
      firstAlert ? circuitAlert(ui, firstAlert) : ui.el('span', {}, `Affected tasks: ${circuit.bad_task_ids?.join(', ') || dash}`),
      otherAlerts.length ? ui.el('details', { class: 'pg-circuit-more' },
        ui.el('summary', {}, `${ui.fmtInt(otherAlerts.length)} more ${otherAlerts.length === 1 ? 'alert' : 'alerts'}`),
        ...otherAlerts.map(alert => circuitAlert(ui, alert))) : null));
  }

  const first = run.headline?.[track1] ?? {}, second = run.headline?.[track2] ?? {};
  const counts = run.counts ?? {};
  const delta = manifest.sequential_deltas?.find(item => item.to_slug === runSlug)?.full_suite?.[track1]?.find(row => row.contender === first.top_contender)?.pass_rate_delta_pp;
  const kpis = [
    ['Track 1 leader', contender(ui, first.top_contender), `${ui.fmtPct(first.top_pass_rate)}${number(delta) ? ` · ${ui.fmtDeltaPp(delta)} vs previous` : ''}`],
    ['Track 2 leader', contender(ui, second.top_contender), ui.fmtPct(second.top_pass_rate)],
    ['Overall clean pass rate', ui.fmtPct(ratio(counts.clean_passes, counts.valid_trials)), `${ui.fmtInt(counts.clean_passes)} / ${ui.fmtInt(counts.valid_trials)} valid trials`],
    ['Median capped time / pass', ui.fmtSeconds(first.median_capped_time_s), 'Track 1 · General Web'],
    ['Median cost / pass', ui.fmtUsd(first.median_cost_usd_per_pass), 'Track 1 · General Web'],
  ];
  root.append(ui.el('div', { class: 'pg-kpis' }, ...kpis.map(([title, value, note]) => ui.el('article', { class: 'pg-kpi' }, ui.el('span', {}, title), ui.el('strong', {}, value), ui.el('small', {}, note)))));

  let board = track1, mode = '', tier = '', query = '', active = { index: 0, direction: 1 }, visible = [];
  let kind = 'suite', axis = 'time';
  const results = ui.el('div', { class: 'pg-leaderboard' }), heatmap = ui.el('div', { class: 'pg-breakdown' }), plot = ui.el('div', { class: 'pg-chart' });
  const headers = ['Rank', 'Contender', 'Mode', 'Protocol', 'Clean Pass Rate', 'Capped Time / Pass', 'Capped Tokens / Pass', 'Cost / Pass', 'Pairwise Efficiency vs Baseline', 'Timeouts', 'Violations / Yellow'];
  const keys = ['rank', 'contender', 'execution_mode', 'protocol_badge', 'pass_rate', 'capped_time_per_pass_s', 'capped_tokens_per_pass', 'actual_cost_usd_per_pass', null, 'timeouts', 'violations'];
  const raw = row => [row.rank, row.contender, row.execution_mode, row.protocol_badge, row.pass_rate, row.capped_time_per_pass_s, row.capped_tokens_per_pass, row.actual_cost_usd_per_pass,
    asText(row.pairwise_efficiency), row.timeouts, row.violations, row.yellow_flags, row.native_debug_supported, row.grayout_reason, row.pass_clean_count, row.valid_total];
  function refresh() {
    const rows = (bundle.leaderboards?.[board]?.rows ?? []).filter(row => (!mode || row.execution_mode === mode) && (!tier || row.contender_tier === tier) &&
      `${row.contender} ${ui.contenderLabel(row.contender)}`.toLowerCase().includes(query));
    const key = keys[active.index];
    visible = sortRows(rows, row => key ? row[key] : row.pairwise_efficiency?.time_ratio, active.direction);
    ui.clear(results);
    if (!visible.length) results.append(ui.emptyState('No matching contenders', 'Change the board, filters, or search.'));
    else {
      const values = visible.map(row => {
        const rate = ui.el('div', { class: 'pg-rate' }, ui.el('strong', {}, ui.fmtPct(row.pass_rate)),
          ui.el('small', {}, `${ui.fmtInt(row.pass_clean_count)} / ${ui.fmtInt(row.valid_total)}`));
        if (number(row.pass_rate)) rate.append(ctx.charts.renderMiniBar(row.pass_rate, 1, ui.contenderColor(row.contender)));
        const pair = row.pairwise_efficiency;
        const pairText = (label, value, ci) => !number(value) ? null : ui.el('div', {}, `${label} ${value.toFixed(2)}×${ci?.every(number) && ci.length === 2 ? ` [${ci.map(v => v.toFixed(2)).join(', ')}]` : ''}`);
        const state = ui.el('div', {}, contender(ui, row.contender, row.contender_tier));
        if (board === track2 && row.native_debug_supported === false) state.append(ui.badge('N/A (no native debug)', 'warn'));
        if (row.efficiency_eligible === false) {
          const badge = ui.badge('Not efficiency eligible', 'neutral');
          badge.title = row.grayout_reason ?? 'Below the efficiency eligibility gate';
          badge.setAttribute('tabindex', '0');
          badge.setAttribute('aria-label', `Not efficiency eligible: ${badge.title}`);
          state.append(badge);
        }
        return [row.rank == null ? dash : ui.el('span', { class: row.rank <= 3 ? 'pg-medal' : '' }, `#${row.rank}`), state,
          row.execution_mode ? ui.badge(row.execution_mode, row.execution_mode) : dash, row.protocol_badge ? ui.badge(row.protocol_badge, 'info') : dash, rate,
          ui.fmtSeconds(row.capped_time_per_pass_s), ui.fmtTokens(row.capped_tokens_per_pass), ui.fmtUsd(row.actual_cost_usd_per_pass),
          pair && (number(pair.time_ratio) || number(pair.token_ratio)) ? ui.el('div', { title: `95% confidence intervals · ${ui.fmtInt(pair.intersection_count)} mutual passes` }, pairText('Time', pair.time_ratio, pair.time_ratio_ci), pairText('Tokens', pair.token_ratio, pair.token_ratio_ci), ui.el('small', {}, '95% CI · mutual passes'), pair.small_intersection_warning ? ui.badge('Small sample', 'warn') : null) : dash,
          ui.fmtInt(row.timeouts), `${ui.fmtInt(row.violations)} / ${ui.fmtInt(row.yellow_flags)}`];
      });
      results.append(table(ui, headers, values, 'Leaderboard', index => visible[index].efficiency_eligible === false ? 'pg-dim' : '', index => {
        active = { index, direction: active.index === index ? -active.direction : (index === 4 ? -1 : 1) };
        refresh();
        results.querySelectorAll('thead button')[index]?.focus();
      }, active));
    }
  }
  function updateHeat() {
    const columns = (bundle.breakdowns ?? []).filter(x => x.kind === kind && (board !== track1 || x.track !== 'devtools_debug') && (board !== track2 || x.track !== 'general_web'));
    const seats = bundle.leaderboards?.[board]?.rows ?? [];
    ui.clear(heatmap);
    if (!columns.length || !seats.length) heatmap.append(ui.emptyState('No breakdown data', 'No categories are available for this view.'));
    else {
      const grid = table(ui, ['Contender', ...columns.map(col => `${ui.suiteLabel(col.id)} (${col.task_count ?? dash})`)], seats.map(seat => [contender(ui, seat.contender), ...columns.map(col => {
        const item = col.rows?.find(row => row.contender === seat.contender);
        const cell = ui.el('span', { class: 'pg-heat', title: `${ui.fmtInt(item?.pass_clean_count)} / ${ui.fmtInt(item?.valid_total)}` }, ui.fmtPct(item?.pass_rate));
        if (number(item?.pass_rate)) cell.style.backgroundColor = `color-mix(in srgb, var(--pass) ${Math.round(item.pass_rate * 26 + 5)}%, var(--surface))`;
        return cell;
      })]), 'Pass rate by category');
      if (columns.length > 9) grid.classList.add('pg-breakdown-wide');
      heatmap.append(grid);
    }
  }
  const efficiencyLink = link(ui, 'Open Efficiency →', 'efficiency');
  const updatePareto = () => {
    efficiencyLink.href = `#/efficiency?${new URLSearchParams({ run: runSlug, board, axis })}`;
    chartPareto(ctx, plot, board, axis);
  };
  root.append(ui.el('section', { class: 'pg-card pg-leader-card' }, ui.el('div', { class: 'pg-leader-head' }, ui.el('h2', {}, 'Leaderboard'),
    tabs(ui, 'Board', entries(boards), board, value => { board = value; refresh(); updateHeat(); updatePareto(); })),
    ui.el('div', { class: 'pg-toolbar' },
      ui.el('div', { class: 'pg-field' }, 'Execution Mode', tabs(ui, 'Execution Mode', [['', 'All'], ['std', 'std'], ['repl', 'repl']], mode, value => { mode = value; refresh(); })),
      ui.el('div', { class: 'pg-field' }, 'Tier', tabs(ui, 'Tier', [['', 'All'], ['os_core_5', 'os_core_5'], ['local_ext_2', 'local_ext_2']], tier, value => { tier = value; refresh(); })),
      searchBox(ui, 'Search contenders', value => { query = value; refresh(); }),
      button(ui, 'Export CSV', () => csv(ui, `${board}-leaderboard`, [...headers.slice(0, -1), 'Violations', 'Yellow Flags', 'Native Debug', 'Grayout Reason', 'Clean Passes', 'Valid'], visible.map(raw))),
      button(ui, 'Export JSON', () => ui.downloadText(`${board}-leaderboard.json`, JSON.stringify(visible, null, 2), 'application/json'))), results),
    card(ui, 'Suite & Apex-30 Blind-Spot Breakdown', tabs(ui, 'Breakdown', [['suite', 'By Suite'], ['apex_category', 'Apex-30 4 Blind Spots'], ['split', 'By Split']], kind, value => { kind = value; updateHeat(); }), heatmap),
    card(ui, 'Pareto Frontier Preview', tabs(ui, 'X-axis', [['time', 'Time'], ['cost', 'Cost']], axis, value => { axis = value; updatePareto(); }), plot, efficiencyLink));
  refresh();
  updateHeat();
  updatePareto();
}
