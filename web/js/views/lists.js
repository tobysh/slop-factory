import {api, h, timecode} from '../api.js';
import {chip} from '../ui.js';

/** One story as a media-bin row: a real poster frame when there is a video, the title, a timecode and the one lifecycle status.
 *  `select` adds a checkbox for bulk actions: {checked, onchange}. */
export function clipRow(story, {href, current = false, select = null} = {}) {
  const state = story.lifecycle || 'approved';
  const detail = state === 'rejected' ? story.status.slice(9).replace(/_/g, ' ') : '';
  const link = h('a', {class: 'clip-title', href: href || `#/review/${story.id}`, 'aria-current': current ? 'true' : false, 'data-id': story.id}, story.title);
  const box = select ? h('input', {type: 'checkbox', class: 'pick', 'aria-label': `Select story ${story.id}: ${story.title}`, checked: select.checked, onchange: e => select.onchange(e.currentTarget.checked)}) : null;
  return h('li', {class: 'clip', 'data-id': story.id},
    box,
    poster(story),
    h('div', {class: 'clip-main'},
      link,
      h('div', {class: 'clip-meta'},
        h('span', null, story.genre),
        h('span', null, 'about ' + timecode(story.words / 2.8)),  // an estimate until the rendered duration is known
        h('span', null, story.model_mean == null ? 'not scored' : `model score ${story.model_mean.toFixed(1)}`),
        story.human_rating != null ? h('span', null, `your rating ${story.human_rating}`) : null)),
    h('div', {class: 'clip-end'}, chip(state, detail)));
}

/** The poster frame from the rendered video. Stories without a video get no tile at all, not an empty one. */
export function poster(story) {
  return story.has_video ? h('img', {class: 'poster', alt: '', loading: 'lazy', src: `/api/poster?id=${story.id}`}) : null;
}

/** A searchable, paged list of stories. `fixed` holds filters the person cannot change, `params()` the ones they can.
 *  Returns {reload, rows} where rows() is the current page, for bulk actions. */
export function storyList(container, {fixed = {}, searchable = true, empty = 'Nothing here.', row = clipRow, params = () => ({}), onload = () => {}}) {
  const state = {page: 1, q: '', rows: []};
  const list = h('ul', {class: 'clips'});
  const summary = h('p', {class: 'dim', role: 'status'});
  const prev = h('button', {class: 'btn', type: 'button', onclick: () => { state.page--; load(); }}, 'Previous');
  const next = h('button', {class: 'btn', type: 'button', onclick: () => { state.page++; load(); }}, 'Next');
  let timer = null, ticket = 0;
  async function load() {
    const mine = ++ticket;
    try {
      const d = await api('/api/stories?' + new URLSearchParams({page: state.page, per: 25, q: state.q, ...fixed, ...params()}));
      if (mine !== ticket) return;
      state.page = d.page;
      state.rows = d.rows;
      list.replaceChildren(...d.rows.map(r => row(r)));
      summary.textContent = d.rows.length ? `Page ${d.page} of ${d.pages} · ${d.total} ${d.total === 1 ? 'story' : 'stories'}` : empty;
      prev.disabled = d.page <= 1; next.disabled = d.page >= d.pages;
      prev.hidden = next.hidden = d.pages <= 1;
      onload(d);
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
  const api2 = () => { state.page = 1; return load(); };
  api2.rows = () => state.rows;
  api2.search = value => { state.q = value; };
  return api2;
}
