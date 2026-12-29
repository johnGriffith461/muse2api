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
