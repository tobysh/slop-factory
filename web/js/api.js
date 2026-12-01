// Talks to the existing /api routes. Nothing here builds HTML from data: use h() to make elements.
export async function api(path, body) {
  const res = await fetch(path, body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {});
  let data;
  try { data = await res.json(); } catch { throw new Error('The server sent an unexpected reply. Is Story Engine still running?'); }
  if (data.error) throw new Error(data.error);
  return data;
}

/** h('button', {class: 'btn', onclick: fn}, 'Label', child) builds an element; text is never parsed as HTML. */
export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === false || value == null) continue;
    if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2), value);
    else el.setAttribute(key, value === true ? '' : value);
  }
  const add = kid => {
    if (Array.isArray(kid)) kid.forEach(add);
    else if (kid != null && kid !== false) el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  };
  kids.forEach(add);
  return el;
}

/** 138.6 seconds -> "02:18" */
export function timecode(seconds) {
  if (seconds == null || !isFinite(seconds)) return '';
  const s = Math.round(seconds);
  return String(Math.floor(s / 60)).padStart(2, '0') + ':' + String(s % 60).padStart(2, '0');
}

/** Replaces an element's children. Unlike replaceChildren, null and false are skipped instead of printed as text. */
export function fill(el, ...kids) {
  el.replaceChildren(...kids.flat(Infinity).filter(k => k != null && k !== false));
  return el;
}
