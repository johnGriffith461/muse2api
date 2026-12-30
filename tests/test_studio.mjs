import assert from 'node:assert/strict';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
const elements = {vidBtn:{},vidRes:{},vidPrompt:{value:'test'},vidDur:{value:'4'},vidSize:{value:'21:9'}};
const storage = new Map();
const timers = new Map();
const requests = [];
const task = {id:'test',kind:'video',status:'processing'};
const replies = [task,null,null,task,{...task,status:'completed'}];
const ctx = vm.createContext({
  $:id=>elements[id], toast:()=>{}, AbortSignal, localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)},
  setTimeout:(fn,delay)=>{timers.set(fn,delay);return fn;}, clearTimeout:fn=>timers.delete(fn),
  api:async (path,opts)=>{
    requests.push([path,opts]);
    const reply=replies.shift();
    if (!reply) throw new Error('offline');
    return reply;
  },
  taskRow:()=>'',fmtTime:()=>'',mergeTask:()=>{},loadTasks:()=>{}
});
for (const name of ['tasks','playground']) vm.runInContext(readFileSync('web/js/'+name+'.js','utf8'),ctx);
for (const n of [0,3,3.9,30.5,31,'']) assert.equal(ctx.validDuration(n),false);
for (const n of [4,30,'6']) assert.equal(ctx.validDuration(n),true);
assert.equal(ctx._normTaskStatus('completed'),'succeeded');
assert.equal(ctx._normTaskStatus('running'),'processing');
assert.equal(ctx._normTaskStatus('error'),'failed');
await Promise.all([ctx.submitCreation('video'),ctx.submitCreation('video')]);
assert.equal(requests.filter(([,o])=>o.method==='POST').length,1);
assert.equal(JSON.parse(storage.get('studio.last.video')).id,'test');
assert.deepEqual([...timers.values()],[4000]);
await Promise.all([ctx.checkCreation('video'),ctx.checkCreation('video')]);
assert.deepEqual([...timers.values()],[8000]);
await ctx.checkCreation('video');
assert.deepEqual([...timers.values()],[4000]);
await ctx.checkCreation('video');
assert.equal(timers.size,0);
assert.equal(elements.vidBtn.disabled,false);
ctx.confirm = ()=>false;
vm.runInContext("allTasks.push({kind:'video',prompt:'test',status:'processing'})",ctx);
const previous = requests.length;
await ctx.submitCreation('video');
assert.equal(requests.length,previous);
ctx.confirm = ()=>true;
await ctx.submitCreation('video');
assert.equal(elements.vidBtn.disabled,true);
assert.equal(JSON.parse(storage.get('studio.last.video')).unknown,true);
console.log('PASS bounds, status, submit lock, saved ID, backoff, manual retry, terminal stop, unknown creation');

ctx.document = {addEventListener(){}};
vm.runInContext(readFileSync('web/js/studio.js','utf8'),ctx);
const legacy = {kind:'video',id:'old',prompt:'画幅 9:16',api_prompt:'全新文生视频创作（纯文本）：生成一个视频（时长严格为 4 秒）：画幅 9:16'};
assert.equal(ctx.params(legacy).duration,4);
assert.equal(ctx.params(legacy).automatic,true);
assert.equal(ctx.params(legacy).size,undefined);
assert.equal(ctx.params({...legacy,prompt:'different'}).duration,undefined);
assert.equal(ctx.params({...legacy,api_prompt:'全新文生视频创作：生成一个16:9横屏宽屏视频（16:9 widescreen landscape video，时长严格为 6 秒）：画幅 9:16'}).size,'16:9');
console.log('PASS legacy parameters and user text isolation');

const notifications = [];
ctx.Notification = class {
  static permission = 'granted';
  constructor(title,options){notifications.push({title,options});}
};
storage.set('studio.notify','true');
const tracked = {tracking:true,kind:'video'};
ctx.notifyResult(tracked,{id:'done',status:'completed'});
ctx.notifyResult(tracked,{id:'done',status:'completed'});
ctx.notifyResult({tracking:false,kind:'video'},{id:'history',status:'completed'});
assert.equal(notifications.length,1);
assert.equal(notifications[0].options.tag,'done');
console.log('PASS one notification per tracked result, no history replay');

// Submitting another shot must preserve the previous watch, including on reload.
ctx.unlockCreation('video');
const first = {id:'first',kind:'video',status:'processing',prompt:'first shot'};
const second = {...first,id:'second',prompt:'next shot'};
replies.push(first,first,second,second);
elements.vidPrompt.value = first.prompt;
ctx.mergeTask = ()=>{};
ctx.taskRow = ()=>'';
ctx.loadTasks = ()=>{};
await ctx.submitCreation('video');
assert.equal(elements.vidBtn.disabled,false);
elements.vidPrompt.value = second.prompt;
await ctx.submitCreation('video');
assert.deepEqual(JSON.parse(storage.get('studio.pending')).map(t=>t.id).sort(),['first','second']);
ctx.confirm = ()=>false;
const countBefore = requests.length;
elements.vidPrompt.value = first.prompt;
await ctx.submitCreation('video');
assert.equal(requests.length,countBefore);
console.log('PASS independent submissions, persistence and duplicate protection');

// A slow board must never delay a completed library request.
const fields = {};
let releaseBoard;
let rendered = false;
const page = vm.createContext({
  validDuration:ctx.validDuration, _normTaskStatus:ctx._normTaskStatus,
  URLSearchParams, AbortController, AbortSignal, setTimeout, clearTimeout,
  document:{addEventListener(){}}, $:id=>fields[id]??={value:''},
  api:async()=>({taskPage:{page:1},mediaPage:{page:1},tasks:[],media:[]}),
  fetch:()=>new Promise(resolve=>{releaseBoard=resolve;}),
  boardPage:1,cleanupCutoff:()=>0,taskPage:1,taskPageSize:20,taskSortDesc:true,_mediaPage:1,_mediaPageSize:20,_mediaKind:'',
  watches:new Map(),backgroundTasks:new Map(),syncMediaSelection(){},watchResults(){},rememberPending(){}
});
vm.runInContext(readFileSync('web/js/studio.js','utf8'),page);
page.navButton=()=>true;
page.renderStudio=()=>{rendered=true;};
const loaded=page.loadTasks();
await new Promise(resolve=>setImmediate(resolve));
assert.equal(rendered,true);
releaseBoard({ok:false});
await loaded;
console.log('PASS library renders before timing board');

assert.deepEqual([...ctx.splitShots(' 镜头一\r\n\n 镜头二 ')],['镜头一','镜头二']);
vm.runInContext("library={estimates:{12:{seconds:100,count:5}}}",page);
assert.match(page.remainingLabel({kind:'video',status:'processing',started_at:Date.now()/1000-20},6),/预计还需/);
assert.equal(page.remainingLabel({kind:'video',status:'queued'},6),'');
console.log('PASS shot import and elapsed-time estimates');

// A dropped acknowledgement must not re-submit earlier shots or change the retry key.
for (const name of ['vidBatch','vidShot','vidSummary','shotImport','shotLines','shotPreview',
                    'shotConfirm','shotCancel','shotReport','shotList','retakePanel','retakeLabel']){
  elements[name] = {value:'',dataset:{},replaceChildren(){},append(){}};
}
elements.vidSize.options = [{value:'21:9'}];
elements.vidBatch.value = 'episode';
elements.shotLines.value = 'one\r\ntwo';
ctx.document.createElement = ()=>({});
ctx.URLSearchParams = URLSearchParams;
ctx.crypto = {randomUUID:()=>String(++serial)};
ctx.confirm = ()=>true;
ctx.watchCreation = ()=>{};
let serial = 0;
const attempts = [];
ctx.api = async (url,options)=>{
  if (url.startsWith('/admin/library?')) return {batches:{episode:{last_shot:4}}};
  if (url==='/admin/video-batch/resume'){
    const body=JSON.parse(options.body);
    assert.equal(body.dry_run,true);
    return {dry_run:true,shots:body.shots.map(({shot})=>({shot,action:'submit'}))};
  }
  attempts.push([JSON.parse(options.body).shot,options.headers['Idempotency-Key']]);
  if (attempts.length===2) throw new Error('offline');
  return {id:'result'+attempts.length};
};
await ctx.previewShots();
assert.equal(attempts.length,0);
assert.equal(elements.vidDur.disabled,true);
await ctx.sendShots();
assert.match(elements.shotReport.textContent,/提交暂停/);
assert.equal(elements.shotConfirm.disabled,false);
vm.runInContext('shotPlan=null',ctx);
ctx.restoreImport();
assert.equal(elements.shotLines.value,'one\ntwo');
await ctx.sendShots();
assert.deepEqual(attempts,[[5,'1'],[6,'2'],[6,'2']]);
assert.equal(ctx.readStudio('shotPlan'),null);
assert.equal(elements.vidDur.disabled,false);
console.log('PASS preview, interrupted multi-shot submission, restored progress and stable retry key');

elements.vidBatch.value='episode';
elements.vidShot.value='1';
elements.shotLines.value='done\nrunning\nfailed\nmissing';
const submitted=[];
ctx.api=async (url,opts)=>{
  if (url.startsWith('/admin/library?')) return {batches:{episode:{last_shot:3}}};
  if (url==='/admin/video-batch/resume') return {dry_run:true,shots:[
    {shot:1,id:'d',action:'skip',status:'completed'},
    {shot:2,id:'r',action:'skip',status:'processing'},
    {shot:3,id:'f',action:'review',status:'failed'},
    {shot:4,action:'submit',status:'missing_shot'}]};
  submitted.push(JSON.parse(opts.body).shot);
  return {id:'four'};
};
await ctx.previewShots();
await ctx.sendShots();
assert.deepEqual(submitted,[4]);
console.log('PASS cross-device resume submits only missing shots');

elements.vidDraftTitle={value:'sample'};
ctx.renderPresets=()=>{};
elements.vidPrompt.focus=()=>{};
elements.vidBatch.value='Episode';
elements.vidShot.value='8';
elements.shotLines.value='intro';
ctx.savePreset('video',false);
ctx.savePreset('video',true);
const [template, savedDraft]=ctx.presets('video');
assert.equal(template.data.shot,undefined);
assert.equal(template.data.batch,undefined);
elements.vidBatch.value='new';
ctx.loadPreset('video',template);
assert.equal(elements.vidBatch.value,'new');
ctx.loadPreset('video',savedDraft);
assert.equal(elements.vidBatch.value,'Episode');
assert.equal(elements.shotLines.value,'intro');
assert.match(ctx.timingBreakdown({kind:'video',elapsed:20,queue_elapsed:3,diagnostics:{attempts:[
  {events:{candidate:100,published:102}}]}}),/取回与保存.*2.0 秒/s);
console.log('PASS template isolation, draft recovery, measured delivery');
