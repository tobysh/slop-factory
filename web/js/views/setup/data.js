import {api, h, fill} from '../../api.js';
import {field, text} from '../../form.js';
import {confirmDialog, toast} from '../../ui.js';

export async function render(root) {
  let info = await api('/api/admin/inventory');
  const list = h('div', {class: 'stack'});
  const word = field('Type the confirmation word', text('', {id: 'admin-confirm', spellcheck: 'false'}));
  const msg = h('p', {role: 'status', class: 'dim'});
  const banner = h('div', {class: 'banner', role: 'alert', hidden: true});
  const go = h('button', {class: 'btn danger', type: 'button', disabled: true}, 'Delete selected');
  const boxes = () => [...list.querySelectorAll('input:checked')].map(i => i.value);
  function sync() {
    const picked = boxes();
    go.disabled = info.running || !picked.length || word.input.value !== info.confirm;
    banner.hidden = !info.running;
    fill(banner, info.running ? [h('strong', null, 'Deleting is switched off while a job is running.'), h('span', null, 'Wait for it to finish, or stop it on the Make page, then come back.')] : []);
  }
  function paint() {
    list.replaceChildren(...Object.entries(info.inventory).map(([k, v], i) => {
      const id = `inv-${i}`;
      return h('div', {class: 'check'}, h('input', {type: 'checkbox', id, value: k, onchange: sync}), h('label', {for: id}, `${v.label} · ${v.count} items · ${(v.bytes / 1e6).toFixed(1)} MB`));
    }));
    word.el.querySelector('label').textContent = `Type ${info.confirm} to confirm`;
    sync();
  }
  word.input.addEventListener('input', sync);
  go.onclick = async () => {
    const cats = boxes(), whole = cats.length === Object.keys(info.inventory).length;
    const names = cats.map(c => info.inventory[c].label).join(', ');
    if (!await confirmDialog({title: 'Delete this data?', message: `${names}. A backup of the database is saved to backups/ first. Footage, music, samples, models, settings and your YouTube sign-in are never touched. This cannot be undone.`, confirmLabel: 'Delete', danger: true})) return;
    go.disabled = true;
    try {
      const r = await api('/api/admin/wipe', {categories: whole ? ['everything'] : cats, confirm: word.input.value});
      info = {...info, inventory: r.inventory}; word.input.value = ''; paint(); toast('Deleted. A database backup was saved first.', {seconds: 6});
    } catch (e) { msg.textContent = e.message; msg.setAttribute('role', 'alert'); sync(); }
  };
  root.append(h('div', {class: 'stack'}, banner, h('p', {class: 'page-lead'}, 'Delete generated data for a fresh start. This is the only place with a wipe. Footage, music, samples, models, settings and your YouTube sign-in are never touched.'),
    h('fieldset', null, h('legend', null, 'Choose what to delete'), list), word.el, go, msg));
  paint();
}
