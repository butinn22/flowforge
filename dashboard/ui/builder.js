/* FlowForge canvas builder — port of the OMP Workbench pipeline builder.
 * Blocks are absolutely positioned on a pannable stage; 4×4 slots per side act as
 * Input/Output ports. Wires are cubic Béziers between ports, feedback wires dashed. */

import { $, esc, field, input, pretty, readJSON, select, textarea, modal, toast } from './dialog.js';

const SIDES = ['top', 'right', 'bottom', 'left'];
const SIDE_NAMES = { top: 'сверху', right: 'справа', bottom: 'снизу', left: 'слева' };
const SYMBOLS = { enter: 'USER ENTER', result: 'USER RESULT', agent: 'АГЕНТ', mixer: 'MIXER' };
const W = 202;
const H = 96;
const EDGE_OPS = { always: 'Всегда', eq: 'Поле равно', neq: 'Поле не равно', exists: 'Поле существует', else: 'Иначе' };
const ENTER_MODES = { start: 'Вход из чата или окна запуска', comment: 'Запросить комментарий', approval: 'Запросить согласование' };
const EFFORTS = ['', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'];

const newId = () => `block-${(crypto.randomUUID?.() || Math.random().toString(16).slice(2, 10)).slice(0, 8)}`;
const ports = () => SIDES.flatMap(side => [1, 2, 3, 4].map(number => `${side}:${number}`));
const direction = port => String(port).split(':')[0];

function point(node, port) {
  const [side, num] = String(port).split(':');
  const ratio = Math.min(0.95, Math.max(0.05, Number(num) / 5 || 0.4));
  return ({
    top: [node.x + W * ratio, node.y, 0, -1],
    bottom: [node.x + W * ratio, node.y + H, 0, 1],
    left: [node.x, node.y + H * ratio, -1, 0],
    right: [node.x + W, node.y + H * ratio, 1, 0],
  })[side] || [node.x + W, node.y + H / 2, 1, 0];
}

function tracePath(flow) {
  const index = new Map(flow.nodes.map(node => [node.id, node]));
  return flow.edges.map((edge, i) => {
    const from = index.get(edge.from);
    const to = index.get(edge.to);
    if (!from || !to) return '';
    const [x, y, a, b] = point(from, edge.fromPort);
    const [u, v, c, d] = point(to, edge.toPort);
    const reach = Math.max(43, Math.min(190, (Math.abs(x - u) + Math.abs(y - v)) * 0.43));
    const controls = [x + a * reach, y + b * reach, u + c * reach, v + d * reach];
    const path = `M ${x} ${y} C ${controls.join(' ')} ${u} ${v}`;
    const condition = edge.condition?.op;
    const raw = edge.comment || (condition === 'else' ? 'Иначе' : edge.feedback ? 'Возврат' : 'Связь');
    const label = `${raw.length > 22 ? `${raw.slice(0, 21)}…` : raw}${edge.instruction ? ' ✎' : ''}`;
    const at = t => {
      const s = 1 - t;
      return [
        s ** 3 * x + 3 * s * s * t * controls[0] + 3 * s * t * t * controls[2] + t ** 3 * u,
        s ** 3 * y + 3 * s * s * t * controls[1] + 3 * s * t * t * controls[3] + t ** 3 * v,
      ];
    };
    const [lx, ly] = [0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8]
      .map(at)
      .find(([cx, cy]) => !flow.nodes.some(node =>
        cx + label.length * 3.4 > node.x && cx - label.length * 3.4 < node.x + W && cy > node.y && cy - 19 < node.y + H)) || at(0.5);
    return `<g class="ff-edge ${edge.feedback ? 'feedback' : ''}" data-node="edge" data-key="${i}">`
      + `<title>${esc(`${from.name} → ${to.name}${raw ? ` · ${raw}` : ''}`)}</title>`
      + `<path class="ff-edge-hit" d="${path}"/>`
      + `<path class="ff-edge-stroke" d="${path}" marker-end="url(#ff-tip${edge.feedback ? '-return' : ''})"/>`
      + (label ? `<text x="${lx}" y="${ly - 9}" text-anchor="middle">${esc(label)}</text>` : '')
      + '</g>';
  }).join('');
}

function contractBlock(label, name, value) {
  return `<details class="ff-contract" ${value ? 'open' : ''}><summary>${esc(label)}</summary>`
    + field('JSON Schema', textarea(name, pretty(value), '{"type":"object","properties":{"text":{"type":"string"}}}', 'rows="5" spellcheck="false"'))
    + `<div class="ff-contract-tools">
        <input data-prop-name placeholder="Имя поля" aria-label="Имя поля" pattern="[A-Za-z_][A-Za-z0-9_-]*">
        <select data-prop-type aria-label="Тип поля">${['string', 'number', 'integer', 'boolean', 'object', 'array']
      .map(type => `<option value="${type}">${type}</option>`).join('')}</select>
        <label class="ff-check"><input type="checkbox" data-prop-required checked> Обязательное</label>
        ${name === 'outputSchema' ? '<label class="ff-check"><input type="checkbox" data-copy-input> Из Input без изменений</label>' : ''}
        <button type="button" class="ff-btn secondary" data-add-property="${esc(name)}">+ Поле</button>
      </div></details>`;
}

function wireContractForm(form) {
  form.addEventListener('click', event => {
    const button = event.target.closest('[data-add-property]');
    if (!button) return;
    const shell = button.closest('.ff-contract-tools');
    const name = shell.querySelector('input[data-prop-name]').value.trim();
    const area = form.elements[button.dataset.addProperty];
    const error = $('#ff-dialog-error', form);
    if (!/^[A-Za-z_][A-Za-z0-9_-]{0,79}$/.test(name) || ['__proto__', 'constructor', 'prototype'].includes(name)) {
      shell.querySelector('input[data-prop-name]').focus();
      return;
    }
    try {
      const data = JSON.parse(area.value || '{}') || { type: 'object' };
      const required = new Set((data.required || []).filter(key => key !== name));
      if (shell.querySelector('input[data-prop-required]').checked) required.add(name);
      area.value = pretty({
        ...data,
        type: 'object',
        properties: { ...(data.properties || {}), [name]: { type: shell.querySelector('select[data-prop-type]').value,
            ...(shell.querySelector('[data-copy-input]')?.checked ? {'x-flowforge-from-input':true} : {}) } },
        required: [...required],
      });
      shell.querySelector('input[data-prop-name]').value = '';
    } catch {
      error.hidden = false;
      error.textContent = 'JSON Schema · проверьте синтаксис JSON';
    }
  });
}

export class Builder {
  constructor({ root, profiles = [], notify = toast, onDirty = () => {} }) {
    this.root = root;
    this.profiles = profiles;
    this.notify = notify;
    this.onDirty = onDirty;
    this.flow = { nodes: [], edges: [] };
    this.zoom = 1;
    this.picked = null;
    this.drag = null;
    this.gesture = null;
    this.suppressClick = false;
    this.wrap = $('.ff-viewport', root);
    this.stage = $('.ff-stage', root);
    this.extent = $('.ff-extent', root);
    this.surface = $('.ff-nodes', root);
    this.bind();
  }

  setFlow(flow) {
    this.flow = flow;
    this.picked = null;
    this.paint();
    this.fit();
  }

  changed() {
    this.onDirty();
  }

  /* ── geometry ─────────────────────────────────────────────────────── */
  bounds() {
    return [
      Math.max(820, ...this.flow.nodes.map(node => node.x + W + 65)),
      Math.max(360, ...this.flow.nodes.map(node => node.y + H + 54)),
    ];
  }

  size() {
    const [w, h] = this.bounds();
    Object.assign(this.stage.style, { width: `${w}px`, height: `${h}px`, transform: `scale(${this.zoom})` });
    Object.assign(this.extent.style, { width: `${w * this.zoom}px`, height: `${h * this.zoom}px` });
  }

  fit() {
    if (!this.wrap) return;
    this.zoom = Math.max(0.45, Math.min(1, (this.wrap.clientWidth - 24) / this.bounds()[0]));
    this.size();
    this.wrap.scrollTo(0, 0);
  }

  zoomBy(delta) {
    this.zoom = Math.min(1.6, Math.max(0.45, this.zoom + delta));
    this.size();
  }

  nodeById(id) {
    return this.flow.nodes.find(node => node.id === id);
  }

  portRole(node, port) {
    return node.ports?.[port]?.direction
      || (this.flow.edges.some(edge => edge.from === node.id && edge.fromPort === port) ? 'out'
        : this.flow.edges.some(edge => edge.to === node.id && edge.toPort === port) ? 'in' : '');
  }

  /* ── paint ────────────────────────────────────────────────────────── */
  paint() {
    if (!this.surface) return;
    this.size();
    // Every interpolated value below passes through esc() (attribute-safe, quote-escaped),
    // so this innerHTML is built from trusted markup plus escaped user text only.
    this.surface.innerHTML = this.flow.nodes.map(node => {
      const profile = this.profiles.find(item => item.id === node.agentId);
      const spec = node.kind === 'agent'
        ? [node.agentId || 'default', node.modelId || (profile && profile.model) || '', node.effort || (profile && profile.effort) || '']
          .filter(Boolean).join(' · ')
        : node.kind === 'enter' ? ENTER_MODES[node.mode] || '' : '';
      const contracts = [node.inputSchema && 'Input', node.outputSchema && 'Output'].filter(Boolean).join(' → ');
      return `<article class="ff-block ${node.kind}" data-block="${esc(node.id)}" style="left:${node.x}px;top:${node.y}px">
        <button type="button" data-node="node" data-key="${esc(node.id)}" class="ff-node-button" aria-label="Настроить ${esc(node.name)}">
          <small>${SYMBOLS[node.kind] || node.kind}${contracts ? ` · ${contracts}` : ''}</small>
          <strong>${esc(node.name)}</strong><span>${esc(spec)}</span>
        </button>
        ${ports().map(port => {
        const role = this.portRole(node, port);
        return `<button type="button" class="ff-port ${direction(port)} ${role}${this.picked?.node === node.id && this.picked.port === port ? ' picked' : ''}"
            style="--slot:${Number(port.at(-1)) / 5}" data-node="port" data-key="${esc(node.id)}" data-port="${port}"
            aria-label="${esc(`${node.name} · ${role === 'in' ? 'Input ' : role === 'out' ? 'Output ' : 'Порт '}${SIDE_NAMES[direction(port)]} ${port.at(-1)}`)}"
            title="${esc(`${port} · ${role === 'in' ? 'Input' : role === 'out' ? 'Output' : 'Свободен'}`)}"></button>`;
      }).join('')}
      </article>`;
    }).join('');
    this.drawWires();
    const count = $('#ff-edge-count', this.root);
    if (count) count.textContent = this.flow.edges.length;
    const list = $('#ff-edge-list', this.root);
    if (list) {
      list.innerHTML = this.flow.edges.map((edge, index) => {
        const from = this.nodeById(edge.from);
        const to = this.nodeById(edge.to);
        if (!from || !to) return '';
        return `<button type="button" class="ff-btn ghost" data-node="edge" data-key="${index}">`
          + `${esc(`${from.name} ${edge.fromPort} ${edge.feedback ? '↶' : '→'} ${to.name} ${edge.toPort}`)}`
          + `${edge.comment ? ` · ${esc(edge.comment)}` : ''}</button>`;
      }).join('');
    }
    const hint = $('#ff-hint', this.root);
    if (hint) {
      hint.textContent = this.picked
        ? 'Выберите Input следующего блока. Esc отменяет выбор.'
        : 'Потяните провод из порта. Нажмите на блок или стрелку, чтобы настроить.';
    }
  }

  drawWires() {
    const traces = $('#ff-traces', this.root);
    if (traces) traces.innerHTML = tracePath(this.flow);
    const grips = $('#ff-grips', this.root);
    if (!grips) return;
    const used = new Map();
    grips.innerHTML = this.flow.edges.flatMap((wire, index) => ['from', 'to'].map(end => {
      const port = wire[`${end}Port`];
      const key = `${wire[end]}/${port}`;
      const repeat = used.get(key) || 0;
      used.set(key, repeat + 1);
      const node = this.nodeById(wire[end]);
      if (!node) return '';
      const [x, y, a, b] = point(node, port);
      const offset = 15 + 11 * repeat;
      return `<circle class="ff-grip ${end}${wire.feedback ? ' feedback' : ''}" data-edge-end="${end}" data-edge-index="${index}" `
        + `cx="${x + a * offset}" cy="${y + b * offset}" r="6"><title>`
        + `${esc(`${end === 'from' ? 'Перенести Output · ' : 'Перенести Input · '}${this.nodeById(wire.from)?.name} → ${this.nodeById(wire.to)?.name}`)}`
        + `</title></circle>`;
    })).join('');
  }

  release(nodeId, port, end) {
    const node = this.nodeById(nodeId);
    if (node?.ports?.[port] && !this.flow.edges.some(row => row[end] === nodeId && row[`${end}Port`] === port)) {
      delete node.ports[port];
    }
  }

  assignPort(nodeId, port, role, fallback) {
    const node = this.nodeById(nodeId);
    node.ports = { ...(node.ports || {}), [port]: { direction: role, schema: node.ports?.[port]?.schema || fallback } };
  }

  removeEdge(row) {
    const index = this.flow.edges.indexOf(row);
    if (index >= 0) this.flow.edges.splice(index, 1);
    this.release(row.from, row.fromPort, 'from');
    this.release(row.to, row.toPort, 'to');
  }

  coords(event) {
    const box = this.stage.getBoundingClientRect();
    return [(event.clientX - box.left) / this.zoom, (event.clientY - box.top) / this.zoom];
  }

  crosses(from, to, ignore) {
    const reached = new Set([to]);
    for (const node of reached) {
      for (const edge of this.flow.edges) {
        if (edge !== ignore && !edge.feedback && edge.from === node) reached.add(edge.to);
      }
    }
    return reached.has(from);
  }

  gestureTarget(event) {
    const item = document.elementFromPoint(event.clientX, event.clientY)?.closest('[data-port]');
    if (!item || !this.root.contains(item)) return null;
    if (item.dataset.node !== 'port') return null;
    const node = this.nodeById(item.dataset.key);
    const port = item.dataset.port;
    if (!node) return null;
    const wanted = this.gesture.end === 'from' ? 'out' : 'in';
    if (node.id === this.gesture.fixed.node) return null;
    if (wanted === 'in' && node.kind === 'enter' && node.mode === 'start') return null;
    if (wanted === 'out' && node.kind === 'result') return null;
    const role = this.portRole(node, port);
    return !role || role === wanted ? { node: node.id, port, item } : null;
  }

  newBlock(kind, position, dropped) {
    return {
      id: newId(), kind, name: SYMBOLS[kind], ...position,
      ...(kind === 'agent' ? { agentId: this.profiles[0]?.id || 'default', prompt: 'Выполни задачу из Input (JSON) и верни результат.' } : {}),
      ...(kind === 'enter' ? { mode: 'comment', prompt: '' } : {}),
      ...(kind === 'mixer' ? {} : {}),
    };
  }

  place() {
    const occupancy = (x, y) => this.flow.nodes.some(node => Math.abs(node.x - x) < W + 36 && Math.abs(node.y - y) < H + 48);
    for (let i = 0; i < 60; i++) {
      const x = 44 + 281 * (i % 4);
      const y = 62 + 191 * Math.floor(i / 4);
      if (!occupancy(x, y)) return { x, y };
    }
    return { x: 44, y: 550 };
  }

  /* ── events ───────────────────────────────────────────────────────── */
  bind() {
    const root = this.root;
    root.addEventListener('pointerdown', event => {
      if (event.button !== 0 || this.gesture) return;
      const palette = event.target.closest('[data-node="add"]');
      const port = event.target.closest('[data-port]');
      const grip = event.target.closest('[data-edge-end]');
      const control = palette || port || grip;
      if (!control) return;
      const common = { pointer: event.pointerId, control, x: event.clientX, y: event.clientY };
      if (palette) this.gesture = { ...common, kind: palette.dataset.key };
      if (grip) {
        const wire = this.flow.edges[Number(grip.dataset.edgeIndex)];
        const end = grip.dataset.edgeEnd;
        const fixed = end === 'from' ? 'to' : 'from';
        this.gesture = { ...common, wire, end, fixed: { node: wire[fixed], port: wire[`${fixed}Port`] } };
      }
      if (port) {
        const node = this.nodeById(port.dataset.key);
        if (!node) return;
        const incoming = this.flow.edges.filter(row => row.to === node.id && row.toPort === port.dataset.port);
        if (incoming.length === 1) {
          const wire = incoming[0];
          this.gesture = { ...common, wire, end: 'to', fixed: { node: wire.from, port: wire.fromPort } };
        } else {
          const role = this.portRole(node, port.dataset.port);
          const startInput = role === 'in' || node.kind === 'result';
          this.gesture = { ...common, end: startInput ? 'from' : 'to', fixed: { node: node.id, port: port.dataset.port } };
        }
      }
      control.setPointerCapture?.(event.pointerId);
    });

    root.addEventListener('pointermove', event => {
      if (!this.gesture || this.gesture.pointer !== event.pointerId) return;
      if (!this.gesture.moved && Math.hypot(event.clientX - this.gesture.x, event.clientY - this.gesture.y) < 5) return;
      this.gesture.moved = true;
      const [x, y] = this.coords(event);
      if (this.gesture.kind) {
        const ghost = $('#ff-ghost', root);
        ghost.textContent = SYMBOLS[this.gesture.kind];
        ghost.hidden = false;
        ghost.style.left = `${x - W / 2}px`;
        ghost.style.top = `${y - H / 2}px`;
        return;
      }
      this.gesture.hover?.classList.remove('drop');
      const target = this.gestureTarget(event);
      this.gesture.hover = target?.item;
      this.gesture.hover?.classList.add('drop');
      const anchor = this.gesture.fixed;
      const node = this.nodeById(anchor.node);
      if (!node) return;
      const [u, v, a, b] = point(node, anchor.port);
      const targetNode = target ? this.nodeById(target.node) : null;
      const next = target && targetNode ? point(targetNode, target.port) : [x, y, 0, 0];
      const bend = Math.max(42, Math.min(140, Math.hypot(u - x, v - y) * 0.45));
      $('#ff-rubber', root).setAttribute('d',
        `M ${u} ${v} C ${[u + a * bend, v + b * bend, next[0] + next[2] * bend, next[1] + next[3] * bend, next[0], next[1]].join(' ')}`);
    });

    root.addEventListener('pointerup', event => this.endGesture(event));
    root.addEventListener('pointercancel', event => this.endGesture(event, true));

    root.addEventListener('click', event => {
      const control = event.target.closest('[data-node],[data-action]');
      if (!control || this.suppressClick) return;
      const { node: kind, key, port, action } = control.dataset;
      if (kind === 'node') this.editNode(this.nodeById(key));
      if (kind === 'port') this.usePort(key, port);
      if (kind === 'edge') this.editEdge(Number(key));
      if (kind === 'add') {
        if (this.flow.nodes.length >= 40) return this.notify('Допустимо до 40 блоков', true);
        this.editNode(this.newBlock(key, this.place(), false), true);
      }
      if (action === 'fit') this.fit();
      if (action === 'zoom') this.zoomBy(Number(control.dataset.step || 1));
    });

    root.addEventListener('keydown', event => {
      if (event.key !== 'Escape') return;
      if (this.gesture) this.endGesture(event, true);
      if (this.picked) {
        event.preventDefault();
        this.picked = null;
        this.paint();
      }
    });

    const surface = this.surface;
    surface.addEventListener('pointerdown', event => {
      const handle = event.target.closest('.ff-node-button');
      if (!handle || event.button !== 0) return;
      const node = this.nodeById(handle.parentElement.dataset.block);
      if (!node) return;
      this.drag = { node, handle, x: node.x, y: node.y, startX: event.clientX, startY: event.clientY, moved: false };
      handle.setPointerCapture(event.pointerId);
    });
    surface.addEventListener('pointermove', event => {
      if (!this.drag) return;
      const dx = (event.clientX - this.drag.startX) / this.zoom;
      const dy = (event.clientY - this.drag.startY) / this.zoom;
      if (!this.drag.moved && Math.hypot(dx, dy) < 6) return;
      this.drag.moved = true;
      this.drag.node.x = Math.min(8000, Math.max(28, Math.round(this.drag.x + dx)));
      this.drag.node.y = Math.min(8000, Math.max(28, Math.round(this.drag.y + dy)));
      const block = this.drag.handle.closest('.ff-block');
      block.style.left = `${this.drag.node.x}px`;
      block.style.top = `${this.drag.node.y}px`;
      this.drawWires();
    });
    const drop = () => {
      if (!this.drag) return;
      if (this.drag.moved) {
        this.suppressClick = true;
        setTimeout(() => { this.suppressClick = false; }, 0);
        this.changed();
        this.size();
      }
      this.drag = null;
    };
    surface.addEventListener('pointerup', drop);
    surface.addEventListener('pointercancel', drop);
  }

  endGesture(event, cancelled = false) {
    if (!this.gesture) return;
    if (event.pointerId != null && this.gesture.pointer !== event.pointerId) return;
    const current = this.gesture;
    const target = current.fixed && !cancelled ? this.gestureTarget(event) : null;
    this.gesture = null;
    current.hover?.classList.remove('drop');
    $('#ff-rubber', this.root).removeAttribute('d');
    $('#ff-ghost', this.root).hidden = true;
    if (!current.moved || cancelled) return;
    this.suppressClick = true;
    setTimeout(() => { this.suppressClick = false; }, 0);
    if (current.kind) {
      if (!this.wrap.contains(document.elementFromPoint(event.clientX, event.clientY))) return;
      if (this.flow.nodes.length >= 40) return this.notify('Допустимо до 40 блоков', true);
      const [x, y] = this.coords(event);
      this.flow.nodes.push(this.newBlock(current.kind, {
        x: Math.min(8000, Math.max(28, Math.round(x - W / 2))),
        y: Math.min(8000, Math.max(28, Math.round(y - H / 2))),
      }, true));
      this.changed();
      this.paint();
      return;
    }
    if (!target) return;
    const { wire, end, fixed } = current;
    const from = end === 'from' ? target : fixed;
    const to = end === 'to' ? target : fixed;
    if (wire && wire[end] === target.node && wire[`${end}Port`] === target.port) return;
    if (this.flow.edges.some(row => row !== wire && row.from === from.node && row.to === to.node
      && row.fromPort === from.port && row.toPort === to.port)) {
      this.notify('Между этими портами уже есть связь', true);
      return;
    }
    const next = { from: from.node, to: to.node, fromPort: from.port, toPort: to.port };
    if (!wire && this.flow.edges.length >= 200) return this.notify('Допустимо до 200 связей', true);
    const feedback = wire?.feedback || this.crosses(from.node, to.node, wire);
    if (wire) {
      const previousNode = wire[end];
      const previousPort = wire[`${end}Port`];
      this.assignPort(target.node, target.port, end === 'from' ? 'out' : 'in',
        this.nodeById(previousNode)?.ports?.[previousPort]?.schema);
      Object.assign(wire, next, feedback ? { feedback: true, limit: wire.limit || 2 } : {});
      this.release(previousNode, previousPort, end);
    } else {
      this.flow.edges.push({ ...next, ...(feedback ? { feedback: true, limit: 2 } : {}) });
    }
    this.picked = null;
    this.changed();
    this.paint();
  }

  usePort(nodeId, port) {
    const node = this.nodeById(nodeId);
    if (!node) return;
    const role = this.portRole(node, port);
    if (!this.picked) {
      if (role === 'in' || node.kind === 'result') return this.notify('Сначала выберите выход Output', true);
      this.picked = { node: nodeId, port };
      this.paint();
      return;
    }
    if (this.picked.node === nodeId) {
      this.picked = null;
      this.paint();
      return;
    }
    if (role === 'out' || (node.kind === 'enter' && node.mode === 'start')) {
      this.picked = null;
      this.paint();
      return this.notify('Выбранный порт уже работает как Output', true);
    }
    const existing = this.flow.edges.findIndex(edge => edge.from === this.picked.node && edge.to === nodeId
      && edge.fromPort === this.picked.port && edge.toPort === port);
    const draft = {
      from: this.picked.node, to: nodeId, fromPort: this.picked.port, toPort: port,
      feedback: this.crosses(this.picked.node, nodeId), limit: 2, priority: 100,
    };
    this.picked = null;
    this.paint();
    this.editEdge(existing, draft);
  }

  /* ── editors ──────────────────────────────────────────────────────── */
  editNode(node, adding = false) {
    if (!node) return;
    const base = field('Название блока', input('name', node.name, '', 'required maxlength="80"'));
    const profileOptions = Object.fromEntries((this.profiles.length ? this.profiles : [{ id: 'default', name: 'default' }])
      .map(profile => [profile.id, [profile.name && profile.name !== profile.id ? `${profile.name} (${profile.id})` : profile.id,
        profile.model].filter(Boolean).join(' · ')]));
    if (!profileOptions[node.agentId]) profileOptions[node.agentId || 'default'] = node.agentId || 'default';
    const controls = node.kind === 'agent'
      ? field('Бот (профиль Hermes)', select('agentId', profileOptions, node.agentId || 'default'))
      + `<div class="ff-grid3">
          ${field('Модель (пусто — из профиля)', input('modelId', node.modelId, 'deepseek/deepseek-chat', 'maxlength="300"'))}
          ${field('Провайдер', input('provider', node.provider, 'auto', 'maxlength="100"'))}
          ${field('Effort', select('effort', Object.fromEntries(EFFORTS.map(level => [level, level || 'по профилю'])), node.effort || ''))}
        </div>`
      + field('Группа сессии внутри задачи', input('sessionGroup', node.sessionGroup, 'Пусто — своя сессия блока', 'maxlength="60"'),
              'При возврате история сохраняется. Одинаковое имя объединяет блоки с одинаковыми настройками.')
      + `<label class="ff-check"><input type="checkbox" name="confirmBefore" ${node.confirmBefore ? 'checked' : ''}> Запросить разрешение перед каждым запуском блока</label>`
      + field('Наборы инструментов', input('toolsets', node.toolsets, 'По профилю или file,terminal'))
      + `<label class="ff-check"><input type="checkbox" name="isolated" ${node.isolated ? 'checked' : ''}> Без автозагрузки памяти, правил и навыков профиля</label>`
      + field('Инструкции блока', textarea('prompt', node.prompt, 'Как агент должен выполнить этот шаг', 'rows="5" maxlength="20000" required'))
      + field('Рабочая папка (необязательно)', input('cwd', node.cwd, 'C:/work/project', 'maxlength="512"'))
      : node.kind === 'enter'
        ? field('Режим USER ENTER', select('mode', ENTER_MODES, node.mode))
        + field('Вопрос или инструкция пользователю', textarea('prompt', node.prompt, 'Показывается при запросе ввода', 'rows="3" maxlength="4000"'))
        : '';
    const form = modal({
      title: `${SYMBOLS[node.kind]} · ${adding ? 'Новый блок' : node.name}`,
      body: base + controls
        + contractBlock('Контракт Input блока', 'inputSchema', node.inputSchema)
        + (node.kind === 'result' ? '' : contractBlock('Контракт Output блока', 'outputSchema', node.outputSchema)),
      submitLabel: adding ? 'Добавить блок' : 'Применить к блоку',
      wide: true,
      extra: adding ? '' : '<button type="button" class="ff-btn danger" data-remove-block>Удалить блок</button>',
      onSubmit: data => {
        const next = {
          ...node,
          name: String(data.get('name')).trim(),
          inputSchema: readJSON(data, 'inputSchema', 'Input'),
          outputSchema: readJSON(data, 'outputSchema', 'Output'),
        };
        if (!next.name) throw new Error('Введите название блока');
        if (node.kind === 'agent') {
          const prompt = String(data.get('prompt')).trim();
          if (!prompt) throw new Error('Введите инструкцию для агента');
          Object.assign(next, {
            agentId: data.get('agentId'), modelId: String(data.get('modelId') || '').trim(),
            provider: String(data.get('provider') || '').trim(), effort: String(data.get('effort') || ''),
            sessionGroup: String(data.get('sessionGroup') || '').trim(),
            toolsets: String(data.get('toolsets') || '').replace(/\s/g, ''), isolated: data.has('isolated'), confirmBefore: data.has('confirmBefore'),
            prompt, cwd: String(data.get('cwd') || '').trim() || undefined,
          });
        }
        if (node.kind === 'enter') Object.assign(next, { mode: data.get('mode'), prompt: String(data.get('prompt') || '') });
        if (!next.cwd) delete next.cwd;
        if (adding) this.flow.nodes.push(next);
        else Object.assign(node, next);
        this.changed();
        this.paint();
      },
    });
    wireContractForm(form);
    $('[data-remove-block]', form)?.addEventListener('click', () => {
      modal({
        title: 'Удалить блок?',
        body: `<p class="ff-note">${esc(node.name)} и его связи будут удалены из черновика.</p>`,
        submitLabel: 'Удалить блок',
        onSubmit: () => {
          this.flow.nodes = this.flow.nodes.filter(row => row !== node);
          for (const row of this.flow.edges.filter(edge => edge.from === node.id || edge.to === node.id)) this.removeEdge(row);
          this.changed();
          this.paint();
        },
      });
    });
  }

  editEdge(index, draft) {
    const existing = index >= 0 ? this.flow.edges[index] : null;
    const row = existing || draft;
    if (!row) return;
    const from = this.nodeById(row.from);
    const to = this.nodeById(row.to);
    if (!from || !to) return;
    const ops = Object.fromEntries(Object.entries(EDGE_OPS).map(([op, label]) => [op, label]));
    const form = modal({
      title: `${from.name} → ${to.name}`,
      body: `<p class="ff-contract-line">Output ${esc(row.fromPort)} → Input ${esc(row.toPort)}</p>`
        + `<div class="ff-grid2">${field('Условие', select('op', ops, row.condition?.op || 'always'))}
           ${field('Приоритет Mixer', input('priority', row.priority ?? 100, '', 'type="number" min="1" max="999" required'), 'Меньше число — выше приоритет')}</div>`
        + `<div class="ff-grid2" id="ff-condition">${field('Поле Output', input('path', row.condition?.path, 'например review.verdict'))}
           ${field('Значение JSON', input('value', row.condition && 'value' in row.condition ? JSON.stringify(row.condition.value) : '', 'true или "approved"'))}</div>`
        + `<div class="ff-grid2"><label class="ff-check"><input name="feedback" type="checkbox" ${row.feedback ? 'checked' : ''}> Обратная связь</label>
           ${field('Лимит возвратов', input('limit', row.limit ?? 2, '', 'type="number" min="1" max="25"'))}</div>`
        + field('Комментарий над стрелкой', input('comment', row.comment, 'например Проверено', 'maxlength="240"'))
        + field('Дополнительная инструкция', textarea('instruction', row.instruction, 'Передаётся агенту по этой связи', 'rows="3" maxlength="8000"'))
        + `<details class="ff-contract" ${row.mapping ? 'open' : ''}><summary>Сопоставление Output → Input</summary>`
        + field('Поля и пути (JSON)', textarea('mapping', pretty(row.mapping), '{"task":"text","review":"$"}', 'rows="4" spellcheck="false"'))
        + '</details>'
        + contractBlock('Схема порта Output', 'outputPort', from.ports?.[row.fromPort]?.schema)
        + contractBlock('Схема порта Input', 'inputPort', to.ports?.[row.toPort]?.schema),
      submitLabel: existing ? 'Применить к связи' : 'Создать связь',
      wide: true,
      extra: existing ? '<button type="button" class="ff-btn danger" data-remove-edge>Удалить связь</button>' : '',
      onSubmit: data => {
        const op = data.get('op');
        const path = String(data.get('path') || '').trim();
        const raw = String(data.get('value') || '').trim();
        const value = ['eq', 'neq'].includes(op) ? readJSON(data, 'value', 'Значение для сравнения') : undefined;
        if (!['always', 'else'].includes(op) && !/^[\w-]+(?:\.[\w-]+)*$/.test(path)) throw new Error('Введите путь поля Output');
        if (['eq', 'neq'].includes(op) && !raw) throw new Error('Введите JSON-значение для сравнения');
        const fields = {
          condition: { op, path, value },
          feedback: data.has('feedback'),
          limit: Number(data.get('limit')),
          priority: Number(data.get('priority')),
          comment: String(data.get('comment') || ''),
          instruction: String(data.get('instruction') || ''),
          mapping: readJSON(data, 'mapping', 'Сопоставление'),
        };
        if (!fields.condition.path) delete fields.condition.path;
        if (op === 'always') delete fields.condition;
        const output = readJSON(data, 'outputPort', 'Output порта');
        const incoming = readJSON(data, 'inputPort', 'Input порта');
        from.ports = { ...(from.ports || {}), [row.fromPort]: { direction: 'out', schema: output } };
        to.ports = { ...(to.ports || {}), [row.toPort]: { direction: 'in', schema: incoming } };
        if (existing) {
          if (op === 'always') delete existing.condition;
          Object.assign(existing, fields);
        }
        else this.flow.edges.push({ ...row, ...fields });
        this.changed();
        this.paint();
      },
    });
    wireContractForm(form);
    const show = () => {
      const op = form.elements.op.value;
      $('#ff-condition', form).hidden = ['always', 'else'].includes(op);
      form.elements.value.disabled = op === 'exists';
      form.elements.limit.disabled = !form.elements.feedback.checked;
    };
    form.elements.op.addEventListener('change', show);
    form.elements.feedback.addEventListener('change', show);
    show();
    $('[data-remove-edge]', form)?.addEventListener('click', () => {
      this.removeEdge(row);
      $('#ff-dialog').close();
      this.changed();
      this.paint();
    });
  }
}

export { SYMBOLS, W, H, ports, point };
