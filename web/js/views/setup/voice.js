import {api, h} from '../../api.js';
import {field, select, saveBar} from '../../form.js';

export async function render(root) {
  const s = (await api('/api/status')).settings, n = s.narration;
  const keep = (list, cur) => list.some(([v]) => String(v) === String(cur)) ? list : [...list, [cur, String(cur)]];
  const f = {
    backend: field('Narration engine', select([['kokoro', 'Kokoro · free local voice'], ['edge', 'Edge · online voice']], n.backend, {id: 'tts_backend'})),
    local: field('Local voice', select(Object.entries(s.local_voices), n.local_voice, {id: 'tts_local_voice'})),
    edge: field('Edge voice', select(keep([['en-GB-RyanNeural', 'en-GB-RyanNeural'], ['en-GB-SoniaNeural', 'en-GB-SoniaNeural'], ['en-US-GuyNeural', 'en-US-GuyNeural'], ['en-US-JennyNeural', 'en-US-JennyNeural']], n.edge_voice), n.edge_voice, {id: 'tts_edge_voice'})),
    rate: field('Speaking rate (only when voice speed is Normal)', select(keep([['-10%', 'Slower (-10%)'], ['-5%', 'Relaxed (-5%)'], ['+0%', 'Normal'], ['+5%', 'Faster (+5%)'], ['+10%', 'Fast (+10%)']], n.rate), n.rate, {id: 'tts_rate'})),
    speed: field('Voice speed (the total speed-up)', select(keep([[1, 'Normal'], [1.1, '1.1x'], [1.2, '1.2x'], [1.3, '1.3x · TikTok'], [1.4, '1.4x'], [1.5, '1.5x']], n.speed), n.speed, {id: 'tts_speed'})),
    pitch: field('Voice pitch', select(keep([[0, 'Natural'], [1, 'Slightly higher (+1)'], [2, 'Higher (+2)'], [3, 'High (+3)'], [4, 'Very high (+4)']], n.pitch), n.pitch, {id: 'tts_pitch'})),
  };
  const sample = h('textarea', {id: 'tts_text', rows: '4', maxlength: '1500'}, 'I found her in the kitchen, holding the letter with both hands. "Did you know about this?" she asked. I pulled out the chair beside her. "No. But we are going to sort it out together."');
  const preview = field('Voice preview text', sample);
  const msg = h('p', {role: 'status', class: 'dim'});
  const audio = h('audio', {controls: true, hidden: true, 'aria-label': 'Voice preview'});
  const values = () => ({backend: f.backend.input.value, local_voice: f.local.input.value, edge_voice: f.edge.input.value, rate: f.rate.input.value, speed: parseFloat(f.speed.input.value), pitch: parseFloat(f.pitch.input.value)});
  const play = h('button', {class: 'btn', type: 'button', onclick: async () => {
    msg.textContent = 'Making the preview…';
    try {
      const res = await fetch('/api/narration/preview', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({narration: values(), text: sample.value})});
      if (!res.ok) throw new Error((await res.json()).error);
      audio.src = URL.createObjectURL(await res.blob()); audio.hidden = false; await audio.play().catch(() => {}); msg.textContent = 'Preview ready.';
    } catch (e) { msg.textContent = e.message; }
  }}, 'Preview voice');
  const tiktok = h('button', {class: 'btn', type: 'button', id: 'tts_tiktok', onclick: () => { f.speed.input.value = '1.3'; f.pitch.input.value = '2'; f.rate.input.value = '+0%'; bar.markDirty(); }}, 'TikTok voice preset');
  const form = h('div', {class: 'stack settings'}, h('p', {class: 'dim'}, s.kokoro_ready ? 'Kokoro is ready.' : 'Kokoro is not set up yet, so Edge is used. Run scripts/setup_kokoro.py to install the free local voice.'),
    f.backend.el, f.local.el, f.edge.el, f.rate.el, f.speed.el, f.pitch.el, preview.el, h('div', {class: 'actions'}, play, tiktok), msg, audio);
  const bar = saveBar(form, async () => { await api('/api/settings', {narration: values()}); return 'Saved to config.json. Used from the next render.'; }, {label: 'Save narration'});
  root.append(form, bar);
}
