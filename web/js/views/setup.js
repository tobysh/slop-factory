import {h} from '../api.js';
import * as models from './setup/models.js';
import * as voice from './setup/voice.js';
import * as look from './setup/look.js';
import * as samples from './setup/samples.js';
import * as data from './setup/data.js';

const PAGES = [['models', 'Models', {render: b => models.render(b, 'models')}], ['quality', 'Quality', {render: b => models.render(b, 'quality')}], ['maintenance', 'Maintenance', {render: b => models.render(b, 'maintenance')}], ['voice', 'Voice and narration', voice], ['look', 'Video look', look], ['samples', 'Style samples', samples], ['data', 'Data and reset', data]];

export function titleFor(rest) {
  const page = PAGES.find(p => p[0] === rest[0]);
  return page ? `Setup: ${page[1]}` : 'Setup';
}

export async function render(view, {rest}) {
  const [id, label, mod] = PAGES.find(p => p[0] === rest[0]) || PAGES[0];
  const body = h('div', {class: 'setup-body'});
  view.append(h('nav', {class: 'subnav', 'aria-label': 'Setup pages'}, PAGES.map(([pid, plabel]) =>
    h('a', {href: `#/setup/${pid}`, 'aria-current': pid === id ? 'page' : false}, plabel))), body);
  return (await mod.render(body)) || null;
}
