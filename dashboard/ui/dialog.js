/* FlowForge builder UI — small modal/form toolkit (no framework). */

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
export const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));

export function field(label, control, hint = '') {
  return `<label class="ff-field"><span>${esc(label)}</span>${control}${hint ? `<small>${esc(hint)}</small>` : ''}</label>`;
}

export function input(name, value, placeholder = '', extra = '') {
  return `<input name="${esc(name)}" value="${esc(value ?? '')}" placeholder="${esc(placeholder)}" ${extra}>`;
}

export function textarea(name, value, placeholder = '', extra = '') {
  return `<textarea name="${esc(name)}" placeholder="${esc(placeholder)}" ${extra}>${esc(value ?? '')}</textarea>`;
}

export function select(name, options, current) {
  return `<select name="${esc(name)}">${Object.entries(options).map(([value, label]) =>
    `<option value="${esc(value)}"${String(current ?? '') === String(value) ? ' selected' : ''}>${esc(label)}</option>`).join('')}</select>`;
}

export function button(label, action, variant = 'secondary', extra = '') {
  return `<button type="button" class="ff-btn ${variant}" data-action="${esc(action)}" ${extra}>${esc(label)}</button>`;
}

/**
 * Open the shared <dialog>. `submit(formData)` may throw to show an inline error.
 * Returns the <form> so callers can wire live controls.
 */
export function modal({ title, body, submitLabel = 'Применить', onSubmit, extra = '', wide = false }) {
  const dialog = $('#ff-dialog');
  dialog.innerHTML = `<form method="dialog" class="ff-dialog${wide ? ' wide' : ''}">
    <header><h2>${esc(title)}</h2><button type="button" class="ff-close" data-close aria-label="Закрыть">✕</button></header>
    <div class="ff-dialog-body"><p class="ff-error" id="ff-dialog-error" role="alert" hidden></p>${body}</div>
    <footer>${extra}<span class="ff-spacer"></span>
      <button type="button" class="ff-btn ghost" data-close>Отмена</button>
      <button type="submit" class="ff-btn primary">${esc(submitLabel)}</button></footer>
  </form>`;
  const form = $('form', dialog);
  const error = $('#ff-dialog-error', dialog);
  dialog.showModal();
  $$('[data-close]', dialog).forEach(node => node.addEventListener('click', () => dialog.close()));

  const commit = () => {
    try {
      const result = onSubmit(new FormData(form), form);
      if (result === false) return;
      dialog.close();
    } catch (problem) {
      error.hidden = false;
      error.textContent = problem.message || String(problem);
      // The body scrolls; an error left below the fold reads as "the button does nothing".
      $('.ff-dialog-body', dialog)?.scrollTo({ top: 0 });
    }
  };

  /* Sandboxed frames (the app mounts this document with sandbox="allow-scripts …")
     refuse native form submission — "Blocked form submission … 'allow-forms' is not set" —
     which silently killed every dialog button. Commit on a plain click instead; Enter is
     routed through the same path and never navigates. */
  const submit = $('button[type="submit"]', form);
  if (submit) {
    submit.type = 'button';
    submit.addEventListener('click', commit);
  }
  form.addEventListener('submit', event => { event.preventDefault(); commit(); });
  form.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || event.target.closest('textarea')) return;
    event.preventDefault();
    commit();
  });
  dialog.addEventListener('close', () => { dialog.innerHTML = ''; }, { once: true });
  return form;
}

export function confirmDialog(title, text, confirmLabel, onConfirm) {
  modal({ title, body: `<p class="ff-note">${esc(text)}</p>`, submitLabel: confirmLabel, onSubmit: () => onConfirm() });
}

export function toast(message, bad = false) {
  const node = $('#ff-toast');
  node.textContent = message;
  node.classList.toggle('bad', Boolean(bad));
  node.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { node.hidden = true; }, 3200);
}

export function pretty(value) {
  return value == null ? '' : JSON.stringify(value, null, 2);
}

export function readJSON(form, key, caption) {
  const raw = String(form.get?.(key) ?? new FormData(form).get(key) ?? '').trim();
  if (!raw) return undefined;
  try {
    return JSON.parse(raw);
  } catch {
    throw new Error(`${caption} · проверьте синтаксис JSON`);
  }
}
