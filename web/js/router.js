import {announce} from './ui.js';

const SITE = 'Story Engine';
let routes = [];
let first = true;
let cleanup = null;

export function defineRoutes(list) { routes = list; }

export function parse(hash) {
  const parts = (hash || '').replace(/^#\/?/, '').split('/').filter(Boolean);
  return {area: parts[0] || 'make', rest: parts.slice(1)};
}

/** Renders the route for the current hash, sets the page title, moves focus to the heading and tells screen readers. */
export async function render() {
  const {area, rest} = parse(location.hash);
  const route = routes.find(r => r.id === area) || routes[0];
  const view = document.getElementById('view');
  const heading = document.getElementById('view-title');
  if (cleanup) { try { cleanup(); } catch {} cleanup = null; }
  view.replaceChildren();
  const title = (route.titleFor ? route.titleFor(rest) : route.title);
  heading.textContent = title;
  document.title = `${title} · ${SITE}`;
  document.querySelectorAll('#nav a').forEach(a => {
    if (a.dataset.area === route.id) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
  try {
    cleanup = (await route.render(view, {rest})) || null;
  } catch (e) {
    view.replaceChildren(Object.assign(document.createElement('p'), {textContent: e.message, role: 'alert'}));
  }
  if (!first) { heading.focus({preventScroll: false}); announce(`${title}`); }  // never steal focus on the first load
  first = false;
}

export function start() {
  window.addEventListener('hashchange', render);
  return render();
}
