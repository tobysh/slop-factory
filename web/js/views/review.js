import {api, h, fill, timecode} from '../api.js';
import {chip, confirmDialog, toast, announce} from '../ui.js';
import {clipRow} from './lists.js';

const SITE = 'Story Engine';
const REASONS = ['Weak hook', 'Slow middle', 'Confusing', 'Too similar to another', 'Not scary enough', 'Weak ending', 'Too graphic'];
const keysOn = () => { try { return localStorage.getItem('se.keys') !== 'off'; } catch { return true; } };

export function titleFor(rest) { return rest[0] ? 'Review a story' : 'Review'; }

/** Inbox on the left (only stories that wait on a person), reader and decisions on the right. */
export async function render(view, {rest}) {
  let rows = [];       // the inbox
  let story = null;    // the story open in the viewer
  let selected = rest[0] ? Number(rest[0]) : null;
  let ticket = 0;
  const list = h('ul', {class: 'clips compact', 'aria-label': 'Stories waiting for your review'});
  const summary = h('p', {class: 'dim', role: 'status'});
  const viewer = h('section', {class: 'viewer', 'aria-label': 'Story'});
  const keyToggle = h('input', {type: 'checkbox', id: 'keys-on', checked: keysOn(), onchange: () => {
    try { localStorage.setItem('se.keys', keyToggle.checked ? 'on' : 'off'); } catch {}
    hint.hidden = !keyToggle.checked;
    announce(keyToggle.checked ? 'List shortcuts on' : 'List shortcuts off');
  }});
  const hint = h('p', {class: 'hint', hidden: !keysOn()}, 'On this page, outside text boxes: ', kbd('J'), ' next, ', kbd('K'), ' previous, ', kbd('A'), ' approve, ', kbd('N'), ' needs work, ', kbd('R'), ' reject. ', kbd('Ctrl K'), ' finds any story.');
  const inbox = h('div', {class: 'inbox'}, summary, list,
    h('div', {class: 'check'}, keyToggle, h('label', {for: 'keys-on'}, 'List shortcuts')), hint);
  view.append(h('div', {class: 'review'}, inbox, viewer));

  async function loadInbox() {
    const mine = ++ticket;
    const d = await api('/api/stories?' + new URLSearchParams({show: 'unrated', per: 50, sort: 'id', dir: 'asc'}));
    if (mine !== ticket) return;
    rows = d.rows;
    paint();
  }
  function paint() {
    list.replaceChildren(...rows.map(r => {
      const li = clipRow(r, {current: r.id === selected});
      li.querySelector('a').addEventListener('click', e => { e.preventDefault(); open(r.id); });
      return li;
    }));
    summary.textContent = rows.length ? `${rows.length} ${rows.length === 1 ? 'story' : 'stories'} waiting for you` : 'Nothing is waiting for your review. Rejected drafts are in the Library.';
  }
  function mark() {
    list.querySelectorAll('li').forEach(li => {
      const on = Number(li.dataset.id) === selected;
      const a = li.querySelector('a');
      if (on) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
      li.classList.toggle('selected', on);
    });
  }
  async function open(id, {focus = false} = {}) {
    selected = id;
    history.replaceState(null, '', `#/review/${id}`);
    mark();
    try { story = await api('/api/story?id=' + id); } catch (e) { viewer.replaceChildren(h('p', {role: 'alert'}, e.message)); return; }
    document.title = `${story.title} · Review · ${SITE}`;
    paintViewer();
    if (focus) viewer.querySelector('h2').focus();
  }

  function paintViewer() {
    const s = story;
    const canDecide = s.status === 'approved' && !s.decision;
    const note = h('input', {id: 'note', type: 'text', maxlength: '500', autocomplete: 'off'});
    const rate = h('fieldset', {class: 'rating'}, h('legend', null, 'Your rating (optional)'),
      h('div', {class: 'rating-row'}, Array.from({length: 10}, (_, i) => i + 1).map(n =>
        h('label', {class: 'rate'}, h('input', {type: 'radio', name: 'rating', value: n, checked: s.human_rating === n}), h('span', null, n)))));
    const rating = () => { const el = viewer.querySelector('input[name=rating]:checked'); return el ? Number(el.value) : null; };
    const video = s.has_video
      ? h('video', {controls: true, preload: 'metadata', poster: `/api/poster?id=${s.id}`, src: `/api/video?id=${s.id}`, 'aria-label': `Video for ${s.title}`})
      : h('p', {class: 'notice'}, 'No video yet. Approve the story, then render it from Publish.');
    const scores = Object.entries(s.scores || {}).filter(([, v]) => typeof v === 'number' && !Array.isArray(v));
    const feedback = s.status.startsWith('rejected:') ? (s.scores.rejection_feedback || s.scores.notes || '') : '';
    const rejected = s.status.startsWith('rejected:');
    const bars = scores.length ? h('section', {class: 'bars', 'aria-label': 'How the engine scored it'}, h('h3', null, 'Engine scores'),
      scores.map(([k, v]) => h('div', {class: 'bar'}, h('span', {class: 'bar-label'}, k.replace(/_/g, ' ')),
        h('span', {class: 'bar-track', role: 'meter', 'aria-label': k.replace(/_/g, ' '), 'aria-valuemin': '0', 'aria-valuemax': '10', 'aria-valuenow': String(v)}, h('i', {style: `width:${Math.max(0, Math.min(100, v * 10))}%`})),
        h('span', {class: 'bar-value'}, String(v))))) : null;
    const picked = new Set();
    const chips = h('div', {class: 'reasons', role: 'group', 'aria-label': 'Reasons for Needs work or Reject (optional)'}, REASONS.map(r =>
      h('button', {class: 'btn sm', type: 'button', 'aria-pressed': 'false', onclick: e => { const on = !picked.has(r); if (on) picked.add(r); else picked.delete(r); e.currentTarget.setAttribute('aria-pressed', String(on)); }}, r)));
    viewer._reasons = () => [...picked];
    const bait = (s.scores && s.scores.comment_bait) || [];
    fill(viewer,
      h('div', {class: 'viewer-head'},
        h('h2', {tabindex: '-1'}, s.title),
        h('div', {class: 'clip-meta'}, chip(s.lifecycle), h('span', null, `#${s.id}`), h('span', null, s.genre),
          h('span', null, `${s.words} words`), h('span', null, 'about ' + timecode(s.words / 2.8) + ' read aloud'),
          s.video_meta && s.video_meta.duration ? h('span', null, `video ${timecode(s.video_meta.duration)}`) : null)),
      rejected ? h('section', {class: 'banner', role: 'note'}, h('strong', null, `The engine rejected this draft: ${s.status.slice(9).replace(/_/g, ' ')}.`),
        feedback ? h('p', null, feedback) : null,
        h('button', {class: 'btn', type: 'button', onclick: () => rescue(s.id)}, 'Approve this draft anyway')) : null,
      h('div', {class: 'viewer-body' + (s.has_video ? ' has-video' : '')},
        h('div', {class: 'viewer-media'}, video, bars),
        h('article', {class: 'reading', 'aria-label': 'Story text'}, s.body.split(/\n{2,}/).map(p => h('p', null, p)))),
      s.decision ? h('p', {class: 'panel'}, `You chose ${s.decision.replace('_', ' ')}${(s.human_review.reasons || []).length ? ` (${s.human_review.reasons.join(', ')})` : ''}${s.human_review.note ? `: ${s.human_review.note}` : ''}.`,
        ' ', h('button', {class: 'btn sm', type: 'button', onclick: () => undo(s.id)}, 'Undo')) : null,
      bait.length ? h('p', {class: 'dim'}, 'Planted for comments: ' + bait.join(' · ')) : null,
      h('p', null, h('a', {href: `/api/story.txt?id=${s.id}`}, 'Download the text')),
      canDecide ? h('section', {class: 'decide', 'aria-label': 'Your decision'},
        h('details', {class: 'extras', open: window.innerWidth > 640}, h('summary', null, 'Rating, reasons and note (optional)'), rate,
          h('div', {class: 'field-note'}, chips, h('div', {class: 'grow'}, h('label', {for: 'note'}, 'Note (optional)'), note))),
        h('div', {class: 'actions'},
          h('button', {class: 'btn primary', type: 'button', onclick: () => decide('approve')}, 'Approve ', kbd('A')),
          h('button', {class: 'btn', type: 'button', onclick: () => decide('needs_work')}, 'Needs work ', kbd('N')),
          h('button', {class: 'btn danger', type: 'button', onclick: () => decide('reject')}, 'Reject ', kbd('R')),
          h('details', {class: 'more'}, h('summary', {class: 'btn quiet'}, 'More'),
            h('div', {class: 'menu'}, h('button', {class: 'btn danger', type: 'button', onclick: () => remove(s)}, 'Delete story…'))))) : null);
    viewer._rating = rating; viewer._note = () => note.value;
  }

  async function decide(decision) {
    if (!story || story.status !== 'approved' || story.decision) return;
    const id = story.id, title = story.title;
    const order = rows.map(r => r.id);
    try {
      await api('/api/story/decision', {id, decision, note: viewer._note ? viewer._note() : '', rating: viewer._rating ? viewer._rating() : null, reasons: viewer._reasons ? viewer._reasons() : []});
    } catch (e) { toast(e.message, {seconds: 8}); return; }
    const verb = {approve: 'Approved', needs_work: 'Sent back for work', reject: 'Rejected'}[decision];
    toast(`${verb}: ${title}`, {actionLabel: 'Undo', onAction: () => undo(id)});
    const next = order[order.indexOf(id) + 1] ?? order[order.indexOf(id) - 1] ?? null;
    story = null;
    await loadInbox();
    refreshBadge();
    if (next != null && rows.some(r => r.id === next)) { await open(next); focusItem(next); }
    else { selected = null; viewer.replaceChildren(h('p', {class: 'dim'}, rows.length ? 'Choose a story from the list.' : 'Inbox clear.')); history.replaceState(null, '', '#/review'); }
  }
  async function undo(id) {
    try { await api('/api/story/decision', {id, decision: 'undo'}); } catch (e) { toast(e.message); return; }
    announce('Decision undone');
    await loadInbox(); refreshBadge();
    if (story && story.id === id) await open(id); else if (selected == null) await open(id);
  }
  async function rescue(id) {
    try { await api('/api/story/override', {id}); } catch (e) { toast(e.message); return; }
    toast('Approved by you. It is back in your review list.');
    await loadInbox(); refreshBadge(); await open(id);
  }
  async function remove(s) {
    const ok = await confirmDialog({title: `Delete “${s.title}”?`, message: `Story #${s.id} and its rendered videos are removed from disk. The premise stays remembered so it is not reused. This cannot be undone.`, confirmLabel: 'Delete story', danger: true});
    if (!ok) return;
    try { await api('/api/story/delete', {id: s.id}); } catch (e) { toast(e.message); return; }
    toast(`Deleted: ${s.title}`);
    story = null; selected = null;
    viewer.replaceChildren(h('p', {class: 'dim'}, 'Choose a story from the list.'));
    await loadInbox(); refreshBadge();
  }
  function focusItem(id) { const a = list.querySelector(`li[data-id="${id}"] a`); if (a) a.focus(); }
  function refreshBadge() { document.dispatchEvent(new CustomEvent('badges')); }

  // Single-key shortcuts work anywhere on this page except in text boxes and dialogs, and can be switched off (WCAG 2.1.4).
  function onKey(e) {
    if (!keysOn() || e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
    const t = e.target;
    if (t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) && t.type !== 'radio' && t.type !== 'checkbox' || t.isContentEditable)) return;
    if (document.querySelector('dialog[open]')) return;
    const key = e.key.toLowerCase();
    const ids = rows.map(r => r.id);
    const at = ids.indexOf(selected);
    if (key === 'j' || key === 'k') {
      e.preventDefault();
      const target = ids[Math.max(0, Math.min(ids.length - 1, (at < 0 ? (key === 'j' ? -1 : ids.length) : at) + (key === 'j' ? 1 : -1)))];
      if (target != null) { const inList = list.contains(document.activeElement); open(target); if (inList) focusItem(target); list.querySelector(`li[data-id="${target}"]`)?.scrollIntoView({block: 'nearest'}); }
    } else if (key === 'a' || key === 'n' || key === 'r') {
      if (story && at >= 0) { e.preventDefault(); decide({a: 'approve', n: 'needs_work', r: 'reject'}[key]); }
    }
  }
  document.addEventListener('keydown', onKey);

  viewer.replaceChildren(h('p', {class: 'dim'}, selected ? 'Loading…' : 'Choose a story from the list.'));
  try { await loadInbox(); } catch (e) { summary.textContent = e.message; summary.setAttribute('role', 'alert'); }
  if (selected) await open(selected);
  else if (rows.length) await open(rows[0].id);
  return () => document.removeEventListener('keydown', onKey);
}

function kbd(text) { return h('span', {class: 'kbd', 'aria-hidden': 'true'}, text); }
