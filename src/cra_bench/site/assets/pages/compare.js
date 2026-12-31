import { boards, button, card, change, contender, control, csv, dash, entries, intro, number, ratio, searchBox, sortRows, table, tabs, track1, track2 } from './overview.js';
import { cellStatus, statusBadge } from './matrix.js';

const rankLabel = rank => number(rank) ? `#${rank}` : dash;
const scopes = [['common_intersection', 'Common Task Intersection'], ['full_suite', 'Full Suite']];
const metricKeys = {
  pass: ['Pass Rate Δ (pp)', 'pass_rate', 100],
  time: ['Capped Time Δ (s)', 'capped_time_per_pass_s', 1],
  cost: ['Cost Δ (USD)', 'actual_cost_usd_per_pass', 1],
};
const taskOnBoard = (task, board) => board === track1 ? task.track === 'general_web' : board === track2 ? task.track === 'devtools_debug' : true;
function indexBundle(bundle) {
  return { bundle, tasks: new Map((bundle.tasks ?? []).map((task, index) => [task.task_id, { task, index }])),
    seats: new Map((bundle.matrix?.contenders ?? []).map((seat, index) => [seat.id, { seat, index }])) };
}
function cellAt(index, taskId, contenderId) {
  return index.bundle.matrix?.cells?.[index.tasks.get(taskId)?.index]?.[index.seats.get(contenderId)?.index] ?? null;
}
function boardRows(index, board) { return index.bundle.leaderboards?.[board]?.rows ?? []; }
function candidates(index, board, taskIds) {
  const published = boardRows(index, board);
  if (published.length) return published;
  const baseline = index.bundle.leaderboards?.ablation?.baseline_contender ?? 'cra_mcp_std';
  return [...index.seats.values()].map(({ seat }) => seat).filter(seat => (board === 'ablation' ? seat.seat_type === 'ablation' || seat.id === baseline : seat.seat_type === 'main') &&
    taskIds.some(id => cellAt(index, id, seat.id)?.[0] > 0)).map(seat => ({ contender: seat.id }));
}
function tasksForBoard(index, board) {
  if (board !== 'ablation') return [...index.tasks].filter(([, { task }]) => taskOnBoard(task, board)).map(([id]) => id);
  const seats = [...index.seats.values()].filter(({ seat }) => seat.seat_type === 'ablation');
  const tracks = new Set([...index.tasks.values()].filter(({ index: i }) => seats.some(seat => index.bundle.matrix?.cells?.[i]?.[seat.index]?.[0] > 0)).map(({ task }) => task.track));
  return [...index.tasks].filter(([, { task }]) => tracks.has(task.track)).map(([id]) => id);
}
function nonNullMean(values) {
  return values.length && values.every(number) ? values.reduce((sum, value) => sum + value, 0) / values.length : null;
}
function recordMetrics(trials, cell, task) {
  const rows = (trials ?? []).map(trial => trial.record).filter(record => record && !record.infra_error && !record.task_broken &&
    !['INFRA_ERROR', 'TASK_BROKEN', 'SKIPPED'].includes(record.status?.toUpperCase()));
  if (rows.length !== cell[1] || rows.filter(record => record.pass_clean === true).length !== cell[2] || rows.some(record => typeof record.pass_clean !== 'boolean')) return null;
  return {
    wall: nonNullMean(rows.map(record => {
      const wall = record.cold_e2e_wall_s, timeout = record.timeout_s ?? task.timeout_s;
      return !number(wall) ? null : record.pass_clean ? wall : number(timeout) ? Math.max(wall, timeout) : null;
    })),
    cost: nonNullMean(rows.map(record => record.usage_missing === false ? record.effective_cost_usd : null)),
  };
}
function preparePair(a, b, board, intersection) {
  const rightTaskIds = new Set(tasksForBoard(b, board));
  const common = tasksForBoard(a, board).filter(id => rightTaskIds.has(id));
  const oldRows = candidates(a, board, common), newRows = candidates(b, board, common);
  const right = new Set(newRows.map(row => row.contender));
  const active = (index, contender) => [...index.tasks.keys()].some(id => {
    const cell = cellAt(index, id, contender);
    return cell?.[0] > (cell?.[8] ?? 0);
  });
  const sharedSeats = oldRows.map(row => row.contender).filter(id => right.has(id) && active(a, id) && active(b, id));
  const publishedIds = new Set(intersection?.task_ids ?? []);
  const matchesPublished = common.length === publishedIds.size && common.every(id => publishedIds.has(id)) &&
    sharedSeats.length === intersection?.contenders?.length && sharedSeats.every(id => intersection.contenders.includes(id));
  const validIds = common.filter(id => [a, b].every((index, i) =>
    (i ? newRows : oldRows).every(row => !cellAt(index, id, row.contender)?.[7]) &&
    sharedSeats.every(contenderId => {
      const cell = cellAt(index, id, contenderId);
      return cell?.[1] > 0;
    })));
  return { common, validIds, sharedSeats, matchesPublished };
}
function scopedRows(index, board, { validIds, sharedSeats }, shardByTask = new Map()) {
  const source = new Map(boardRows(index, board).map(row => [row.contender, row]));
  const missing = new Set();
  const rows = sharedSeats.map(contenderId => {
    let passes = 0, violations = 0, time = 0, cost = 0, timeKnown = true, costKnown = true;
    for (const id of validIds) {
      const cell = cellAt(index, id, contenderId);
      const [trials, valid, clean, , vetoes, , , , , meanWall, meanCost] = cell;
      const task = index.tasks.get(id).task;
      passes += clean / valid;
      violations += vetoes;
      const meanIsValidMean = trials === valid;
      let wall = null, spend = null;
      if (meanIsValidMean && number(meanWall)) {
        if (clean === valid) wall = meanWall;
        else if (valid === 1 && number(task.timeout_s)) wall = Math.max(meanWall, task.timeout_s);
      }
      if (meanIsValidMean && source.get(contenderId)?.usage_missing === false && number(meanCost)) spend = meanCost;
      if (shardByTask.has(id)) {
        const exact = recordMetrics(shardByTask.get(id)?.get(contenderId), cell, task);
        if (exact) { wall = exact.wall; spend = exact.cost; }
      } else if (!number(wall) || !number(spend)) missing.add(id);
      if (number(wall)) time += wall;
      else timeKnown = false;
      if (number(spend)) cost += spend;
      else costKnown = false;
    }
    return { contender: contenderId, pass_rate: ratio(passes, validIds.length), capped_time_per_pass_s: timeKnown ? ratio(time, passes) : null,
      actual_cost_usd_per_pass: costKnown ? ratio(cost, passes) : null, violations: validIds.length ? violations : null };
  });
  const ordered = rows.sort((a, b) => (b.pass_rate ?? -1) - (a.pass_rate ?? -1) ||
    (a.capped_time_per_pass_s ?? Infinity) - (b.capped_time_per_pass_s ?? Infinity) || a.contender.localeCompare(b.contender));
  return { rows: ordered.map((row, i) => ({ ...row, rank: validIds.length ? i + 1 : null })), missing };
}
async function fillShards(data, slug, ids, target, isCurrent) {
  const tasks = [...ids];
  await Promise.all(Array.from({ length: Math.min(6, tasks.length) }, async () => {
    while (tasks.length && isCurrent()) {
      const id = tasks.shift();
      const grouped = new Map();
      try {
        const shard = await data.loadTaskShard(slug, id);
        for (const trial of shard.trials ?? []) {
          if (!grouped.has(trial.contender)) grouped.set(trial.contender, []);
          grouped.get(trial.contender).push(trial);
        }
        target.set(id, grouped);
      } catch { target.set(id, null); }
    }
  }));
}

export async function render(root, ctx) {
  const { ui, manifest, params, data, charts } = ctx;
  const runs = manifest.runs ?? [], bySlug = new Map(runs.map(run => [run.slug, run]));
  root.append(intro(ui, 'Run Comparison', 'Measure what changed between a baseline and a target, then inspect the tasks behind the differences.'));
  if (runs.length < 2) {
    root.append(ui.emptyState('Two runs are needed', 'Add a second run to the build to compare configurations, scores, and task outcomes.'));
    return;
  }
  const value = key => params?.get(key);
  const b = bySlug.has(value('b')) ? value('b') : bySlug.has(ctx.runSlug) ? ctx.runSlug : runs.at(-1).slug;
  const bIndex = runs.findIndex(run => run.slug === b);
  const a = bySlug.has(value('a')) ? value('a') : runs[bIndex === 0 ? 1 : bIndex - 1].slug;
  const board = Object.hasOwn(boards, value('board')) ? value('board') : track1;
  const scope = value('scope') === 'full_suite' ? 'full_suite' : 'common_intersection';
  const route = { a, b, board, scope };
  const navigate = patch => ctx.navigate('compare', { ...route, ...patch });
  if (value('a') !== a || value('b') !== b) {
    const query = new URLSearchParams(params ?? '');
    query.set('a', a);
    query.set('b', b);
    history.replaceState(history.state, '', `#/compare?${query}`);
  }
  const runOptions = runs.map(run => [run.slug, run.label ?? run.slug]);
  root.append(ui.el('div', { class: 'pg-toolbar pg-controls' }, control(ui, 'Run A · Baseline', runOptions, a, slug => navigate({ a: slug })),
    control(ui, 'Run B · Target', runOptions, b, slug => navigate({ b: slug })), button(ui, 'Swap A and B', () => navigate({ a: b, b: a })),
    control(ui, 'Board', entries(boards), board, key => navigate({ board: key })), tabs(ui, 'Scope', scopes, scope, key => navigate({ scope: key }))));
  const left = bySlug.get(a), right = bySlug.get(b);
  const diffFields = [['Suite Version', run => run.detected_suite ?? run.version], ['Task Count', run => run.counts?.tasks], ['Model', run => run.model_display_name],
    ['Harness Mode', run => run.environment?.harness_modes?.join(', ') || null], ['Sandbox', run => run.environment?.sandbox_modes?.join(', ') || null],
    ['Judge Calibration', run => run.flags?.judge_calibrated == null ? null : run.flags.judge_calibrated ? 'Calibrated' : 'Uncalibrated'], ['Pricing Version', run => run.pricing?.version], ['Git SHA', run => run.git_sha]];
  root.append(card(ui, 'Environment & Configuration Diff', ui.el('div', { class: 'pg-two pg-config-strip' }, ...[[left, right, 'A · Baseline'], [right, left, 'B · Target']].map(([run, other, label]) =>
    ui.el('article', { class: 'pg-config' }, ui.el('p', { class: 'pg-kicker' }, label), ui.el('h3', {}, run.label ?? run.slug),
      ui.el('dl', { class: 'pg-facts' }, ...diffFields.map(([key, getter]) => {
        const current = getter(run), different = (current ?? null) !== (getter(other) ?? null);
        return ui.el('div', { class: different ? 'pg-changed' : '' }, ui.el('dt', {}, key), ui.el('dd', {}, current == null ? dash : String(current), different ? ui.badge('Changed', 'info') : null));
      })))))));
  const stage = ui.el('div', { class: 'pg-flow' });
  root.append(stage);
  async function load() {
    ui.clear(stage);
    stage.append(ui.skeletonBlock(240), ui.el('p', { role: 'status' }, 'Loading comparison data…'));
    let source, target;
    try { [source, target] = (await Promise.all([data.loadBundle(a), data.loadBundle(b)])).map(indexBundle); }
    catch {
      ui.clear(stage);
      stage.append(ui.emptyState('Could not load both runs', 'Check that both bundle files are available.', button(ui, 'Retry', load)));
      return;
    }
    ui.clear(stage);
    const pairwise = manifest.pairwise_intersections;
    const publishedPair = pairwise?.[`${a}__${b}`] ?? pairwise?.[`${b}__${a}`];
    const published = pairwise == null ? manifest.common_intersection?.[board] : publishedPair?.[board];
    const pair = pairwise == null && scope === 'common_intersection' ? preparePair(source, target, board, published) : null;
    const publishedA = published?.by_run?.[a], publishedB = published?.by_run?.[b];
    const usePublished = scope === 'common_intersection' && a !== b &&
      (pairwise != null || pair?.matchesPublished || runs.length === 2) && Array.isArray(publishedA) && Array.isArray(publishedB);
    let availableA = usePublished ? publishedA : [], availableB = usePublished ? publishedB : [];
    const shardsA = new Map(), shardsB = a === b ? shardsA : new Map();
    let missingA = new Set(), missingB = new Set();
    function recalculate() {
      const localA = scopedRows(source, board, pair, shardsA), localB = scopedRows(target, board, pair, shardsB);
      availableA = localA.rows;
      availableB = localB.rows;
      missingA = localA.missing;
      missingB = localB.missing;
    }
    if (scope === 'full_suite') { availableA = boardRows(source, board); availableB = boardRows(target, board); }
    else if (!usePublished && pair) recalculate();
    let metric = 'pass';
    const summary = ui.el('div', { class: 'pg-chips' }), chart = ui.el('div', { class: 'pg-chart' }), deltas = ui.el('div', {});
    const status = ui.el('p', { class: 'pg-note', 'aria-live': 'polite' });
    const signed = (value, formatter) => !number(value) ? dash : `${value > 0 ? '+' : value < 0 ? '−' : ''}${formatter(Math.abs(value))}`;
    const fmtTime = value => signed(value, ui.fmtSeconds), fmtCost = value => signed(value, ui.fmtUsd);
    const fmtRank = value => number(value) && value !== 0 ? ui.badge(value > 0 ? `▲+${value}` : `▼${value}`, value > 0 ? 'pass' : 'fail') : number(value) ? ui.badge('No change', 'neutral') : null;
    function rows() {
      const ls = new Map(availableA.map(row => [row.contender, row])), rs = new Map(availableB.map(row => [row.contender, row]));
      const get = (l, r, key, scale) => change(l?.[key], r?.[key], scale);
      return [...new Set([...ls.keys(), ...rs.keys()])].map(id => {
        const l = ls.get(id), r = rs.get(id);
        return { id, l, r, rank: change(r?.rank, l?.rank), pass: get(l, r, 'pass_rate', 100), time: get(l, r, 'capped_time_per_pass_s'), cost: get(l, r, 'actual_cost_usd_per_pass'), violations: get(l, r, 'violations') };
      });
    }
    function refresh() {
      const [label, key, scale] = metricKeys[metric];
      const format = { pass: ui.fmtDeltaPp, time: fmtTime, cost: fmtCost }[metric];
      const higherIsBetter = metric === 'pass';
      const list = sortRows(rows(), item => item[metric], higherIsBetter ? -1 : 1);
      ui.clear(chart);
      ui.clear(deltas);
      const items = list.filter(item => number(item[metric])).map(({ id, l, r, [metric]: delta }) => ({ id, label: ui.contenderLabel(id), delta,
        from: number(l?.[key]) ? l[key] * scale : null, to: number(r?.[key]) ? r[key] * scale : null, color: ui.contenderColor(id) }));
      if (items.length) charts.renderDeltaBarChart(chart, { items, unitLabel: label, formatter: format, higherIsBetter });
      else chart.append(ui.emptyState('No comparable metric values', 'Try a different metric, board, or comparison scope.'));
      if (list.length) deltas.append(table(ui, ['Contender', 'Rank A → B', 'Pass Rate A → B', 'Pass Rate Δ', 'Capped Time Δ', 'Cost Δ', 'Violations Δ'], list.map(item => [
        contender(ui, item.id), ui.el('div', { class: 'pg-inline' }, `${rankLabel(item.l?.rank)} → ${rankLabel(item.r?.rank)}`, fmtRank(item.rank)),
        `${ui.fmtPct(item.l?.pass_rate)} → ${ui.fmtPct(item.r?.pass_rate)}`, ui.fmtDeltaPp(item.pass), fmtTime(item.time), fmtCost(item.cost), signed(item.violations, ui.fmtInt),
      ]), 'Contender deltas'));
    }
    const exportDiff = () => csv(ui, 'contender-diff', ['Run A', 'Run B', 'Board', 'Scope', 'Contender', 'Rank A', 'Rank B', 'Rank Δ', 'Pass Rate A', 'Pass Rate B', 'Pass Rate Δ (pp)', 'Capped Time Δ (s)', 'Cost Δ (USD)', 'Violations Δ'],
      sortRows(rows(), row => row[metric], metric === 'pass' ? -1 : 1).map(row => [a, b, board, scope, row.id, row.l?.rank, row.r?.rank, row.rank, row.l?.pass_rate, row.r?.pass_rate, row.pass, row.time, row.cost, row.violations]));
    if (usePublished) summary.append(ui.badge(`${ui.fmtInt(published.task_count)} shared tasks · ${published.task_match_basis ?? dash}`, 'info'));
    else if (pair) summary.append(ui.badge(`${ui.fmtInt(pair.common.length)} shared tasks · task_id_only`, 'info'), ui.badge(`${ui.fmtInt(pair.sharedSeats.length ? pair.validIds.length : 0)} shared valid tasks scored`, 'neutral'));
    else if (scope === 'common_intersection') summary.append(ui.badge('No published intersection for this pair and board', 'neutral'));
    else summary.append(ui.badge('Full suite · task sets may differ', 'neutral'));
    const scoring = card(ui, 'Contender Delta Analysis', summary, ui.el('div', { class: 'pg-toolbar' },
      control(ui, 'Delta metric', entries(metricKeys).map(([id, [label]]) => [id, label]), metric, value => { metric = value; refresh(); }), button(ui, 'Export Diff CSV', exportDiff)), status, chart, deltas);
    const sharedTaskIds = pairwise == null ? null : new Set(Object.values(publishedPair ?? {}).flatMap(entry => entry.task_ids ?? []));
    stage.append(scoring, flips(ctx, source, target, a, b, sharedTaskIds));
    refresh();
    if (missingA.size || missingB.size) {
      status.textContent = 'Checking trial records for exact wall-time caps and cost on the common task set…';
      const attached = root.isConnected;
      const isCurrent = () => stage.parentNode === root && scoring.parentNode === stage && (!attached || scoring.isConnected);
      const tasksA = a === b ? new Set([...missingA, ...missingB]) : missingA;
      await Promise.all([fillShards(data, a, tasksA, shardsA, isCurrent), ...(a === b ? [] : [fillShards(data, b, missingB, shardsB, isCurrent)])]);
      if (!isCurrent()) return;
      recalculate();
      status.textContent = 'Unavailable values are shown as —. Costs with missing usage are not estimated.';
      refresh();
    }
  }
  await load();
}

function flips(ctx, a, b, aSlug, bSlug, sharedTaskIds) {
  const { ui } = ctx;
  const pass = state => ['PASS', 'PASS+Y'].includes(state);
  const fail = state => ['FAIL', 'TO', 'VETO'].includes(state);
  const items = [];
  const shared = id => b.tasks.has(id) && (!sharedTaskIds || sharedTaskIds.has(id));
  for (const [id, { task }] of a.tasks) {
    if (!shared(id)) continue;
    for (const seat of a.seats.keys()) {
      if (!b.seats.has(seat)) continue;
      const before = cellAt(a, id, seat), after = cellAt(b, id, seat);
      const oldState = cellStatus(before), newState = cellStatus(after);
      if (oldState === newState) continue;
      const type = fail(oldState) && pass(newState) ? 'improvement' : pass(oldState) && fail(newState) ? 'regression' : 'state';
      items.push({ id, task, seat, oldState, newState, type, wall: change(before?.[9], after?.[9]), cost: change(before?.[10], after?.[10]) });
    }
  }
  let seat = '', type = '', suite = '', query = '';
  const out = ui.el('div', {}), count = ui.el('p', { class: 'pg-note', 'aria-live': 'polite' });
  const signed = (value, formatter) => number(value) ? `${value > 0 ? '+' : value < 0 ? '−' : ''}${formatter(Math.abs(value))}` : dash;
  function refresh() {
    const visible = items.filter(item => (!seat || item.seat === seat) && (!type || item.type === type) && (!suite || item.task.suite === suite) &&
      [item.id, item.task.suite, ...(item.task.tags ?? []), ui.contenderLabel(item.seat)].filter(Boolean).join(' ').toLowerCase().includes(query));
    ui.clear(out);
    count.textContent = `${ui.fmtInt(visible.length)} outcome changes`;
    if (!visible.length) out.append(ui.emptyState('No matching outcome flips', 'Try other filters or choose two different runs.'));
    else out.append(table(ui, ['Task', 'Contender', 'Run A', 'Run B', 'Mean Wall Δ', 'Mean Cost Δ', 'Inspect'], visible.map(item => [
      ui.el('div', {}, item.id, ui.el('small', {}, item.task.suite ? ui.suiteLabel(item.task.suite) : dash)), contender(ui, item.seat), statusBadge(ui, item.oldState), statusBadge(ui, item.newState),
      signed(item.wall, ui.fmtSeconds), signed(item.cost, ui.fmtUsd), ui.el('div', { class: 'pg-chips' },
        button(ui, 'Inspect A', () => ctx.openTrialDrawer({ runSlug: aSlug, taskId: item.id, contender: item.seat })),
        button(ui, 'Inspect B', () => ctx.openTrialDrawer({ runSlug: bSlug, taskId: item.id, contender: item.seat }))),
    ]), 'Task outcome changes across both runs'));
  }
  const seats = [...a.seats.keys()].filter(id => b.seats.has(id));
  const suites = [...new Set([...a.tasks.values()].filter(({ task }) => shared(task.task_id)).map(({ task }) => task.suite).filter(Boolean))].sort();
  const panel = card(ui, 'Task Outcome Flip Explorer', ui.el('p', { class: 'pg-note' }, sharedTaskIds
    ? 'This explorer shows status changes for tasks in the published pairwise intersection, independent of the selected board.'
    : 'This explorer shows status changes across all shared task IDs, independent of the selected board.'),
    ui.el('div', { class: 'pg-toolbar' },
      control(ui, 'Contender', [['', 'All contenders'], ...seats.map(id => [id, ui.contenderLabel(id)])], seat, value => { seat = value; refresh(); }),
      control(ui, 'Flip type', [['', 'All Flips'], ['improvement', 'Improvements (FAIL → PASS)'], ['regression', 'Regressions (PASS → FAIL)']], type, value => { type = value; refresh(); }),
      control(ui, 'Suite', [['', 'All suites'], ...suites.map(id => [id, ui.suiteLabel(id)])], suite, value => { suite = value; refresh(); }),
      searchBox(ui, 'Search shared tasks', value => { query = value; refresh(); })), count, out);
  refresh();
  return panel;
}
