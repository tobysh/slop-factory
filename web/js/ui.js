import {api, h} from './api.js';

const SVG = 'http://www.w3.org/2000/svg';
const PATHS = {
  make: 'M12 5v14M5 12h14',
  review: 'M4 6h16M4 12h10M4 18h16',
  publish: 'M12 19V6M6 12l6-6 6 6',
  library: 'M5 4h4v16H5zM11 4h4v16h-4zM17 6l3 .8-3 13.2-3-.8z',
  setup: 'M4 8h10M18 8h2M4 16h2M10 16h10M14 5v6M8 13v6',
  collapse: 'M15 6l-6 6 6 6',
  expand: 'M9 6l6 6-6 6',
  // status shapes (a different shape per state, so colour is never the only signal)
  drafting: 'M12 4a8 8 0 100 16 8 8 0 000-16z',
  rejected: 'M5 5h14v14H5zM9 9l6 6M15 9l-6 6',
  review_state: 'M12 4a8 8 0 100 16 8 8 0 000-16zM12 4v16',
  approved: 'M5 12l5 5 9-10',
  rendering: 'M12 4a8 8 0 018 8',
  ready: 'M8 5l11 7-11 7z',
  queued: 'M12 4a8 8 0 100 16 8 8 0 000-16zM12 8v4l3 2',
  uploaded: 'M12 19V6M6 12l6-6 6 6',
  failed: 'M12 4l9 16H3zM12 10v4M12 17v.5',
};

export function icon(name) {
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  const path = document.createElementNS(SVG, 'path');
  path.setAttribute('d', PATHS[name] || PATHS.drafting);
  for (const [k, v] of Object.entries({fill: 'none', stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round'})) path.setAttribute(k, v);
  if (name === 'ready') path.setAttribute('fill', 'currentColor');
  if (name === 'drafting') path.setAttribute('stroke-dasharray', '3 3');
  svg.append(path);
  return svg;
}

// One status vocabulary for the whole app: label, shape and colour role.
export const STATES = {
  drafting: ['Drafting', 'drafting', 'dim'],
  rejected: ['Rejected', 'rejected', 'dim'],
  needs_review: ['Needs review', 'review_state', 'attention'],
  approved: ['Approved', 'approved', 'ready'],
  rendering: ['Rendering', 'rendering', 'signal'],
  ready: ['Ready', 'ready', 'ready'],
  queued: ['Queued', 'queued', 'dim'],
  uploaded: ['Uploaded', 'uploaded', 'ready'],
  failed: ['Failed', 'failed', 'problem'],
};

export function chip(state, detail) {
  const [label, shape, role] = STATES[state] || [state, 'drafting', 'dim'];
  return h('span', {class: `chip ${role}`}, icon(shape), detail ? `${label}: ${detail}` : label);
}

/** A chip with its own label, for things that are not story states (for example a setup check). */
export function badge(shape, role, label) {
  return h('span', {class: `chip ${role}`}, icon(shape), label);
}

export function announce(message) {
  const live = document.getElementById('announce');
  live.textContent = '';
  setTimeout(() => { live.textContent = message; }, 30);  // a change is needed for the reader to speak it
}

/** A modal that names what will happen. Resolves true on confirm; Escape or Cancel resolves false. Focus returns to the opener. */
export function confirmDialog({title, message, confirmLabel = 'OK', danger = false}) {
  const dialog = document.getElementById('dialog');
  const opener = document.activeElement;
  document.getElementById('dialog-title').textContent = title;
  document.getElementById('dialog-body').textContent = message;
  const ok = document.getElementById('dialog-ok');
  ok.textContent = confirmLabel;
  ok.className = 'btn ' + (danger ? 'danger' : 'primary');
  return new Promise(resolve => {
    dialog.addEventListener('close', () => {
      if (opener && opener.focus) opener.focus();
      resolve(dialog.returnValue === 'ok');
    }, {once: true});
    dialog.returnValue = 'cancel';
    dialog.showModal();
    (danger ? document.getElementById('dialog-cancel') : ok).focus();  // a destructive dialog starts on Cancel
  });
}

/** A short message with an optional action (for example Undo). Stays 10 seconds, and is announced politely. */
export function toast(message, {actionLabel, onAction, seconds = 10} = {}) {
  const box = document.getElementById('toasts');
  const el = h('div', {class: 'toast'}, h('span', null, message));
  const remove = () => el.remove();
  if (actionLabel) el.append(h('button', {class: 'btn sm', type: 'button', onclick: () => { remove(); onAction && onAction(); }}, actionLabel));
  box.append(el);
  announce(message);
  setTimeout(remove, seconds * 1000);
  return remove;
}

/** Ctrl or Cmd+K: find a story by title or number, or jump to an area. Everything here is also reachable from the sidebar and lists. */
export function openPalette(areas) {
  const dialog = document.getElementById('palette');
  const input = document.getElementById('palette-input');
  const list = document.getElementById('palette-list');
  if (dialog.open) return;
  const opener = document.activeElement;
  let items = [], at = 0, ticket = 0, timer = null;
  const go = item => { dialog.close(); location.hash = item.href; };
  function paint() {
    list.replaceChildren(...items.map((item, i) => h('li', {id: `pal-${i}`, role: 'option', 'aria-selected': String(i === at), class: i === at ? 'on' : '', onclick: () => go(item)},
      item.chip ? chip(item.chip) : null, h('span', null, item.label), item.hint ? h('span', {class: 'dim'}, item.hint) : null)));
    input.setAttribute('aria-activedescendant', items.length ? `pal-${at}` : '');
    list.querySelector('.on')?.scrollIntoView({block: 'nearest'});
  }
  async function search() {
    const text = input.value.trim().toLowerCase();
    const mine = ++ticket;
    const pages = areas.filter(a => !text || a.label.toLowerCase().includes(text)).map(a => ({label: `Go to ${a.label}`, href: `#/${a.id}`}));
    let stories = [];
    if (text) {
      try { stories = (await api('/api/stories?' + new URLSearchParams({show: 'all', per: 10, q: text}))).rows; } catch {}
    }
    if (mine !== ticket) return;
    items = [...stories.map(s => ({label: s.title, hint: `#${s.id} · ${s.genre}`, chip: s.lifecycle, href: `#/review/${s.id}`})), ...pages];
    at = 0;
    paint();
    announce(items.length ? `${items.length} results` : 'No results');
  }
  input.value = '';
  input.oninput = () => { clearTimeout(timer); timer = setTimeout(search, 150); };
  input.onkeydown = e => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); if (items.length) { at = (at + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length; paint(); } }
    else if (e.key === 'Enter' && items[at]) { e.preventDefault(); go(items[at]); }
  };
  dialog.addEventListener('close', () => { if (opener && opener.focus && document.activeElement === document.body) opener.focus(); }, {once: true});
  dialog.showModal();
  search();
  input.focus();
}
