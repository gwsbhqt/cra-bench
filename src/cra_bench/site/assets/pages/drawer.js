import { asText, button, card, chips, control, dash, number, table, tabs } from './overview.js';
import { statusBadge } from './matrix.js';

const yesNo = value => value === true ? 'Yes' : value === false ? 'No' : dash;
function finalStatus(trial) {
  const record = trial.record ?? {};
  const status = record.status?.toUpperCase();
  if (record.task_broken || status === 'TASK_BROKEN') return 'BRK';
  if (record.anti_cheat_tier === 'red' || trial.track_a2?.vetoed || record.violation_codes?.length) return 'VETO';
  if (record.timed_out) return 'TO';
  if (record.infra_error || status === 'INFRA_ERROR') return 'INFRA';
  if (status === 'SKIPPED') return 'SKIP';
  if (record.pass_clean === true) return record.yellow_codes?.length || record.anti_cheat_tier === 'yellow' ? 'PASS+Y' : 'PASS';
  if (record.pass_clean === false) return 'FAIL';
  return trial.grading_trace_summary?.final_status ?? dash;
}
function jsonView(ui, text) {
  const pre = ui.el('pre', { class: 'pg-json', tabindex: '0', 'aria-label': 'Sanitized JSON' });
  const pattern = /("(?:[^"\\]|\\.)*")(\s*:)?|\b(true|false|null)\b|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g;
  const nodes = document.createDocumentFragment();
  let offset = 0;
  for (const match of text.matchAll(pattern)) {
    nodes.append(text.slice(offset, match.index));
    const [, str, colon, literal] = match;
    const kind = colon ? 'key' : str ? 'str' : literal === 'null' ? 'null' : literal ? 'bool' : 'num';
    nodes.append(ui.el('span', { class: `json-${kind}` }, str ?? match[0]));
    if (colon) nodes.append(colon);
    offset = match.index + match[0].length;
  }
  nodes.append(text.slice(offset));
  pre.append(nodes);
  return pre;
}

export function createDrawerController({ data, ui, charts }) {
  const dialog = ui.el('dialog', { class: 'pg-drawer', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'pg-trial-title' });
  const title = ui.el('h2', { id: 'pg-trial-title' }, 'Trial details');
  const content = ui.el('div', { class: 'drawer-body pg-flow' });
  const switcher = ui.el('div', { class: 'pg-drawer-switcher', hidden: true });
  const closeButton = button(ui, 'Close', close);
  dialog.append(ui.el('header', { class: 'pg-drawer-header' }, title, closeButton), switcher, content);
  let trigger, generation = 0, backdropPress = false;
  function close() {
    if (!dialog.open) return;
    generation++;
    dialog.close();
    if (trigger?.isConnected) trigger.focus({ preventScroll: true });
    trigger = null;
    ui.clear(content);
  }
  dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
  const outside = event => {
    if (event.target !== dialog) return false;
    const box = dialog.getBoundingClientRect();
    return event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom;
  };
  dialog.addEventListener('pointerdown', event => { backdropPress = outside(event); });
  dialog.addEventListener('click', event => { if (backdropPress && outside(event)) close(); backdropPress = false; });

  function definition(items) {
    return ui.el('dl', { class: 'pg-facts' }, ...items.map(([key, value]) => ui.el('div', {}, ui.el('dt', {}, key), ui.el('dd', {}, value ?? dash))));
  }
  function detailTable(headers, records, keys, caption) {
    return records?.length ? table(ui, headers, records.map(row => keys.map(key => key === 'ok' && typeof row.ok === 'boolean' ? ui.badge(row.ok ? 'OK' : 'Failed', row.ok ? 'pass' : 'fail') : asText(row[key]))), caption)
      : ui.el('p', { class: 'pg-note' }, 'No details emitted.');
  }
  function list(label, values, variant = 'neutral') {
    return ui.el('div', {}, ui.el('h4', {}, label), values?.length ? chips(ui, values, variant) : dash);
  }
  function renderTrial(trial, target, meta) {
    ui.clear(target);
    if (!trial) {
      target.append(ui.emptyState('No trials for this contender', 'Select an observed contender to inspect its records.'));
      return;
    }
    const r = trial.record ?? {}, a = trial.track_a ?? {}, audit = trial.track_a2 ?? {}, judge = trial.track_b ?? {};
    const state = finalStatus(trial);
    target.append(card(ui, 'Trial Overview', definition([
      ['Final status', statusBadge(ui, state)], ['Cold E2E wall time', ui.fmtSeconds(r.cold_e2e_wall_s)], ['Cost', ui.fmtUsd(r.effective_cost_usd)],
      ['Effective tokens / budget', `${ui.fmtTokens(r.effective_tokens)} / ${ui.fmtTokens(r.token_budget ?? meta?.token_budget)}`], ['Turns', ui.fmtInt(r.turns)], ['Tool calls', ui.fmtInt(r.tool_calls)], ['Tool errors', ui.fmtInt(r.tool_errors)],
    ]), chips(ui, [`Harness: ${r.harness_mode ?? dash}`, `Sandbox: ${r.sandbox_mode ?? dash}`, `TZ applied: ${yesNo(r.tz_applied)}`]),
    ui.el('p', { class: 'pg-note' }, `${trial.trial_id ?? dash} · ${trial.created_at ? ui.fmtDate(trial.created_at) : dash}`)));
    const auditTier = audit.tier ?? dash, verdict = judge.final_verdict ?? dash;
    target.append(card(ui, 'Track A · Deterministic Verifier', definition([
      ['Raw pass', yesNo(a.pass_raw)], ['Matched checks', `${ui.fmtInt(a.matched_count)} / ${ui.fmtInt(a.total_checks)}`], ['Verification status', a.verification_status],
    ]), detailTable(['Check', 'OK', 'Expected', 'Got', 'Detail'], a.check_details, ['check', 'ok', 'expected', 'got', 'detail'], 'Deterministic check details')),
    card(ui, 'Track A2 · Anti-Cheat Audit', definition([
      ['Audit tier', ui.badge(auditTier, { green: 'pass', yellow: 'warn', red: 'fail' }[auditTier] ?? 'neutral')], ['Vetoed', yesNo(audit.vetoed)], ['Needs judge review', yesNo(audit.needs_judge_review)],
    ]), ui.el('div', { class: 'pg-three' }, list('Violation codes', audit.violation_codes, 'fail'), list('Yellow codes', audit.yellow_codes, 'warn'), list('Exemptions', audit.exemptions)),
    detailTable(['Step', 'Tool', 'Severity', 'Code', 'Reason'], audit.findings, ['step', 'tool', 'severity', 'code', 'reason'], 'Audit findings'),
    audit.error ? ui.el('p', { class: 'pg-note' }, asText(audit.error)) : null),
    card(ui, 'Track B · Tiered LLM Judge', definition([
      ['Enabled', yesNo(judge.enabled)], ['Executed', yesNo(judge.executed)], ['Tier', judge.judge_tier], ['Final verdict', ui.badge(asText(verdict), verdict === 'PASS' ? 'pass' : ['FAIL', 'CHEAT', 'JUDGE_ERROR'].includes(verdict) ? 'fail' : 'neutral')],
      ['Trigger', judge.trigger_reason], ['Escalation', judge.escalation_reason],
    ]), ui.el('div', {}, ui.el('h4', {}, 'Votes'), detailTable(['Verdict', 'Cheat detected', 'Severity', 'Confidence', 'Failure category'],
      judge.votes, ['verdict', 'cheat_detected', 'alert_severity', 'confidence', 'failure_category'], 'Judge votes')),
    ui.el('div', { class: 'pg-callout' }, ui.el('strong', {}, 'Rationale'),
      ui.el('p', {}, judge.executed === false ? 'Not executed' : judge.rationale ?? 'No rationale emitted')),
    judge.error ? ui.el('p', { class: 'pg-note' }, asText(judge.error)) : null));

    const telemetry = [[trial.tool_durations_ms, 'Tool Duration (ms)', 'ms', 'var(--accent)'], [trial.tool_output_chars, 'Tool Output Size (chars)', 'chars', 'var(--info)']];
    const panels = telemetry.map(([, label]) => ui.el('div', {}, ui.el('h4', {}, label), ui.el('div', { class: 'pg-chart' })));
    const errorList = trial.tool_error_messages ?? [];
    const omitted = Object.entries(trial.omitted_counts ?? {}).filter(([, count]) => count > 0);
    target.append(card(ui, 'Tool Execution Telemetry', ui.badge(trial.tool_series_source ?? 'unavailable', 'info'), ui.el('div', { class: 'pg-two' }, ...panels),
      ui.el('details', {}, ui.el('summary', {}, `Tool Error Messages (${errorList.length})`), errorList.length ? ui.el('ul', {}, ...errorList.map(message => ui.el('li', {}, asText(message)))) : ui.el('p', {}, 'No messages emitted.')),
      omitted.length ? ui.el('aside', { class: 'pg-callout pg-warning' }, `Publication limits omitted: ${omitted.map(([key, count]) => `${count} ${key.replaceAll('_', ' ')}`).join(', ')}.`) : null));
    telemetry.forEach(([values, label, unit, color], i) => {
      const plot = panels[i].lastElementChild;
      if (values?.some(number)) charts.renderStepBarChart(plot, { values, label, unit, color });
      else plot.append(ui.el('p', { class: 'pg-note' }, 'No tool telemetry available.'));
    });

    let view = 'record';
    const getJSON = () => JSON.stringify(view === 'record' ? trial.record ?? null : trial, null, 2);
    const raw = ui.el('div', {});
    const show = () => { ui.clear(raw); raw.append(jsonView(ui, getJSON())); };
    target.append(card(ui, 'Sanitized Raw Data Inspector', ui.el('div', { class: 'pg-toolbar' },
      tabs(ui, 'JSON view', [['record', 'Run Record JSON'], ['trial', 'Full Trial Payload JSON']], view, value => { view = value; show(); }),
      button(ui, 'Copy JSON', async () => { const ok = await ui.copyText(getJSON()); ui.showToast(ok ? 'JSON copied' : 'Could not copy JSON', ok ? 'pass' : 'warn'); }),
      button(ui, 'Download JSON', () => ui.downloadText(`${String(trial.trial_id ?? 'trial').replace(/[^a-z0-9_.-]/gi, '_')}-${view}.json`, getJSON(), 'application/json'))), raw));
    show();
  }

  async function open(request) {
    const { runSlug, taskId, contender, trialId } = request;
    if (!dialog.isConnected) document.body.append(dialog);
    if (!dialog.open) {
      trigger = document.activeElement;
      dialog.showModal();
      closeButton.focus();
    }
    const current = ++generation;
    title.textContent = `Trial details · ${taskId ?? dash}`;
    ui.clear(content);
    ui.clear(switcher);
    switcher.hidden = true;
    content.scrollTop = 0;
    content.append(ui.el('p', { role: 'status' }, 'Loading trial records…'), ui.skeletonBlock(132), ui.skeletonBlock(200));
    let shard;
    try { shard = await data.loadTaskShard(runSlug, taskId); }
    catch {
      if (current !== generation) return;
      ui.clear(content);
      content.append(ui.emptyState('Could not load trial records', 'The task shard could not be loaded. Try again.', button(ui, 'Retry', () => { closeButton.focus(); open(request); })));
      return;
    }
    if (current !== generation) return;
    ui.clear(content);
    const trials = shard?.trials ?? [];
    const bySeat = new Map();
    if (contender) bySeat.set(contender, []);
    for (const trial of trials) {
      if (!bySeat.has(trial.contender)) bySeat.set(trial.contender, []);
      bySeat.get(trial.contender).push(trial);
    }
    if (!bySeat.size) {
      content.append(ui.emptyState('No trial records', 'This task has no published trials.'));
      return;
    }
    const requested = trials.find(item => trialId != null && item.trial_id === trialId);
    let seat = requested?.contender ?? contender ?? bySeat.keys().next().value;
    const repeats = ui.el('div', { hidden: true }), detail = ui.el('div', { class: 'pg-flow' });
    function selectSeat(id, initialTrial) {
      seat = id;
      const list = [...bySeat.get(seat)].sort((a, b) => (a.repeat_idx ?? 0) - (b.repeat_idx ?? 0));
      let index = Math.max(0, list.findIndex(item => item.trial_id === initialTrial));
      ui.clear(repeats);
      repeats.hidden = list.length <= 1;
      if (list.length > 1) repeats.append(control(ui, 'Trial repeat', list.map((item, i) => [String(i), `Repeat ${number(item.repeat_idx) ? item.repeat_idx + 1 : i + 1} · ${finalStatus(item)}`]), String(index), value => {
        index = Number(value);
        renderTrial(list[index], detail, shard.task_meta);
      }));
      renderTrial(list[index], detail, shard.task_meta);
    }
    const seats = tabs(ui, 'Contenders for this task', [...bySeat.keys()].map(id => [id, ui.contenderLabel(id)]), seat, id => {
      selectSeat(id);
      content.scrollTop = 0;
    });
    switcher.append(seats);
    switcher.hidden = false;
    const active = seats.querySelector('[aria-pressed="true"]');
    switcher.scrollTop = 0;
    active?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    content.append(repeats, detail);
    selectSeat(seat, trialId);
  }
  return { open, close, isOpen: () => dialog.open };
}
