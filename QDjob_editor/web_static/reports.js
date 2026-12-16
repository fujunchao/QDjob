'use strict';
const $ = id => document.getElementById(id);
const [outcomes, processes, triggers] = JSON.parse($('labels').textContent);
const filters = $('filters');
let current, selected, requestId = 0;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

const execution = $('execution');
let statusRequest = 0;
async function loadExecution() {
  if (!execution) return;
  const seq = ++statusRequest;
  let data;
  try {
    const response = await fetch('/api/execution-status', {cache: 'no-store', signal: AbortSignal.timeout(5000)});
    if (response.status === 401) return location.replace('/login');
    if (response.ok) data = (await response.json()).data;
  } catch { /* 状态不可读时丢弃旧快照，历史查询仍可独立使用。 */ }
  if (seq !== statusRequest) return;
  const title = el('strong', '候选执行器');
  if (data?.availability !== 'fresh') {
    const message = data?.availability === 'stale' ? '心跳已过期，当前运行状态未知' : '无法读取状态快照';
    execution.replaceChildren(title, el('span', message, 'label attention'));
    return;
  }
  const simulation = data.mode === 'simulation';
  const candidate = !simulation && data.runner?.kind === 'candidate';
  const state = {paused: '已暂停', active: '已启用', draining: '正在停服'}[data.state];
  const batch = {idle: '暂无批次', running: '批次运行中', closed: `上批退出码 ${data.exit_code}`,
                 unknown: '批次结果待核实', start_error: '批次启动失败'}[data.batch];
  const warning = ['unknown', 'start_error'].includes(data.batch) || data.exit_code;
  if (candidate) {
    const label = el('span', '二开真实执行', 'label running');
    label.title = `二开真实执行器 · 源码摘要 ${data.runner.artifact_sha256}`;
    execution.replaceChildren(title, label, el('span', `调度${state}`), el('span', batch, warning ? 'problem' : ''),
      el('small', `退出码 0 仅表示进程退出，不等于业务完成或成功 · 版本 ${data.runner.version}`));
    return;
  }
  execution.replaceChildren(title, el('span', simulation ? '模拟模式' : '独立程序', 'label running'),
    el('span', `调度${state}`), el('span', batch, warning ? 'problem' : ''),
    el('small', simulation ? '模拟任务不会产生真实业务结果' : '仅显示候选端状态'));
}

function showReport(id, focus = false) {
  const run = current.items.find(item => item.id === id);
  if (!run) return;
  selected = run.id;
  for (const button of $('list').querySelectorAll('button')) {
    button.setAttribute('aria-pressed', String(button.dataset.id === id));
  }
  const detail = $('detail');
  const head = el('div', null, 'section-head');
  head.append(el('h2', `${run.simulation ? '模拟 · ' : ''}${triggers[run.trigger]}执行 · ${run.started_at}`),
              el('span', outcomes[run.outcome], 'label ' + run.outcome));
  const summary = el('div', null, 'summary');
  const score = el('div', null, 'score');
  score.append(el('strong', run.completed), el('span', ` / ${run.started}`), el('small', '已完成 / 已启动'));
  const meta = el('div', null, 'meta');
  const exit = run.exit_code === null ? '' : ` · 退出码 ${run.exit_code}`;
  const finished = run.finished_at?.startsWith(run.started_at.slice(0, 10)) ? run.finished_at.slice(11) : run.finished_at;
  meta.append(el('div', '进程' + processes[run.process] + exit, run.process),
              el('div', `用户 ${run.users} · 已跳过 ${run.skipped}` + (finished ? ` · 结束于 ${finished}` : '')));
  summary.append(score, meta);
  detail.replaceChildren(head, summary);
  if (run.simulation) {
    const day = run.simulation_date ? `按 ${run.simulation_date} 的任务规则演练。` : '';
    detail.append(el('p', `${day}仅含模拟数据，未执行真实任务。`, 'hint'));
  }
  if (run.issues.length) detail.append(el('p', run.issues.join('，') + '。以下为已记录的结果。', 'issue'));
  const stats = el('div', null, 'legend');
  for (const [key, name] of Object.entries({completed:'完成', failed:'失败', attention:'需处理', stopped:'停止', unresolved:'待确认'})) {
    if (run[key]) stats.append(el('span', `${name} ${run[key]}`, key));
  }
  if (stats.childElementCount) detail.append(stats);
  const notice = current.previews.find(n => n.id === run.id);
  if (notice) {
    const preview = el('details');
    preview.append(el('summary', '通知预览 · 未发送'), el('p', notice.text));
    detail.append(preview);
  }
  if (!run.tasks.length && !run.blocked.length) detail.append(el('p', '没有可识别的任务明细。', 'hint'));
  const groups = new Map();
  for (const task of [...run.tasks, ...run.blocked]) {
    if (!groups.has(task.user)) groups.set(task.user, []);
    groups.get(task.user).push(task);
  }
  for (const [user, tasks] of groups) {
    const group = el('div', null, 'group');
    group.append(el('h3', '用户 ' + String(user).padStart(2, '0')));
    const strip = el('div', null, 'segments');
    const rows = el('ol');
    for (const task of tasks) {
      const row = el('li', null, task.status || 'attention');
      row.append(el('span', task.task || '前置检查'), el('span', task.reason));
      rows.append(row);
      const piece = el('i', null, task.status || 'attention');
      piece.title = `${task.task || '前置检查'} · ${task.reason}`;
      strip.append(piece);
    }
    group.append(strip, rows);
    detail.append(group);
  }
  if (focus && window.matchMedia('(max-width: 760px)').matches) {
    detail.focus({preventScroll: true});
    detail.scrollIntoView({block: 'start'});
  }
}

function render(data) {
  current = data;
  $('status').textContent = data.warning;
  $('total').textContent = `共 ${data.total} 批`;
  $('totals').replaceChildren();
  if (data.total) {
    $('totals').append(el('strong', `所选批次共启动 ${data.totals.started} 项`));
    for (const [key, title] of Object.entries({completed:'完成', failed:'失败', attention:'需处理', stopped:'停止', unresolved:'待确认'})) {
      if (data.totals[key]) $('totals').append(el('span', `${title} ${data.totals[key]}`, key));
    }
  }
  $('list').replaceChildren();
  let date = '';
  for (const item of data.items) {
    const [day, time] = item.started_at.split(' ');
    if (date !== day) {
      date = day;
      $('list').append(el('h3', date));
    }
    const button = el('button', null, 'entry');
    button.dataset.id = item.id;
    button.append(el('time', time), el('span', item.simulation ? '模拟' : triggers[item.trigger], 'source'),
                  el('span', outcomes[item.outcome], 'label ' + item.outcome),
                  el('b', item.started ? `${item.completed}/${item.started}` : '—'));
    button.addEventListener('click', () => showReport(item.id, true));
    $('list').append(button);
  }
  $('pager').hidden = data.total <= data.limit;
  $('prev').disabled = data.page <= 1;
  $('next').disabled = data.page * data.limit >= data.total;
  $('page').textContent = `${data.page} / ${Math.ceil(data.total / data.limit)}`;
  if (data.items.length) {
    const preferred = data.items.find(r => r.id === selected) || data.items[0];
    showReport(preferred.id);
  } else {
    $('list').append(el('p', '暂无匹配批次', 'hint'));
    const filtered = [...new FormData(filters).values()].some(Boolean);
    $('detail').replaceChildren(el('h2', filtered ? '没有符合条件的运行记录' : '暂无运行记录'),
      el('p', filtered ? '清除筛选或选择其他日期。' : '请确认已配置日志目录。写入首个批次后，点击刷新。', 'hint'));
  }
}

async function load(page = 1) {
  const params = new URLSearchParams(new FormData(filters));
  params.set('page', page);
  params.set('limit', 12);
  const seq = ++requestId;
  $('reload').disabled = true;
  try {
    const res = await fetch('/api/runs?' + params, {cache: 'no-store'});
    if (seq !== requestId) return;
    if (res.status === 401) return location.replace('/login');
    const payload = await res.json();
    if (seq !== requestId) return;
    if (!payload.ok) { $('status').textContent = payload.message; return; }
    render(payload.data);
  } catch {
    $('status').textContent = '读取失败，保留上次结果。请检查连接后刷新。';
  } finally {
    if (seq === requestId) $('reload').disabled = false;
  }
}
filters.addEventListener('submit', e => {e.preventDefault(); load();});
filters.addEventListener('change', () => {selected = null; load();});
filters.addEventListener('reset', () => {selected = null; setTimeout(() => load(), 0);});
$('prev').onclick = () => load(current.page - 1);
$('next').onclick = () => load(current.page + 1);
$('reload').onclick = () => { loadExecution(); load(current?.page || 1); };
$('logout').onclick = async () => {
  try {
    const res = await fetch('/api/auth/logout', {method:'POST', headers:{'X-CSRF-Token':document.querySelector('[name=csrf-token]').content}});
    if (res.ok || res.status === 401) return location.replace('/login');
  } catch { /* 在下方显示统一错误 */ }
  $('status').textContent = '退出未完成，请刷新页面后重试。';
};
load();
if (execution) {
  loadExecution();
  setInterval(() => { if (!document.hidden) loadExecution(); }, 10000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) loadExecution(); });
}
