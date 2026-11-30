import {h} from '../api.js';

const PAGES = [['models', 'Models'], ['voice', 'Voice and narration'], ['look', 'Video look'], ['samples', 'Style samples'], ['data', 'Data and reset']];

export function titleFor(rest) {
  const page = PAGES.find(p => p[0] === rest[0]);
  return page ? `Setup: ${page[1]}` : 'Setup';
}

export function render(view, {rest}) {
  const current = rest[0] || PAGES[0][0];
  view.append(
    h('nav', {class: 'subnav', 'aria-label': 'Setup pages'}, PAGES.map(([id, label]) =>
      h('a', {href: `#/setup/${id}`, 'aria-current': id === current ? 'page' : false}, label))),
    h('p', {class: 'page-lead'}, 'These pages move over from the current Settings, Video design, Style samples and Admin tabs in the last phase. Until then, change them on the current page.'),
    h('p', null, h('a', {class: 'btn', href: '/'}, 'Open the current page')));
}
