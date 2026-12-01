import {api, h, fill} from '../api.js';
import {chip, confirmDialog, toast, announce} from '../ui.js';

const LISTS = [
  ['review', 'Ready to queue', 'ready', 'Rendered videos waiting for you to queue them for upload.'],
  ['approved', 'Queued', 'queued', 'Approved and uploaded in the next run, within the daily limit.'],
  ['uploaded', 'Uploaded', 'uploaded', ''],
  ['failed', 'Failed', 'failed', 'These stopped with an error. Queue them again once the problem is fixed.'],
  ['skipped', 'Skipped', 'rejected', 'Not uploaded. You can move them back to ready.'],
];

export async function render(view) {
  const head = h('div', {class: 'panel stack'});
  const lists = h('div', {class: 'stack'});
  view.append(head, lists);
  let busy = false;

  async function act(ids, action, text) {
    try { const r = await api('/api/publish/set', {ids, action}); toast(r.changed.length ? `${text} ${r.changed.length} video${r.changed.length === 1 ? '' : 's'}.` : 'Nothing changed.', {seconds: 5}); }
    catch (e) { toast(e.message, {seconds: 8}); }
    load(); document.dispatchEvent(new CustomEvent('badges'));
  }
  async function job(path, body, message) {
    try { const r = await api(path, body); toast(r.queued ? `Queued behind the running job (position ${r.queued}).` : message, {seconds: 6}); }
    catch (e) { toast(e.message, {seconds: 8}); }
  }

  async function load() {
    if (busy) return; busy = true;
    try {
      const first = await api('/api/publish');
      const stories = await api('/api/stories?per=10&show=missing');
      const counts = first.counts || {};
      const used = first.uploaded_24h, allowed = first.max_per_day;
      const fetched = await Promise.all(LISTS.filter(([k]) => counts[k]).map(async ([k]) => [k, (await api('/api/publish?status=' + k)).rows]));
      const byStatus = Object.fromEntries(fetched);
      const times = (byStatus.uploaded || []).map(r => r.uploaded).filter(t => t && t > Date.now() / 1000 - 86400);
      const next = used >= allowed && times.length ? new Date((Math.min(...times) + 86400) * 1000).toLocaleString([], {weekday: 'short', hour: '2-digit', minute: '2-digit'}) : null;
      fill(head,
        h('div', {class: 'meter-row'},
          h('div', null, h('strong', null, 'Uploads in the last 24 hours'),
            h('div', {class: 'progress', role: 'meter', 'aria-label': 'Uploads in the last 24 hours', 'aria-valuemin': '0', 'aria-valuemax': String(allowed), 'aria-valuenow': String(Math.min(used, allowed)),
              'aria-valuetext': `${used} used, ${allowed} allowed${next ? `, next slot opens ${next}` : ''}`}, h('i', {style: `width:${Math.min(100, used / Math.max(1, allowed) * 100)}%`})),
            h('p', {class: 'dim'}, `${used} used · ${allowed} allowed${next ? ` · next slot opens ${next}` : ''}`)),
          h('p', {class: 'dim'}, `Uploads are ${first.privacy}. ${first.require_review ? 'Every video waits for your approval.' : 'Videos are queued automatically.'}`)),
        !first.signed_in || !first.has_client ? h('p', {class: 'field-error', role: 'alert'}, !first.has_client ? 'YouTube is not set up yet: add your OAuth client file as described in the README.' : 'Not signed in to YouTube yet. The first upload opens the sign-in page.') : null,
        h('div', {class: 'actions'},
          h('button', {class: 'btn primary', type: 'button', onclick: () => job('/api/publish/run', {dry_run: false}, 'Upload started. Follow it on Make.')}, `Upload approved now${counts.approved ? ` (${counts.approved})` : ''}`),
          h('button', {class: 'btn', type: 'button', onclick: () => job('/api/publish/run', {dry_run: true}, 'Dry run started. Nothing is uploaded.')}, 'Dry run'),
          h('button', {class: 'btn', type: 'button', disabled: !counts.review, onclick: async () => {
            if (await confirmDialog({title: `Queue all ${counts.review} waiting videos?`, message: `They will be uploaded in the next run, up to ${allowed} per 24 hours. Uploads are ${first.privacy}.`, confirmLabel: 'Queue them all'})) act('waiting', 'approve', 'Queued');
          }}, `Approve all waiting${counts.review ? ` (${counts.review})` : ''}`),
          h('button', {class: 'btn', type: 'button', disabled: !stories.total, onclick: () => job('/api/render', {format: 'vertical'}, 'Rendering started. Follow it on Make.')}, `Render missing videos${stories.total ? ` (${stories.total})` : ''}`)));
      lists.replaceChildren(...LISTS.filter(([k]) => counts[k]).map(([k, title, state, note]) => {
        const rows = [...(byStatus[k] || [])];
        if (k === 'uploaded') rows.sort((x, y) => (y.uploaded || 0) - (x.uploaded || 0));
        const item = r => {
          const gone = r.title === '(story deleted)';
          const when = r.uploaded ? new Date(r.uploaded * 1000).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'}) : null;
          return h('li', {class: 'clip'},
            h('div', null, gone ? h('span', {class: 'clip-title'}, `Story #${r.id} (the story was deleted)`) : h('a', {class: 'clip-title', href: `#/review/${r.id}`}, r.title),
              h('div', {class: 'clip-meta'}, r.genre ? h('span', null, r.genre) : null, when ? h('span', null, `Uploaded ${when}`) : null, r.error ? h('span', {class: 'problem-text'}, r.error) : null)),
            h('div', {class: 'clip-end'}, chip(state),
              h('span', {class: 'actions'},
                ['review', 'skipped', 'failed'].includes(k) ? h('button', {class: 'btn sm', type: 'button', 'aria-label': `Queue story ${r.id}`, onclick: () => act([r.id], 'approve', 'Queued')}, 'Queue') : null,
                ['review', 'failed', 'approved'].includes(k) ? h('button', {class: 'btn sm', type: 'button', 'aria-label': `Skip story ${r.id}`, onclick: () => act([r.id], 'skip', 'Skipped')}, 'Skip') : null,
                ['skipped', 'failed', 'approved'].includes(k) ? h('button', {class: 'btn sm', type: 'button', 'aria-label': `Move story ${r.id} back to ready`, onclick: () => act([r.id], 'review', 'Moved')}, 'Back to ready') : null,
                r.remote_id ? h('a', {class: 'btn sm', href: `https://www.youtube.com/watch?v=${encodeURIComponent(r.remote_id)}`, target: '_blank', rel: 'noopener'}, 'Open on YouTube') : null)));
        };
        return h('section', {'aria-labelledby': `pub-${k}`}, h('h2', {id: `pub-${k}`}, `${title} · ${counts[k]}`), note ? h('p', {class: 'dim'}, note) : null,
          h('ul', {class: 'clips nothumb'}, rows.map(item)));
      }));
      if (!lists.children.length) lists.append(h('p', {class: 'dim'}, 'No videos yet. Render a story and it will appear here.'));
    } catch (e) { fill(head, h('p', {role: 'alert'}, e.message)); }
    finally { busy = false; }
  }
  await load();
}
