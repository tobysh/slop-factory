import {api, h, timecode} from '../api.js';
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
  const minutesField = field('Length in minutes', minutes, {hint: ' '});
  const lengthPick = segmented('length', 'Length', LENGTHS, last.minutes || 2.7, v => { minutes.value = v; update(); });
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
    const hint = minutesField.el.querySelector('.hint');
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
    genre.el, ask.el, count.el, lengthPick, minutesField.el, format.el, renderBox.el,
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

  // run panel
  const head = h('h2', {id: 'run-head'}, 'Ready when you are');
  const sub = h('p', {class: 'dim'});
  const bar = h('div', {class: 'progress', role: 'progressbar', 'aria-labelledby': 'run-head', 'aria-valuemin': '0', 'aria-valuemax': '100'}, h('i'));
  const live = h('div', {class: 'sr-only', role: 'status', 'aria-live': 'polite'});
  const stop = h('button', {class: 'btn danger', type: 'button', hidden: true, onclick: async () => { await api('/api/stop', {}); refresh(); }}, 'Stop');
  const rows = h('ul', {class: 'jobrows', 'aria-label': 'Stories in this batch'});
  const queue = h('div', {class: 'queue'});
  const stageList = h('ol', {class: 'stages', 'aria-label': 'Pipeline stages'});
  const activity = h('ul', {class: 'activity'});
  const issuesOnly = check('Only things that need attention', false, {id: 'issues'});
  const liveText = h('pre', {class: 'live', tabindex: '0', 'aria-label': 'Live model answer'}, 'Start a batch to watch the model write.');
  const raw = h('pre', {class: 'live', tabindex: '0', 'aria-label': 'Console output'});
  const announceOn = check('Announce activity updates', false, {id: 'announce-activity'});
  const run = h('section', {class: 'runpanel panel stack', 'aria-label': 'Run'}, head, sub, bar, live, h('div', {class: 'actions'}, stop), rows, queue,
    h('details', null, h('summary', null, 'Pipeline stages'), stageList),
    h('details', null, h('summary', null, 'Activity'), h('div', {class: 'actions'}, issuesOnly.el, announceOn.el,
      h('a', {class: 'btn sm', href: '/api/log.txt', download: 'story-engine.log'}, 'Save activity log'), h('a', {class: 'btn sm', href: '/api/model-logs.zip', download: 'model-logs.zip'}, 'Download model logs')),
      h('div', {'aria-live': 'off', id: 'activity-region'}, activity)),
    h('details', null, h('summary', null, 'Live model output'), liveText),
    h('details', null, h('summary', null, 'Console output'), raw));
  announceOn.input.addEventListener('change', () => activity.parentElement.setAttribute('aria-live', announceOn.input.checked ? 'polite' : 'off'));
  view.append(h('div', {class: 'make'}, form, run));
  paintPresets(); update();

  let lastSaid = '', closed = false, timer = null, source = null;
  async function refresh() {
    let d;
    try { d = await api('/api/status'); } catch (e) { sub.textContent = 'Cannot reach the app. Reconnecting…'; return; }
    const {job, queue: waiting, activity: act} = d;
    const events = act.events || [];
    const started = job.started || 0;
    const wins = events.filter(e => e.stage === 'Approved');
    const drops = events.filter(e => e.kind === 'dropped');
    const retries = events.filter(e => e.kind === 'retry');
    const stageEvent = [...events].reverse().find(e => e.raw && /^\[stage\]/.test(e.raw.trim()));
    const model = d.model_activity || {};
    const stageKey = job.phase === 'videos' ? 'render' : model.stage || '';
    const total = job.count || 0;
    const elapsed = job.started ? Math.max(0, Math.floor((job.finished || Date.now() / 1000) - started)) : 0;
    stop.hidden = !job.running;
    head.textContent = job.running ? (job.label || 'Running') : job.error ? 'The last run stopped with an error' : job.started ? 'Last run finished' : 'Ready when you are';
    let pct = null, headline = '';
    if (job.running && job.phase === 'stories' && total) {
      pct = Math.min(100, wins.length / total * 100);
      headline = `${wins.length} of ${total} stories done · ${timecode(elapsed)} elapsed`;
      if (wins.length) headline += ` · about ${timecode(elapsed / wins.length * (total - wins.length))} left`;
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

    // one row per story slot: finished, the one being written, then waiting
    const items = [];
    wins.forEach(e => items.push(h('li', {class: 'jobrow'}, chip('approved'), h('div', null, h('div', {class: 'clip-title'}, e.title), e.detail ? h('div', {class: 'clip-meta'}, e.detail) : null))));
    if (job.running && job.phase === 'stories') {
      for (let i = wins.length; i < total; i++) {
        if (i === wins.length) {
          const text = stageEvent ? stageEvent.title : STAGE_TEXT[model.stage] || 'Starting';
          const problem = retries.length ? retries[retries.length - 1] : null;
          items.push(h('li', {class: 'jobrow current'}, chip('rendering'), h('div', null, h('div', {class: 'clip-title'}, `Story ${i + 1}: ${text}`),
            problem ? h('div', {class: 'clip-meta'}, `Last attempt needed work: ${problem.reason || problem.title}`) : null)));
        } else items.push(h('li', {class: 'jobrow'}, chip('drafting'), h('div', {class: 'clip-title dim'}, `Story ${i + 1}: waiting`)));
      }
    }
    drops.slice(-5).forEach(e => items.push(h('li', {class: 'jobrow'}, chip('rejected', 'dropped'), h('div', null, h('div', {class: 'clip-title'}, e.title), e.detail ? h('div', {class: 'clip-meta'}, e.detail.split('\n')[0]) : null))));
    rows.replaceChildren(...items);
    stageList.replaceChildren(...STAGES.map(([k, l]) => h('li', {'aria-current': k === stageKey && job.running ? 'step' : false, class: k === stageKey && job.running ? 'on' : ''}, l)));

    queue.replaceChildren(...(waiting.length ? [h('h3', null, `Up next · ${waiting.length}`), h('ol', {class: 'queue-list'}, waiting.map((q, i) => h('li', null, h('span', null, q.label),
      h('span', {class: 'actions'},
        h('button', {class: 'btn sm', type: 'button', disabled: i === 0, 'aria-label': `Move ${q.label} up`, onclick: async () => { await api('/api/queue/move', {id: q.id, direction: 'up'}); refresh(); }}, 'Up'),
        h('button', {class: 'btn sm', type: 'button', disabled: i === waiting.length - 1, 'aria-label': `Move ${q.label} down`, onclick: async () => { await api('/api/queue/move', {id: q.id, direction: 'down'}); refresh(); }}, 'Down'),
        h('button', {class: 'btn sm danger', type: 'button', 'aria-label': `Remove ${q.label} from the queue`, onclick: async () => { await api('/api/queue/remove', {id: q.id}); refresh(); }}, 'Remove'))))) ] : []));

    const shown = events.filter(e => !issuesOnly.input.checked || ['error', 'warning', 'retry', 'dropped'].includes(e.kind)).slice(-80).reverse();
    activity.replaceChildren(...(shown.length ? shown.map(e => h('li', null, h('strong', null, e.stage || e.kind), ' ', e.title, e.detail ? h('div', {class: 'dim'}, e.detail.split('\n')[0]) : null)) : [h('li', {class: 'dim'}, 'No activity yet.')]));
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
