import {api, h, fill, timecode} from '../api.js';
import {chip, announce, toast} from '../ui.js';
import {field, number, select, check, segmented} from '../form.js';

const LENGTHS = [[2.7, 'Short'], [10, '10 min'], [20, '20 min'], [30, '30 min']];
const FORMATS = [['vertical', 'Vertical · 9:16'], ['horizontal', 'Horizontal · 16:9'], ['youtube_pair', 'YouTube · 30m + Short']];
const STAGES = [['premises', 'Premises'], ['beats', 'Plan'], ['write', 'Draft'], ['repair', 'Repair'], ['continuity', 'Check'], ['score', 'Score'], ['compare', 'Compare'], ['render', 'Video']];
const STAGE_TEXT = {premises: 'Choosing premises', beats: 'Planning the story', write: 'Writing the draft', repair: 'Correcting the draft', continuity: 'Checking continuity', score: 'Scoring', compare: 'Comparing with samples', metadata: 'Writing upload details'};
const store = {
  get(k, d) { try { return JSON.parse(localStorage.getItem('se.' + k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem('se.' + k, JSON.stringify(v)); } catch {} },
};

export async function render(view) {
  const status = await api('/api/status');
  const wpm = status.wpm || 170;
  const last = store.get('launch', {});
  const genre = field('Genre', select(status.genres, last.genre || status.genres[0], {id: 'genre'}));
  const count = field('How many', number(last.count || 3, {id: 'count', min: 1, max: 50}));
  const minutes = number(last.minutes || 2.7, {id: 'minutes', min: 0.5, max: 40, step: 0.1});
  minutes.setAttribute('aria-label', 'Custom length in minutes');
  const lengthPick = segmented('length', 'Length', LENGTHS, last.minutes || 2.7, v => { minutes.value = v; update(); });
  lengthPick.querySelector('.seg-row').append(h('span', {class: 'custom-length'}, minutes, h('span', {'aria-hidden': 'true'}, 'min')));
  const lengthHint = h('p', {class: 'hint', id: 'length-hint'});
  minutes.setAttribute('aria-describedby', 'length-hint');
  const format = field('Video format', select(FORMATS, last.format || 'vertical', {id: 'format'}));
  const renderBox = check('Render videos afterwards', last.render !== false, {id: 'render'});
  const workers = field('Stories in parallel', number(last.workers || status.settings.workers || 3, {id: 'workers', min: 1, max: 8}));
  const split = check('Split long stories into parts', !!last.split, {id: 'split'});
  const part = field('Minutes per part', number(last.part || 2.9, {id: 'part', min: 0.5, max: 40, step: 0.1}));
  const ask = field('Answers', select([['multi', 'Several shorter answers'], ['single', 'One long answer']], 'multi', {id: 'ask'}));
  const message = h('p', {class: 'field-error', role: 'alert'});
  const presets = h('div', {class: 'presets', role: 'group', 'aria-label': 'Saved presets'});

  function values() {
    return {genre: genre.input.value, count: +count.input.value, minutes: +minutes.value, format: format.input.value, render: renderBox.input.checked,
      workers: +workers.input.value, split: split.input.checked, part: +part.input.value};
  }
  function update() {
    const v = values();
    const hint = lengthHint;
    hint.textContent = v.format === 'youtube_pair' ? 'A 30 minute video plus a Short.' :
      `About ${Math.round(v.minutes * wpm).toLocaleString()} words, read aloud at ${wpm} words a minute.`;
    lengthPick.set(LENGTHS.some(([m]) => m === v.minutes) ? v.minutes : '');
    ask.el.hidden = v.genre !== 'askreddit';
    part.el.hidden = !v.split;
  }
  function paintPresets() {
    const list = store.get('presets', []);
    presets.replaceChildren(...list.map((p, i) => h('span', {class: 'preset'},
      h('button', {class: 'btn sm', type: 'button', onclick: () => start(p)}, `${p.genre} · ${p.minutes} min · ${p.format}`),
      h('button', {class: 'btn sm quiet', type: 'button', 'aria-label': `Remove preset ${p.genre}, ${p.minutes} minutes, ${p.format}`, onclick: () => { list.splice(i, 1); store.set('presets', list); paintPresets(); }}, '×'))));
  }
  async function start(v = values()) {
    message.textContent = '';
    try {
      const r = await api('/api/start', {genre: v.genre, count: v.count, minutes: v.minutes, workers: v.workers, render: v.render, format: v.format,
        split_minutes: v.split ? v.part : 0, ask_style: v.genre === 'askreddit' ? ask.input.value : undefined});
      store.set('launch', v);
      toast(r.queued ? `Queued behind the running job (position ${r.queued}).` : 'Batch started.', {seconds: 5});
      refresh();
    } catch (e) { message.textContent = e.message; }
  }
  for (const el of [genre.input, count.input, minutes, format.input, split.input]) el.addEventListener('input', update);
  const form = h('form', {class: 'launcher panel stack', 'aria-label': 'Start a batch', onsubmit: e => { e.preventDefault(); start(); }},
    presets,
    genre.el, ask.el, count.el, lengthPick, lengthHint, format.el, renderBox.el,
    h('details', {class: 'advanced'}, h('summary', null, 'Advanced'), workers.el, split.el, part.el),
    message,
    h('div', {class: 'actions'}, h('button', {class: 'btn primary', type: 'submit'}, 'Start batch ', h('span', {class: 'kbd', 'aria-hidden': 'true'}, 'Ctrl Enter')),
      h('button', {class: 'btn', type: 'button', onclick: () => {
        const list = store.get('presets', []); const v = values();
        list.push({genre: v.genre, minutes: v.minutes, format: v.format, count: v.count, render: v.render, workers: v.workers, split: v.split, part: v.part});
        store.set('presets', list.slice(-6)); paintPresets(); announce('Preset saved');
      }}, 'Save as preset')),
    h('p', {class: 'hint'}, 'Render missing videos now lives on the Publish page.'));
  form.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); start(); } });

  // run panel: one summary, one card per story, details tucked away
  const head = h('h2', {id: 'run-head'}, 'Ready when you are');
  const sub = h('p', {class: 'dim'});
  const bar = h('div', {class: 'progress', role: 'progressbar', 'aria-labelledby': 'run-head', 'aria-valuemin': '0', 'aria-valuemax': '100'}, h('i'));
  const live = h('div', {class: 'sr-only', role: 'status', 'aria-live': 'polite'});
  const stop = h('button', {class: 'btn danger', type: 'button', hidden: true, onclick: async () => { await api('/api/stop', {}); refresh(); }}, 'Stop');
  const cards = h('ul', {class: 'jobrows', 'aria-label': 'Stories in this batch'});
  const dropped = h('details', {class: 'dropped', hidden: true});
  const queue = h('div', {class: 'queue'});
  const activity = h('ul', {class: 'activity'});
  const issuesOnly = check('Only things that need attention', false, {id: 'issues'});
  const usageOn = check('Show token usage', false, {id: 'usage'});
  const liveText = h('pre', {class: 'live', tabindex: '0', 'aria-label': 'Live model answer'}, 'Start a batch to watch the model write.');
  const raw = h('pre', {class: 'live', tabindex: '0', 'aria-label': 'Console output'});
  const announceOn = check('Announce activity updates', false, {id: 'announce-activity'});
  const more = h('details', {class: 'more-details'}, h('summary', null, 'Details'),
    h('div', {class: 'stack'},
      h('h3', null, 'Activity'), h('div', {class: 'actions'}, issuesOnly.el, usageOn.el, announceOn.el,
        h('a', {class: 'btn sm', href: '/api/log.txt', download: 'story-engine.log'}, 'Save activity log'), h('a', {class: 'btn sm', href: '/api/model-logs.zip', download: 'model-logs.zip'}, 'Download model logs')),
      h('div', {'aria-live': 'off', id: 'activity-region'}, activity),
      h('h3', null, 'Live model output'), liveText,
      h('h3', null, 'Console output'), raw));
  const run = h('section', {class: 'runpanel panel stack', 'aria-label': 'Run'}, head, sub, bar, live, h('div', {class: 'actions'}, stop), cards, dropped, queue, more);
  announceOn.input.addEventListener('change', () => activity.parentElement.setAttribute('aria-live', announceOn.input.checked ? 'polite' : 'off'));
  issuesOnly.input.addEventListener('change', () => refresh());
  usageOn.input.addEventListener('change', () => refresh());
  view.append(h('div', {class: 'make'}, form, run));
  paintPresets(); update();

  const stepOf = text => {
    const t = (text || '').toLowerCase();
    return /expanding|repair|correct/.test(t) ? 'repair' : /continuity|check/.test(t) ? 'continuity' : /scor/.test(t) ? 'score' : /compar/.test(t) ? 'compare'
      : /writing|draft/.test(t) ? 'write' : /plan|outline|beat/.test(t) ? 'beats' : /premise/.test(t) ? 'premises' : '';
  };
  function stepper(active) {
    const at = STAGES.findIndex(([k]) => k === active);
    return h('ol', {class: 'stepper', 'aria-label': 'Pipeline stages'}, STAGES.map(([k, l], i) => h('li', {class: i < at ? 'done' : i === at ? 'now' : '', 'aria-current': i === at ? 'step' : false},
      h('span', {class: 'sr-only'}, i < at ? 'Done: ' : i === at ? 'Current: ' : 'Next: '), l)));
  }

  let lastSaid = '', closed = false, timer = null, source = null;
  async function refresh() {
    let d;
    try { d = await api('/api/status'); } catch (e) { sub.textContent = 'Cannot reach the app. Reconnecting…'; return; }
    const {job, queue: waiting, activity: act} = d;
    const events = act.events || [];
    const wins = events.filter(e => e.stage === 'Approved');
    const drops = events.filter(e => e.kind === 'dropped');
    const retries = events.filter(e => e.kind === 'retry');
    const stageEvent = [...events].reverse().find(e => e.raw && /^\[stage\]/.test(e.raw.trim()));
    const model = d.model_activity || {};
    const total = job.count || 0;
    const elapsed = job.started ? Math.max(0, Math.floor((job.finished || Date.now() / 1000) - job.started)) : 0;
    stop.hidden = !job.running;
    head.textContent = job.running ? (job.label || 'Running') : job.error ? 'The last run stopped with an error' : job.started ? 'Last run finished' : 'Ready when you are';
    let pct = null, headline;
    if (job.running && job.phase === 'stories' && total) {
      pct = Math.min(100, wins.length / total * 100);
      headline = `${wins.length} of ${total} stories done · ${timecode(elapsed)} elapsed` + (wins.length ? ` · about ${timecode(elapsed / wins.length * (total - wins.length))} left` : '');
    } else if (job.running) headline = `${job.phase === 'videos' ? 'Rendering videos' : job.phase === 'upload' ? 'Uploading' : 'Working'} · ${timecode(elapsed)} elapsed`;
    else if (job.error) headline = job.error;
    else if (job.started) headline = `${wins.length} approved, ${drops.length} dropped · ${timecode(elapsed)}`;
    else headline = 'Fill in the launcher and press Start batch.';
    sub.textContent = headline;
    if (pct == null) bar.removeAttribute('aria-valuenow'); else bar.setAttribute('aria-valuenow', String(Math.round(pct)));
    bar.setAttribute('aria-valuetext', headline);
    bar.firstChild.style.width = (job.running ? (pct == null ? 100 : pct) : (job.started && !job.error ? 100 : 0)) + '%';
    const said = job.running ? `${job.id}:${wins.length}:${job.phase}` : `${job.id}:end`;
    if (said !== lastSaid && (job.running || job.started)) { live.textContent = headline; lastSaid = said; }

    // cards: finished stories, the one in progress (with its stepper and a one-line status), then the ones waiting
    const items = wins.map(e => h('li', {class: 'jobrow'}, chip('approved'), h('div', null, h('div', {class: 'clip-title'}, e.title), e.detail ? h('div', {class: 'clip-meta'}, e.detail) : null)));
    if (job.running && job.phase === 'stories') {
      for (let i = wins.length; i < total; i++) {
        if (i > wins.length) { items.push(h('li', {class: 'jobrow'}, chip('drafting', 'waiting'), h('div', {class: 'clip-title dim'}, `Story ${i + 1}`))); continue; }
        const text = stageEvent ? stageEvent.title : STAGE_TEXT[model.stage] || 'Starting';
        const problem = retries.length ? retries[retries.length - 1] : null;
        const note = problem ? `Last attempt: ${problem.reason || problem.title}${problem.detail ? '. ' + problem.detail.split('\n')[0].slice(0, 140) : ''}` : null;
        items.push(h('li', {class: 'jobrow current'}, chip('drafting'), h('div', null, h('div', {class: 'clip-title'}, `Story ${i + 1}: ${text}`),
          stepper(stepOf(stageEvent ? stageEvent.stage || stageEvent.title : '') || model.stage), note ? h('div', {class: 'clip-meta'}, note) : null)));
      }
    } else if (job.running && job.phase === 'videos') {
      items.push(h('li', {class: 'jobrow current'}, chip('rendering'), h('div', null, h('div', {class: 'clip-title'}, 'Rendering videos'), stepper('render'))));
    }
    fill(cards, items);

    dropped.hidden = !drops.length;
    fill(dropped, h('summary', null, `Dropped (${drops.length})`), h('ul', {class: 'activity'}, drops.map(e => h('li', null, h('strong', null, e.title), e.detail ? h('div', {class: 'dim'}, e.detail.split('\n')[0]) : null))));

    fill(queue, waiting.length ? [h('h3', null, `Up next · ${waiting.length}`), h('ol', {class: 'queue-list'}, waiting.map((q, i) => h('li', null, h('span', null, q.label),
      h('span', {class: 'actions'},
        h('button', {class: 'btn sm', type: 'button', disabled: i === 0, 'aria-label': `Move ${q.label} up`, onclick: async () => { await api('/api/queue/move', {id: q.id, direction: 'up'}); refresh(); }}, 'Up'),
        h('button', {class: 'btn sm', type: 'button', disabled: i === waiting.length - 1, 'aria-label': `Move ${q.label} down`, onclick: async () => { await api('/api/queue/move', {id: q.id, direction: 'down'}); refresh(); }}, 'Down'),
        h('button', {class: 'btn sm danger', type: 'button', 'aria-label': `Remove ${q.label} from the queue`, onclick: async () => { await api('/api/queue/remove', {id: q.id}); refresh(); }}, 'Remove'))))) ] : []);

    const shown = events.filter(e => (usageOn.input.checked || e.kind !== 'usage') && (!issuesOnly.input.checked || ['error', 'warning', 'retry', 'dropped'].includes(e.kind))).slice(-80).reverse();
    fill(activity, shown.length ? shown.map(e => h('li', null, h('strong', null, e.stage || e.kind), ' ', e.title, e.detail ? h('div', {class: 'dim'}, e.detail.split('\n')[0]) : null)) : [h('li', {class: 'dim'}, 'No activity yet.')]);
    raw.textContent = (d.log || []).slice(-200).join('\n');
    if (closed) return;
    clearTimeout(timer);
    timer = setTimeout(refresh, document.hidden ? 8000 : job.running ? 1500 : 5000);
  }
  source = new EventSource('/api/live');
  source.addEventListener('output', e => { try { const m = JSON.parse(e.data); if (m.text != null) liveText.textContent = m.text || 'Waiting for the model…'; } catch {} });
  await refresh();
  return () => { closed = true; clearTimeout(timer); source.close(); };
}
