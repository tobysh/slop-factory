import {h} from '../api.js';
import {storyList} from './lists.js';

export function render(view) {
  view.append(h('p', {class: 'page-lead'}, 'Every story, including rejected drafts. The detail view and rescuing a draft arrive in a later phase.'));
  storyList(view, {fixed: {show: 'all'}, empty: 'No stories match.'});
}
