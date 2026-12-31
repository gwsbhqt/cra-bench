import { asText, boards, button, card, chartPareto, chips, contender, control, csv, dash, entries, intro, number, sortRows, table, tabs, track1 } from './overview.js';

const axes = [['time', 'Capped Time / Pass (s)'], ['cost', 'Cost / Pass (USD)'], ['tokens', 'Effective Tokens / Pass']];
const tokenSegments = [
  ['input_tokens_total', 'Input', 'var(--accent)'], ['cache_read_tokens_total', 'Cache Read', 'var(--info)'],
  ['cache_write_tokens_total', 'Cache Write', 'var(--warn)'], ['output_tokens_total', 'Output', 'var(--pass)'],
];
const timeSegments = [
  ['browser_boot_mean_s', 'Browser Boot', 'var(--accent)'], ['llm_wait_mean_s', 'LLM Wait', 'var(--info)'],
  ['tool_exec_mean_s', 'Tool Exec', 'var(--pass)'], ['post_read_mean_s', 'Post Read', 'var(--warn)'],
];
function sortableSection(ui, container, rows, fields, title, file, sort) {
  ui.clear(container);
  if (!rows.length) {
    container.append(ui.emptyState(`No ${title.toLowerCase()} data`, 'No contender diagnostics were emitted for this board.'));
    return;
  }
  const renderTable = () => {
    const [index, direction] = sort;
    const ordered = sortRows(rows, fields[index][1], direction);
    const headers = fields.map(([label]) => label);
    ui.clear(container);
    if (file) container.append(button(ui, 'Export CSV', () => csv(ui, file, headers, ordered.map(row => fields.map(([, getter]) => getter(row))))));
    container.append(table(ui, headers, ordered.map(row => fields.map(([, getter, format]) => {
      const value = getter(row);
      return format ? format(value, row) : asText(value);
    })), title, undefined, next => {
      sort[0] = next;
      sort[1] = next === index ? -direction : 1;
      renderTable();
      container.querySelectorAll('thead button')[next]?.focus();
    }, { index, direction }));
  };
  renderTable();
}
function stack(ctx, target, rows, panelKey, fields, format) {
  ctx.ui.clear(target);
  const segments = fields.map(([key, label, color]) => ({ key, label, color }));
  const available = rows.flatMap(row => {
    const panel = row[panelKey];
    if (!panel || !segments.every(segment => number(panel[segment.key]))) return [];
    const values = Object.fromEntries(segments.map(segment => [segment.key, panel[segment.key]]));
    const total = Object.values(values).reduce((sum, value) => sum + value, 0);
    return [{ id: row.id, label: ctx.ui.contenderLabel(row.id), values, total, note: 'Run-wide diagnostics' }];
  });
  if (available.length && available.some(row => row.total > 0)) ctx.charts.renderStackedBarChart(target, { rows: available, segments, unitFormatter: format });
  else target.append(ctx.ui.emptyState('No composition data to chart', 'A stacked bar needs values for every component and at least one nonzero total.'));
}

export async function render(root, ctx) {
  const { ui, bundle, params } = ctx;
  root.append(intro(ui, 'Efficiency & Stability', 'Read capability and resource use together. The frontier shows the lowest observed cost for a given level of clean task completion.'));
  if (!bundle) {
    root.append(ui.emptyState('No benchmark run', 'Select a run to see efficiency and trial diagnostics.'));
    return;
  }
  const requestedBoard = params?.get('board'), requestedAxis = params?.get('axis');
  let board = Object.hasOwn(boards, requestedBoard) ? requestedBoard : track1;
  let axis = axes.some(([key]) => key === requestedAxis) ? requestedAxis : 'time', highlighted;
  const plot = ui.el('div', { class: 'pg-chart' }), champions = ui.el('div', {});
  const tokenPlot = ui.el('div', { class: 'pg-chart' }), timePlot = ui.el('div', { class: 'pg-chart' });
  const tokens = ui.el('div', { class: 'pg-flow' }), timing = ui.el('div', { class: 'pg-flow' });
  const diagnostics = bundle.diagnostics ?? {}, tokenSort = [0, 1], timeSort = [0, 1];
  const info = ui.el('p', { class: 'pg-note' });
  const identity = ['Contender', row => row.id, (id, row) => contender(ui, id, row.leaderboard.contender_tier)];
  const mode = ['Mode', row => row.leaderboard.execution_mode, value => value ? ui.badge(value, value) : dash];
  const field = (label, panel, key, format) => [label, row => row[panel]?.[key], format];
  const t = (label, key, format = v => ui.fmtTokens(v)) => field(label, 'token', key, format);
  const l = (label, key, format = v => ui.fmtSeconds(v, 1)) => field(label, 'latency', key, format);
  const s = (label, key, format = v => ui.fmtInt(v)) => field(label, 'stability', key, format);
  const tokenFields = [identity, mode, t('Total Cost (USD)', 'effective_cost_usd_total', v => ui.fmtUsd(v, v < 0.1 ? 4 : 2)),
    field('Cost / Pass', 'leaderboard', 'actual_cost_usd_per_pass', v => ui.fmtUsd(v, 4)),
    t('Effective Tokens', 'effective_tokens_total'), t('Input', 'input_tokens_total'), t('Cache Read', 'cache_read_tokens_total'), t('Cache Write', 'cache_write_tokens_total'),
    t('Cache Hit %', 'cache_hit_ratio', v => ui.fmtPct(v, 1)), t('Output', 'output_tokens_total'), t('Schema Tokens (p50)', 'schema_tokens_p50'), t('Skill Tokens (p50)', 'skill_tokens_p50'),
    t('Peak Context (p50)', 'peak_context_tokens_p50'), t('Peak Context (p90)', 'peak_context_tokens_p90')];
  const latencyFields = [identity, mode, l('Wall p50', 'wall_p50_s'), l('Wall p90', 'wall_p90_s'), l('Boot mean', 'browser_boot_mean_s'), l('LLM Wait mean', 'llm_wait_mean_s'),
    l('Tool Exec mean', 'tool_exec_mean_s'), l('Post Read mean', 'post_read_mean_s'), l('Turns mean', 'turns_mean', value => number(value) ? value.toFixed(1) : dash),
    l('Tool Calls mean', 'tool_calls_mean', value => number(value) ? value.toFixed(1) : dash), s('Tool Error Rate', 'tool_error_rate', v => ui.fmtPct(v, 1)),
    s('Timeouts', 'timeouts'), s('Violations', 'violations'), s('Yellow Flags', 'yellow_flags'), ['Error Buckets', row => {
      const values = row.stability?.error_buckets;
      if (values == null) return null;
      const ranked = sortRows(entries(values), ([, count]) => count, -1);
      return ranked.length ? ranked.map(([key, count]) => `${key}: ${ui.fmtInt(count)}`).join(' · ') : 'None recorded';
    }]];

  function updatePlot() {
    const points = chartPareto(ctx, plot, board, axis, highlighted, point => {
      const id = typeof point === 'string' ? point : point?.contender;
      if (id) { highlighted = highlighted === id ? undefined : id; updatePlot(); }
    });
    ui.clear(champions);
    const frontier = points.filter(point => point.on_frontier && point.efficiency_eligible);
    champions.append(ui.el('h3', {}, 'Frontier Champions'), frontier.length ? chips(ui, frontier.map(point => ui.contenderLabel(point.contender)), 'pass')
      : ui.el('p', { class: 'pg-note' }, 'No eligible frontier points on this axis.'));
    const threshold = bundle.leaderboards?.[board];
    info.textContent = `Eligibility gate: ${ui.fmtPct(threshold?.dynamic_grayout_threshold)} clean pass rate and at least ${ui.fmtInt(threshold?.min_pass_count_gate)} clean passes.`;
  }
  function updateDiagnostics() {
    const rows = (bundle.leaderboards?.[board]?.rows ?? []).map(leaderboard => ({ id: leaderboard.contender, leaderboard,
      token: diagnostics.token_attribution?.[leaderboard.contender], latency: diagnostics.time_breakdown?.[leaderboard.contender], stability: diagnostics.stability_and_errors?.[leaderboard.contender] }));
    stack(ctx, tokenPlot, rows, 'token', tokenSegments, ui.fmtTokens);
    stack(ctx, timePlot, rows, 'latency', timeSegments, ui.fmtSeconds);
    sortableSection(ui, tokens, rows, tokenFields, 'Token and cost attribution', `${board}-token-cost`, tokenSort);
    sortableSection(ui, timing, rows, latencyFields, 'Latency and stability', null, timeSort);
  }
  root.append(card(ui, 'Interactive Pareto Frontier', ui.el('div', { class: 'pg-toolbar' },
    control(ui, 'Board', entries(boards), board, value => { board = value; highlighted = undefined; updatePlot(); updateDiagnostics(); }),
    tabs(ui, 'X-axis', axes, axis, value => { axis = value; updatePlot(); })), plot, champions, info),
    card(ui, 'Token & Cost Attribution', ui.el('p', { class: 'pg-note' }, 'The board selects contenders. Diagnostic totals span the run; Cost / Pass is board-specific.'), tokenPlot, tokens),
    card(ui, 'Latency & Stability', ui.el('p', { class: 'pg-note' }, 'Component means and stability counters are run-wide for the contenders on this board.'), timePlot, timing));
  const decomposition = diagnostics.code_change_attribution?.ab_2x2_decompositions ?? [];
  const ablation = bundle.leaderboards?.ablation?.rows ?? [];
  if (decomposition.length || ablation.length) {
    const decompTable = decomposition.length ? table(ui, ['Contender', 'Baseline App / Skill', 'Variant App / Skill', 'Baseline Rate', 'Variant Rate', 'Tool Δ', 'Skill Δ', 'Combined Δ', 'Interaction Δ'], decomposition.map(row => {
      const hashes = metadata => `${metadata?.app_git_sha ?? dash} / ${metadata?.skill_sha256 ?? dash}`;
      return [contender(ui, row.contender), hashes(row.baseline), hashes(row.variant), ui.fmtPct(row.baseline?.pass_rate), ui.fmtPct(row.variant?.pass_rate),
        ...['pure_tool_gain_pp', 'skill_guidance_gain_pp', 'combined_synergy_gain_pp', 'interaction_effect_pp'].map(key => ui.fmtDeltaPp(row[key]))];
    }), 'Cra app and skill decomposition') : ui.el('p', { class: 'pg-note' }, 'No complete app × skill version grid was emitted for this run. The Cra seat results below are descriptive, not a version-effect estimate.');
    const seatTable = ablation.length ? table(ui, ['Cra Seat', 'Mode', 'Clean Pass Rate', 'Capped Time / Pass', 'Cost / Pass'], ablation.map(row => [contender(ui, row.contender), row.execution_mode,
      ui.fmtPct(row.pass_rate, 1), ui.fmtSeconds(row.capped_time_per_pass_s, 1), ui.fmtUsd(row.actual_cost_usd_per_pass, 4)]), 'Cra 4-way ablation results') : null;
    root.append(card(ui, '2×2 Cra Ablation Decomposition', decompTable, seatTable));
  }
  updatePlot();
  updateDiagnostics();
}
