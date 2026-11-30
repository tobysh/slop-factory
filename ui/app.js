'use strict';
/* ================================================================ helpers */
const $=id=>document.getElementById(id);
function h(tag,props,...kids){
 const el=document.createElement(tag);
 for(const [k,v] of Object.entries(props||{})){
  if(v==null||v===false)continue;
  if(k==='class')el.className=v;
  else if(k==='text')el.textContent=v;
  else if(k==='dataset')Object.assign(el.dataset,v);
  else if(k.startsWith('on')&&typeof v==='function')el.addEventListener(k.slice(2),v);
  else if(typeof v!=='string'&&k in el)el[k]=v;
  else el.setAttribute(k,v===true?'':v);
 }
 for(const c of kids.flat()){if(c==null||c===false)continue;el.append(c.nodeType?c:document.createTextNode(String(c)))}
 return el;
}
async function api(path,body){
 const r=await fetch(path,body!==undefined?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{});
 let data;try{data=await r.json()}catch(e){throw new Error(r.ok?'The app sent a reply it could not read.':`Request failed (${r.status}).`)}
 if(data&&data.error)throw new Error(data.error);
 return data;
}
async function postBlob(path,body){
 const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 if(!r.ok){let msg=`Request failed (${r.status}).`;try{msg=(await r.json()).error||msg}catch(e){}throw new Error(msg)}
 return r.blob();
}
function toast(message,kind='info',ms=4200){
 const el=h('div',{class:'toast '+kind,role:kind==='bad'?'alert':'status',text:message});
 $('toasts').append(el);setTimeout(()=>el.remove(),ms);
}
const fail=e=>toast(e.message||String(e),'bad',7000);
/** Two-step destructive button: the first click arms it, the second runs the action. No browser dialogs. */
function armed(btn,label,action){
 const original=btn.textContent;let timer=null;
 btn.addEventListener('click',async()=>{
  if(!btn.classList.contains('armed')){btn.classList.add('armed');btn.textContent=label;timer=setTimeout(()=>{btn.classList.remove('armed');btn.textContent=original},3500);return}
  clearTimeout(timer);btn.classList.remove('armed');btn.textContent=original;await action();
 });
 return btn;
}
async function busy(btn,fn){btn.disabled=true;btn.classList.add('busy');try{return await fn()}finally{btn.disabled=false;btn.classList.remove('busy')}}
async function copyText(text,btn){
 try{await navigator.clipboard.writeText(text);const t=btn.textContent;btn.textContent='Copied';setTimeout(()=>btn.textContent=t,1200)}
 catch(e){toast('Copying was blocked by the browser. Select the text and copy it instead.','warn')}
}
const plural=(n,word)=>`${n} ${word}${n===1?'':'s'}`;
const clock=s=>{s=Math.max(0,Math.round(s||0));return `${Math.floor(s/60)}:${String(s%60).padStart(2,'0')}`};
const elapsedText=s=>{s=Math.max(0,Math.floor(s));return s>=3600?`${Math.floor(s/3600)}h ${Math.floor(s%3600/60)}m`:`${Math.floor(s/60)}m ${String(s%60).padStart(2,'0')}s`};
const reasonText=status=>status.slice(9).replace(/_/g,' ');
const typing=e=>e.target.closest('input,textarea,select,[contenteditable],video,audio');

const state={settings:null,genres:[],wpm:145,job:null,rows:[],uploads:null,cal:null};

/* ================================================================ router */
const routes=['create','library','publish','video','samples','settings','admin'];
const titles={create:'Create',library:'Library',publish:'Publish',video:'Video design',samples:'Style samples',settings:'Settings',admin:'Admin'};
let route='create';
function parseHash(){
 const m=location.hash.match(/^#\/([a-z]+)(?:\/(\d+))?(?:\?(.*))?$/);
 return {route:m&&routes.includes(m[1])?m[1]:'create',id:m&&m[2]?+m[2]:null,query:Object.fromEntries(new URLSearchParams((m&&m[3])||''))};
}
function onRoute(){
 const {route:r,id,query}=parseHash();route=r;
 for(const x of routes)$('tab-'+x).classList.toggle('hidden',x!==r);
 document.querySelectorAll('#nav a').forEach(a=>{const on=a.dataset.route===r;a.classList.toggle('on',on);on?a.setAttribute('aria-current','page'):a.removeAttribute('aria-current')});
 updateTitle();
 if(r==='library'){if(query.f)setLibFilter(query.f);loadStories().then(()=>{if(id)select(id,{scroll:true})})}
 if(r==='publish')loadUploads();
 if(r==='samples')loadSamples();
 if(r==='settings'){loadSettings();checkReadiness()}
 if(r==='admin')loadAdmin();
 if(r==='video')loadVideo();
 window.scrollTo(0,0);
}
window.addEventListener('hashchange',onRoute);
function updateTitle(){
 const j=state.job,run=j&&j.running;
 document.title=(run?`● ${jobLabel(j)} · `:'')+titles[route]+' · Story Engine';
}

/* ================================================================ job polling */
let lastSeq=0,jobStarted=null,events=[],counts={},wasRunning=false,pollBusy=false,pollAgain=false,pollTimer=null,lastApproved=0,modelActivity={};
function jobLabel(j){
 if(!j||!j.running)return j&&j.error?'Needs attention':j&&j.started?'Finished':'Idle';
 if(j.stopping)return 'Stopping';
 if(j.kind==='upload')return 'Uploading';
 if(j.phase==='videos')return 'Rendering';
 return 'Writing';
}
async function pollJob(){
 clearTimeout(pollTimer);
 if(pollBusy){pollAgain=true;return}
 pollBusy=true;
 try{
  const r=await api(`/api/job?after=${lastSeq}${logView==='console'?'&log=1':''}`);
  $('conn-banner').classList.add('hidden');
  if(lastSeq>0&&(r.job.started!==jobStarted||r.sequence<lastSeq)){events=[];lastSeq=0;jobStarted=r.job.started;pollAgain=true;return}
  jobStarted=r.job.started;
  if(lastSeq===0)events=r.events;else events.push(...r.events);
  if(events.length>2000)events=events.slice(-2000);
  const changed=r.sequence!==lastSeq;lastSeq=r.sequence;
  counts=r.counts||{};state.job=r.job;state.wpm=r.wpm||state.wpm;modelActivity=r.model_activity||{};
  if(r.log)$('raw-log').textContent=r.log.join('\n');
  renderJob();
  if(changed)renderActivity();
  const j=r.job;
  if(j.running&&(counts.approved||0)>lastApproved){lastApproved=counts.approved;loadStories()}
  if(wasRunning&&!j.running)jobFinished(j);
  if(!wasRunning&&j.running)lastApproved=0;
  wasRunning=j.running;
 }catch(e){$('conn-banner').classList.remove('hidden')}
 finally{
  pollBusy=false;
  if(pollAgain){pollAgain=false;pollJob()}
  else pollTimer=setTimeout(pollJob,state.job&&state.job.running?1500:document.hidden?15000:5000);
 }
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)pollJob()});
function jobFinished(j){
 if(j.error)toast('The job stopped with an error: '+j.error,'bad',9000);
 else if(j.kind==='upload')toast(`Uploads finished: ${plural(j.made||0,'video')} uploaded.`,'ok');
 else toast(`Finished: ${plural(counts.approved||0,'story')} approved, ${plural(counts.videos||0,'video')} rendered.`,'ok');
 loadStories();loadUploads();
 if(route==='settings')renderSettingsLock();
}
function latestEvent(){for(let i=events.length-1;i>=0;i--){if(events[i].kind!=='usage')return events[i]}return null}
function renderJob(){
 const j=state.job;if(!j)return;
 const run=j.running,done=counts.approved||0,label=jobLabel(j);
 const percent=j.count?Math.min(100,done/j.count*100):0;
 const indeterminate=run&&(!j.count||j.phase==='videos'||j.kind==='upload');
 // sidebar card
 $('jc-dot').className='dot'+(run?' run':j.error?' err':j.started?' done':'');
 $('jc-title').textContent=run&&j.kind==='batch'&&j.phase!=='videos'&&j.count?`Writing ${done}/${j.count}`:label;
 const last=latestEvent();
 $('jc-detail').textContent=j.error||(last?last.title:run?'Starting…':j.started?'The last job has finished.':'No job running.');
 $('jc-bar').style.width=(run?percent:0)+'%';$('jc-meter').classList.toggle('busy',indeterminate);
 $('jc-stop').classList.toggle('hidden',!run);$('jc-stop').disabled=!!j.stopping;
 // create page
 $('job-state').textContent=label;$('job-state').className='chip '+(run?'ok':j.error?'bad':j.started?'acc':'');
 $('job-title').textContent=run?(j.kind==='upload'?'Uploading to YouTube':j.phase==='videos'?'Rendering videos':'Writing and reviewing stories'):j.error?'The last job needs attention':j.started?'Last job finished':'Ready when you are';
 $('job-detail').textContent=j.error||(j.started?`${done}${j.count?' of '+j.count:''} stories approved · ${plural(counts.videos||0,'video')} rendered`:'Your batch progress will appear here.');
 $('metric-approved').textContent=done;$('metric-videos').textContent=counts.videos||0;$('metric-retries').textContent=counts.retry||0;$('metric-dropped').textContent=counts.dropped||0;
 $('prog').style.width=percent+'%';$('progress').setAttribute('aria-valuenow',Math.round(percent));$('progress').classList.toggle('busy',indeterminate&&!percent);
 const issues=(counts.retry||0)+(counts.dropped||0)+(counts.warning||0)+(counts.error||0)+(counts.repair||0);$('issues-count').textContent=issues||'';
 for(const id of ['go','renderonly','library-render'])$(id).disabled=run;
 $('stop').classList.toggle('hidden',!run);$('stop').disabled=!!j.stopping;
 $('up-run').disabled=run||!dueCount();
 renderStages();tick();updateTitle();
 if(route==='settings')renderSettingsLock();
}
function tick(){
 const j=state.job;if(!j)return;
 const t=j.started?elapsedText((j.finished||Date.now()/1000)-j.started):'—';
 $('metric-time').textContent=t;$('jc-time').textContent=j.started?t:'';
}
setInterval(()=>{if(state.job&&state.job.running)tick();liveClock()},1000);
async function stopJob(){try{await api('/api/stop',{});toast('Stopping after the current step…');pollJob()}catch(e){fail(e)}}
$('stop').onclick=stopJob;$('jc-stop').onclick=stopJob;

/* ================================================================ activity log */
let logView='activity';const eventNodes=new Map();let renderedFor=null;
const kindLabels={retry:'Revising',dropped:'Dropped',success:'Done',usage:'Tokens',error:'Error',warning:'Notice',repair:'Repair',info:'Step'};
const issueKinds=['retry','dropped','warning','error','repair'];
function eventNode(e){
 if(eventNodes.has(e.id))return eventNodes.get(e.id);
 const time=h('time',{dateTime:e.time,text:new Date(e.time).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false})});
 const content=h('div',{class:'c'},h('div',{class:'t',text:e.title}));
 if(e.detail)content.append(h('details',{},h('summary',{text:[e.stage,e.reason,'Details'].filter(Boolean).join(' · ')}),h('pre',{text:e.detail})));
 const node=h('article',{class:'ev '+e.kind},time,h('span',{class:'badge',text:kindLabels[e.kind]||'Step'}),content);
 eventNodes.set(e.id,node);return node;
}
function renderActivity(){
 if(!['activity','issues','all'].includes(logView))return;
 const log=$('log');
 if(renderedFor!==jobStarted){eventNodes.clear();renderedFor=jobStarted}
 const follow=$('log-follow').checked&&log.scrollTop+log.clientHeight>=log.scrollHeight-60;
 const shown=events.filter(e=>logView==='all'||(logView==='issues'?issueKinds.includes(e.kind):e.kind!=='usage'));
 const nodes=shown.map(eventNode);
 if(!nodes.length)nodes.push(h('div',{class:'empty',text:events.length?'Nothing here. Everything in this batch went smoothly so far.':'No activity yet. Start a batch to follow its progress.'}));
 const scroll=log.scrollTop;log.replaceChildren(...nodes);log.scrollTop=follow?log.scrollHeight:scroll;
 if(eventNodes.size>2500){const keep=new Set(events.map(e=>e.id));for(const id of eventNodes.keys())if(!keep.has(id))eventNodes.delete(id)}
}
$('log-tabs').addEventListener('click',e=>{
 const b=e.target.closest('[role=tab]');if(!b)return;logView=b.dataset.view;
 document.querySelectorAll('#log-tabs [role=tab]').forEach(t=>t.setAttribute('aria-selected',String(t===b)));
 $('log').classList.toggle('hidden',!['activity','issues','all'].includes(logView));
 $('live-view').classList.toggle('hidden',logView!=='live');$('raw-log').classList.toggle('hidden',logView!=='console');
 if(logView==='console'||logView==='live')pollJob();
 renderActivity();
});
$('log-follow').onchange=()=>{if($('log-follow').checked)for(const id of ['log','raw-log','live-text'])$(id).scrollTop=$(id).scrollHeight};
$('log-menu-btn').onclick=e=>{e.stopPropagation();const open=$('log-menu').classList.toggle('hidden');$('log-menu-btn').setAttribute('aria-expanded',String(!open))};
document.addEventListener('click',()=>{$('log-menu').classList.add('hidden');$('log-menu-btn').setAttribute('aria-expanded','false')});

/* ================================================================ live model output */
let liveModel={},liveConnected=false;
const stageNames={premises:'Premises',beats:'Story plan',write:'Draft',repair:'Corrections',continuity:'Continuity',score:'Scoring',compare:'Comparison',metadata:'Upload details'};
const stageList=[['premises','Premises'],['beats','Plan'],['write','Draft'],['repair','Repair'],['continuity','Check'],['score','Score'],['compare','Compare'],['render','Video']];
function renderStages(){
 const j=state.job||{};
 const active=!j.running?null:j.phase==='videos'?'render':j.kind==='upload'?null:(liveModel.stage||modelActivity.stage);
 $('stage-strip').replaceChildren(...stageList.map(([key,label])=>{const li=h('li',{text:label});if(key===active){li.className='active';li.setAttribute('aria-current','step')}return li}));
}
function liveReadable(text){
 if($('live-raw').checked)return text;
 const m=text.match(/"body"\s*:\s*"((?:\\.|[^"\\])*)/s);if(!m)return text;
 let body=m[1];if(body.endsWith('\\'))body=body.slice(0,-1);
 try{return JSON.parse('"'+body+'"')}catch(e){return body.replace(/\\n/g,'\n').replace(/\\"/g,'"')}
}
function liveClock(){
 const d=liveModel;if(!d.started)return;
 const now=Date.now()/1000,elapsed=Math.floor((d.finished||now)-d.started),quiet=Math.max(0,Math.floor(now-d.updated));
 const parts=[stageNames[d.stage]||d.stage,d.model,`${elapsed}s`,`${(d.characters||0).toLocaleString()} characters`];
 if(d.output_tokens!=null)parts.push(`${d.output_tokens.toLocaleString()} tokens`);
 if(['waiting','streaming'].includes(d.state))parts.push(d.state==='waiting'?'waiting for first output':`last output ${quiet}s ago`);
 $('live-meta').textContent=parts.filter(Boolean).join(' · ');
 $('live-note').textContent=d.error||(!liveConnected?'Reconnecting to the live feed. The batch continues on the server.':d.truncated?'Showing the latest 100,000 characters. The pipeline keeps the full answer.':d.state==='waiting'?'The model is loading or reading its prompt. No answer text yet.':quiet>20&&d.state==='streaming'?'No new text recently. The model request is still open.':'Draft output is shown before quality checks. Prompts and model thinking are not displayed.');
}
function renderLive(data){
 liveModel=data;const box=$('live-text');
 const follow=$('log-follow').checked&&box.scrollTop+box.clientHeight>=box.scrollHeight-60,scroll=box.scrollTop;
 const text=data.text||(data.state==='waiting'?'Waiting for the model’s first answer…':'Start a batch to watch the local model write.');
 const display=liveReadable(text);
 if(box.textContent!==display){box.textContent=display;box.scrollTop=follow?box.scrollHeight:scroll}
 const labels={waiting:'Reading prompt',streaming:'Writing live',complete:'Complete',error:'Request failed',stopped:'Stopped'};
 $('live-state').textContent=labels[data.state]||'Waiting for a batch';
 $('live-state').className='chip '+(data.state==='streaming'?'ok':data.state==='error'?'bad':'');
 $('live-dot').classList.toggle('hidden',data.state!=='streaming');$('live-dot').classList.toggle('run',data.state==='streaming');
 liveClock();renderStages();
}
const liveFeed=new EventSource('/api/live');
liveFeed.addEventListener('output',ev=>{liveConnected=true;try{renderLive(JSON.parse(ev.data))}catch(e){$('live-note').textContent='Could not read a live update. Waiting for the next one.'}});
liveFeed.onopen=()=>{liveConnected=true;liveClock()};
liveFeed.onerror=()=>{liveConnected=false;liveClock()};
$('live-raw').onchange=()=>renderLive(liveModel);
$('live-copy').onclick=()=>copyText($('live-text').textContent,$('live-copy'));

/* ================================================================ create */
const presets=[[1.5,'90s'],[2.7,'Short ~3m'],[10,'10m'],[20,'20m'],[30,'30m']];
$('presets').replaceChildren(...presets.map(([m,l])=>h('button',{type:'button',dataset:{m},text:l})));
$('presets').onclick=e=>{const b=e.target.closest('[data-m]');if(b){$('minutes').value=b.dataset.m;hint()}};
function hint(){
 const m=parseFloat($('minutes').value)||0,fmt=$('fmt').value,wpm=state.wpm;
 document.querySelectorAll('#presets button').forEach(b=>b.classList.toggle('on',+b.dataset.m===m));
 const note=fmt==='youtube_pair'?'Landscape full story plus a vertical opening excerpt under 3 minutes with a spoken callout. Set the Related video in YouTube Studio after uploading.'
  :m>3.9?'Long-form: written in parts from a story plan and posted as a regular video, not a Short. Slower and costs more per story.'
  :fmt!=='vertical'?'':m>2.9?'Over the 3-minute Shorts and Reels limit. Narration is sped up to fit, but only so far.'
  :m<1.0?'Under a minute: not eligible for TikTok Creator Rewards.':'Good short-form length. The headline is read first.';
 $('wordhint').textContent=`About ${Math.round(m*wpm)} words per story at ${wpm} words per minute. ${note}`;
}
$('minutes').oninput=hint;
$('split').onchange=()=>{$('partminutes').disabled=!$('split').checked};
$('fmt').onchange=()=>{const paired=$('fmt').value==='youtube_pair';if(paired){$('minutes').value=30;$('split').checked=false;$('partminutes').disabled=true}$('split').disabled=paired;hint()};
$('genre').onchange=()=>$('askbox').classList.toggle('hidden',$('genre').value!=='askreddit');
$('go').onclick=()=>busy($('go'),async()=>{
 try{await api('/api/start',{genre:$('genre').value,count:+$('count').value,minutes:+$('minutes').value,workers:+$('workers').value,render:$('render').checked,format:$('fmt').value,split_minutes:$('split').checked?+$('partminutes').value:0,ask_style:$('askstyle').value});
  toast(`Batch started: ${plural(+$('count').value,'story')}.`,'ok');pollJob()}catch(e){fail(e)}});
$('renderonly').onclick=()=>startRenderMissing($('renderonly'));
$('library-render').onclick=()=>startRenderMissing($('library-render'));
function startRenderMissing(btn){return busy(btn,async()=>{try{await api('/api/render',{format:$('fmt').value,split_minutes:$('split').checked?+$('partminutes').value:0});toast('Rendering missing videos. Progress is in the sidebar.','ok');pollJob()}catch(e){fail(e)}})}
function envWarning(){
 const st=state.settings;if(!st)return '';
 if(st.backend==='api'&&!st.has_api_key)return 'No ANTHROPIC_API_KEY found. Set it before starting the UI, or switch to the Claude Code login backend in Settings.';
 if(['cli','hybrid'].includes(st.backend)&&!st.has_claude_cli)return 'The "claude" command was not found on PATH. Install Claude Code and log in first.';
 if(!st.has_ffmpeg)return 'ffmpeg was not found: stories will work, but videos cannot be rendered. Install ffmpeg.';
 if(!st.footage_files)return 'No footage in the footage/ folder yet. Add gameplay clips you have the rights to before rendering videos.';
 return '';
}
function applyCreateSettings(){
 const st=state.settings;if(!st)return;
 const w=envWarning();$('warn').textContent=w;$('warn').classList.toggle('hidden',!w);
 const single=['local','hybrid'].includes(st.backend);$('workers').disabled=single;if(single)$('workers').value=1;
 $('workers-hint').textContent=single?'Local and hybrid backends write one story at a time.':'';
}

/* ================================================================ glance & quality */
function dueCount(){const u=state.uploads;if(!u)return 0;const room=Math.max(0,u.max_per_day-u.uploaded_24h);return Math.min(room,u.items.filter(i=>i.status==='approved'&&i.attempts<u.max_attempts).length)}
function renderGlance(){
 const rows=state.rows;
 const n=f=>rows.filter(FILTERS.find(x=>x[0]===f)[2]).length;
 $('g-review').textContent=n('review');$('g-missing').textContent=n('missing');$('g-ready').textContent=n('ready');
 $('nav-library').textContent=n('review')||'';
 const u=state.uploads,waiting=u?u.items.filter(i=>i.status==='review').length:0,queued=u?u.items.filter(i=>['review','approved'].includes(i.status)).length:0;
 $('g-queue').textContent=u?queued:'—';$('nav-publish').textContent=waiting||'';
 const c=state.cal;if(!c)return;
 const rej=Object.entries(c.rejected||{}).sort((a,b)=>b[1]-a[1]),total=rej.reduce((s,[,v])=>s+v,0),approved=n('approved');
 $('g-rate').textContent=approved+total?`${Math.round(approved/(approved+total)*100)}% approved`:'—';
 $('g-reasons').replaceChildren(...(rej.length?rej.map(([k,v])=>h('div',{class:'bar-row'},h('span',{text:k.replace(/_/g,' ')}),h('b',{text:v}),h('div',{class:'meter'},h('i',{style:`width:${v/rej[0][1]*100}%`})))):[h('div',{class:'empty sm',text:'No rejections yet.'})]));
 $('cal').textContent=c.rated?`You rated ${c.rated} stories (average ${c.avg_human}; the model gave ${c.avg_model}). `+(c.correlation==null?'Rate at least 3, with some variety, to see whether the model agrees with you.':`Agreement ${c.correlation}: near 1 means the automatic scores match your taste.`):'Rate stories in the Library to check whether the automatic scores match your taste.';
}

/* ================================================================ library */
const FILTERS=[
 ['review','To review',r=>r.status==='approved'&&r.human_rating==null],
 ['missing','Needs video',r=>r.status==='approved'&&!r.has_video],
 ['ready','Video ready',r=>r.has_video],
 ['approved','Approved',r=>r.status==='approved'],
 ['rejected','Rejected',r=>r.status.startsWith('rejected:')],
 ['all','All',()=>true]];
let libFilter=localStorage.getItem('libFilter')||'approved',selectedId=null,lastIndex=0,shown=[],viewToken=0;
if(!FILTERS.some(f=>f[0]===libFilter))libFilter='approved';
function setLibFilter(f){if(FILTERS.some(x=>x[0]===f)){libFilter=f;localStorage.setItem('libFilter',f);renderStories()}}
async function loadStories(){
 try{const [rows,cal]=await Promise.all([api('/api/stories'),api('/api/calibration')]);state.rows=rows;state.cal=cal;renderStories();renderGlance();api('/api/analytics').then(showPerf).catch(e=>{$('perfsum').textContent=e.message})}
 catch(e){$('library-count').textContent='Could not load the library: '+e.message}
}
function scoreClass(v){const pass=state.settings?state.settings.pass_mean:7;return v==null?'':v>=pass?'hi':v<pass-1.5?'lo':'mid'}
function statusChip(r){
 if(r.status.startsWith('rejected:'))return h('span',{class:'chip bad',text:'Rejected · '+reasonText(r.status)});
 if(r.upload==='uploaded')return h('span',{class:'chip acc',text:'Uploaded'});
 if(r.has_video)return h('span',{class:'chip ok',text:'Video ready'});
 return h('span',{class:'chip',text:r.scores&&r.scores.human_override?'Override · needs video':'Needs video'});
}
function renderStories(){
 const rows=state.rows,query=$('library-search').value.trim().toLowerCase(),sort=$('library-sort').value;
 $('library-filters').replaceChildren(...FILTERS.map(([key,label,test])=>h('button',{type:'button','aria-pressed':String(key===libFilter),dataset:{f:key}},label,h('b',{text:rows.filter(test).length}))));
 const test=FILTERS.find(f=>f[0]===libFilter)[2];
 shown=rows.filter(r=>test(r)&&(!query||`${r.id} ${r.title} ${r.genre}`.toLowerCase().includes(query)));
 const by={new:(a,b)=>b.id-a.id,old:(a,b)=>a.id-b.id,score:(a,b)=>(b.model_mean??-1)-(a.model_mean??-1),rating:(a,b)=>(b.human_rating??-1)-(a.human_rating??-1)}[sort];
 shown.sort(by);
 $('library-count').textContent=`${shown.length} of ${rows.length} stories`;
 const list=$('stories');
 if(!shown.length){list.replaceChildren(h('li',{class:'empty',text:rows.length?'No stories match. Try another filter or search.':'No stories yet. Start a batch or add your own story.'}));return}
 list.replaceChildren(...shown.map(r=>{
  const mins=(r.words/state.wpm).toFixed(1);
  return h('li',{class:'item',role:'option',id:'story-'+r.id,'aria-selected':String(r.id===selectedId),dataset:{id:r.id}},
   h('div',{class:'item-title',text:r.title}),
   h('div',{class:'item-meta'},h('span',{text:'#'+r.id}),h('span',{text:r.genre}),h('span',{text:`${mins} min`}),
    r.model_mean!=null?h('span',{class:'score '+scoreClass(r.model_mean),title:'Model score',text:r.model_mean.toFixed(1)}):null,
    r.human_rating!=null?h('span',{title:'Your rating',text:'★ '+r.human_rating}):null,r.views!=null?h('span',{title:'YouTube views',text:fmtN(r.views)+' views'}):null,statusChip(r)));
 }));
}
$('library-filters').onclick=e=>{const b=e.target.closest('[data-f]');if(b)setLibFilter(b.dataset.f)};
$('library-search').oninput=renderStories;$('library-sort').onchange=renderStories;
$('stories').onclick=e=>{const li=e.target.closest('[data-id]');if(li)select(+li.dataset.id)};
function markSelected(){document.querySelectorAll('#stories .item').forEach(li=>li.setAttribute('aria-selected',String(+li.dataset.id===selectedId)))}
function select(id,{scroll=false}={}){
 selectedId=id;const i=shown.findIndex(r=>r.id===id);if(i>=0)lastIndex=i;
 markSelected();history.replaceState(null,'',`#/library/${id}`);
 const li=$('story-'+id);if(li)li.scrollIntoView({block:scroll?'center':'nearest'});
 view(id);
}
function move(delta){
 if(!shown.length)return;
 let i=shown.findIndex(r=>r.id===selectedId);
 i=i<0?(delta>0?lastIndex:lastIndex-1):i+delta;
 select(shown[Math.max(0,Math.min(shown.length-1,i))].id);
}
function closeStory(){
 selectedId=null;$('viewer-body').classList.add('hidden');$('viewer-empty').classList.remove('hidden');$('lib').classList.remove('detail-open');
 const v=document.querySelector('#viewer-body video');if(v)v.pause();
 markSelected();history.replaceState(null,'','#/library');
}
document.addEventListener('keydown',e=>{
 if(route!=='library'||e.ctrlKey||e.metaKey||e.altKey||document.querySelector('dialog[open]'))return;
 if(e.key==='Escape'&&e.target===$('library-search')){$('library-search').blur();return}
 if(typing(e))return;
 if(e.key==='j'||e.key==='ArrowDown'){e.preventDefault();move(1)}
 else if(e.key==='k'||e.key==='ArrowUp'){e.preventDefault();move(-1)}
 else if(e.key==='/'){e.preventDefault();$('library-search').focus()}
 else if(e.key==='Escape'&&selectedId)closeStory();
 else if(/^[0-9]$/.test(e.key)&&selectedId){const row=state.rows.find(r=>r.id===selectedId);if(row&&row.status==='approved')rate(e.key==='0'?10:+e.key)}
});
async function rate(value){
 const id=selectedId;
 try{const r=await api('/api/story/rating',{id,rating:value});
  const row=state.rows.find(x=>x.id===id);if(row)row.human_rating=value;
  state.cal=r.calibration;document.querySelectorAll('#v-rating button[data-v]').forEach(b=>b.classList.toggle('on',+b.dataset.v===value));
  renderStories();renderGlance();toast(value==null?'Rating cleared.':`Rated ${value}/10.`,'ok',1600);
 }catch(e){fail(e)}
}
function scoreBars(scores){
 const keys=['hook','twist','pacing','voice','tts','structure'].filter(k=>typeof scores[k]==='number');
 if(!keys.length)return null;
 return h('div',{class:'scores'},...keys.flatMap(k=>{const v=scores[k];return [h('span',{text:k==='tts'?'Read-aloud':k}),h('div',{class:'meter '+(v<5?'lo':v>=8?'hi':'')},h('i',{style:`width:${v*10}%`})),h('b',{text:v})]}));
}
async function view(id){
 const token=++viewToken;
 let s;try{s=await api('/api/story?id='+id)}catch(e){fail(e);return}
 if(token!==viewToken)return;
 const row=state.rows.find(r=>r.id===id)||{},rejected=s.status.startsWith('rejected:'),running=!!(state.job&&state.job.running),m=s.video_meta;
 const mins=(s.words/state.wpm).toFixed(1);
 const tools=[];
 if(rejected){const b=h('button',{class:'btn primary',text:'Approve anyway',disabled:running,title:running?'Available when the current job finishes.':'Approve this saved draft so it can be rendered.'});
  b.onclick=()=>busy(b,async()=>{try{await api('/api/story/override',{id});toast('Approved. You can render it now.','ok');await loadStories();view(id)}catch(e){fail(e)}});tools.push(b)}
 const renderBtn=label=>{const b=h('button',{class:s.has_video?'btn ghost':'btn primary',text:label,disabled:running});b.onclick=()=>busy(b,async()=>{try{await api('/api/story/render',{id});toast('Rendering started. Progress is in the sidebar.','ok');pollJob()}catch(e){fail(e)}});return b};
 if(!rejected&&!s.has_video)tools.push(renderBtn(s.scores&&s.scores.render_options?'Render saved choices':'Render video'));
 if(s.has_video){
  tools.push(h('a',{class:'btn primary',href:`/api/video?id=${id}`,download:s.video_file||`${s.file_stem}.mp4`,text:'Download video'}));
  if(m&&m.description){const cap=h('button',{class:'btn secondary',text:'Copy upload caption'});cap.onclick=()=>copyText(m.description,cap);tools.push(cap)}
 }
 const copy=h('button',{class:'btn secondary',text:'Copy text'});copy.onclick=()=>copyText(`${s.title}\n\n${s.body}`,copy);
 tools.push(copy,h('a',{class:'btn ghost',href:'/api/story.txt?id='+id,text:'Download .txt'}));
 if(!rejected&&s.has_video)tools.push(renderBtn('Render again'));
 const design=h('button',{class:'btn ghost',text:'Preview in video design'});design.onclick=()=>{useStoryInDesign(s);location.hash='#/video'};tools.push(design);
 tools.push(h('span',{class:'spacer'}));
 tools.push(armed(h('button',{class:'btn danger',text:'Delete'}),'Click again to delete',async()=>{
  try{await api('/api/story/delete',{id});toast('Story deleted. Its premise stays remembered so it is not repeated.','ok');
   state.rows=state.rows.filter(r=>r.id!==id);renderStories();renderGlance();
   if(shown.length)move(1);else closeStory()}catch(e){fail(e)}}));

 const side=[];
 if(!rejected){
  side.push(h('div',{},h('p',{class:'section-label',text:'Your rating'}),h('div',{class:'rating',id:'v-rating'},
   ...Array.from({length:10},(_,i)=>{const v=i+1;return h('button',{type:'button',class:s.human_rating===v?'on':'',dataset:{v},text:v,title:`Rate ${v} (key ${v===10?0:v})`,onclick:()=>rate(v)})}),
   h('button',{type:'button',class:'clear',text:'Clear',onclick:()=>rate(null)}))));
 }
 const bars=scoreBars(s.scores||{});
 if(bars){const mean=row.model_mean!=null?` · average ${row.model_mean.toFixed(1)}`:'';const pw=s.scores.pairwise?` · head-to-head ${typeof s.scores.pairwise==='object'?JSON.stringify(s.scores.pairwise):s.scores.pairwise}`:'';
  side.push(h('div',{},h('p',{class:'section-label',text:'Model scores'+mean+pw}),bars))}
 if(rejected)side.push(h('div',{class:'callout bad'},h('strong',{text:'Rejected: '+reasonText(s.status)}),(s.scores&&(s.scores.rejection_feedback||s.scores.notes))||'No detailed feedback was saved.'));
 else if(s.scores&&s.scores.human_override)side.push(h('div',{class:'callout warn'},h('strong',{text:'Approved by your override. Originally rejected: '+reasonText(s.scores.human_override.previous_status)}),s.scores.rejection_feedback||s.scores.notes||''));
 else if(s.scores&&s.scores.notes)side.push(h('div',{class:'callout info'},h('strong',{text:'Editor notes'}),s.scores.notes));

 let videoCol=null;
 if(s.has_video){
  const flags=m?[`${m.duration}s`,m.format,m.format==='vertical'&&m.shorts_eligible===false?'too long for Shorts':null,m.tiktok_rewards_eligible===false?'under 1 min for TikTok rewards':null,m.pairing_instructions||null].filter(Boolean).join(' · '):'';
  const extra=[];
  for(const p of (m&&m.series_parts)||[])extra.push(h('a',{class:'btn ghost sm',href:`/api/video?id=${id}&part=${p.part}`,download:p.file.split('/').pop(),text:'Part '+p.part}));
  if(m&&m.short_file)extra.push(h('a',{class:'btn ghost sm',href:`/api/video?id=${id}&variant=short`,download:m.short_file.split('/').pop(),text:'Download Short'}));
  videoCol=h('div',{class:'v-video'},h('video',{controls:true,preload:'metadata',src:`/api/video?id=${id}&t=${Date.now()}`,class:m&&m.format==='horizontal'?'landscape':''}),h('p',{class:'hint',text:flags}),extra.length?h('div',{class:'dl-row'},extra):null);
 }
 const bait=(s.scores&&s.scores.comment_bait)||[];
 const body=$('viewer-body');
 const old=body.querySelector('video');if(old)old.pause();
 body.replaceChildren(
  h('button',{class:'btn ghost sm v-back',text:'← All stories',onclick:closeStory}),
  h('div',{class:'v-head'},h('div',{},h('h2',{text:s.title}),h('div',{class:'v-meta'},statusChip({...row,status:s.status,has_video:s.has_video}),h('span',{text:`#${s.id} · ${s.genre} · ${s.words} words · about ${mins} min`}))),
   h('button',{class:'btn ghost sm',text:'✕',title:'Close (Esc)','aria-label':'Close story',onclick:closeStory})),
  h('div',{class:'toolbar'},tools),
  h('div',{class:'v-grid'+(videoCol?'':' novideo')},videoCol,h('div',{class:'v-side'},side)),
  s.stats?h('p',{class:'sub',style:'margin-bottom:14px',text:`On YouTube: ${fmtN(s.stats.views)} views · ${fmtPct(s.stats.avg_view_pct)} watched on average · ${fmtS(s.stats.avg_view_duration)} average watch · ${fmtN(s.stats.likes)} likes`}):null,
  s.premise?h('div',{style:'margin-bottom:14px'},h('p',{class:'section-label',text:'Premise'}),h('p',{class:'premise',text:s.premise})):null,
  bait.length?h('div',{style:'margin-bottom:14px'},h('p',{class:'section-label',text:'Planted for comments'}),h('p',{class:'premise',text:bait.join(' · ')})):null,
  h('p',{class:'section-label',text:'Story'}),h('p',{class:'story-body',text:s.body}));
 $('viewer-empty').classList.add('hidden');body.classList.remove('hidden');$('lib').classList.add('detail-open');
 $('viewer').scrollTop=0;
}

/* ---------------------------------------------------------------- import dialog */
function iwords(){const n=($('ititle').value+' '+$('ibody').value).trim().split(/\s+/).filter(Boolean).length;
 $('iwords').textContent=n?`${n} words, about ${(n/state.wpm).toFixed(1)} min read aloud`+(n/state.wpm>2.95&&$('imode').value==='single'&&!$('iextraspeed').checked?'. This makes a full-length video with no extra speed-up.':''):''}
function importMode(){
 const mode=$('imode').value,paired=mode==='pair';$('iformat').disabled=paired;if(paired)$('iformat').value='horizontal';
 $('ipartbox').classList.toggle('hidden',mode!=='split');
 const extra=mode==='single'&&$('iformat').value==='vertical';$('iextraspeed').disabled=!extra;if(!extra)$('iextraspeed').checked=false;
 $('imodehint').textContent=mode==='split'?'Keeps your voice speed. Every part opens with the title; later parts repeat about 10 seconds.':paired?'Landscape full video plus a vertical opening Short under 3 minutes. Set the Related video link in YouTube Studio.':$('iextraspeed').checked?'Speeds narration up within the existing limit to fit a Short. Very long stories can still run over 3 minutes.':'Keeps your voice speed and the full story with no time limit. Over 3 minutes is a regular upload.';
 iwords();
}
$('import-open').onclick=()=>{importMode();$('import-dialog').showModal();$('ititle').focus()};
$('import-form').addEventListener('submit',e=>{if(!e.submitter||e.submitter.value!=='cancel')e.preventDefault()});
$('ibody').oninput=iwords;$('ititle').oninput=iwords;
$('imode').onchange=importMode;$('iformat').onchange=importMode;$('iextraspeed').onchange=importMode;
$('ifile').onchange=async()=>{const f=$('ifile').files[0];if(!f)return;const t=(await f.text()).trim(),i=t.indexOf('\n');
 if(i>0&&!$('ititle').value){$('ititle').value=t.slice(0,i).replace(/^#+\s*/,'').trim();$('ibody').value=t.slice(i+1).trim()}else $('ibody').value=t;iwords()};
async function importStory(render,btn){return busy(btn,async()=>{try{
 const r=await api('/api/story/import',{genre:$('igenre').value,title:$('ititle').value,body:$('ibody').value,render,video_mode:$('imode').value,format:$('iformat').value,part_minutes:+$('ipartminutes').value,allow_extra_speedup:$('iextraspeed').checked});
 $('import-dialog').close();$('ititle').value='';$('ibody').value='';$('ifile').value='';iwords();
 toast(`Added as #${r.id}.`+(r.warnings.length?' '+r.warnings.join(' '):'')+(r.rendering?' Rendering now.':''),r.warnings.length?'warn':'ok',7000);
 if(r.rendering)pollJob();
 setLibFilter('all');await loadStories();select(r.id,{scroll:true});
}catch(e){$('imsg').textContent=e.message}})}
$('iadd').onclick=()=>importStory(true,$('iadd'));$('iaddonly').onclick=()=>importStory(false,$('iaddonly'));

/* ================================================================ publish */
const UP_FILTERS=[['review','Needs review'],['approved','Approved'],['failed','Failed'],['uploaded','Uploaded'],['skipped','Skipped'],['all','All']];
const UP_CHIPS={review:['info','Needs review'],approved:['acc','Approved'],uploaded:['ok','Uploaded'],failed:['bad','Failed'],skipped:['','Skipped']};
let upFilter=null,upGenre='',upMin=null,upSort='new',upPreview=null;const upSel=new Set();
function upVisible(items,status,genre,min,sort){
 const out=items.filter(i=>(status==='all'||i.status===status)&&(!genre||i.genre===genre)&&(min==null||(i.model_mean!=null&&i.model_mean>=min)));
 return out.sort((a,b)=>sort==='old'?a.id-b.id:sort==='score'?(b.model_mean??-1)-(a.model_mean??-1)||b.id-a.id:b.id-a.id);
}
async function loadUploads(){
 try{state.uploads=await api('/api/uploads');renderUploads();renderGlance();$('up-run').disabled=!!(state.job&&state.job.running)||!dueCount()}
 catch(e){$('up-setup').textContent='Could not load the upload queue: '+e.message;$('up-setup').classList.remove('hidden')}
}
function renderUploads(){
 const u=state.uploads;if(!u)return;
 const count=s=>s==='all'?u.items.length:u.items.filter(i=>i.status===s).length;
 if(!upFilter)upFilter=count('review')?'review':'all';
 const setup=!u.client_ready?'YouTube is not set up. Download an OAuth client file to secrets/youtube_client.json, then run: .venv/bin/python publisher.py auth youtube'
  :!u.signed_in?'Not signed in to YouTube. Run: .venv/bin/python publisher.py auth youtube':'';
 $('up-setup').textContent=setup;$('up-setup').classList.toggle('hidden',!setup);
 const due=dueCount();
 $('up-summary').replaceChildren(
  ...[['Uploaded in the last 24 hours',`${u.uploaded_24h} of ${u.max_per_day}`],['Due on the next run',plural(due,'video')],['Privacy',u.privacy],['Review',u.require_review?'Required before upload':'Automatic'],['YouTube account',u.signed_in?'Signed in':'Not signed in']]
   .map(([k,v])=>h('div',{},h('span',{text:k}),h('strong',{text:v}))));
 $('up-run').textContent=due?`Upload ${plural(due,'due video')}`:'Nothing due to upload';
 $('up-filters').replaceChildren(...UP_FILTERS.map(([k,l])=>h('button',{type:'button','aria-pressed':String(k===upFilter),dataset:{f:k}},l,h('b',{text:count(k)}))));
 const genres=[...new Set(u.items.map(i=>i.genre).filter(Boolean))].sort();
 if(upGenre&&!genres.includes(upGenre))upGenre='';
 $('up-genre').replaceChildren(h('option',{value:'',text:'All genres'}),...genres.map(g=>h('option',{value:g,text:g})));$('up-genre').value=upGenre;
 const items=upVisible(u.items,upFilter,upGenre,upMin,upSort);
 if(upPreview!=null&&!items.some(i=>i.id===upPreview))upPreview=null;
 for(const id of [...upSel])if(!items.some(i=>i.id===id))upSel.delete(id);
 $('up-empty').textContent=u.items.length?'Nothing in this list.':'No rendered videos yet. Render videos and they appear here for review.';
 $('up-empty').classList.toggle('hidden',items.length>0);
 $('up-rows').replaceChildren(...items.flatMap(i=>{
  const [cc,cl]=UP_CHIPS[i.status]||['',i.status];
  const btn=(label,status,cls='ghost')=>h('button',{class:'btn sm '+cls,text:label,onclick:()=>setUploads([i.id],status)});
  const actions=i.status==='review'?[btn('Approve','approved','primary'),btn('Skip','skipped')]:i.status==='approved'?[btn('Back to review','review')]
   :i.status==='failed'?[btn('Retry','approved','secondary'),btn('Skip','skipped')]:i.status==='skipped'?[btn('Restore','review')]
   :i.remote_id?[h('a',{class:'btn sm ghost',href:'https://youtube.com/watch?v='+encodeURIComponent(i.remote_id),target:'_blank',rel:'noopener',text:'Open on YouTube ↗'})]:[];
  const cb=h('input',{type:'checkbox','aria-label':'Select '+i.title,checked:upSel.has(i.id),disabled:i.status==='uploaded',onchange:e=>{e.target.checked?upSel.add(i.id):upSel.delete(i.id);renderBulk()}});
  const pv=h('button',{type:'button',class:'btn sm ghost',text:upPreview===i.id?'Hide preview':'Preview','aria-expanded':String(upPreview===i.id),onclick:()=>{upPreview=upPreview===i.id?null:i.id;renderUploads()}});
  const row=h('tr',{},h('td',{class:'cb'},cb),
   h('td',{},h('a',{class:'t-title',href:`#/library/${i.id}`,text:i.title}),h('div',{class:'t-sub',text:[`#${i.id}`,i.genre,i.model_mean!=null?`score ${i.model_mean}`:null,i.upload_title&&i.upload_title!==i.title?`Upload title: ${i.upload_title}`:null].filter(Boolean).join(' · ')}),
    i.error?h('div',{class:'t-err',text:`${i.error} (attempt ${i.attempts} of ${u.max_attempts})`}):null),
   h('td',{class:'num',text:i.duration?clock(i.duration):'—'}),
   h('td',{},h('span',{class:'chip '+cc,text:cl})),
   h('td',{class:'row-actions'},pv,...actions));
  return upPreview===i.id?[row,h('tr',{class:'up-preview'},h('td'),h('td',{colspan:4},h('video',{controls:true,preload:'none',src:`/api/video?id=${i.id}`})))]:[row];
 }));
 $('up-all').checked=items.length>0&&items.filter(i=>i.status!=='uploaded').every(i=>upSel.has(i.id));
 renderBulk();
}
function renderBulk(){$('up-bulk').classList.toggle('hidden',!upSel.size);$('up-selected').textContent=`${upSel.size} selected`}
async function setUploads(ids,status){
 try{const r=await api('/api/uploads/status',{ids,status});state.uploads=r;upSel.clear();renderUploads();renderGlance();
  const verb={approved:'approved',skipped:'skipped',review:'moved back to review'}[status];
  toast(r.changed.length?`${plural(r.changed.length,'video')} ${verb}.`:'Nothing changed: those videos are not in a state that allows it.',r.changed.length?'ok':'warn')}
 catch(e){fail(e)}
}
$('up-filters').onclick=e=>{const b=e.target.closest('[data-f]');if(b){upFilter=b.dataset.f;upSel.clear();renderUploads()}};
$('up-genre').onchange=e=>{upGenre=e.target.value;renderUploads()};
$('up-min').oninput=e=>{const v=parseFloat(e.target.value);upMin=Number.isFinite(v)?v:null;renderUploads()};
$('up-sort').onchange=e=>{upSort=e.target.value;renderUploads()};
$('up-all').onchange=e=>{const items=upVisible(state.uploads.items,upFilter,upGenre,upMin,upSort).filter(i=>i.status!=='uploaded');items.forEach(i=>e.target.checked?upSel.add(i.id):upSel.delete(i.id));renderUploads()};
$('up-bulk').onclick=e=>{const b=e.target.closest('[data-bulk]');if(b)setUploads([...upSel],b.dataset.bulk)};
$('up-run').onclick=()=>busy($('up-run'),async()=>{try{await api('/api/uploads/run',{});toast('Uploading. Progress is in the sidebar.','ok');pollJob()}catch(e){fail(e)}});

/* ================================================================ video design */
// One schema drives the controls: `when` hides fields that do not apply to the current choices.
const post=v=>v.card==='post',cardOn=v=>v.card!=='off',boxOff=v=>!v.caption_box;
const DESIGN=[
 {title:'Background footage',fields:[
  {k:'footage_crop_x',label:'Crop position, left to right',type:'range',min:0,max:1,step:.01,fmt:'pct',hint:'Which part of wide footage stays in a vertical frame.'},
  {k:'footage_zoom',label:'Zoom',type:'range',min:1,max:1.6,step:.05,fmt:'x'},
  {k:'footage_dim',label:'Darken',type:'range',min:0,max:.8,step:.05,fmt:'pct',hint:'Makes captions easier to read on bright footage.'},
  {k:'footage_blur',label:'Blur',type:'range',min:0,max:20,step:1,fmt:'px'},
  {k:'footage_saturation',label:'Colour saturation',type:'range',min:0,max:2,step:.05,fmt:'x'},
  {k:'footage_vignette',label:'Vignette (darker edges)',type:'check'},
 ]},
 {title:'Effects',fields:[
  {k:'footage_grade',label:'Colour grade',type:'select',options:[['none','None'],['warm','Warm'],['cool','Cool'],['noir','Black and white'],['horror','Horror (cold, washed out)'],['vhs','VHS tape']],hint:'Applied to the footage only, never to the card, graphic or captions.'},
  {k:'footage_contrast',label:'Contrast',type:'range',min:.5,max:1.6,step:.05,fmt:'x'},
  {k:'footage_brightness',label:'Brightness',type:'range',min:-.3,max:.3,step:.01,fmt:'raw'},
  {k:'footage_grain',label:'Film grain',type:'range',min:0,max:40,step:1,fmt:'raw'},
  {k:'cut_effect',label:'At each footage cut',type:'select',options:[['none','Plain cut'],['flash','Soft white flash'],['dip','Quick dip to black']],hint:'A brief, gentle flash or dip. Not shown in the still preview.'},
  {k:'video_fade_in',label:'Fade in from black',type:'range',min:0,max:2,step:.05,fmt:'s',hint:'Keep it short: the first second is the hook.'},
  {k:'video_fade_out',label:'Fade out to black',type:'range',min:0,max:2,step:.05,fmt:'s'},
 ]},
 {title:'Custom graphic',fields:[
  {k:'_graphics',type:'graphics',full:true},
  {k:'graphic',label:'Overlay',type:'asset',empty:'None',hint:'A logo, sticker or full-frame border from your graphics. Use only images you have the rights to.',full:true},
  {k:'graphic_timing',label:'Show',type:'select',options:[['always','For the whole video'],['title','Only with the title card'],['after_title','Only after the title card']],when:v=>!!v.graphic},
  {k:'graphic_size',label:'Width',type:'range',min:.05,max:1,step:.01,fmt:'pct',when:v=>!!v.graphic},
  {k:'graphic_opacity',label:'Opacity',type:'range',min:.1,max:1,step:.05,fmt:'pct',when:v=>!!v.graphic},
  {k:'graphic_x',label:'Position, left to right',type:'range',min:0,max:1,step:.01,fmt:'pct',when:v=>!!v.graphic},
  {k:'graphic_y',label:'Position, top to bottom',type:'range',min:0,max:1,step:.01,fmt:'pct',when:v=>!!v.graphic,hint:'Shorts, Reels and TikTok cover roughly the top 12% and bottom 22% with their own buttons and text.'},
 ]},
 {title:'Title card',fields:[
  {k:'card',label:'Layout',type:'select',options:[['post','Social post'],['text','Text panel'],['off','No title card']]},
  {k:'font',label:'Font',type:'font'},
  {k:'card_name',label:'Channel name',type:'text',max:40,when:post},
  {k:'card_handle',label:'Handle',type:'text',max:30,placeholder:'@yourchannel',when:post},
  {k:'_avatar',type:'avatar',when:v=>post(v)&&v.card_avatar,full:true},
  {sub:'Show',when:post},
  {k:'card_avatar',label:'Avatar',type:'check',when:post},
  {k:'card_awards',label:'Award row',type:'check',when:post},
  {k:'card_footer',label:'Like, comment and share row',type:'check',when:post},
  {k:'card_award_emoji',label:'Award emoji (space-separated)',type:'text',max:60,when:v=>post(v)&&v.card_awards,full:true},
  {k:'card_share_label',label:'Share label',type:'text',max:12,placeholder:'Blank hides it',when:v=>post(v)&&v.card_footer},
  {k:'card_align',label:'Title alignment',type:'select',options:[['left','Left'],['center','Centred']],when:post},
  {sub:'Colours',when:cardOn},
  {k:'card_background',label:'Card',type:'color',when:cardOn},
  {k:'card_image',label:'Background image',type:'asset',empty:'None (plain colour)',when:post,hint:'Cropped to fill the card, under the text. Upload images under Custom graphic. Pick a text colour that stays readable on it.',full:true},
  {k:'card_text',label:'Title text',type:'color',when:cardOn},
  {k:'card_muted',label:'Handle and icons',type:'color',when:post},
  {k:'card_accent',label:'Avatar circle (no image)',type:'color',when:v=>post(v)&&v.card_avatar},
  {k:'card_opacity',label:'Card opacity',type:'range',min:.4,max:1,step:.05,fmt:'pct',when:cardOn},
  {k:'card_border_color',label:'Border',type:'color',when:v=>post(v)&&v.card_border_width>0},
  {sub:'Shape and position',when:cardOn},
  {k:'card_width',label:'Card width',type:'range',min:.5,max:.95,step:.01,fmt:'pct',when:post},
  {k:'card_y',label:'Position, top to bottom',type:'range',min:.15,max:.85,step:.01,fmt:'pct',when:cardOn},
  {k:'card_font_scale',label:'Title size',type:'range',min:.6,max:1.5,step:.05,fmt:'x',when:cardOn},
  {k:'card_padding',label:'Padding',type:'range',min:.6,max:1.8,step:.05,fmt:'x',when:post},
  {k:'card_radius',label:'Corner radius',type:'range',min:0,max:60,step:1,fmt:'px',when:post},
  {k:'card_shadow',label:'Shadow',type:'range',min:0,max:2,step:.1,fmt:'x',when:post},
  {k:'card_border_width',label:'Border width',type:'range',min:0,max:8,step:1,fmt:'px',when:post},
  {k:'card_line_height',label:'Title line spacing',type:'range',min:1,max:1.6,step:.05,fmt:'x',when:post},
  {k:'card_name_scale',label:'Name size',type:'range',min:.6,max:1.6,step:.05,fmt:'x',when:post},
  {k:'card_avatar_scale',label:'Avatar size',type:'range',min:.6,max:1.6,step:.05,fmt:'x',when:v=>post(v)&&v.card_avatar},
  {k:'title_wrap_chars',label:'Characters per title line',type:'range',min:12,max:40,step:1,fmt:'raw',when:v=>v.card==='text'},
  {sub:'Timing'},
  {k:'read_title',label:'Read the title aloud',type:'check'},
  {k:'title_secs',label:'Hold when not read aloud (s)',type:'number',min:0,max:15,step:.5},
  {k:'card_fade_in',label:'Card fade in',type:'range',min:0,max:1,step:.05,fmt:'s',when:post},
  {k:'card_fade_out',label:'Card fade out',type:'range',min:0,max:1,step:.05,fmt:'s',when:post},
 ]},
 {title:'Captions',fields:[
  {k:'captions',label:'Show story captions',type:'check'},
  {k:'caption_animation',label:'Pop animation',type:'check',when:v=>v.captions},
  {k:'caption_highlight',label:'Highlight',type:'select',options:[['karaoke','Each word as it is spoken'],['off','No highlight']],when:v=>v.captions},
  {k:'caption_font',label:'Caption font',type:'font',placeholder:'Same as title',when:v=>v.captions},
  {k:'caption_bold',label:'Bold',type:'check',when:v=>v.captions},
  {k:'caption_uppercase',label:'All capitals',type:'check',when:v=>v.captions},
  {k:'caption_italic',label:'Italic',type:'check',when:v=>v.captions},
  {k:'caption_pop',label:'Pop strength',type:'range',min:0,max:10,step:1,fmt:'raw',when:v=>v.captions&&v.caption_animation},
  {sub:'Colours',when:v=>v.captions},
  {k:'caption_color',label:'Spoken-word highlight',type:'color',when:v=>v.captions&&v.caption_highlight==='karaoke'},
  {k:'caption_base_color',label:'Text',type:'color',when:v=>v.captions},
  {k:'caption_outline_color',label:'Outline',type:'color',when:v=>v.captions&&boxOff(v)},
  {k:'caption_outline',label:'Outline thickness',type:'range',min:0,max:3,step:.1,fmt:'x',when:v=>v.captions&&boxOff(v)},
  {k:'caption_shadow',label:'Shadow',type:'range',min:0,max:3,step:.1,fmt:'x',when:v=>v.captions&&boxOff(v)},
  {k:'caption_box',label:'Background box',type:'check',when:v=>v.captions},
  {k:'caption_box_color',label:'Box colour',type:'color',when:v=>v.captions&&v.caption_box},
  {k:'caption_box_opacity',label:'Box opacity',type:'range',min:0,max:1,step:.05,fmt:'pct',when:v=>v.captions&&v.caption_box},
  {sub:'Size and layout',when:v=>v.captions},
  {k:'caption_scale',label:'Size',type:'range',min:.5,max:1.5,step:.05,fmt:'x',when:v=>v.captions},
  {k:'caption_spacing',label:'Letter spacing',type:'range',min:0,max:10,step:1,fmt:'px',when:v=>v.captions},
  {k:'caption_words',label:'Words per caption (doubled for landscape)',type:'number',min:1,max:8,step:1,when:v=>v.captions},
  {k:'caption_x',label:'Horizontal position',type:'range',min:.1,max:.9,step:.01,fmt:'pct',when:v=>v.captions},
  {k:'caption_y',label:'Position in vertical videos',type:'range',min:.1,max:.9,step:.01,fmt:'pct',when:v=>v.captions},
  {k:'caption_y_horizontal',label:'Position in landscape videos',type:'range',min:.1,max:.9,step:.01,fmt:'pct',when:v=>v.captions},
 ]},
 {title:'Overlays',fields:[
  {k:'watermark',label:'Watermark',type:'text',max:40,placeholder:'@yourchannel',hint:'Shown for the whole video. Leave blank for none.',full:true},
  {k:'watermark_y',label:'Watermark position, top to bottom',type:'range',min:.03,max:.97,step:.01,fmt:'pct',when:v=>!!v.watermark,hint:'Shorts, Reels and TikTok cover roughly the top 12% and bottom 22% with their own buttons and text.'},
  {k:'watermark_opacity',label:'Watermark opacity',type:'range',min:.1,max:1,step:.05,fmt:'pct',when:v=>!!v.watermark},
  {k:'watermark_scale',label:'Watermark size',type:'range',min:.5,max:2,step:.05,fmt:'x',when:v=>!!v.watermark},
  {k:'watermark_color',label:'Watermark colour',type:'color',when:v=>!!v.watermark},
  {k:'progress_bar',label:'Progress bar',type:'check',hint:'A thin bar that fills as the video plays.',full:true},
  {k:'progress_color',label:'Bar colour',type:'color',when:v=>v.progress_bar},
  {k:'progress_position',label:'Bar position',type:'select',options:[['top','Top'],['bottom','Bottom (YouTube draws its own bar here)']],when:v=>v.progress_bar},
  {k:'progress_height',label:'Bar thickness',type:'range',min:2,max:24,step:1,fmt:'px',when:v=>v.progress_bar},
  {k:'progress_track_color',label:'Track behind the bar',type:'color',when:v=>v.progress_bar&&v.progress_track_opacity>0},
  {k:'progress_track_opacity',label:'Track opacity',type:'range',min:0,max:1,step:.05,fmt:'pct',when:v=>v.progress_bar},
  {k:'next_part_text',label:'End caption on split videos',type:'text',max:40,hint:'{n} becomes the next part number. Shown for the last 3 seconds.',full:true},
 ]}];
const DESIGN_PRESETS={
 'Bold yellow':{caption_uppercase:true,caption_bold:true,caption_highlight:'karaoke',caption_color:'#FFE500',caption_base_color:'#FFFFFF',caption_box:false,caption_scale:1.15,caption_outline:1.4,caption_shadow:1.5,caption_words:2},
 'Boxed':{caption_box:true,caption_box_color:'#000000',caption_box_opacity:.65,caption_highlight:'karaoke',caption_color:'#FFE500',caption_base_color:'#FFFFFF',caption_uppercase:false},
 'Minimal':{caption_highlight:'off',caption_animation:false,caption_bold:false,caption_box:false,caption_outline:.6,caption_shadow:.5,card_awards:false,card_footer:false,card_radius:16,card_shadow:.5},
 'Dark card':{card_background:'#16181C',card_text:'#F2F3F5',card_muted:'#9AA0AA',card_accent:'#7C6CF2',card_opacity:.94},
 'Cinematic':{footage_dim:.25,footage_vignette:true,footage_saturation:.85,caption_bold:true,caption_shadow:2,card_background:'#111317',card_text:'#F4F4F5',card_muted:'#A1A1AA',card_opacity:.88},
 'Horror grade':{footage_grade:'horror',footage_grain:10,footage_vignette:true,footage_dim:.15,cut_effect:'dip',video_fade_in:.3,video_fade_out:.6},
 'Creator kit':{watermark:'@yourchannel',watermark_opacity:.5,progress_bar:true,progress_color:'#FFE500',progress_height:8},
};
let videoLoaded=false,videoDefaults={},videoKeys=[],videoSaved={},videoPreviewUrl=null,previewTimer=null,previewBusy=false,previewDirty=false,previewRevision=0,avatarState={},graphicChoices=[];
const assetOptions=empty=>[new Option(empty||'None',''),...graphicChoices.map(n=>new Option(n,n))];
// Graphic pickers list the files in assets/graphics/; refill them after an upload or delete, keeping each choice.
function refreshAssetSelects(){document.querySelectorAll('select.asset-select').forEach(el=>{const v=el.value;el.replaceChildren(...assetOptions(el.dataset.empty));el.value=graphicChoices.includes(v)?v:''})}
const fmtValue=(f,v)=>f==='pct'?Math.round(v*100)+'%':f==='x'?v.toFixed(2)+'×':f==='px'?v+' px':f==='s'?v.toFixed(2)+' s':String(v);
// `prefix` 'qa-' builds a copy for the preview's quick-edit panel; it writes through to the 'va-' control.
function designField(f,prefix='va-'){
 if(f.sub)return h('div',{class:'design-sub',text:f.sub,dataset:{when:DESIGN_WHEN.push(f.when)-1}});
 if(f.type==='graphics'&&prefix!=='va-')return null;
 const id=prefix+f.k,full=f.full||f.type==='range';
 let control;
 if(f.type==='avatar')control=prefix==='va-'?h('div',{class:'avatar-row',id:'avatar-row'}):null;
 else if(f.type==='graphics')control=prefix==='va-'?h('div',{class:'graphics-row',id:'graphics-row'}):null;
 else if(f.type==='asset')control=h('select',{id,class:'asset-select',dataset:{empty:f.empty||'None'}},...assetOptions(f.empty));
 else if(f.type==='check')control=h('label',{class:'check'},h('input',{type:'checkbox',id}),f.label);
 else if(f.type==='select')control=h('select',{id},...f.options.map(([v,l])=>new Option(l,v)));
 else if(f.type==='color'){const pick=h('input',{type:'color',id,'aria-label':f.label});const hex=h('input',{type:'text',maxlength:7,'aria-label':f.label+' hex',dataset:{hexFor:id}});control=h('div',{class:'color-field'},pick,hex)}
 else if(f.type==='range')control=h('input',{type:'range',id,min:f.min,max:f.max,step:f.step});
 else if(f.type==='number')control=h('input',{type:'number',id,min:f.min,max:f.max,step:f.step});
 else control=h('input',{type:'text',id,maxlength:f.max||60,placeholder:f.placeholder||'',list:f.type==='font'?'video-fonts':null});
 const label=f.type==='check'||f.type==='avatar'||f.type==='graphics'?null:h('label',{for:id},f.label,f.type==='range'?h('output',{dataset:{value:f.k,fmt:f.fmt}}):null);
 return h('div',{class:'field'+(full?' full':'')+(f.type==='check'?' check-field':''),dataset:{when:DESIGN_WHEN.push(f.when)-1}},label,control,f.hint?h('span',{class:'hint',text:f.hint}):null);
}
const DESIGN_WHEN=[];
$('design-groups').replaceChildren(
 ...DESIGN.map(g=>h('div',{class:'card'},h('div',{class:'card-head'},h('h2',{text:g.title})),h('div',{class:'design-grid'},...g.fields.map(f=>designField(f))))),
 h('datalist',{id:'video-fonts'},...['Noto Sans','Noto Serif','DejaVu Sans','Liberation Sans','Liberation Serif','sans','serif'].map(f=>h('option',{value:f}))));
$('design-presets').replaceChildren(...Object.keys(DESIGN_PRESETS).map(name=>h('button',{type:'button',text:name,onclick:()=>{setVideoValues({...videoValues(),...DESIGN_PRESETS[name]});queueVideoPreview();toast(`Applied “${name}”. Save the design to keep it.`,'info',2500)}})));
function videoValues(){const v={};for(const key of videoKeys){const el=$('va-'+key);if(!el)continue;v[key]=el.type==='checkbox'?el.checked:['range','number'].includes(el.type)?Number(el.value):el.value}return v}
function setVideoValues(value){for(const [key,v] of Object.entries(value)){const el=$('va-'+key);if(el){if(el.type==='checkbox')el.checked=v;else el.value=v}}videoLabels()}
function videoLabels(){
 const v=videoValues();
 // quick-edit copies follow the main controls
 document.querySelectorAll('#vp-quick [id^="qa-"]').forEach(el=>{const src=$('va-'+el.id.slice(3));if(!src||document.activeElement===el)return;if(el.type==='checkbox')el.checked=src.checked;else el.value=src.value});
 document.querySelectorAll('#tab-video output[data-value]').forEach(el=>{el.textContent=fmtValue(el.dataset.fmt,v[el.dataset.value])});
 document.querySelectorAll('#tab-video [data-hex-for]').forEach(el=>{if(document.activeElement!==el)el.value=$(el.dataset.hexFor).value.toUpperCase()});
 document.querySelectorAll('#tab-video [data-when]').forEach(el=>{const w=DESIGN_WHEN[+el.dataset.when];el.classList.toggle('hidden',!!w&&!w(v))});
}
function videoDirty(){$('va-bar').classList.toggle('hidden',JSON.stringify(videoValues())===JSON.stringify(videoSaved))}
function renderAvatar(){
 const row=$('avatar-row');if(!row)return;
 const img=avatarState.exists?h('img',{src:'/api/video/avatar?t='+Date.now(),alt:'Current avatar'}):h('div',{class:'avatar-empty',text:'None'});
 const input=h('input',{type:'file',accept:'image/png,image/jpeg,image/webp',class:'hidden',onchange:async e=>{
  const f=e.target.files[0];if(!f)return;if(f.size>4e6){toast('The image is over 4 MB. Choose a smaller one.','warn');return}
  const data=await new Promise((ok,bad)=>{const r=new FileReader();r.onload=()=>ok(r.result);r.onerror=bad;r.readAsDataURL(f)});
  try{avatarState=(await api('/api/video/avatar',{image:data})).avatar;renderAvatar();queueVideoPreview();toast('Avatar saved. It is used by the next render.','ok')}catch(err){fail(err)}}});
 const upload=h('button',{type:'button',class:'btn secondary sm',text:avatarState.exists?'Replace image':'Upload image',onclick:()=>input.click()});
 const remove=avatarState.uploaded?h('button',{type:'button',class:'btn ghost sm',text:'Remove',onclick:async()=>{try{avatarState=(await api('/api/video/avatar/delete',{})).avatar;renderAvatar();queueVideoPreview()}catch(err){fail(err)}}}):null;
 row.replaceChildren(img,h('div',{},h('div',{class:'actions',style:'margin:0'},upload,remove,input),h('span',{class:'hint',text:avatarState.exists?(avatarState.uploaded?'Square-cropped to 512 px.':`Using ${avatarState.name} from the assets folder.`):'Without an image, the first letter of the channel name is shown.'})));
}
function renderGraphics(){
 const row=$('graphics-row');if(!row)return;
 const input=h('input',{type:'file',accept:'image/png,image/webp,image/jpeg',class:'hidden',onchange:async e=>{
  const f=e.target.files[0];e.target.value='';if(!f)return;if(f.size>8e6){toast('The image is over 8 MB. Choose a smaller one.','warn');return}
  const data=await new Promise((ok,bad)=>{const r=new FileReader();r.onload=()=>ok(r.result);r.onerror=bad;r.readAsDataURL(f)});
  try{const r=await api('/api/video/graphic',{image:data,name:f.name});graphicChoices=r.graphics;refreshAssetSelects();renderGraphics();
   if(!$('va-graphic').value){$('va-graphic').value=r.name}queueVideoPreview();toast(`Added ${r.name}. Save the design to use it in renders.`,'ok')}catch(err){fail(err)}}});
 const tiles=graphicChoices.map(name=>h('figure',{class:'graphic-tile'},
  h('img',{src:'/api/video/graphic?name='+encodeURIComponent(name)+'&t='+Date.now(),alt:name}),
  h('figcaption',{text:name,title:name}),
  h('button',{type:'button',class:'btn ghost sm',text:'Delete','aria-label':'Delete '+name,onclick:async()=>{
   if(!confirm(`Delete ${name} from the graphics folder?`))return;
   try{graphicChoices=(await api('/api/video/graphic/delete',{name})).graphics;refreshAssetSelects();renderGraphics();queueVideoPreview()}catch(err){fail(err)}}})));
 row.replaceChildren(
  h('div',{class:'actions',style:'margin:0'},h('button',{type:'button',class:'btn secondary sm',text:'Upload image',onclick:()=>input.click()}),input,
   h('span',{class:'hint',text:'PNG or WebP with transparency works best. Stored in assets/graphics/.'})),
  tiles.length?h('div',{class:'graphic-tiles'},...tiles):h('p',{class:'hint',text:'No graphics yet. Upload a logo, sticker, frame or card background.'}));
}
async function loadVideo(){
 if(videoLoaded)return;
 try{const s=(await api('/api/status')).settings;videoDefaults=s.video_defaults;videoKeys=Object.keys(s.video_defaults);avatarState=s.avatar||{};
  graphicChoices=s.graphic_choices||[];refreshAssetSelects();
  setVideoValues(s.video);videoSaved=videoValues();renderAvatar();renderGraphics();
  for(const name of s.footage_choices)$('vp-footage').add(new Option(name,name));
  // Preview on real footage by default: the remembered clip, or the first one.
  const remembered=localStorage.getItem('previewFootage');
  if(s.footage_choices.length){$('vp-footage').value=s.footage_choices.includes(remembered)?remembered:s.footage_choices[0];$('vp-frame').value=localStorage.getItem('previewFrame')||5}
  videoLoaded=true;videoDirty();queueVideoPreview()}
 catch(e){$('vp-message').textContent=e.message}
}
function queueVideoPreview(){videoLabels();videoDirty();previewRevision++;clearTimeout(previewTimer);previewTimer=setTimeout(renderVideoPreview,450)}
async function renderVideoPreview(){
 if(!videoLoaded)return;if(previewBusy){previewDirty=true;return}
 previewBusy=true;previewDirty=false;const revision=previewRevision;$('vp-message').textContent='Rendering preview…';
 try{const r=await fetch('/api/video/preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({video:videoValues(),format:$('vp-format').value,stage:$('vp-stage').value,title:$('vp-title').value,caption:$('vp-caption').value,footage:$('vp-footage').value,frame_at:Number($('vp-frame').value)})});
  if(!r.ok){let msg=`Request failed (${r.status}).`;try{msg=(await r.json()).error||msg}catch(e){}throw new Error(msg)}
  const blob=await r.blob();let layout=null;try{layout=JSON.parse(r.headers.get('X-Preview-Layout')||'null')}catch(e){}
  if(revision!==previewRevision){previewDirty=true;return}
  setPreviewLayout(layout);
  const next=URL.createObjectURL(blob);$('vp-image').src=next;$('vp-image').classList.remove('hidden');$('vp-placeholder').classList.add('hidden');
  $('vp-framebox').style.aspectRatio=$('vp-format').value==='vertical'?'9 / 16':'16 / 9';
  $('vp-download').href=next;$('vp-download').classList.remove('hidden');if(videoPreviewUrl)URL.revokeObjectURL(videoPreviewUrl);videoPreviewUrl=next;
  $('vp-message').textContent='Rendered with the real video renderer.';
 }catch(e){$('vp-message').textContent=e.message}
 finally{previewBusy=false;if(previewDirty)renderVideoPreview()}
}
$('appearance-controls').addEventListener('input',e=>{
 const hex=e.target.dataset&&e.target.dataset.hexFor;
 if(hex){if(/^#[0-9a-fA-F]{6}$/.test(e.target.value)){$(hex).value=e.target.value;queueVideoPreview()}return}
 if(/^v[ap]-/.test(e.target.id))queueVideoPreview();
});
$('appearance-controls').addEventListener('change',e=>{
 if(e.target.id==='vp-footage')localStorage.setItem('previewFootage',e.target.value);
 if(e.target.id==='vp-frame')localStorage.setItem('previewFrame',e.target.value);
 if(e.target.tagName==='SELECT'||e.target.type==='checkbox')queueVideoPreview();
});
/* ---- click and drag on the preview */
// The server measures where each element landed (video_preview.render_preview_layout); clicking one opens
// its settings beside the preview, and dragging moves it by changing the position settings it reports.
const PREVIEW_PARTS={
 footage:{label:'Background footage',keys:['footage_crop_x','footage_zoom','footage_dim','footage_blur','footage_saturation','footage_vignette','footage_grade','footage_contrast','footage_brightness','footage_grain']},
 graphic:{label:'Custom graphic',keys:['graphic','graphic_timing','graphic_size','graphic_opacity','graphic_x','graphic_y'],more:'_graphics'},
 card:{label:'Title card',keys:['card','card_y','card_width','card_background','card_image','card_opacity','card_radius','card_shadow','card_padding','card_border_width','card_border_color']},
 card_avatar:{label:'Avatar',keys:['card_avatar','card_avatar_scale','card_accent'],more:'_avatar'},
 card_name:{label:'Channel name',keys:['card_name','card_handle','card_name_scale','card_text']},
 card_awards:{label:'Award row',keys:['card_awards','card_award_emoji']},
 card_title:{label:'Headline',keys:['font','card_text','card_font_scale','card_align','card_line_height']},
 card_footer:{label:'Like, comment and share row',keys:['card_footer','card_share_label','card_muted']},
 title_text:{label:'Title text',keys:['font','card_text','card_background','card_opacity','card_font_scale','title_wrap_chars','card_y']},
 captions:{label:'Captions',keys:['caption_font','caption_scale','caption_base_color','caption_color','caption_box','caption_box_color','caption_uppercase','caption_words','caption_x','caption_y','caption_y_horizontal']},
 next_part:{label:'Next-part caption',keys:['next_part_text','caption_y','caption_y_horizontal']},
 watermark:{label:'Watermark',keys:['watermark','watermark_color','watermark_opacity','watermark_scale','watermark_y']},
 progress:{label:'Progress bar',keys:['progress_bar','progress_color','progress_position','progress_height','progress_track_opacity','progress_track_color']},
};
const DESIGN_FIELDS=Object.fromEntries(DESIGN.flatMap(g=>g.fields).filter(f=>f.k).map(f=>[f.k,f]));
let previewItems=[],previewSelected=null,previewDrag=null,pendingLayout;
// Card parts move with the card, so dragging the headline drags the whole card.
const moveFor=item=>item.move||(item.kind.startsWith('card_')&&(previewItems.find(i=>i.kind==='card')||{}).move)||null;
function setPreviewLayout(layout){
 if(previewDrag){pendingLayout=layout;return}
 previewItems=layout&&Array.isArray(layout.items)?layout.items:[];drawHotspots();
}
function drawHotspots(){
 const box=$('vp-hotspots');
 box.replaceChildren(...previewItems.map((item,i)=>{
  const part=PREVIEW_PARTS[item.kind];if(!part)return null;
  const [x,y,w,hh]=item.box,mv=moveFor(item);
  const el=h('button',{type:'button',class:'hotspot'+(mv?' movable':'')+(previewSelected===item.kind?' selected':''),
   'aria-label':`Edit ${part.label.toLowerCase()}`+(mv?'. Arrow keys move it.':''),title:part.label+(mv?' · drag to move':''),
   dataset:{i},style:`left:${x*100}%;top:${y*100}%;width:${w*100}%;height:${hh*100}%`},h('span',{class:'hotspot-label',text:part.label}));
  return el;
 }));
}
function selectPart(kind){
 previewSelected=kind;
 document.querySelectorAll('#vp-hotspots .hotspot').forEach(el=>el.classList.toggle('selected',previewItems[+el.dataset.i].kind===kind));
 const part=PREVIEW_PARTS[kind],q=$('vp-quick');
 if(!part){q.replaceChildren(h('p',{class:'hint',text:'Click anything in the preview to edit it here. Drag the card, captions, watermark or graphic to move them.'}));return}
 const fields=part.keys.map(k=>DESIGN_FIELDS[k]).filter(Boolean);
 const showAll=h('button',{type:'button',class:'btn ghost sm',text:'Show in all settings',onclick:()=>revealFields([part.more,...part.keys].filter(Boolean))});
 q.replaceChildren(
  h('div',{class:'quick-head'},h('h3',{text:part.label}),h('span',{class:'spacer'}),showAll,h('button',{type:'button',class:'btn ghost sm icon',title:'Close','aria-label':'Close',text:'×',onclick:()=>selectPart(null)})),
  h('div',{class:'design-grid'},...fields.map(f=>designField(f,'qa-'))));
 videoLabels();
}
function revealFields(keys){
 const els=keys.map(k=>k==='_avatar'?$('avatar-row'):k==='_graphics'?$('graphics-row'):$('va-'+k)).filter(Boolean).map(el=>el.closest('.field')).filter(el=>el&&!el.classList.contains('hidden'));
 if(!els.length)return;
 els[0].scrollIntoView({behavior:'smooth',block:'center'});
 els.forEach(el=>{el.classList.remove('flash');void el.offsetWidth;el.classList.add('flash')});
}
// Move an element by (dx, dy) frame fractions from where the drag started. Returns the applied movement.
function applyMove(mv,start,dx,dy){
 const out={x:0,y:0};
 for(const [axis,d] of [['x',dx],['y',dy]]){
  if(!mv[axis])continue;
  const [key,per]=mv[axis],f=DESIGN_FIELDS[key],el=$('va-'+key);if(!f||!el)continue;
  const step=f.step||.01,value=Math.min(f.max,Math.max(f.min,Math.round((start[key]+d*per)/step)*step));
  el.value=+value.toFixed(4);out[axis]=(value-start[key])/per;
 }
 return out;
}
function hotspotEvent(e){const el=e.target.closest('.hotspot');return el?{el,item:previewItems[+el.dataset.i]}:null}
$('vp-hotspots').addEventListener('pointerdown',e=>{
 if(e.button!==0)return;
 const hit=hotspotEvent(e),rect=$('vp-hotspots').getBoundingClientRect();
 const mv=hit&&moveFor(hit.item);
 previewDrag={x:e.clientX,y:e.clientY,rect,hit,mv,moved:false,start:videoValues(),box:hit?[...hit.item.box]:null};
 $('vp-hotspots').setPointerCapture(e.pointerId);
});
$('vp-hotspots').addEventListener('pointermove',e=>{
 const d=previewDrag;if(!d||!d.mv)return;
 const dx=(e.clientX-d.x)/d.rect.width,dy=(e.clientY-d.y)/d.rect.height;
 if(!d.moved&&Math.hypot(e.clientX-d.x,e.clientY-d.y)<4)return;
 if(!d.moved){d.moved=true;d.hit.el.classList.add('dragging');selectPart(d.hit.item.kind)}
 const got=applyMove(d.mv,d.start,dx,dy);
 d.hit.item.box[0]=d.box[0]+got.x;d.hit.item.box[1]=d.box[1]+got.y;
 d.hit.el.style.left=d.hit.item.box[0]*100+'%';d.hit.el.style.top=d.hit.item.box[1]*100+'%';
 queueVideoPreview();
});
function endDrag(){
 const d=previewDrag;if(!d)return;previewDrag=null;
 if(d.hit)d.hit.el.classList.remove('dragging');
 if(!d.moved)selectPart(d.hit?d.hit.item.kind:'footage');
 if(pendingLayout!==undefined){const l=pendingLayout;pendingLayout=undefined;setPreviewLayout(l)}
}
$('vp-hotspots').addEventListener('pointerup',endDrag);
$('vp-hotspots').addEventListener('pointercancel',endDrag);
$('vp-hotspots').addEventListener('keydown',e=>{
 const hit=hotspotEvent(e);if(!hit)return;
 if(e.key==='Escape'){selectPart(null);return}
 const mv=moveFor(hit.item),dir={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
 if(!mv||!dir||(dir[0]&&!mv.x)||(dir[1]&&!mv.y))return;
 e.preventDefault();const n=e.shiftKey?.05:.01;
 // n is the change in the setting itself; applyMove takes frame fractions
 const got=applyMove(mv,videoValues(),dir[0]*n/(mv.x?mv.x[1]:1),dir[1]*n/(mv.y?mv.y[1]:1));
 hit.item.box[0]+=got.x;hit.item.box[1]+=got.y;
 hit.el.style.left=hit.item.box[0]*100+'%';hit.el.style.top=hit.item.box[1]*100+'%';
 if(previewSelected!==hit.item.kind)selectPart(hit.item.kind);
 queueVideoPreview();
});
$('vp-hotspots').addEventListener('click',e=>{if(e.detail===0){const hit=hotspotEvent(e);if(hit)selectPart(hit.item.kind)}}); // keyboard Enter/Space
// Quick-edit controls write through to the main ones, which videoValues() reads.
function quickInput(e){
 const t=e.target,hex=t.dataset&&t.dataset.hexFor;
 if(hex){if(!/^#[0-9a-fA-F]{6}$/.test(t.value))return;$(hex).value=t.value}
 const id=hex||t.id;if(!id||!id.startsWith('qa-'))return;
 const src=$('va-'+id.slice(3));if(!src)return;
 if(src.type==='checkbox')src.checked=$(id).checked;else src.value=$(id).value;
 queueVideoPreview();
}
$('vp-quick').addEventListener('input',quickInput);
$('vp-quick').addEventListener('change',quickInput);
selectPart(null);
$('vp-refresh').onclick=()=>{clearTimeout(previewTimer);renderVideoPreview()};
$('va-reset').onclick=()=>{setVideoValues(videoDefaults);queueVideoPreview()};
$('va-discard').onclick=()=>{setVideoValues(videoSaved);queueVideoPreview()};
$('va-save').onclick=()=>busy($('va-save'),async()=>{try{await api('/api/settings',{video:videoValues()});videoSaved=videoValues();videoDirty();toast('Video design saved. It applies to the next render.','ok')}catch(e){fail(e)}});
function useStoryInDesign(s){$('vp-title').value=s.title.slice(0,300);$('vp-caption').value=s.body.split(/\s+/).slice(0,12).join(' ').slice(0,200);if(videoLoaded)queueVideoPreview()}
$('vp-use-story').onclick=async()=>{if(!selectedId){toast('Open a story in the Library first.','warn');return}try{useStoryInDesign(await api('/api/story?id='+selectedId))}catch(e){fail(e)}};

/* ================================================================ samples */
async function loadSamples(){
 let d;try{d=await api('/api/samples')}catch(e){fail(e);return}
 const groups=Object.entries(d);
 $('slist').replaceChildren(...groups.map(([g,items])=>h('div',{class:'sample-group'},h('h3',{},g,h('span',{class:'chip',text:items.length})),
  items.length?items.map(it=>h('div',{class:'sample-row'},h('button',{class:'link',text:it.name,onclick:()=>openSample(it.name)}),h('span',{class:'sub',text:`${it.words} words`}),
   armed(h('button',{class:'btn ghost sm',text:'Delete'}),'Confirm delete',async()=>{try{await api('/api/sample/delete',{name:it.name});toast(`Deleted ${it.name}.`,'ok');loadSamples()}catch(e){fail(e)}}))):h('p',{class:'sub',text:'No samples yet.'}))));
}
async function openSample(name){try{const s=await api('/api/sample?name='+encodeURIComponent(name));$('sview').replaceChildren(h('div',{class:'card-head'},h('h2',{text:s.name})),h('p',{class:'sample-text',text:s.text}))}catch(e){fail(e)}}
$('sadd').onclick=()=>busy($('sadd'),async()=>{try{const r=await api('/api/sample',{genre:$('sgenre').value,text:$('stext').value});toast('Saved as '+r.name,'ok');$('stext').value='';loadSamples()}catch(e){fail(e)}});

/* ================================================================ settings */
const localTaskLabels={premises:'Story ideas',beats:'Outlines',write:'Writing',repair:'Corrections & repairs',continuity:'Continuity checks',score:'Quality scoring',compare:'Sample comparisons',metadata:'Titles & upload details'};
$('local-task-models').replaceChildren(...Object.entries(localTaskLabels).map(([stage,label])=>{const sel=h('select',{id:'lm-'+stage});sel.add(new Option(stage==='repair'?'Use writing model':'Use default model',''));return h('div',{class:'field'},h('label',{for:'lm-'+stage,text:label}),sel)}));
let localModelsLoadedAt=0,localModelsUrl='',localModelsRequest=0,settingsSnapshot=null;
function populateLocalModels(models){
 const installed=[...new Set(models)].sort((a,b)=>a.localeCompare(b));
 for(const id of ['local_model',...Object.keys(localTaskLabels).map(s=>'lm-'+s)]){
  const select=$(id),value=select.value,options=[];
  if(id!=='local_model')options.push(new Option(id==='lm-repair'?'Use writing model':'Use default model',''));
  else if(!value&&!installed.length)options.push(new Option('No local models installed',''));
  options.push(...installed.map(m=>new Option(m,m)));
  if(value&&!installed.includes(value))options.push(new Option(value+' (not installed)',value));
  select.replaceChildren(...options);select.value=value||(id==='local_model'?(installed[0]||''):'');
 }
 settingsDirty();
}
async function refreshLocalModels(force=false){
 const url=$('local_url').value.trim();
 if(!force&&localModelsUrl===url&&Date.now()-localModelsLoadedAt<15000)return;
 const request=++localModelsRequest;localModelsUrl=url;localModelsLoadedAt=Date.now();
 $('local_refresh').disabled=true;$('local_models_message').textContent='Loading installed models from Ollama…';
 try{const r=await api('/api/local/models?url='+encodeURIComponent(url));if(request!==localModelsRequest||url!==$('local_url').value.trim())return;
  populateLocalModels(r.models);$('local_models_message').textContent=r.models.length?`${plural(r.models.length,'installed model')} available.`:'No local models installed on this Ollama server. Download one with ollama pull, then refresh.'}
 catch(e){if(request!==localModelsRequest)return;localModelsLoadedAt=0;$('local_models_message').textContent='Could not load models. '+e.message}
 finally{if(request===localModelsRequest)$('local_refresh').disabled=false}
}
$('local_refresh').onclick=()=>refreshLocalModels(true);$('local_url').onchange=()=>refreshLocalModels(true);
for(const id of ['local_model',...Object.keys(localTaskLabels).map(s=>'lm-'+s)])$(id).addEventListener('focus',()=>refreshLocalModels());
function localTaskModels(){return Object.fromEntries(Object.keys(localTaskLabels).map(stage=>[stage,$('lm-'+stage).value.trim()]))}
function localSettings(){return {url:$('local_url').value.trim(),model:$('local_model').value.trim(),context:+$('local_context').value}}
const backendHints={api:'Uses your ANTHROPIC_API_KEY. Model fields below apply.',cli:'Uses your Claude Code login through claude -p.',local:'Every stage runs on Ollama. No Claude usage.',hybrid:'Ollama plans, checks and scores; Claude Code writes and repairs.'};
function showBackend(){
 const b=$('backend').value,local=['local','hybrid'].includes(b);
 $('local_settings').classList.toggle('hidden',!local);$('backend-hint').textContent=backendHints[b]||'';
 $('m_write').disabled=b!=='api';$('m_score').disabled=b!=='api';
 for(const stage of ['write','repair'])$('lm-'+stage).disabled=b==='hybrid';
 if(local)refreshLocalModels();
}
$('backend').onchange=()=>{showBackend();settingsDirty()};
$('local_check').onclick=()=>busy($('local_check'),async()=>{$('local_message').textContent='Checking Ollama…';try{const r=await api('/api/local/check',{local:localSettings(),local_models:localTaskModels(),backend:$('backend').value});populateLocalModels(r.models);$('local_message').textContent=r.message}catch(e){$('local_message').textContent=e.message}});
function narrationSettings(){return {backend:$('tts_backend').value,local_voice:$('tts_local_voice').value,edge_voice:$('tts_edge_voice').value,rate:$('tts_rate').value,speed:parseFloat($('tts_speed').value),pitch:parseFloat($('tts_pitch').value)}}
function selectValue(id,value){const el=$(id);if(![...el.options].some(o=>o.value===value))el.add(new Option(value,value));el.value=value}
let previewUrl=null;
$('tts_tiktok').onclick=()=>{$('tts_speed').value='1.3';$('tts_pitch').value='2';$('tts_rate').value='+0%';settingsDirty();$('tts_message').textContent='TikTok voice selected: 1.3x, pitch +2. Preview it, then save.'};
$('tts_preview').onclick=()=>busy($('tts_preview'),async()=>{$('tts_message').textContent='Generating preview…';try{
 const blob=await postBlob('/api/narration/preview',{narration:narrationSettings(),text:$('tts_text').value});
 if(previewUrl)URL.revokeObjectURL(previewUrl);previewUrl=URL.createObjectURL(blob);const audio=$('tts_audio');audio.src=previewUrl;audio.classList.remove('hidden');
 $('tts_message').textContent='Preview ready. Save settings to use this voice for videos.';audio.play().catch(()=>{});
}catch(e){$('tts_message').textContent=e.message}});
function collectSettings(){
 return {local:localSettings(),local_models:localTaskModels(),narration:narrationSettings(),backend:$('backend').value,pass_mean:$('pass_mean').value,workers:$('workers_s').value,premise_sim:$('premise_sim').value,samples_per_prompt:$('samples_per_prompt').value,pairwise_rounds:$('pairwise_rounds').value,pairwise_min_wins:$('pairwise_min_wins').value,continuity:$('continuity').checked,engagement:$('engagement').checked,comment_bait:$('comment_bait').checked,
  models:{write:$('m_write').value,beats:$('m_write').value,score:$('m_score').value,compare:$('m_score').value,continuity:$('m_score').value}};
}
function settingsDirty(){if(settingsSnapshot===null)return;$('settings-bar').classList.toggle('hidden',JSON.stringify(collectSettings())===settingsSnapshot)}
function renderSettingsLock(){const run=!!(state.job&&state.job.running);$('settings-locked').classList.toggle('hidden',!run);$('ssave').disabled=run}
$('settings-form').addEventListener('input',settingsDirty);$('settings-form').addEventListener('change',settingsDirty);
async function loadSettings(force=false){
 if(!force&&settingsSnapshot!==null&&!$('settings-bar').classList.contains('hidden'))return; // keep unsaved edits
 let s;try{const st=await api('/api/status');s=st.settings;state.settings=s}catch(e){fail(e);return}
 for(const k of ['backend','pass_mean','premise_sim','samples_per_prompt','pairwise_rounds','pairwise_min_wins'])$(k).value=s[k];
 $('m_write').value=s.models.write;$('m_score').value=s.models.score;$('workers_s').value=s.workers;
 $('continuity').checked=s.continuity;$('engagement').checked=s.engagement;$('comment_bait').checked=s.comment_bait;
 for(const stage of Object.keys(localTaskLabels))selectValue('lm-'+stage,s.local_models?.[stage]||'');
 $('local_url').value=s.local.url;selectValue('local_model',s.local.model);selectValue('local_context',String(s.local.context));
 $('tts_local_voice').replaceChildren(...Object.entries(s.local_voices).map(([value,label])=>new Option(label,value)));
 selectValue('tts_backend',s.narration.backend);selectValue('tts_local_voice',s.narration.local_voice);selectValue('tts_edge_voice',s.narration.edge_voice);
 selectValue('tts_rate',s.narration.rate);selectValue('tts_speed',String(s.narration.speed));selectValue('tts_pitch',String(s.narration.pitch));
 $('tts_status').textContent=s.kokoro_ready?'Local voice files are installed.':'Local voice files are missing. Run .venv/bin/python scripts/setup_kokoro.py to install them.';
 $('env').textContent=`Story model: ${s.backend==='hybrid'?s.local.model+' + Claude Code':s.backend==='local'?s.local.model:s.backend==='cli'?'Claude Code default':s.model}. API key found: ${s.has_api_key?'yes':'no'}. Claude Code CLI found: ${s.has_claude_cli?'yes':'no'}. ffmpeg found: ${s.has_ffmpeg?'yes':'no'}. Footage files: ${s.footage_files}.`;
 showBackend();settingsSnapshot=JSON.stringify(collectSettings());settingsDirty();renderSettingsLock();
}
$('sdiscard').onclick=()=>loadSettings(true);
$('ssave').onclick=()=>busy($('ssave'),async()=>{try{const r=await api('/api/settings',collectSettings());state.settings=r.settings;settingsSnapshot=JSON.stringify(collectSettings());settingsDirty();applyCreateSettings();hint();toast('Settings saved to config.json.','ok');checkReadiness()}catch(e){fail(e)}});
async function checkReadiness(){
 const btn=$('ready-refresh');btn.disabled=true;
 try{const r=await api('/api/readiness'),ok=r.stories_ready&&r.videos_ready;
  $('nav-setup').classList.toggle('hidden',ok);
  const missing=r.checks.filter(c=>c.state==='missing').map(c=>c.name);
  $('setup-banner-text').textContent=ok?'':`Setup needs attention: ${missing.join(', ')||'see the setup checks'}.`;$('setup-banner').classList.toggle('hidden',ok);
  $('ready-summary').textContent=`Stories: ${r.stories_ready?'ready':'needs attention'} · Videos: ${r.videos_ready?'ready':'needs attention'}`;
  const order={missing:0,warning:1,ready:2};
  $('ready-checks').replaceChildren(...[...r.checks].sort((a,b)=>order[a.state]-order[b.state]).map(c=>h('div',{class:'check-item '+c.state},
   h('span',{class:'mark',text:c.state==='ready'?'✓':c.state==='warning'?'○':'!'}),h('strong',{text:c.name+(c.state==='warning'?' (optional)':'')}),
   h('div',{text:c.detail}),c.fix?h('div',{},h('code',{text:c.fix})):null)));
 }catch(e){$('ready-summary').textContent='Could not check setup: '+e.message}
 finally{btn.disabled=false}
}
$('ready-refresh').onclick=checkReadiness;

/* ================================================================ admin */
let adminInfo=null;
const adminNote={videos:'Videos waiting in the upload queue are removed too; uploaded ones stay on YouTube.',stories:'Also deletes the videos made from these stories.',premises:'The next batch may repeat old ideas.',history:'Without it, a story could be uploaded to YouTube a second time.'};
function adminSelected(){return [...document.querySelectorAll('#admin-list input')].filter(i=>i.checked).map(i=>i.value)}
function adminRefresh(){
 const sel=adminSelected(),word=adminInfo?adminInfo.confirm:'DELETE';
 $('admin-go').disabled=!adminInfo||!sel.length||$('admin-confirm').value!==word||adminInfo.running;
 $('admin-note').textContent=(sel.length?sel.filter(k=>adminNote[k]).map(k=>adminNote[k]).join(' '):'Choose the data to delete.')+(adminInfo&&adminInfo.running?' A job is running: stop it first.':'');
}
function adminRender(){
 const inv=adminInfo.inventory;
 $('admin-list').replaceChildren(...Object.entries(inv).map(([k,v])=>h('label',{},h('input',{type:'checkbox',value:k,onchange:adminRefresh}),h('span',{text:v.label}),h('span',{class:'sub',text:`${v.count} · ${(v.bytes/1e6).toFixed(1)} MB`}))));
 $('admin-label').textContent='Type '+adminInfo.confirm+' to confirm';adminRefresh();
}
async function loadAdmin(){try{adminInfo=await api('/api/admin/inventory');adminRender()}catch(e){$('admin-msg').textContent=e.message}}
$('admin-confirm').oninput=adminRefresh;
$('admin-all').onclick=()=>{document.querySelectorAll('#admin-list input').forEach(i=>i.checked=true);adminRefresh()};
$('admin-none').onclick=()=>{document.querySelectorAll('#admin-list input').forEach(i=>i.checked=false);adminRefresh()};
$('admin-go').onclick=async()=>{
 const cats=adminSelected(),whole=cats.length===Object.keys(adminInfo.inventory).length;
 $('admin-go').disabled=true;$('admin-msg').textContent='Deleting…';
 try{const r=await api('/api/admin/wipe',{categories:whole?['everything']:cats,confirm:$('admin-confirm').value});
  adminInfo.inventory=r.inventory;$('admin-confirm').value='';adminRender();
  $('admin-msg').textContent=`Done. Backup saved to ${r.report.backup||'(no database yet)'}.`;toast('Selected data deleted.','ok');loadStories();loadUploads()}
 catch(e){$('admin-msg').textContent=e.message;adminRefresh()}
};

/* ================================================================ boot */
async function boot(){
 try{
  const s=await api('/api/status');state.settings=s.settings;state.genres=s.genres;state.wpm=s.wpm;
  for(const id of ['genre','sgenre','igenre'])$(id).replaceChildren(...s.genres.map(g=>new Option(g,g)));
  $('minutes').value=s.settings.minutes;$('askstyle').value=s.settings.ask_style;$('workers').value=s.settings.workers;
  $('askbox').classList.toggle('hidden',$('genre').value!=='askreddit');
  applyCreateSettings();hint();
 }catch(e){$('conn-banner').classList.remove('hidden')}
 onRoute();pollJob();loadStories();loadUploads();checkReadiness();
}
boot();

/* ---- YouTube performance panel (data from analytics.py) */
let perf=null;
const fmtPct=v=>v==null?'-':Math.round(v)+'%',fmtS=v=>v==null?'-':Math.round(v)+'s',fmtN=v=>v==null?'-':(+v).toLocaleString();
function perfRow(vals){return h('tr',{},...vals.map(x=>h('td',x instanceof Node?{}:{text:String(x)},x instanceof Node?x:null)))}
function showPerf(d){
 perf=d;const n=d.videos.length;
 $('perfsum').textContent=!n?'Nothing uploaded yet. Uploaded videos appear here with their views and retention.':!d.with_stats?`${n} uploaded. Press Refresh stats to fetch their numbers.`:`${d.with_stats} of ${n} uploaded videos have stats, last fetched ${new Date(d.fetched*1000).toLocaleString()}. YouTube's numbers lag about two days, and private videos have no views.`;
 $('perfrefresh').disabled=!n;
 const groups=d.groups[$('perfby').value]||[];
 $('perfgroups').classList.toggle('hidden',!groups.length);
 $('perfgroups').querySelector('tbody').replaceChildren(...groups.map(g=>perfRow([g.value,g.videos,fmtN(g.median_views),fmtN(g.total_views),fmtPct(g.avg_view_pct),fmtS(g.avg_view_duration),fmtPct(g.kept_at_half),g.likes_per_1k==null?'-':g.likes_per_1k])));
 $('perfvids').classList.toggle('hidden',!n);
 $('perfvids').querySelector('tbody').replaceChildren(...d.videos.map(v=>perfRow([v.id,h('a',{href:v.url,target:'_blank',rel:'noopener',text:v.title}),v.hook.text||'-',v.voice,v.has_stats?fmtN(v.views):'-',v.has_stats?fmtPct(v.avg_view_pct):'-',v.retention&&v.retention['0.5']!=null?fmtPct(v.retention['0.5']*100):'-'])));
}
$('perfby').onchange=()=>perf&&showPerf(perf);
$('perfrefresh').onclick=async()=>{const b=$('perfrefresh');b.disabled=true;$('perfmsg').textContent='Fetching stats from YouTube…';
 try{const r=await api('/api/analytics/refresh',{});$('perfmsg').textContent=r.message||'Updated.';showPerf(r);loadStories()}catch(e){$('perfmsg').textContent=e.message;b.disabled=false}};
