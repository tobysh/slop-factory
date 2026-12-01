import {api, h} from '../../api.js';
import {field, text, number, select, check, saveBar} from '../../form.js';

// key, label, kind, attributes. The keys are the video appearance settings validated by video_appearance.py.
const CONTROLS = [
  ['Title card', [
    ['card', 'Layout', 'select', [['post', 'Social post'], ['text', 'Text panel'], ['off', 'No title card']]],
    ['card_name', 'Channel name', 'text', {maxlength: 40}],
    ['card_background', 'Card colour', 'color'], ['card_text', 'Text colour', 'color'],
    ['card_width', 'Card width', 'range', {min: 0.5, max: 0.95, step: 0.01}, 'pct'],
    ['card_y', 'Card position, top to bottom', 'range', {min: 0.15, max: 0.85, step: 0.01}, 'pct'],
    ['card_font_scale', 'Title size', 'range', {min: 0.6, max: 1.5, step: 0.05}, 'x'],
    ['title_secs', 'Title hold when not read aloud (seconds)', 'number', {min: 0, max: 15, step: 0.5}],
    ['read_title', 'Read the title aloud', 'check']]],
  ['Captions', [
    ['captions', 'Show story captions', 'check'], ['caption_animation', 'Caption pop animation', 'check'],
    ['font', 'Font family', 'text', {maxlength: 60}],
    ['caption_color', 'Spoken-word highlight', 'color'], ['caption_base_color', 'Unspoken words', 'color'], ['caption_outline_color', 'Outline', 'color'],
    ['caption_scale', 'Caption size', 'range', {min: 0.5, max: 1.5, step: 0.05}, 'x'],
    ['caption_outline', 'Outline thickness', 'range', {min: 0, max: 3, step: 0.1}, 'x'],
    ['caption_y', 'Vertical caption position', 'range', {min: 0.1, max: 0.9, step: 0.01}, 'pct'],
    ['caption_y_horizontal', 'Landscape caption position', 'range', {min: 0.1, max: 0.9, step: 0.01}, 'pct'],
    ['caption_words', 'Words per caption (doubled for landscape)', 'number', {min: 1, max: 8, step: 1}]]],
];

export async function render(root) {
  const s = (await api('/api/status')).settings;
  let base = s.video, genres = s.video_genres || {};
  const controls = {};
  const outputs = {};
  const genre = field('Design for', select([['', 'All genres (default design)'], ...s.genres_list.map(g => [g, g + (genres[g] ? ' · custom design' : '')])], '', {id: 'va-genre'}),
    {hint: 'Pick a genre to give it its own card and captions. Genres without their own design use the default.'});
  const msg = h('p', {role: 'status', class: 'dim'});
  const image = h('img', {alt: 'Rendered preview of your video design', hidden: true, class: 'look-image'});
  const pmsg = h('p', {role: 'status', class: 'dim'});
  const pv = {
    format: field('Frame', select([['vertical', 'Vertical · 9:16'], ['horizontal', 'Landscape · 16:9']], 'vertical', {id: 'vp-format'})),
    stage: field('Show', select([['title', 'Opening title'], ['captions', 'Story captions'], ['next_part', 'Next-part ending']], 'title', {id: 'vp-stage'})),
    title: field('Sample title', text('My landlord charged rent for my houseplant.', {id: 'vp-title', maxlength: 300})),
    caption: field('Sample caption', text('It was printed on a cushion.', {id: 'vp-caption', maxlength: 200})),
    footage: field('Preview footage', select([['', 'Plain background'], ...s.footage_choices.map(n => [n, n])], '', {id: 'vp-footage'})),
  };
  function build(key, label, kind, extra, fmt) {
    let ctl, el;
    const value = base[key];
    if (kind === 'check') { const c = check(label, value, {id: `va-${key}`}); ctl = c.input; el = c.el; }
    else {
      const input = kind === 'select' ? select(extra, value, {id: `va-${key}`}) : kind === 'text' ? text(value, {id: `va-${key}`, ...(extra || {})})
        : h('input', {type: kind, id: `va-${key}`, value, ...(extra || {})});
      const f = field(label, input); ctl = input; el = f.el;
      if (kind === 'range') { const out = h('output', {for: `va-${key}`}); outputs[key] = [out, fmt]; f.el.querySelector('label').append(' ', out); }
    }
    controls[key] = ctl;
    return el;
  }
  const resetKeys = keys => { const g = genre.input.value; const src = g ? {...base} : s.video_defaults; setValues(Object.fromEntries(keys.map(k => [k, src[k]]))); bar.markDirty(); queue(); };
  const group = (title, kids, onReset) => h('details', {class: 'panel stack', open: true}, h('summary', null, title), kids,
    h('button', {class: 'btn sm', type: 'button', onclick: onReset}, `Reset ${title.toLowerCase()}`));
  const groups = CONTROLS.map(([title, items]) => group(title, items.map(([k, l, kind, extra, fmt]) => build(k, l, kind, extra, fmt)), () => resetKeys(items.map(i => i[0]))));
  const values = () => Object.fromEntries(Object.entries(controls).map(([k, el]) => [k, el.type === 'checkbox' ? el.checked : ['range', 'number'].includes(el.type) ? Number(el.value) : el.value]));
  const setValues = v => { for (const [k, val] of Object.entries(v)) { const el = controls[k]; if (!el) continue; if (el.type === 'checkbox') el.checked = !!val; else el.value = val; } labels(); };
  const labels = () => { for (const [k, [out, fmt]] of Object.entries(outputs)) { const v = Number(controls[k].value); out.textContent = fmt === 'x' ? v.toFixed(2) + '×' : Math.round(v * 100) + '%'; } };
  labels();

  let timer = null, busy = false, again = false, revision = 0;
  async function preview() {
    if (busy) { again = true; return; }
    busy = true; again = false; const mine = revision;
    pmsg.textContent = 'Rendering preview…';
    try {
      const res = await fetch('/api/video/preview', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({video: values(), format: pv.format.input.value, stage: pv.stage.input.value,
        title: pv.title.input.value, caption: pv.caption.input.value, footage: pv.footage.input.value})});
      if (!res.ok) throw new Error((await res.json()).error);
      const url = URL.createObjectURL(await res.blob());
      if (image.src.startsWith('blob:')) URL.revokeObjectURL(image.src);
      image.src = url; image.hidden = false; pmsg.textContent = mine === revision ? 'Preview is up to date.' : 'Updating…';
    } catch (e) { pmsg.textContent = e.message; pmsg.setAttribute('role', 'alert'); }
    finally { busy = false; if (again || mine !== revision) preview(); }
  }
  const queue = () => { labels(); revision++; clearTimeout(timer); timer = setTimeout(preview, 550); };  // refresh automatically after edits
  const reset = h('button', {class: 'btn', type: 'button', onclick: () => { const g = genre.input.value; setValues(g ? base : s.video_defaults); bar.markDirty(); queue(); }}, 'Reset whole design');
  genre.input.addEventListener('change', () => { const g = genre.input.value; setValues({...base, ...(g ? genres[g] || {} : {})}); reset.textContent = g ? 'Use the default design' : 'Reset whole design'; queue(); });
  const layout = h('div', {class: 'look'}, h('div', {class: 'stack'}, genre.el, group('Preview scene and footage', [pv.format.el, pv.stage.el, pv.title.el, pv.caption.el, pv.footage.el,
    h('p', {class: 'hint'}, 'Sample text is for previewing. Rendered videos use each story’s own title and narration.')], () => { pv.format.input.value = 'vertical'; pv.stage.input.value = 'title'; pv.title.input.value = 'My landlord charged rent for my houseplant.'; pv.caption.input.value = 'It was printed on a cushion.'; pv.footage.input.value = ''; queue(); }), groups),
    h('aside', {class: 'look-preview', 'aria-label': 'Preview'}, image, pmsg, reset));
  root.addEventListener('input', queue);
  root.addEventListener('change', queue);
  const bar = saveBar(layout, async () => {
    const g = genre.input.value;
    const r = await api('/api/settings', g ? {video_genres: {[g]: values()}} : {video: values()});
    base = r.settings.video; genres = r.settings.video_genres || {};
    for (const o of genre.input.options) if (o.value) o.textContent = o.value + (genres[o.value] ? ' · custom design' : '');
    return g ? `Design for ${g} saved. It is used the next time you render.` : 'Video design saved. It is used the next time you render.';
  }, {label: 'Save video design'});
  root.append(layout, bar);
  queue();
  return () => { clearTimeout(timer); revision++; };
}
