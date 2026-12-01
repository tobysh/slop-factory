import {api, h, fill} from '../api.js';
import {toast, announce, confirmDialog} from '../ui.js';
import {field, select, check, segmented} from '../form.js';
import {clipRow, storyList} from './lists.js';

// Rejected drafts are in their own tab and never mixed into the others.
const TABS = [
  ['all', 'All', ['needs_review', 'approved', 'ready', 'queued', 'uploaded', 'failed']],
  ['needs_review', 'Needs review', ['needs_review']],
  ['ready', 'Ready', ['ready', 'queued']],
  ['published', 'Published', ['uploaded']],
  ['rejected', 'Rejected', ['rejected']],
];
const SORTS = [['newest', 'Newest first', 'id', 'desc'], ['oldest', 'Oldest first', 'id', 'asc'], ['best', 'Highest model score', 'model_mean', 'desc'], ['worst', 'Lowest model score', 'model_mean', 'asc']];

export async function render(view) {
  const status = await api('/api/status');
  let tab = 'all';
  const picked = new Set();
  const genre = field('Genre', select([['', 'All genres'], ...status.genres.map(g => [g, g])], '', {id: 'lib-genre'}));
  const sort = field('Sort by', select(SORTS.map(([v, l]) => [v, l]), 'newest', {id: 'lib-sort'}));
  const size = field('Per page', select([[25, '25'], [50, '50'], [100, '100'], [200, '200']], 25, {id: 'lib-size'}));
  const group = check('Group rejected attempts by premise', true, {id: 'lib-group'});
  const tabs = segmented('lib-tab', 'Show', TABS.map(([v, l]) => [v, l]), 'all', v => { tab = v; picked.clear(); reload(); announce(`${TABS.find(t => t[0] === v)[1]} tab`); });
  const bulk = h('div', {class: 'bulk panel', hidden: true, role: 'region', 'aria-label': 'Selected stories'});
  view.append(h('p', {class: 'page-lead'}, 'Every story. Rejected drafts are in their own tab. Open a story to read it.'), tabs,
    h('div', {class: 'filters'}, genre.el, sort.el, size.el, group.el), bulk);

  let reload = () => {};
  const selectAll = check('Select everything on this page', false, {id: 'lib-all'});
  function paintBulk() {
    bulk.hidden = !picked.size && !(reload.rows && reload.rows().length);
    const n = picked.size;
    fill(bulk, selectAll.el, h('span', {role: 'status'}, n ? `${n} selected` : 'None selected'),
      tab === 'rejected' ? h('button', {class: 'btn sm', type: 'button', disabled: !n, onclick: () => approveSelected()}, 'Approve selected anyway') : null,
      h('button', {class: 'btn sm danger', type: 'button', disabled: !n, onclick: () => deleteSelected()}, 'Delete selected…'));
  }
  async function each(ids, path, body) {
    let failed = 0, last = '';
    for (const id of ids) { try { await api(path, {id, ...body}); } catch (e) { failed++; last = e.message; } }
    return {failed, last, done: ids.length - failed};
  }
  async function approveSelected() {
    const ids = [...picked];
    if (!await confirmDialog({title: `Approve ${ids.length} rejected draft${ids.length === 1 ? '' : 's'} anyway?`, message: 'They go to your review list and become available to render.', confirmLabel: 'Approve them'})) return;
    const r = await each(ids, '/api/story/override');
    toast(r.failed ? `Approved ${r.done}. ${r.failed} failed: ${r.last}` : `Approved ${r.done}.`, {seconds: 8});
    picked.clear(); document.dispatchEvent(new CustomEvent('badges')); reload();
  }
  async function deleteSelected() {
    const ids = [...picked];
    if (!await confirmDialog({title: `Delete ${ids.length} stor${ids.length === 1 ? 'y' : 'ies'}?`, message: 'The stories and their rendered videos are removed from disk. Premises stay remembered. This cannot be undone.', confirmLabel: 'Delete', danger: true})) return;
    const r = await each(ids, '/api/story/delete');
    toast(r.failed ? `Deleted ${r.done}. ${r.failed} failed: ${r.last}` : `Deleted ${r.done}.`, {seconds: 8});
    picked.clear(); document.dispatchEvent(new CustomEvent('badges')); reload();
  }
  selectAll.input.addEventListener('change', () => {
    reload.rows().forEach(r => selectAll.input.checked ? picked.add(r.id) : picked.delete(r.id));
    document.querySelectorAll('.clip .pick').forEach(b => { b.checked = selectAll.input.checked; });
    paintBulk();
  });
  const row = story => {
    const li = clipRow(story, {select: {checked: picked.has(story.id), onchange: on => { if (on) picked.add(story.id); else picked.delete(story.id); paintBulk(); }}});
    const end = li.querySelector('.clip-end');
    if (story.attempts > 1) end.prepend(h('span', {class: 'dim'}, `${story.attempts} attempts at this premise`));
    return li;
  };
  reload = storyList(view, {fixed: {show: 'all'}, row, empty: 'No stories here.', onload: () => { selectAll.input.checked = false; paintBulk(); },
    params: () => {
      const [, , by, dir] = SORTS.find(s => s[0] === sort.input.value);
      return {lifecycle: TABS.find(t => t[0] === tab)[2].join(','), genre: genre.input.value, sort: by, dir, per: size.input.value,
        group: group.input.checked && tab === 'rejected' ? 'premise' : ''};
    }});
  group.el.hidden = false;
  for (const el of [genre.input, sort.input, size.input, group.input]) el.addEventListener('change', () => { picked.clear(); reload(); announce('List updated'); });
}
