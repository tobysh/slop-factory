import {api, h} from '../api.js';

export async function render(view) {
  view.append(h('p', {class: 'page-lead'}, 'Ready, queued and uploaded lists arrive in a later phase. Until then, publishing stays on the current Publish page.'),
    h('p', null, h('a', {class: 'btn primary', href: '/'}, 'Open the current page')));
  try {
    const d = await api('/api/publish');
    const c = d.counts || {};
    view.append(h('div', {class: 'panel stack'},
      h('p', null, `${c.review || 0} waiting for review · ${c.approved || 0} approved · ${c.uploaded || 0} uploaded · ${c.failed || 0} failed`),
      h('p', {class: 'dim'}, `Uploaded in the last 24 hours: ${d.uploaded_24h} of ${d.max_per_day} allowed. Privacy: ${d.privacy}.`)));
  } catch (e) { view.append(h('p', {role: 'alert'}, e.message)); }
}
