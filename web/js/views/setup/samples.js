import {api, h} from '../../api.js';
import {field, select} from '../../form.js';
import {confirmDialog, toast} from '../../ui.js';

export async function render(root) {
  const status = await api('/api/status');
  const genre = field('Genre', select(status.genres, status.genres[0], {id: 'sgenre'}));
  const body = h('textarea', {id: 'stext', rows: '8'});
  const paste = field('Paste a sample story', body, {hint: 'Samples guide the voice and are used for head-to-head comparisons.'});
  const msg = h('p', {role: 'status', class: 'dim'});
  const list = h('div', {class: 'stack'});
  const view = h('section', {class: 'panel', hidden: true, 'aria-live': 'polite'});
  root.append(h('div', {class: 'stack'}, genre.el, paste.el,
    h('div', {class: 'actions'}, h('button', {class: 'btn primary', type: 'button', onclick: async () => {
      try { await api('/api/sample', {genre: genre.input.value, text: body.value}); body.value = ''; msg.textContent = 'Sample added.'; load(); } catch (e) { msg.textContent = e.message; msg.setAttribute('role', 'alert'); }
    }}, 'Add sample'), msg), h('h2', null, 'Your samples'), list, view));
  async function show(g, i, it) {
    const s = await api('/api/sample?name=' + encodeURIComponent(it.name));
    view.hidden = false;
    view.replaceChildren(h('h3', null, `${g} sample ${i + 1}`), h('div', {class: 'reading'}, s.text.split(/\n{2,}/).map(p => h('p', null, p))));
  }
  async function remove(g, i, it) {
    const ok = await confirmDialog({title: `Delete ${g} sample ${i + 1}?`, message: `This ${it.words}-word sample is removed from disk. It will no longer guide new drafts.`, confirmLabel: 'Delete sample', danger: true});
    if (!ok) return;
    await api('/api/sample/delete', {name: it.name});
    view.hidden = true;
    toast('Sample deleted.', {seconds: 4});
    load();
  }
  function sampleRow(g, i, it) {
    return h('li', {class: 'sample'},
      h('button', {class: 'btn quiet', type: 'button', onclick: () => show(g, i, it)}, `Sample ${i + 1} · ${it.words} words`),
      h('button', {class: 'btn sm danger', type: 'button', 'aria-label': `Delete ${g} sample ${i + 1}`, onclick: () => remove(g, i, it)}, 'Delete'));
  }
  async function load() {
    const all = await api('/api/samples');
    const groups = Object.entries(all).filter(([, items]) => items.length);
    if (!groups.length) { list.replaceChildren(h('p', {class: 'dim'}, 'No samples yet.')); return; }
    list.replaceChildren(...groups.map(([g, items]) => h('section', null, h('h3', null, g), h('ul', {class: 'plain'}, items.map((it, i) => sampleRow(g, i, it))))));
  }
  await load();
}
