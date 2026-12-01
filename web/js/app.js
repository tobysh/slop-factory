import {api, h} from './api.js';
import {icon, announce, openPalette} from './ui.js';
import {defineRoutes, start} from './router.js';
import * as make from './views/make.js';
import * as review from './views/review.js';
import * as publish from './views/publish.js';
import * as library from './views/library.js';
import * as setup from './views/setup.js';

const AREAS = [
  {id: 'make', label: 'Make', title: 'Make', mod: make},
  {id: 'review', label: 'Review', title: 'Review', mod: review},
  {id: 'publish', label: 'Publish', title: 'Publish', mod: publish},
  {id: 'library', label: 'Library', title: 'Library', mod: library},
  {id: 'setup', label: 'Setup', title: 'Setup', mod: setup},
];
defineRoutes(AREAS.map(a => ({id: a.id, title: a.title, titleFor: a.mod.titleFor, render: a.mod.render})));

// sidebar
const nav = document.getElementById('nav');
const badges = {};
for (const a of AREAS) {
  const badge = h('span', {class: 'badge', hidden: true});
  badges[a.id] = badge;
  nav.append(h('li', null, h('a', {href: `#/${a.id}`, 'data-area': a.id}, icon(a.id), h('span', {class: 'label'}, a.label), badge)));
}
function setBadge(id, count, what) {
  const b = badges[id];
  b.hidden = !count;
  b.textContent = count || '';
  b.setAttribute('aria-label', count ? `${count} ${what}` : '');
}

// collapse and theme (both remembered)
const shell = document.getElementById('shell');
const collapse = document.getElementById('collapse');
function setCollapsed(on) {
  shell.classList.toggle('collapsed', on);
  shell.classList.toggle('expanded', !on);
  collapse.setAttribute('aria-expanded', String(!on));
  collapse.replaceChildren(icon(on ? 'expand' : 'collapse'), h('span', {class: 'sr-only'}, on ? 'Expand the sidebar' : 'Collapse the sidebar'));
  try { localStorage.setItem('se.collapsed', on ? '1' : '0'); } catch {}
}
collapse.onclick = () => setCollapsed(!shell.classList.contains('collapsed'));
let saved = null;
try { saved = localStorage.getItem('se.collapsed'); } catch {}
setCollapsed(saved === '1');

const THEMES = [['auto', 'Theme: match system'], ['light', 'Theme: light'], ['dark', 'Theme: dark']];
const themeButton = document.getElementById('theme');
function setTheme(name) {
  if (name === 'auto') document.documentElement.removeAttribute('data-theme'); else document.documentElement.dataset.theme = name;
  themeButton.replaceChildren(h('span', {class: 'label'}, THEMES.find(t => t[0] === name)[1]));
  themeButton.dataset.theme = name;
  try { localStorage.setItem('se.theme', name); } catch {}
}
let theme = 'auto';
try { theme = localStorage.getItem('se.theme') || 'auto'; } catch {}
setTheme(theme);
themeButton.onclick = () => { const next = THEMES[(THEMES.findIndex(t => t[0] === themeButton.dataset.theme) + 1) % 3][0]; setTheme(next); announce(THEMES.find(t => t[0] === next)[1]); };

// run indicator: always visible while something runs; announced politely only when its state changes
const run = document.getElementById('run');
const runText = document.getElementById('run-text');
const runBar = document.getElementById('run-bar');
const runFill = document.getElementById('run-fill');
let lastSaid = '', lastJob = false;
const onMake = () => (location.hash.replace(/^#\/?/, '').split('/')[0] || 'make') === 'make';  // the Make page has its own summary and Stop
window.addEventListener('hashchange', () => { run.hidden = !lastJob || onMake(); });
document.getElementById('run-stop').onclick = async () => { try { await api('/api/stop', {}); announce('Stopping the run'); poll(); } catch (e) { announce(e.message); } };
function elapsed(job) {
  const s = Math.max(0, Math.floor((job.finished || Date.now() / 1000) - job.started));
  return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, '0')}s`;
}
async function poll() {
  let data;
  try { data = await api('/api/run'); } catch { return schedule(8000); }
  const {job, queue, counts} = data;
  lastJob = job.running;
  run.hidden = !job.running || onMake();
  if (job.running) {
    const phase = job.phase === 'videos' ? 'Rendering videos' : job.phase === 'upload' ? 'Uploading' : 'Writing stories';
    const done = counts.approved || 0;
    const progress = job.count && job.phase === 'stories' ? Math.min(100, done / job.count * 100) : null;
    const detail = job.count && job.phase === 'stories' ? ` · ${done} of ${job.count}` : '';
    const text = `${job.stopping ? 'Stopping. ' : ''}${phase}${detail} · ${elapsed(job)}${queue.length ? ` · ${queue.length} queued` : ''}`;
    runText.textContent = text;
    runBar.setAttribute('aria-valuenow', progress == null ? '' : String(Math.round(progress)));
    if (progress == null) runBar.removeAttribute('aria-valuenow');
    runBar.setAttribute('aria-valuetext', text);
    runFill.style.width = (progress == null ? 100 : progress) + '%';
    const said = `${job.id}:${job.phase}:${job.stopping}`;
    if (said !== lastSaid) { announce(`${phase} started`); lastSaid = said; }
  } else if (lastSaid) {
    announce(job.error ? `The run stopped with an error: ${job.error}` : 'The run finished');
    lastSaid = '';
  }
  schedule(job.running ? 1500 : 6000);
}
let timer = null;
function schedule(ms) { clearTimeout(timer); timer = setTimeout(poll, document.hidden ? Math.max(ms, 15000) : ms); }

// badges count only what waits on a person
async function refreshBadges() {
  try {
    const stories = await api('/api/stories?per=10&show=unrated');
    setBadge('review', stories.counts.review, 'stories need your review');
    const pub = await api('/api/publish');
    setBadge('publish', (pub.counts || {}).approved || 0, 'videos approved and waiting to upload');
  } catch {}
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) { poll(); refreshBadges(); } });

document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openPalette(AREAS); }
});
document.addEventListener('badges', refreshBadges);

start();
poll();
refreshBadges();
setInterval(refreshBadges, 60000);
