import {h} from './api.js';

let counter = 0;
/** A labelled field: the label is always linked to its control, with optional hint text. Returns {el, input}. */
export function field(label, control, {hint, id} = {}) {
  id = id || control.id || `f${++counter}`;
  control.id = id;
  const hintId = hint ? `${id}-hint` : null;
  if (hintId) control.setAttribute('aria-describedby', hintId);
  return {input: control, el: h('div', {class: 'field'}, h('label', {for: id}, label), control, hint ? h('p', {class: 'hint', id: hintId}, hint) : null)};
}
export const text = (value = '', attrs = {}) => h('input', {type: 'text', value, autocomplete: 'off', ...attrs});
export const number = (value, attrs = {}) => h('input', {type: 'number', value, ...attrs});
export function select(options, value, attrs = {}) {
  const el = h('select', attrs, options.map(o => { const [v, l] = Array.isArray(o) ? o : [o, o]; return h('option', {value: v, selected: String(v) === String(value)}, l); }));
  return el;
}
export function check(label, checked, attrs = {}) {
  const id = attrs.id || `c${++counter}`;
  const input = h('input', {type: 'checkbox', id, checked: !!checked, ...attrs});
  return {input, el: h('div', {class: 'check'}, input, h('label', {for: id}, label))};
}
/** A row of radio buttons styled as a segmented control. onchange gets the chosen value. */
export function segmented(name, label, options, value, onchange) {
  const group = h('fieldset', {class: 'segmented'}, h('legend', null, label),
    h('div', {class: 'seg-row'}, options.map(([v, l]) => h('label', {class: 'seg'},
      h('input', {type: 'radio', name, value: v, checked: String(v) === String(value), onchange: () => onchange(v)}), h('span', null, l)))));
  group.set = v => group.querySelectorAll('input').forEach(i => { i.checked = String(i.value) === String(v); });
  return group;
}
/** Shows a message the screen reader will announce, tied to the field it is about. */
export function status(el, message, bad = false) {
  el.textContent = message;
  el.setAttribute('role', bad ? 'alert' : 'status');
}

/** A sticky bar that tracks unsaved changes inside `root` and saves them. onSave resolves with a short message or throws. */
export function saveBar(root, onSave, {label = 'Save changes'} = {}) {
  const msg = h('span', {role: 'status', class: 'dim'}, 'No unsaved changes.');
  const btn = h('button', {class: 'btn primary', type: 'button'}, label);
  const bar = h('div', {class: 'savebar'}, btn, msg);
  const dirty = () => { msg.textContent = 'Unsaved changes.'; msg.classList.remove('bad'); };
  root.addEventListener('input', dirty);
  root.addEventListener('change', dirty);
  btn.onclick = async () => {
    btn.disabled = true;
    try { msg.textContent = (await onSave()) || 'Saved.'; msg.classList.remove('bad'); }
    catch (e) { msg.textContent = e.message; msg.classList.add('bad'); msg.setAttribute('role', 'alert'); }
    finally { btn.disabled = false; setTimeout(() => msg.setAttribute('role', 'status'), 100); }
  };
  bar.markDirty = dirty;
  return bar;
}
