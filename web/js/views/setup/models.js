import {api, h, fill} from '../../api.js';
import {field, text, number, select, check, saveBar} from '../../form.js';
import {badge, confirmDialog} from '../../ui.js';

const TASKS = {premises: 'Story ideas', beats: 'Outlines', write: 'Writing', repair: 'Corrections and repairs', continuity: 'Continuity checks', score: 'Quality scoring', compare: 'Sample comparisons', metadata: 'Titles and upload details'};
const BACKENDS = [['api', 'Anthropic API key'], ['cli', 'Claude Code login (claude -p)'], ['local', 'Local model · Ollama (no Claude usage)'], ['hybrid', 'Hybrid · local planning and checks, Claude Code writing']];
const RETENTION = [[0, 'Forever'], [7, '7 days'], [14, '14 days'], [30, '30 days'], [90, '90 days']];

/** One module builds the fields; each Setup page attaches its own part and saves only its own settings. part: models, quality or maintenance. */
export async function render(root, part = 'models') {
  const d = await api('/api/status');
  const s = d.settings;
  const retention = RETENTION.some(([v]) => v === s.reject_retention_days) ? RETENTION : [...RETENTION, [s.reject_retention_days, `${s.reject_retention_days} days`]];
  const f = {
    backend: field('Model backend', select(BACKENDS, s.backend, {id: 'backend'})),
    pass: field('Pass mark (average score, 1 to 10)', number(s.pass_mean, {id: 'pass_mean', min: 1, max: 10, step: 0.5})),
    url: field('Ollama address', text(s.local.url, {id: 'local_url'})),
    model: field('Default local model', select([[s.local.model, s.local.model]], s.local.model, {id: 'local_model'})),
    context: field('Context size', select([[8192, '8K · lower memory'], [16384, '16K · default'], [32768, '32K · more memory']], s.local.context, {id: 'local_context'})),
    keep: field('Keep rejected drafts', select(retention, s.reject_retention_days, {id: 'retention'}), {hint: 'Older rejected drafts are removed after each batch. Approved stories, videos and premise memory are never removed, and the database is backed up first.'}),
    sim: field('Premise similarity limit (0.3 to 0.99, lower is stricter)', number(s.premise_sim, {id: 'premise_sim', min: 0.3, max: 0.99, step: 0.01})),
    rounds: field('Head-to-head rounds against a sample (0 turns it off)', number(s.pairwise_rounds, {id: 'pairwise_rounds', min: 0, max: 5})),
    wins: field('Rounds the story must win', number(s.pairwise_min_wins, {id: 'pairwise_min_wins', min: 0, max: 5})),
    samples: field('Samples shown per story (0 to 6)', number(s.samples_per_prompt, {id: 'samples_per_prompt', min: 0, max: 6})),
    workers: field('Default stories in parallel (1 to 8)', number(s.workers, {id: 'workers', min: 1, max: 8})),
    write: field('Writer model (Claude)', text(s.models.write, {id: 'm_write'})),
    score: field('Scoring and judging model (Claude)', text(s.models.score, {id: 'm_score'})),
  };
  const tog = {continuity: check('Continuity checker (extra editor pass)', s.continuity, {id: 'continuity'}),
    engagement: check('Engagement hooks (closing question, open loops)', s.engagement, {id: 'engagement'}),
    bait: check('Comment bait (petty details, one debatable detail)', s.comment_bait, {id: 'comment_bait'})};
  const tasks = Object.keys(s.local_models || TASKS).map(k => [k, field(`${TASKS[k] || k}`, select([['', k === 'repair' ? 'Use writing model' : 'Use default model']], '', {id: `lm-${k}`}))]);
  const localBox = h('div', {class: 'stack'}, f.url.el, f.model.el, f.context.el,
    h('details', null, h('summary', null, 'Assign local models by task'), h('p', {class: 'hint'}, 'Leave a task on the default to use the default model. Hybrid keeps writing and corrections on Claude Code.'), tasks.map(t => t[1].el)));
  const msg = h('p', {role: 'status', class: 'dim'});
  const refreshBtn = h('button', {class: 'btn', type: 'button'}, 'Refresh model list');
  const checkBtn = h('button', {class: 'btn', type: 'button'}, 'Check local models');
  let installed = [];
  function fillModels(models) {
    installed = [...new Set(models)].sort();
    const fillOne = (sel, blank, current) => {
      const opts = [...(blank ? [h('option', {value: ''}, blank)] : []), ...installed.map(m => h('option', {value: m}, m))];
      if (current && !installed.includes(current)) opts.push(h('option', {value: current}, `${current} (not installed)`));
      sel.replaceChildren(...opts); sel.value = current || (blank ? '' : installed[0] || '');
    };
    fillOne(f.model.input, '', f.model.input.value || s.local.model);
    tasks.forEach(([k, fl]) => fillOne(fl.input, k === 'repair' ? 'Use writing model' : 'Use default model', fl.input.dataset.v ?? s.local_models[k] ?? ''));
  }
  tasks.forEach(([k, fl]) => { fl.input.dataset.v = s.local_models[k] || ''; });
  const taskValues = () => Object.fromEntries(tasks.map(([k, fl]) => [k, fl.input.value.trim()]));
  const localValues = () => ({url: f.url.input.value.trim(), model: f.model.input.value.trim(), context: +f.context.input.value});
  async function loadModels() {
    refreshBtn.disabled = true; msg.textContent = 'Loading installed models from Ollama…';
    try { const r = await api('/api/local/models?url=' + encodeURIComponent(f.url.input.value.trim())); tasks.forEach(([k, fl]) => { fl.input.dataset.v = fl.input.value; }); fillModels(r.models);
      msg.textContent = r.models.length ? `${r.models.length} installed models available.` : 'No local models installed on this Ollama server. Download one with ollama pull, then refresh.'; }
    catch (e) { msg.textContent = 'Could not load models. ' + e.message; }
    finally { refreshBtn.disabled = false; }
  }
  refreshBtn.onclick = loadModels;
  checkBtn.onclick = async () => {
    checkBtn.disabled = true; msg.textContent = 'Checking Ollama…';
    try { const r = await api('/api/local/check', {local: localValues(), local_models: taskValues(), backend: f.backend.input.value}); msg.textContent = r.message; }
    catch (e) { msg.textContent = e.message; } finally { checkBtn.disabled = false; }
  };
  function showBackend() {
    const b = f.backend.input.value, local = ['local', 'hybrid'].includes(b);
    localBox.hidden = !local; refreshBtn.hidden = checkBtn.hidden = !local;
    f.write.input.disabled = f.score.input.disabled = b !== 'api';
    tasks.forEach(([k, fl]) => { if (k === 'write' || k === 'repair') fl.input.disabled = b === 'hybrid'; });
    if (local && part === 'models' && !installed.length) loadModels();
  }
  f.backend.input.addEventListener('change', showBackend);

  const prune = h('button', {class: 'btn', type: 'button'}, 'Remove old drafts now');
  const pruneMsg = h('p', {role: 'status', class: 'dim'});
  prune.onclick = async () => {
    const days = +f.keep.input.value || 30;
    try {
      const r = await api('/api/admin/retention?days=' + days);
      if (!r.eligible) { pruneMsg.textContent = `No rejected drafts are older than ${days} days.`; return; }
      const ok = await confirmDialog({title: `Remove ${r.eligible} old rejected drafts?`, message: `Rejected drafts older than ${days} days are deleted. Approved stories, videos and premise memory stay. The database is backed up first.`, confirmLabel: 'Remove drafts', danger: true});
      if (!ok) return;
      const done = await api('/api/admin/prune', {days});
      pruneMsg.textContent = `Removed ${done.removed} rejected draft${done.removed === 1 ? '' : 's'}. Backup: ${done.backup}`;
    } catch (e) { pruneMsg.textContent = e.message; }
  };

  const STATE = {ready: ['approved', 'ready', 'Ready'], warning: ['review_state', 'attention', 'Optional']};
  const checks = h('div', {class: 'checks'}, h('p', {class: 'dim'}, 'Checking your setup…'));
  const readyHeading = h('h2', null, 'Setup checks');
  api('/api/readiness').then(r => fill(checks,
    h('p', {role: 'status'}, `Stories: ${r.stories_ready ? 'ready' : 'needs attention'} · Videos: ${r.videos_ready ? 'ready' : 'needs attention'}`),
    h('ul', {class: 'plain checklist'}, r.checks.map(c => {
      const [shape, role, label] = STATE[c.state] || ['failed', 'problem', 'Needs attention'];
      return h('li', {class: 'check-item'}, badge(shape, role, label), h('div', null, h('strong', null, c.name), h('div', {class: 'dim'}, c.detail), c.fix ? h('div', {class: 'fix'}, c.fix) : null));
    })))).catch(e => fill(checks, h('p', {role: 'alert'}, e.message)));

  const pages = {
    models: {body: [h('h2', null, 'Story generation'), f.backend.el, localBox, h('div', {class: 'actions'}, refreshBtn, checkBtn), msg],
      save: () => ({local: localValues(), local_models: taskValues(), backend: f.backend.input.value}), label: 'Save models'},
    quality: {body: [h('h2', null, 'Pass mark and originality'), f.pass.el, f.sim.el, f.rounds.el, f.wins.el, f.samples.el, f.workers.el,
      h('h2', null, 'Claude models'), f.write.el, f.score.el, h('h2', null, 'Extra passes'), tog.continuity.el, tog.engagement.el, tog.bait.el],
      save: () => ({pass_mean: f.pass.input.value, workers: f.workers.input.value, premise_sim: f.sim.input.value, samples_per_prompt: f.samples.input.value,
        pairwise_rounds: f.rounds.input.value, pairwise_min_wins: f.wins.input.value, continuity: tog.continuity.input.checked,
        engagement: tog.engagement.input.checked, comment_bait: tog.bait.input.checked,
        models: {write: f.write.input.value, beats: f.write.input.value, score: f.score.input.value, compare: f.score.input.value, continuity: f.score.input.value}}), label: 'Save quality settings'},
    maintenance: {body: [readyHeading, checks, h('h2', null, 'Rejected drafts'), f.keep.el, prune, pruneMsg],
      save: () => ({reject_retention_days: +f.keep.input.value}), label: 'Save maintenance'},
  };
  const chosen = pages[part];
  const form = h('div', {class: 'stack settings'}, chosen.body);
  const bar = saveBar(form, async () => { await api('/api/settings', chosen.save()); return 'Saved to config.json. New settings apply from the next batch.'; }, {label: chosen.label});
  root.append(form, bar);
  showBackend();
}
