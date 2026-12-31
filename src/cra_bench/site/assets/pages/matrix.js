import { asText, button, card, chips, contender, control, csv, dash, intro, number, ratio, searchBox } from './overview.js';

export const cellStates = {
  PASS: ['Clean pass', 'pass'], 'PASS+Y': ['Clean pass with a yellow audit flag', 'pass'],
  FAIL: ['Not all valid repeats passed', 'fail'], TO: ['Timeout', 'warn'], VETO: ['Red veto or violation', 'fail'],
  INFRA: ['Infrastructure error', 'neutral'], BRK: ['Broken task', 'neutral'], SKIP: ['Skipped', 'neutral'], [dash]: ['Unobserved', 'neutral'],
};
export function cellStatus(cell) {
  if (!cell) return dash;
  const [trials, valid, passed, timeouts, violations, yellow, infra, broken, skipped] = cell;
  if (!trials) return dash;
  if (broken) return 'BRK';
  if (violations) return 'VETO';
  if (timeouts) return 'TO';
  if (infra) return 'INFRA';
  if (valid && passed === valid) return yellow ? 'PASS+Y' : 'PASS';
  if (valid) return 'FAIL';
  return skipped ? 'SKIP' : dash;
}
export function statusBadge(ui, state) {
  const badge = ui.badge(state, cellStates[state]?.[1] ?? 'neutral');
  badge.classList.add('pg-status', statusClass(state));
  badge.title = cellStates[state]?.[0] ?? state;
  return badge;
}
const statusClass = state => `pg-status-${state === dash ? 'none' : state.toLowerCase().replace('+', '-')}`;
const groupMatches = (seat, group) => group === 'all' || seat.seat_type === group;
const sorts = [['discrimination', 'Most Discriminative'], ['hardest', 'Hardest First'], ['easiest', 'Easiest First'], ['id', 'Task ID']];
const outcomes = [['', 'All Tasks'], ['disagreed', 'Disagreed / Discriminative'], ['failure', 'Any Failure'], ['violation', 'Any Violation'], ['yellow', 'Any Yellow Flag'], ['timeout', 'Any Timeout']];

export async function render(root, ctx) {
  const { bundle, ui, charts } = ctx;
  root.append(intro(ui, 'Task Matrix', 'Compare task outcomes across contenders. Open a cell to inspect its trial, grading, and telemetry.'));
  const tasks = bundle?.tasks ?? [], allSeats = bundle?.matrix?.contenders ?? [];
  if (!tasks.length || !allSeats.length) {
    root.append(ui.emptyState('No task matrix', 'This run does not contain task and contender observations.'));
    return;
  }
  const model = { query: '', track: '', suite: '', apex_category: '', split: '', group: 'main', outcome: '', sort: 'discrimination' };
  const view = ui.el('div', {}), summary = ui.el('p', { class: 'pg-note', 'aria-live': 'polite' });
  const empty = label => ['', label];
  const facet = (key, label, wildcard, format) => {
    const values = [...new Set(tasks.map(task => task[key]).filter(Boolean))].sort();
    const node = control(ui, label, [empty(wildcard), ...values.map(value => [value, format(value)])], '', value => { model[key] = value; update(); });
    if (key === 'apex_category') {
      node.querySelector('select').disabled = !values.length;
      if (values.length) node.classList.add('pg-apex');
    }
    return node;
  };
  const outcomeMatches = (cells, key, discrimination) => {
    if (key === 'disagreed') return (model.group === 'main' && discrimination > 0) || (cells.some(cell => cell?.[2] > 0) && cells.some(cell => cell?.[1] > cell?.[2]));
    if (key === 'failure') return cells.some(cell => cell?.[1] > cell?.[2]);
    const index = { timeout: 3, violation: 4, yellow: 5 }[key];
    return index === undefined || cells.some(cell => cell?.[index] > 0);
  };
  let shown = [], seats = [];
  function update() {
    seats = allSeats.map((seat, i) => ({ ...seat, i })).filter(seat => groupMatches(seat, model.group));
    shown = tasks.map((task, i) => ({ task, cells: seats.map(seat => bundle.matrix.cells?.[i]?.[seat.i] ?? null) })).filter(({ task, cells }) =>
      ['track', 'suite', 'apex_category', 'split'].every(key => !model[key] || task[key] === model[key]) &&
      [task.task_id, task.suite, ui.suiteLabel(task.suite), task.apex_category, ...(task.tags ?? [])].filter(Boolean).join(' ').toLowerCase().includes(model.query) &&
      outcomeMatches(cells, model.outcome, task.discrimination));
    const groupStats = ({ cells }) => cells.reduce(([pass, valid], cell) => [pass + (cell?.[2] ?? 0), valid + (cell?.[1] ?? 0)], [0, 0]);
    const solve = row => model.group === 'main' ? row.task.main_solve_rate : ratio(...groupStats(row));
    const discrimination = row => {
      if (model.group === 'main') return row.task.discrimination;
      const passRate = solve(row);
      return passRate == null ? null : 2 * passRate * (1 - passRate);
    };
    shown.sort((a, b) => {
      let order = 0;
      if (model.sort === 'discrimination') order = (discrimination(b) ?? -Infinity) - (discrimination(a) ?? -Infinity);
      if (model.sort === 'hardest') order = (solve(a) ?? Infinity) - (solve(b) ?? Infinity);
      if (model.sort === 'easiest') order = (solve(b) ?? -Infinity) - (solve(a) ?? -Infinity);
      return order || a.task.task_id.localeCompare(b.task.task_id);
    });
    ui.clear(view);
    summary.textContent = `${ui.fmtInt(shown.length)} of ${ui.fmtInt(tasks.length)} tasks · ${ui.fmtInt(seats.length)} contenders`;
    if (!shown.length || !seats.length) {
      view.append(ui.emptyState('No matching tasks or contenders', 'Change a filter or select a different seat group.'));
      return;
    }
    const head = ui.el('tr', {}, ui.el('th', { scope: 'col' }, 'Task'), ...seats.map(seat => ui.el('th', { scope: 'col' }, contender(ui, seat.id), ui.el('small', {}, seat.execution_mode ?? dash))));
    const rows = shown.map(row => {
      const { task, cells } = row;
      const [pass, valid] = model.group === 'main' ? [task.main_passed, task.main_valid] : groupStats(row);
      const bar = discrimination(row);
      const progress = ui.el('div', { class: 'pg-task-stats' }, `${ui.fmtInt(pass)} / ${ui.fmtInt(valid)} valid`,
        number(bar) ? charts.renderMiniBar(bar, 1, 'var(--accent)') : null);
      const label = ui.el('th', { scope: 'row' }, ui.el('strong', {}, task.task_id), chips(ui,
        [task.suite && ui.suiteLabel(task.suite), task.apex_category && ui.suiteLabel(task.apex_category), task.split].filter(Boolean)), progress);
      return ui.el('tr', {}, label, ...cells.map((cell, i) => {
        const state = cellStatus(cell), time = cell?.[9];
        const title = `${task.task_id} · ${ui.contenderLabel(seats[i].id)} · ${cellStates[state][0]}${cell ? ` · ${ui.fmtInt(cell[2])}/${ui.fmtInt(cell[1])} clean · ${ui.fmtSeconds(time)}` : ''}`;
        const trigger = button(ui, state, () => ctx.openTrialDrawer({ runSlug: ctx.runSlug, taskId: task.task_id, contender: seats[i].id }));
        trigger.classList.add('pg-cell', statusClass(state));
        trigger.setAttribute('aria-label', title);
        trigger.title = title;
        if (number(time)) trigger.append(ui.el('small', {}, ui.fmtSeconds(time, 0)));
        return ui.el('td', {}, trigger);
      }));
    });
    view.append(ui.el('div', { class: 'pg-table-wrap pg-matrix-wrap', role: 'region', 'aria-label': 'Scrollable task matrix', tabindex: '0' },
      ui.el('table', { class: 'pg-table pg-matrix' }, ui.el('thead', {}, head), ui.el('tbody', {}, ...rows))));
  }
  const exportRows = () => csv(ui, 'task-matrix', ['Task', 'Track', 'Suite', 'Apex category', 'Split', 'Contender', 'State', 'Trials', 'Valid', 'Clean Passes', 'Timeouts', 'Violations', 'Yellow Flags', 'Infra Errors', 'Broken', 'Skipped', 'Mean Wall (s)', 'Mean Cost (USD)'],
    shown.flatMap(({ task, cells }) => seats.map((seat, i) => [task.task_id, task.track, task.suite, task.apex_category, task.split, seat.id, cellStatus(cells[i]), ...(cells[i] ?? Array(11).fill(null))])));
  const toolbar = ui.el('div', { class: 'pg-toolbar' }, searchBox(ui, 'Task ID, tag, or suite', value => { model.query = value; update(); }),
    facet('track', 'Track', 'All tracks', value => ({ general_web: 'General Web', devtools_debug: 'DevTools Debug' })[value] ?? asText(value)),
    facet('suite', 'Suite', 'All suites', ui.suiteLabel), facet('apex_category', 'Apex-30 Blind Spot', 'All blind spots', ui.suiteLabel), facet('split', 'Split', 'All splits', asText),
    control(ui, 'Seat group', [['main', 'Main 7'], ['all', 'All 10'], ['ablation', 'Ablation']], model.group, value => { model.group = value; update(); }),
    control(ui, 'Outcome', outcomes, model.outcome, value => { model.outcome = value; update(); }), control(ui, 'Sort', sorts, model.sort, value => { model.sort = value; update(); }),
    button(ui, 'Export Matrix CSV', exportRows));
  const legend = ui.el('div', { class: 'pg-legend' }, ...Object.entries(cellStates).map(([key, [label]]) => ui.el('span', { class: 'pg-inline' }, statusBadge(ui, key), label)));
  root.append(card(ui, 'Task Outcomes', toolbar, legend, summary, view));
  update();
}
