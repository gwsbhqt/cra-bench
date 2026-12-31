import { card, chips, contender, control, dash, entries, intro, link, number, sortRows, table, tabs, track1, track2 } from './overview.js';

const metrics = {
  pass: ['Clean Pass Rate', 'pass_rate', 'pass_rate_delta_pp', 'pass_rate_from', 'pass_rate_to', true],
  time: ['Capped Time / Pass', 'capped_time_per_pass_s', 'time_delta_s', 'time_from', 'time_to', false],
  cost: ['Cost / Pass', 'actual_cost_usd_per_pass', 'cost_delta_usd', 'cost_from', 'cost_to', false],
  tokens: ['Capped Tokens / Pass', 'capped_tokens_per_pass', 'tokens_delta', 'tokens_from', 'tokens_to', false],
};

export async function render(root, ctx) {
  const { ui, charts, manifest } = ctx;
  const runs = manifest.runs ?? [], transitions = manifest.sequential_deltas ?? [];
  root.append(intro(ui, 'Benchmark History', 'Follow rank and performance across published snapshots. Use common tasks to separate performance changes from suite changes.'));
  if (!runs.length) {
    root.append(ui.emptyState('No benchmark runs', 'Add a run when building the static site.'));
    return;
  }
  if (runs.length === 1) root.append(ui.el('aside', { class: 'pg-callout' }, ui.el('strong', {}, 'One run in the registry'),
    ui.el('p', {}, 'Add a second run to enable comparisons: ', ui.el('code', {}, 'cra-bench build-site --run ... --run ...'))));

  let scope = runs.length > 1 ? 'common_intersection' : 'full_suite', board = track1, metric = 'pass', index = transitions.length - 1;
  const meta = ui.el('div', {}), trend = ui.el('div', { class: 'pg-chart' }), bump = ui.el('div', { class: 'pg-chart' });
  const diff = ui.el('div', { class: 'pg-flow' });
  const formats = { pass: ui.fmtPct, time: ui.fmtSeconds, cost: ui.fmtUsd, tokens: ui.fmtTokens };
  const signed = (value, formatter) => !number(value) ? dash : `${value > 0 ? '+' : value < 0 ? '−' : ''}${formatter(Math.abs(value))}`;
  const formatDelta = value => metric === 'pass' ? ui.fmtDeltaPp(value) : signed(value, formats[metric]);
  const rank = value => value == null ? dash : `#${value}`;

  function refreshDeltas() {
    ui.clear(diff);
    const transition = transitions[index];
    if (!transition) {
      diff.append(ui.emptyState('No adjacent-run deltas', 'Deltas are available once the manifest has adjacent runs.'));
      return;
    }
    const [, , deltaKey, fromKey, toKey, higher] = metrics[metric];
    const rows = transition[scope]?.[board] ?? [];
    const ordered = sortRows(rows, row => row[deltaKey], higher ? -1 : 1);
    diff.append(ui.el('div', { class: 'pg-toolbar' }, chips(ui, transition.context_changes?.length ? transition.context_changes : ['No recorded context changes']),
      link(ui, 'Open Full Diff →', 'compare', { a: transition.from_slug, b: transition.to_slug, board, scope })));
    const items = ordered.filter(row => number(row[deltaKey])).map(row => ({ id: row.contender, label: ui.contenderLabel(row.contender),
      delta: row[deltaKey], from: metric === 'pass' && number(row[fromKey]) ? row[fromKey] * 100 : row[fromKey],
      to: metric === 'pass' && number(row[toKey]) ? row[toKey] * 100 : row[toKey], color: ui.contenderColor(row.contender) }));
    if (items.length) {
      const plot = ui.el('div', { class: 'pg-chart' });
      diff.append(plot);
      charts.renderDeltaBarChart(plot, { items, unitLabel: metrics[metric][0], formatter: formatDelta, higherIsBetter: higher });
    }
    if (!rows.length) diff.append(ui.emptyState('No comparable rows', 'The selected transition and scope have no published contender deltas.'));
    else diff.append(table(ui, ['Contender', 'Rank A → B', 'Baseline', 'Target', 'Change'], ordered.map(row => [contender(ui, row.contender),
      `${rank(row.rank_from)} → ${rank(row.rank_to)}`, formats[metric](row[fromKey]), formats[metric](row[toKey]), formatDelta(row[deltaKey])]), 'Adjacent run deltas'));
  }

  function refresh() {
    const intersection = manifest.common_intersection?.[board];
    const common = scope === 'common_intersection';
    ui.clear(meta);
    meta.append(ui.badge(common ? `${ui.fmtInt(intersection?.task_count)} shared tasks · ${intersection?.task_match_basis ?? dash}` : 'Full suite · task sets may differ', common ? 'info' : 'neutral'));
    const views = runs.map(run => common ? intersection?.by_run?.[run.slug] ?? [] : run.headline?.[board]?.rows ?? []);
    const maps = views.map(rows => new Map(rows.map(row => [row.contender, row])));
    const seats = new Map(views.flat().map(row => [row.contender, row.execution_mode]));
    const [label, key] = metrics[metric];
    const series = [...seats].map(([id, mode]) => ({ id, label: ui.contenderLabel(id), color: ui.contenderColor(id), mode,
      values: maps.map(map => map.get(id)?.[key] ?? null), ranks: maps.map(map => map.get(id)?.rank ?? null) }));
    ui.clear(trend);
    ui.clear(bump);
    if (series.some(item => item.values.some(number))) charts.renderTrendChart(trend, { runs, series, yLabel: label, yFormatter: formats[metric],
      percent: metric === 'pass', onPointClick: run => {
        const slug = typeof run === 'string' ? run : run?.slug;
        if (runs.some(item => item.slug === slug)) ctx.navigate('overview', { run: slug });
      } });
    else trend.append(ui.emptyState('No trend data', 'No observations are available in this scope.'));
    if (series.some(item => item.ranks.some(number))) charts.renderRankBumpChart(bump, { runs, series });
    else bump.append(ui.emptyState('No ranks available', 'Change the board or scope to see available ranks.'));
    refreshDeltas();
  }

  const registry = table(ui, ['Run', 'Version', 'Timestamp', 'Git SHA', 'Profile', 'Model', 'Environment', 'Pricing', 'Track 1', 'Track 2', 'Actions'], runs.map((run, i) => {
    const env = run.environment ?? {};
    const compare = runs[i === 0 ? 1 : i - 1];
    return [run.label ?? run.slug, run.version, run.timestamp == null ? dash : ui.fmtDate(run.timestamp), run.git_sha, run.profile, run.model_display_name,
      ui.el('div', {}, `${env.os ?? dash} · Concurrency ${env.concurrency ?? dash}`, ui.el('small', {}, `Harness: ${env.harness_modes?.join(', ') || dash} · Sandbox: ${env.sandbox_modes?.join(', ') || dash} · Judge: ${env.judge_mode ?? dash}`)),
      ui.el('div', {}, run.pricing?.version ?? dash, ui.el('small', {}, ui.fmtUsd(run.pricing?.total_cost_usd))), ui.fmtPct(run.headline?.[track1]?.top_pass_rate), ui.fmtPct(run.headline?.[track2]?.top_pass_rate),
      ui.el('div', { class: 'pg-chips' }, link(ui, 'Inspect', 'overview', { run: run.slug }), compare ? link(ui, 'Compare', 'compare', i === 0 ? { a: run.slug, b: compare.slug } : { a: compare.slug, b: run.slug }) : null)];
  }), 'Run registry and environment timeline');

  root.append(ui.el('div', { class: 'pg-toolbar pg-controls' }, tabs(ui, 'Scope', [['common_intersection', 'Common Task Intersection (Like-for-Like)'], ['full_suite', 'Full Suite']], scope, value => { scope = value; refresh(); }),
    control(ui, 'Board', [[track1, 'Track 1'], [track2, 'Track 2'], ['ablation', 'Ablation']], board, value => { board = value; refresh(); }),
    control(ui, 'Metric', entries(metrics).map(([id, [label]]) => [id, label]), metric, value => { metric = value; refresh(); }), meta),
    card(ui, 'Multi-Run Trend', trend), card(ui, 'Rank Trajectory', bump),
    card(ui, 'Sequential Run-over-Run Deltas', transitions.length ? control(ui, 'Adjacent runs', transitions.map((item, i) => [String(i), `${item.from_label ?? item.from_slug} → ${item.to_label ?? item.to_slug}`]), String(index), value => { index = Number(value); refreshDeltas(); }) : null, diff),
    card(ui, 'Run Registry & Environment Timeline', registry));
  refresh();
}
