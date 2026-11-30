import {api, h} from '../api.js';
import {chip} from '../ui.js';

export async function render(view) {
  view.append(
    h('p', {class: 'page-lead'}, 'The batch launcher and per-story progress rows arrive in the next phase. Until then, start batches from the current page.'),
    h('p', null, h('a', {class: 'btn primary', href: '/'}, 'Open the current Create page')));
  const box = h('div', {class: 'panel stack', 'aria-live': 'off'});
  view.append(h('h2', null, 'Right now'), box);
  async function refresh() {
    try {
      const {job, queue} = await api('/api/run');
      box.replaceChildren(
        h('div', null, job.running ? chip('rendering', job.label || job.phase) : chip(job.error ? 'failed' : 'ready', job.error || (job.started ? 'last job finished' : 'idle'))),
        queue.length ? h('div', null, h('strong', null, 'Up next'), h('ol', null, queue.map(q => h('li', null, q.label)))) : h('p', {class: 'dim'}, 'Nothing is queued.'));
    } catch (e) { box.replaceChildren(h('p', {role: 'alert'}, e.message)); }
  }
  await refresh();
  const timer = setInterval(refresh, 4000);
  return () => clearInterval(timer);
}
