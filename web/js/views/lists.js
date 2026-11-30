import {api, h, timecode} from '../api.js';
import {chip} from '../ui.js';

/** One story as a media-bin row. Phase 1 shows it read-only; opening a story arrives with the Review screen. */
export function clipRow(story) {
  const state = story.status && story.status.startsWith('rejected:') ? 'rejected'
    : story.has_video ? 'ready' : story.human_rating == null ? 'needs_review' : 'approved';
  const detail = state === 'rejected' ? story.status.slice(9).replace(/_/g, ' ') : '';
  return h('li', {class: 'clip'},
    h('div', {class: 'poster', 'aria-hidden': 'true'}, '#' + story.id),
    h('div', null,
      h('div', {class: 'clip-title'}, story.title),
      h('div', {class: 'clip-meta'},
        h('span', null, story.genre),
        h('span', null, `${story.words} words`),
        h('span', null, 'about ' + timecode(story.words / 2.8)),  // placeholder estimate until the rendered duration is known
        h('span', null, story.model_mean == null ? 'not scored' : `model score ${story.model_mean.toFixed(1)}`))),
    h('div', {class: 'clip-end'}, chip(state, detail), story.human_rating != null ? h('span', {class: 'dim'}, `Your rating ${story.human_rating}`) : null));
}

/** A searchable, paged list of stories. `fixed` holds filters the person cannot change (for example show=unrated). */
export function storyList(container, {fixed = {}, searchable = true, empty = 'Nothing here.'}) {
  const state = {page: 1, q: ''};
  const list = h('ul', {class: 'clips'});
  const summary = h('p', {class: 'dim', role: 'status'});
  const prev = h('button', {class: 'btn', type: 'button', onclick: () => { state.page--; load(); }}, 'Previous');
  const next = h('button', {class: 'btn', type: 'button', onclick: () => { state.page++; load(); }}, 'Next');
  let timer = null, ticket = 0;
  async function load() {
    const mine = ++ticket;
    try {
      const d = await api('/api/stories?' + new URLSearchParams({page: state.page, per: 25, q: state.q, ...fixed}));
      if (mine !== ticket) return;
      state.page = d.page;
      list.replaceChildren(...d.rows.map(clipRow));
      summary.textContent = d.rows.length ? `Page ${d.page} of ${d.pages} · ${d.total} ${d.total === 1 ? 'story' : 'stories'}` : empty;
      prev.disabled = d.page <= 1; next.disabled = d.page >= d.pages;
      prev.hidden = next.hidden = d.pages <= 1;
    } catch (e) { summary.textContent = e.message; summary.setAttribute('role', 'alert'); }
  }
  if (searchable) {
    const input = h('input', {id: 'story-search', type: 'search', autocomplete: 'off', placeholder: 'Title or #id', oninput: () => {
      clearTimeout(timer); timer = setTimeout(() => { state.q = input.value; state.page = 1; load(); }, 250);
    }});
    container.append(h('div', {class: 'filters'}, h('div', null, h('label', {for: 'story-search'}, 'Search'), input)));
  }
  container.append(summary, list, h('div', {class: 'filters'}, prev, next));
  load();
  return load;
}
