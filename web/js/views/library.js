import {api, h} from '../api.js';
import {toast, announce, confirmDialog} from '../ui.js';
import {field, select, check} from '../form.js';
import {clipRow, storyList} from './lists.js';

const SHOWS = [['all', 'Everything'], ['unrated', 'Needs review'], ['approved', 'Approved'], ['ready', 'Has a video'], ['rejected', 'Rejected drafts']];

export async function render(view) {
  const status = await api('/api/status');
  const show = field('Show', select(SHOWS, 'all', {id: 'lib-show'}));
  const genre = field('Genre', select([['', 'All genres'], ...status.genres.map(g => [g, g])], '', {id: 'lib-genre'}));
  const group = check('Group rejected attempts by premise', true, {id: 'lib-group'});
  view.append(h('p', {class: 'page-lead'}, 'Every story, including rejected drafts. Open a story to read it. A rejected draft can be approved anyway.'),
    h('div', {class: 'filters'}, show.el, genre.el, group.el));
  let reload = () => {};
  const row = story => {
    const li = clipRow(story);
    const end = li.querySelector('.clip-end');
    if (story.attempts > 1) end.prepend(h('span', {class: 'dim'}, `${story.attempts} attempts at this premise`));
    if (story.lifecycle === 'rejected') end.append(h('button', {class: 'btn sm', type: 'button', 'aria-label': `Approve “${story.title}” anyway`, onclick: async () => {
      if (!await confirmDialog({title: `Approve “${story.title}” anyway?`, message: `The engine rejected this draft (${story.status.slice(9).replace(/_/g, ' ')}). Approving it puts it in your review list and makes it available to render.`, confirmLabel: 'Approve anyway'})) return;
      try { await api('/api/story/override', {id: story.id}); toast('Approved. It is in your review list.'); document.dispatchEvent(new CustomEvent('badges')); reload(); }
      catch (e) { toast(e.message, {seconds: 8}); }
    }}, 'Approve anyway'));
    return li;
  };
  reload = storyList(view, {fixed: {}, row, empty: 'No stories match.', params: () => ({show: show.input.value, genre: genre.input.value,
    group: group.input.checked && ['all', 'rejected'].includes(show.input.value) ? 'premise' : ''})});
  for (const el of [show.input, genre.input, group.input]) el.addEventListener('change', () => { reload(); announce('List updated'); });
}
