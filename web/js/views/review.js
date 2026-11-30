import {h} from '../api.js';
import {storyList} from './lists.js';

export function render(view) {
  view.append(h('p', {class: 'page-lead'}, 'Approved stories that still need your rating. Rejected drafts are not listed here: find them in the Library. Reading, watching, rating and approving in one place arrives in a later phase.'));
  storyList(view, {fixed: {show: 'unrated'}, searchable: false, empty: 'Nothing is waiting for your review.'});
}
