/* FlowForge app shell: flow list, editor toolbar, run panel, API bridge.
 * Runs standalone in a browser (same-origin fetch) or inside the desktop app's
 * sandboxed frame (postMessage RPC relayed by desktop/plugin.js). */

import { Builder, SYMBOLS } from './builder.js';
import { $, $$, confirmDialog, esc, modal, toast } from './dialog.js';

const FRAMED = window.parent !== window;
const BASE = (() => {
  const path = location.pathname;
  const index = path.indexOf('/api/plugins/flowforge');
  return index >= 0 ? path.slice(0, index) + '/api/plugins/flowforge' : '/api/plugins/flowforge';
})();

/* ── API: direct fetch, or postMessage RPC through the host page ─────── */
let sequence = 0;
const pending = new Map();
/* Injected by the desktop page when the document is embedded; empty in a browser. */
const TOKEN = typeof window.__FF_TOKEN__ === 'string' ? window.__FF_TOKEN__ : '';

function setApiStatus(text, bad = false) {
  const node = $('#ff-api-status');
  if (!node) return;
  node.textContent = text;
  node.classList.toggle('bad', Boolean(bad));
}

if (FRAMED) {
  window.addEventListener('message', event => {
    const data = event.data || {};
    if (event.source !== window.parent || data.token !== TOKEN || data.type !== 'ff-api-result' || !pending.has(data.id)) return;
    const { resolve, reject } = pending.get(data.id);
    pending.delete(data.id);
    if (data.ok) resolve(data.data);
    else reject(new Error(data.error || 'Ошибка API'));
  });
}

/**
 * The desktop transport wraps backend failures as
 *   "Error invoking remote method 'hermes:api': Error: 400 {"detail":"…"}"
 * — unreadable in a banner. Pull the detail out and drop the plumbing.
 */
function humanize(error) {
  const raw = String((error && error.message) || error || '');
  const detail = raw.match(/\{"detail":"((?:[^"\\]|\\.)*)"/);
  if (detail) {
    try {
      return JSON.parse(`"${detail[1]}"`);
    } catch {
      return detail[1];
    }
  }
  const status = raw.match(/\b(4\d\d|5\d\d)\b/);
  const tail = raw.split('Error:').pop().trim();
  return status && !tail.includes(' ' + status[1]) ? `${tail}` : tail || raw;
}

async function api(path, { method = 'GET', body } = {}) {
  if (FRAMED) {
    const id = ++sequence;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      window.parent.postMessage({ type: 'ff-api', token: TOKEN, id, path, method, body }, '*');
      setTimeout(() => {
        if (pending.has(id)) {
          pending.delete(id);
          setApiStatus('нет ответа от Hermes', true);
          reject(new Error(`Таймаут запроса ${path} — страница не получила ответ от приложения`));
        }
      }, 20000);
    }).then(result => {
      setApiStatus('API ok');
      return result;
    }, error => {
      setApiStatus(humanize(error), true);
      throw Object.assign(new Error(humanize(error)), { cause: error });
    });
  }
  const response = await fetch(BASE + path, {
    method,
    headers: body ? { 'content-type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { raw: text }; }
  if (!response.ok) {
    const message = (data && (data.detail || data.error)) || `HTTP ${response.status}`;
    setApiStatus(message, true);
    throw new Error(message);
  }
  setApiStatus('API ok');
  return data;
}

/* ── state ──────────────────────────────────────────────────────────── */
const state = {
  flows: [],
  flow: null,
  dirty: false,
  profiles: [],
  run: null,
  poll: 0, epoch: 0, history: [],
  view: 'canvas',
};

const builder = new Builder({
  root: $('#ff-builder'),
  notify: (message, bad) => toast(message, bad),
  onDirty: () => markDirty(true),
});

function notice(message = '', bad = false) {
  const node = $('#ff-notice');
  if (!node) return;
  node.hidden = !message;
  node.textContent = message;
  node.classList.toggle('bad', Boolean(bad));
}

function markDirty(dirty = true) {
  state.dirty = dirty;
  const chip = $('#ff-draft');
  if (chip) {
    chip.textContent = dirty ? 'Черновик' : 'Сохранено';
    chip.classList.toggle('dirty', dirty);
  }
  $('#ff-reset')?.toggleAttribute('hidden', !dirty || !state.flow?.id);
}

function setFlow(flow, force = false) {
  if (state.dirty && !force && state.flow?.id) {
    confirmDialog('Отбросить черновик?', 'В текущей цепочке есть несохранённые правки.', 'Отбросить', () => {
      state.dirty = false;
      setFlow(flow, true);
    });
    return;
  }
  const switched = !flow.id || state.flow?.id !== flow.id;
  if (switched) {
    ++state.epoch;
    clearTimeout(state.poll);
    state.history = [];
    state.run = null;
    $('#ff-run-input').value = '';
  }
  state.flow = flow;
  state.dirty = false;
  markDirty(false);
  notice('');
  $('#ff-name').value = flow.name || '';
  $('#ff-command').value = flow.command || '';
  updateCommandHint();
  builder.setFlow(flow);
  renderFlowList();
  $('#ff-empty')?.toggleAttribute('hidden', Boolean(flow.nodes?.length));
  $('#ff-published').hidden = !(flow.id && flow.command);
  if (flow.id && flow.command) {
    $('#ff-published code').textContent = `/flow run ${flow.command} <задача>`;
  }
  renderRuns();
  if (switched && flow.id) loadHistory(flow.id);
}

function updateCommandHint() {
  const hint = $('#ff-command-hint');
  if (!hint) return;
  const command = $('#ff-command').value.trim();
  hint.textContent = command ? `@flow/${command}` : 'Будет создана из названия при сохранении';
}

/* ── flow list ──────────────────────────────────────────────────────── */
function renderFlowList() {
  const list = $('#ff-flow-list');
  if (!list) return;
  list.innerHTML = state.flows.length
    ? state.flows.map(flow => `<li>
        <button type="button" class="ff-flow${flow.id === state.flow?.id ? ' active' : ''}" data-open="${esc(flow.id)}">
          <strong>${esc(flow.name)}</strong>
          <small>${flow.command ? `@flow/${esc(flow.command)}` : 'без команды'} · ${flow.nodes || 0} блоков</small>
        </button>
        <button type="button" class="ff-icon" data-duplicate="${esc(flow.id)}" title="Дублировать">⧉</button>
        <button type="button" class="ff-icon danger" data-delete="${esc(flow.id)}" title="Удалить">✕</button>
      </li>`).join('')
    : '<li class="ff-empty-list">Нет цепочек. Создайте новую или откройте шаблон.</li>';
}

async function loadFlows() {
  const data = await api('/flows');
  state.flows = data.flows || [];
  renderFlowList();
}

async function openFlow(id) {
  const data = await api(`/flows/${encodeURIComponent(id)}`);
  if (!data.flow) throw new Error('Цепочка не найдена');
  setFlow(data.flow, true);
}

/* ── save / validate ────────────────────────────────────────────────── */
async function saveFlow() {
  const flow = state.flow;
  if (!flow) return;
  flow.name = $('#ff-name').value.trim();
  flow.command = $('#ff-command').value.trim().toLowerCase();
  const button = $('#ff-save');
  button.disabled = true;
  try {
    const data = await api('/flows', { method: 'POST', body: { flow } });
    state.flow = data.flow;
    state.dirty = false;
    markDirty(false);
    await loadFlows();
    setFlow(data.flow, true);
    const warnings = data.warnings || data.flow.warnings || [];
    notice(warnings.length ? `Сохранено с замечаниями: ${warnings.join(' · ')}` : '', warnings.length > 0);
    if (!state.history.length) loadHistory(data.flow.id);
    toast(`Сохранено · ${data.flow.id}${data.flow.command ? ` · @flow/${data.flow.command}` : ''}`);
  } catch (error) {
    notice(`Не сохранено: ${error.message}`, true);
    toast(error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function validateFlow() {
  try {
    const flow = { ...state.flow, name: $('#ff-name').value.trim(), command: $('#ff-command').value.trim() };
    const data = await api('/validate', { method: 'POST', body: { flow } });
    if (data.ok) {
      notice((data.warnings || []).join(' · '));
      toast(`Схема корректна · ${data.nodes} блоков, ${data.edges} связей`);
    } else {
      const issue = data.issues?.[0] || data.error || 'Ошибка схемы';
      notice(`Проверка схемы: ${issue}`, true);
      toast(issue, true);
    }
  } catch (error) {
    toast(error.message, true);
  }
}

/* ── run panel ──────────────────────────────────────────────────────── */
function runStatusLabel(run) {
  return {
    running: 'идёт', waiting: 'ждёт ответа', done: 'готово', failed: 'ошибка', cancelled: 'отменён',
  }[run.status] || run.status;
}

function renderRuns() {
  const box = $('#ff-steps');
  if (!box) return;
  const run = state.run;
  $('#ff-run-status').textContent = run ? `${runStatusLabel(run)} · ${run.id}` : 'нет прогона';
  $('#ff-run-status').className = `ff-run-status ${run?.status || ''}`;
  $('#ff-history').innerHTML = '<option value="">Выберите прогон</option>' + state.history.map(row =>
    `<option value="${esc(row.id)}">${esc(new Date(row.startedAt).toLocaleString('ru-RU'))} · ${esc(runStatusLabel(row))} · ${esc(row.id)}</option>`).join('');
  $('#ff-history').value = run?.id || '';
  $('#ff-cancel').disabled = !['running','waiting'].includes(run?.status);
  $('#ff-retry').hidden = !(run?.revision && run.status === 'failed');
  const agents = (run?.steps || []).filter(step => step.sessionId);
  const partial = agents.some(s => s.tokenSource === 'unverified' || (s.tokens?.cache_read || 0) > (s.tokens?.input || 0));
  const hits = agents.reduce((n, step) => n + (step.tokens?.cache_read || 0), 0);
  const total = agents.reduce((n, step) => n + (step.tokens?.input || 0), 0);
  $('#ff-metrics').hidden = !agents.length;
  $('#ff-metrics').textContent = `Вызовы ${agents.length} · Сессии ${new Set(agents.map(s => s.sessionId)).size} · Из кэша ${partial ? 'неполные данные' : total ? (100*hits/total).toFixed(1)+'%' : '—'}`;
  if (!run) {
    box.innerHTML = '<p class="ff-note">Запустите цепочку, чтобы увидеть шаги, контракты и маршруты.</p>';
    $('#ff-pending').hidden = true;
    $('#ff-result').hidden = true;
    return;
  }
  const open = $$('.ff-step > details', box).map(d => d.open);
  box.innerHTML = (run.steps || []).map(step => {
    const route = step.route || {};
    const arrow = route.to ? `${route.feedback ? '↶' : '→'} ${esc(route.to)}` : '';
    return `<article class="ff-step ${esc(step.status)}">
      <header><span class="ff-step-index">${step.index}</span>
        <strong>${esc(step.node)}</strong>
        <span class="ff-step-kind">${esc(SYMBOLS[step.kind] || step.kind)}</span>
        <span class="ff-step-route">${arrow}</span>
        ${step.sessionId ? `<span class="ff-step-session" title="${esc(step.sessionId)}">${esc(step.sessionId.slice(-8))}</span>` : ''}
        <span class="ff-step-status">${esc(step.status)}</span></header>
      ${step.kind === 'agent' ? `<div class="ff-step-meta">${esc(step.model || step.profile)}
        ${step.resumed ? ` · <b>↶ с шага ${esc(step.previousStep)}</b>` : ''}
        ${step.durationMs ? ` · ${(step.durationMs/1000).toFixed(1)} с` : ''}
        ${step.tokens?.input ? ` · кэш ${esc(step.tokens.cache_read || 0)}/${esc(step.tokens.input)}` : ''}</div>` : ''}
      <details ${open[step.index-1] ? 'open' : ''}><summary>Input / Output</summary>
        <div class="ff-step-io">
          <div><small>Input</small><pre>${esc(JSON.stringify(step.input, null, 1) || '')}</pre></div>
          <div><small>Output</small><pre>${esc(JSON.stringify(step.output, null, 1) || '')}</pre></div>
        </div>
        ${step.text && step.text !== JSON.stringify(step.output) ? `<details class="ff-nested"><summary>Ответ агента</summary><pre class="ff-text">${esc(step.text.slice(0, 6000))}</pre></details>` : ''}
        ${step.error ? `<p class="ff-error">${esc(step.error)}</p>` : ''}
      </details>
    </article>`;
  }).join('') || '<p class="ff-note">Первый блок ещё выполняется…</p>';

  const pendingBox = $('#ff-pending');
  pendingBox.hidden = !run.pending;
  const questionId = run.pending ? run.id + '/' + run.pending.stepIndex : '';
  if (run.pending && pendingBox.dataset.question !== questionId) {
    const pendingNode = run.pending;
    pendingBox.innerHTML = `<h3>${esc(pendingNode.node)} · ${pendingNode.mode === 'permission' ? 'разрешение' : pendingNode.mode === 'approval' ? 'согласование' : 'комментарий'}</h3>
      <p class="ff-note">${esc(pendingNode.prompt || '')}</p>
      <p>${esc(pendingNode.input?.questions || pendingNode.input?.result || pendingNode.input?.plan || '')}</p>
      <details><summary>Все данные шага</summary><pre>${esc(JSON.stringify(pendingNode.input, null, 1))}</pre></details>
      ${pendingNode.mode === 'permission'
      ? `<div class="ff-row"><button class="ff-btn primary" data-answer='{"approved":true}'>Разрешить один раз</button>
         <button class="ff-btn danger" data-answer='{"approved":false}'>Отменить прогон</button></div>`
      : pendingNode.mode === 'approval'
      ? `<div class="ff-row"><button class="ff-btn primary" data-answer='{"approved":true,"comment":""}'>Согласовать</button>
         <button class="ff-btn danger" data-answer='{"approved":false,"comment":""}'>На доработку</button></div>
         <textarea id="ff-answer-comment" rows="2" placeholder="Комментарий (необязательно)"></textarea>`
      : '<textarea id="ff-answer-comment" rows="3" placeholder="Ваш ответ агенту"></textarea><div class="ff-row"><button class="ff-btn primary" data-answer="text">Отправить</button></div>'}`;
  }
  pendingBox.dataset.question = questionId;
  const resultBox = $('#ff-result');
  resultBox.hidden = !run.result && !run.error;
  if (run.result) resultBox.innerHTML = `<h3>Итог</h3><pre>${esc(run.result.answer || JSON.stringify(run.result, null, 1))}</pre>`;
  else if (run.error) resultBox.innerHTML = `<h3 class="bad">Ошибка</h3><p class="ff-error">${esc(run.error)}</p>`;
}

function receiveRun(run) {
  const prior = state.run;
  state.run = run;
  const row = state.history.find(item => item.id === run.id);
  if (row) row.status = run.status;
  else state.history.unshift({id: run.id, startedAt: run.startedAt, status: run.status});
  if (prior?.id !== run.id || prior.status !== run.status || prior.steps.length !== run.steps.length ||
      prior.steps.at(-1)?.status !== run.steps.at(-1)?.status) renderRuns();
}

async function loadHistory(flowId) {
  const epoch = state.epoch;
  try {
    const data = await api('/runs?limit=100&flowId=' + encodeURIComponent(flowId));
    if (epoch !== state.epoch || flowId !== state.flow?.id) return;
    state.history = (data.runs || []).filter(r => r.flowId === flowId);
    selectRun(state.history[0]?.id);
  } catch (error) { toast(error.message, true); }
}

function selectRun(id) {
  ++state.epoch;
  clearTimeout(state.poll);
  state.run = null;
  renderRuns();
  if (id) pollRun(id, state.epoch);
}

async function startRun() {
  if (!state.flow || $('#ff-run').disabled) return;
  const input = $('#ff-run-input').value;
  $('#ff-run').disabled = true;
  try {
    if (state.dirty || !state.flow.id) await saveFlow();
    if (state.dirty || !state.flow.id) return;
    const flowId = state.flow.id;
    const data = await api('/runs', { method: 'POST', body: { flowId, input } });
    if (state.flow?.id !== flowId) return;
    ++state.epoch;
    clearTimeout(state.poll);
    receiveRun(data.run);
    pollRun(data.run.id, state.epoch);
    toast('Прогон запущен');
  } catch (error) { toast(error.message, true); }
  finally { $('#ff-run').disabled = false; }
}

async function pollRun(runId, epoch) {
  if (epoch !== state.epoch) return;
  clearTimeout(state.poll);
  let delay = 4000;
  try {
    const data = await api(`/runs/${encodeURIComponent(runId)}`);
    if (epoch !== state.epoch || data.run.flowId !== state.flow?.id) return;
    receiveRun(data.run);
    if (!['running', 'waiting'].includes(data.run.status)) return;
    if (data.run.status === 'running') delay = 1500;
  } catch (error) {
    if (epoch !== state.epoch) return;
    setApiStatus(error.message, true);
  }
  state.poll = setTimeout(() => pollRun(runId, epoch), delay);
}

async function changeRun(action, body) {
  if (!state.run || state.busy) return;
  const id = state.run.id;
  const epoch = ++state.epoch;
  clearTimeout(state.poll);
  state.busy = true;
  const buttons = $$('#ff-pending button, #ff-retry, #ff-cancel').filter(b => !b.disabled);
  buttons.forEach(b => b.disabled = true);
  try {
    const data = await api(`/runs/${encodeURIComponent(id)}/${action}`, {method: 'POST', body});
    if (epoch === state.epoch) receiveRun(data.run);
  } catch (error) { toast(error.message, true); }
  finally {
    state.busy = false;
    buttons.forEach(b => b.disabled = false);
    $('#ff-cancel').disabled = !['running','waiting'].includes(state.run?.status);
    pollRun(id, epoch);
  }
}

/* ── diagram ────────────────────────────────────────────────────────── */
async function showDiagram() {
  if (!state.flow?.id) {
    toast('Сначала сохраните цепочку', true);
    return;
  }
  try {
    const query = state.run ? `?run=${encodeURIComponent(state.run.id)}` : '';
    const data = await api(`/flows/${encodeURIComponent(state.flow.id)}/svg${query}`);
    modal({
      title: `Диаграмма · ${state.flow.name}`,
      body: `<div class="ff-diagram">${data.svg}</div>
             <p class="ff-note">Экспорт: <a href="${BASE}/flows/${encodeURIComponent(state.flow.id)}/export${query}" target="_blank" rel="noopener">открыть HTML</a></p>`,
      submitLabel: 'Закрыть',
      wide: true,
      onSubmit: () => {},
    });
  } catch (error) {
    toast(error.message, true);
  }
}

/* ── wiring ─────────────────────────────────────────────────────────── */
function bind() {
  $('#ff-save').addEventListener('click', saveFlow);
  $('#ff-validate').addEventListener('click', validateFlow);
  $('#ff-run').addEventListener('click', startRun);
  $('#ff-diagram').addEventListener('click', showDiagram);
  $('#ff-cancel').addEventListener('click', () => changeRun('cancel'));
  $('#ff-history').addEventListener('change', event => selectRun(event.target.value));
  $('#ff-retry').addEventListener('click', () => {
    const id = state.run?.id;
    confirmDialog('Повторить шаг?', 'Агент может повторить уже выполненные действия с файлами.', 'Повторить',
      () => { if (state.run?.id === id) changeRun('retry'); });
  });
  $('#ff-name').addEventListener('input', event => { state.flow.name = event.target.value; markDirty(); });
  $('#ff-command').addEventListener('input', event => {
    state.flow.command = event.target.value;
    updateCommandHint();
    markDirty();
  });
  $('#ff-reset').addEventListener('click', () => {
    const current = state.flows.find(flow => flow.id === state.flow.id);
    if (current) openFlow(current.id);
  });
  $('#ff-new').addEventListener('click', async () => {
    const data = await api('/template?kind=blank');
    setFlow({ ...data.flow, id: undefined, command: '' }, true);
    state.dirty = true;
    markDirty(true);
  });
  $('#ff-template').addEventListener('click', async () => {
    const data = await api('/template?kind=branch');
    setFlow({ ...data.flow, id: undefined, command: '' }, true);
    state.dirty = true;
    markDirty(true);
  });
  $('#ff-flow-list').addEventListener('click', async event => {
    const open = event.target.closest('[data-open]');
    const duplicate = event.target.closest('[data-duplicate]');
    const remove = event.target.closest('[data-delete]');
    try {
      if (open) await openFlow(open.dataset.open);
      if (duplicate) {
        const data = await api(`/flows/${encodeURIComponent(duplicate.dataset.duplicate)}`);
        const copy = { ...data.flow, id: undefined, name: `${data.flow.name} (копия)`, command: '' };
        setFlow(copy, true);
        state.dirty = true;
        markDirty(true);
      }
      if (remove) {
        const flow = state.flows.find(item => item.id === remove.dataset.delete);
        confirmDialog('Удалить цепочку?', `${flow?.name || ''} будет удалена.`, 'Удалить', async () => {
          await api(`/flows/${encodeURIComponent(remove.dataset.delete)}`, { method: 'DELETE' });
          await loadFlows();
          if (state.flow?.id === remove.dataset.delete) {
            const first = state.flows[0];
            if (first) await openFlow(first.id);
            else {
              const data = await api('/template?kind=blank');
              setFlow({ ...data.flow, id: undefined, command: '' }, true);
            }
          }
          toast('Удалено');
        });
      }
    } catch (error) {
      toast(error.message, true);
    }
  });
  $('#ff-pending').addEventListener('click', event => {
    const button = event.target.closest('[data-answer]');
    if (!button) return;
    const comment = $('#ff-answer-comment')?.value || '';
    let answer;
    try {
      answer = button.dataset.answer === 'text' ? { text: comment } : JSON.parse(button.dataset.answer);
    } catch {
      answer = { text: comment };
    }
    if (answer && typeof answer === 'object' && 'approved' in answer) answer.comment = comment;
    if (!('approved' in answer) && !comment.trim()) return toast('Введите ответ', true);
    changeRun('answer', {answer, stepIndex: state.run?.pending?.stepIndex});
  });
  document.addEventListener('keydown', event => {
    if ((event.ctrlKey || event.metaKey) && event.key === 's') {
      event.preventDefault();
      saveFlow();
    }
  });
  window.addEventListener('beforeunload', event => {
    if (state.dirty) {
      event.preventDefault();
      event.returnValue = '';
    }
  });
  window.addEventListener('resize', () => builder.size());
}

async function boot() {
  bind();
  try {
    const [flows, agents] = await Promise.all([api('/flows'), api('/agents')]);
    state.flows = flows.flows || [];
    state.profiles = agents.profiles || [];
    builder.profiles = state.profiles;
    $('#ff-agents').textContent = state.profiles.length
      ? `боты: ${state.profiles.map(profile => profile.id).join(', ')}`
      : 'бот: default';
    renderFlowList();
    if (state.flows.length) await openFlow(state.flows[0].id);
    else {
      const data = await api('/template?kind=branch');
      setFlow({ ...data.flow, id: undefined, command: '' }, true);
      state.dirty = true;
      markDirty(true);
    }
    renderRuns();
  } catch (error) {
    $('#ff-flow-list').innerHTML = `<li class="ff-empty-list">Ошибка: ${esc(error.message)}</li>`;
  }
  if (FRAMED) window.parent.postMessage({ type: 'ff-ready' }, '*');
}

boot();
