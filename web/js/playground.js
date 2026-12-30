const creators = {image:'img', video:'vid'};
const watches = new Map();
const backgroundTasks = new Map();
let resultRequest;
let resultRetry;
function pendingTasks(){
  return [...watches.values(), ...backgroundTasks.values()].filter(state=>!state.done && !state.stopped);
}
function rememberPending(){
  saveStudio('pending',pendingTasks().map(({kind,id})=>({kind,id})));
}
function watchResults(){
  if (typeof window==='undefined') return;
  const ids = pendingTasks().map(state=>state.id).slice(0,32).sort().join(',');
  if (ids === resultRequest?.ids) return;
  clearTimeout(resultRetry);
  resultRequest?.controller.abort();
  resultRequest = null;
  if (ids) waitForResults(ids);
}
async function waitForResults(ids){
  const controller = new AbortController();
  const request = {ids,controller};
  resultRequest = request;
  const timer = setTimeout(()=>controller.abort(),16000);
  let delay = 100;
  try {
    const result = await api('/admin/task-events?ids='+encodeURIComponent(ids),{signal:controller.signal,cache:'no-store'});
    if (request !== resultRequest) return;
    if (!Array.isArray(result?.ready)) throw new Error();
    if (result.ready.length){
      await loadTasks();
      if (request !== resultRequest) return;
      delay = 2000;
    } else if (backgroundTasks.size) await loadTasks();
  } catch {
    if (request !== resultRequest) return;
    delay = 8000;
    if (backgroundTasks.size) await loadTasks();
  } finally {
    clearTimeout(timer);
    if (request === resultRequest){
      resultRequest = null;
      resultRetry = setTimeout(watchResults, delay);
    }
  }
}
const creationPaths = {image:'/v1/images/tasks', video:'/v1/videos'};

function readStudio(key){
  try { return JSON.parse(localStorage.getItem('studio.' + key)); }
  catch { return null; }
}
function saveStudio(key, value){
  try { localStorage.setItem('studio.' + key, JSON.stringify(value)); }
  catch { toast('本机存储不可用，请在任务中心查看进度','warn'); }
}
function draft(kind){
  const key = creators[kind];
  const data = {prompt:$(key+'Prompt').value, size:$(key+'Size').value};
  if (kind === 'video'){
    data.duration = $('vidDur').value;
    data.batch = $('vidBatch')?.value.trim() || '';
    if ($('vidShot')?.value) data.shot = Number($('vidShot').value);
    if ($('vidShot')?.dataset?.source) data.retake_of = $('vidShot').dataset.source;
  }
  return data;
}
function validDuration(value){
  const seconds = Number(value);
  return Number.isInteger(seconds) && seconds >= 4 && seconds <= 30;
}
function updateDraft(kind){
  const data = draft(kind);
  saveStudio('draft.'+kind, data);
  const duration = validDuration(data.duration) ? Number(data.duration)+' 秒' : '请输入 4–30 的整数';
  $(creators[kind]+'Summary').textContent = kind === 'video' ? '视频 · '+data.size+' · '+duration : '图片 · '+data.size;
}
function fillDraft(kind, data){
  const key = creators[kind];
  $(key+'Prompt').value = data.prompt || '';
  const size = $(key+'Size');
  if ([...size.options].some(o => o.value === data.size)) size.value = data.size;
  if (kind === 'video'){
    $('vidDur').value = data.duration ?? 5;
    $('vidBatch').value = data.batch || '';
    $('vidShot').value = data.shot ?? '';
    setRetake(data.retake_of);
  }
  updateDraft(kind);
}
function notificationLabel(){
  const button = $('notifyTasks');
  button.hidden = !('Notification' in window);
  if (button.hidden) return;
  const enabled = readStudio('notify') && Notification.permission==='granted';
  button.textContent = Notification.permission==='denied'?'系统通知已被浏览器阻止':enabled?'关闭系统通知':'开启系统通知';
  button.title = '在浏览器网站设置中允许通知，保持控制台打开即可接收任务结果';
  button.setAttribute('aria-pressed',String(!!enabled));
}
async function toggleNotifications(){
  if (readStudio('notify') && Notification.permission==='granted') saveStudio('notify',false);
  else {
    const permission = await Notification.requestPermission();
    saveStudio('notify',permission==='granted');
    if (permission!=='granted') toast('可在浏览器的网站设置中允许通知','warn');
  }
  notificationLabel();
}
function durationWarning(task){
  const q = task.quality;
  if (!q || !['short','long'].includes(q.status)) return '';
  return '片长偏差 · 要求 '+q.requested_seconds+' 秒，实测 '+q.actual_seconds+' 秒';
}
function notifyResult(state,task){
  if (!state.tracking || state.done) return;
  state.tracking = false;
  const failed = _normTaskStatus(task.status)==='failed';
  const warning = durationWarning(task);
  const message = warning ? warning+'，请核对原片' :
    videoResultUncertain(task) ? '未取回成片，请先核对原任务' :
    failed?'任务失败，请查看详情':'任务已完成，可预览或下载';
  toast(message,failed || warning?'warn':'ok');
  if (!readStudio('notify') || typeof Notification==='undefined' || Notification.permission!=='granted') return;
  try {
    const notice = new Notification('Muse2API · '+(state.kind==='video'?'视频':'图片'),{body:message,tag:task.id});
    notice.onclick = ()=>{window.focus();showTasks('',task.id);notice.close();};
  } catch {toast('此浏览器仅支持页面内提醒','warn');}
}
function setRetake(source){
  $('vidShot').dataset.source = source || '';
  $('vidShot').readOnly = $('vidBatch').readOnly = !!source;
  $('retakePanel').hidden = !source;
  $('retakeLabel').textContent = source ? $('vidBatch').value+' · 镜头 '+$('vidShot').value+' · 补拍将保留已有版本' : '';
  $('vidBtn').textContent = source ? '提交补拍' : '开始生成视频';
  $('shotImport').hidden = !!source;
}
function cancelRetake(){
  setRetake('');
  $('vidShot').value = '';
  updateDraft('video');
}
function initCreators(){
  for (const item of readStudio('pending') || []){
    if (creators[item.kind] && item.id) backgroundTasks.set(item.id,{...item,tracking:true});
  }
  for (const [kind,key] of Object.entries(creators)){
    fillDraft(kind, readStudio('draft.'+kind) || {});
    renderPresets(kind);
    $('tab-'+kind).addEventListener('input', () => updateDraft(kind));
    const last = readStudio('last.'+kind);
    if (last?.id) watchCreation(kind, last, backgroundTasks.has(last.id));
    else if (last?.unknown) creationUnknown(kind);
  }
  restoreImport();
  watchResults();
}
async function recoverSubmission(){
  const pending = readStudio('last.video');
  if (!pending?.unknown || !pending.requestId) return;
  try {
    const task = await api('/admin/video-submission',{headers:{'Idempotency-Key':pending.requestId},cache:'no-store',signal:AbortSignal.timeout(10000)});
    if (!task?.id || readStudio('last.video')?.requestId !== pending.requestId) return;
    const last = {id:task.id,size:pending.size,duration:pending.duration};
    saveStudio('last.video',last);
    saveStudio('params.'+task.id,last);
    watchCreation('video',last,true,task);
  } catch {
    toast('暂未确认提交结果，请稍后再核对原任务','warn');
  }
}
function creationUnknown(kind){
  const key = creators[kind];
  const box = $(key+'Res');
  box.hidden = false;
  box.innerHTML = `提交结果未知，请先核对任务，避免重复生成。 <button onclick="showTasks()">查看任务中心</button>
    <button class="ghost" onclick="unlockCreation('${kind}')">已核对，允许重新提交</button>`;
  $(key+'Btn').disabled = true;
  if (kind==='video' && readStudio('last.video')?.requestId){
    box.insertAdjacentHTML('afterbegin','<button onclick="recoverSubmission()">核对原提交</button> ');
    recoverSubmission();
  }
}
function unlockCreation(kind){
  saveStudio('last.'+kind, null);
  $(creators[kind]+'Btn').disabled = false;
  $(creators[kind]+'Res').hidden = true;
}
function videoResultUncertain(task){
  if (task?.kind !== 'video' || _normTaskStatus(task.status) !== 'failed') return false;
  return task.diagnostics?.attempts?.some(a=>['no_result','retrieval','timeout'].includes(a.result) || a.events?.checking) ||
    /未出现新的生成结果|未能取回文件|服务重启中断|等待生成超时/.test([task.error,task.last_error].join(' '));
}
function submitCreation(kind){
  if (typeof navigator !== 'undefined' && navigator.locks){
    return navigator.locks.request('studio.submit.'+kind,{ifAvailable:true},lock=>{
      if (!lock) return toast('其他页面正在提交，请稍候','warn');
      return submitOnce(kind);
    });
  }
  return submitOnce(kind);
}
async function submitOnce(kind){
  const key = creators[kind];
  const btn = $(key+'Btn');
  if (btn.disabled || (kind==='video' && submittingShots)) return;
  if (kind==='video' && shotPlan) return toast('请先完成或取消分镜预览','warn');
  const data = draft(kind);
  data.prompt = data.prompt.trim();
  if (!data.prompt) return toast('请输入提示词','warn');
  if (kind === 'video'){
    if (!validDuration(data.duration)) return toast('时长须为 4–30 秒的整数','warn');
    data.duration = Number(data.duration);
    if (data.shot != null && (!data.batch || !Number.isInteger(data.shot) || data.shot<1 || data.shot>99999)) return toast('请填写批次，镜头号为 1–99999 的整数','warn');
  } else data.timeout = 600;
  if (!data.size) return toast('请选择画幅','warn');
  const lastSaved = readStudio('last.'+kind);
  if (lastSaved?.unknown) return creationUnknown(kind);
  if (lastSaved?.id && watches.get(kind)?.id !== lastSaved.id){
    toast('发现其他页面提交的任务，正在查询','warn');
    return watchCreation(kind,lastSaved);
  }
  if (data.retake_of && !confirm('为镜头 '+data.shot+' 重新生成一个版本，会使用生成额度。确认提交吗？')) return;
  const previous = watches.get(kind)?.task;
  const uncertain = [previous,...allTasks].find(t=>t?.kind===kind && t.prompt?.trim()===data.prompt && videoResultUncertain(t));
  const recent = [...pendingTasks().map(state=>state.task).filter(Boolean),...allTasks].find(t=>t.kind===kind && t.prompt?.trim()===data.prompt &&
    (['processing','queued','running','pending'].includes(t.status) || Date.now()/1000-t.created_at<300));
  if (!data.retake_of && uncertain){
    if (!confirm('同一提示词的上次任务尚未确认成片，再次生成可能重复消耗额度。仍要提交吗？')) return;
  } else if (!data.retake_of && recent && !confirm('近期已有相同提示词的任务，仍要再次生成吗？')) return;
  if (pendingTasks().length >= 30) return toast('当前跟踪的任务较多，请等部分任务完成后再提交','warn');
  moveToBackground(kind);
  btn.disabled = true;
  const box = $(key+'Res');
  box.hidden = false;
  box.textContent = '正在提交…';
  const requestId = globalThis.crypto?.randomUUID?.();
  const headers = requestId ? {'Idempotency-Key':requestId} : {};
  saveStudio('last.'+kind,{unknown:true,requestId,size:data.size,duration:data.duration});
  let task;
  try {
    task = await api(creationPaths[kind], {method:'POST',headers,body:JSON.stringify(data),signal:AbortSignal.timeout(60000)});
    if (!task?.id) throw new Error();
  } catch (e){
    if (![400,401,403,409,413,422,429].includes(e.status)) return creationUnknown(kind);
    saveStudio('last.'+kind,null);
    box.textContent = '提交失败 · '+safeError(e.message);
    btn.disabled = false;
    return;
  }
  if (kind==='video' && data.shot && Number($('vidShot').value)===data.shot){
    setRetake('');
    $('vidShot').value = '';
    updateDraft(kind);
  }
  const last = {id:task.id, size:data.size, duration:data.duration};
  saveStudio('last.'+kind,last);
  saveStudio('params.'+task.id,last);
  watchCreation(kind,last,true,{...task,kind,prompt:data.prompt});
}
function moveToBackground(kind){
  const previous = watches.get(kind);
  if (!previous) return;
  clearTimeout(previous.timer);
  if (!previous.done && !previous.stopped) backgroundTasks.set(previous.id,previous);
  watches.delete(kind);
}
function watchCreation(kind,last,tracking=false,task=null){
  moveToBackground(kind);
  const previous = backgroundTasks.get(last.id);
  backgroundTasks.delete(last.id);
  const state = {kind,id:last.id,tracking:tracking || !!previous?.tracking,failures:0,task:task || previous?.task};
  watches.set(kind,state);
  $(creators[kind]+'Btn').disabled = kind==='video' && submittingShots;
  rememberPending();
  watchResults();
  checkCreation(kind);
}
function renderCreation(state){
  const box = $(creators[state.kind]+'Res');
  box.hidden = false;
  const task = allTasks.find(t => t.id === state.id) || state.task;
  const retry = `<button class="ghost mini" onclick="checkCreation('${state.kind}')">立即查询</button>`;
  let notice = '';
  if (state.stopped) notice = state.stopped + ' ' + retry;
  else if (state.failures) notice = '查询暂时中断 · '+fmtTime(state.next/1000).slice(11)+' 再查 '+retry;
  else if (!state.done) notice = '正在查询… '+retry;
  const others = [...backgroundTasks.values()].filter(t=>t.kind===state.kind).length;
  if (others) notice += ` <button class="ghost mini" onclick="showTasks('active')">另有 ${others} 个任务进行中</button>`;
  box.innerHTML = notice + (task ? taskRow(task) : '');
}
async function checkCreation(kind){
  const state = watches.get(kind);
  if (!state || state.busy || state.done) return;
  clearTimeout(state.timer);
  state.busy = true;
  state.stopped = '';
  renderCreation(state);
  let delay = 4000;
  try {
    const task = await api(creationPaths[kind]+'/'+encodeURIComponent(state.id), {signal:AbortSignal.timeout(16000)});
    if (task?.id !== state.id || !task.status) throw new Error();
    if (watches.get(kind) !== state) return;
    state.task = {...state.task,...task};
    state.failures = 0;
    const done = ['succeeded','failed'].includes(_normTaskStatus(task.status));
    if (done && state.tracking) notifyResult(state,task);
    state.tracking = !done;
    state.done = done;
    mergeTask(task);
    if (done) loadTasks();
  } catch (e){
    if ([401,403,404].includes(e.status)){
      state.stopped = e.status === 404 ? '任务记录已移除' : '无权查看，请核对登录状态';
    } else {
      state.failures++;
      delay = Math.min(60000, 4000 * 2 ** (state.failures-1));
    }
  } finally {
    state.busy = false;
    if (watches.get(kind) !== state) return;
    state.next = Date.now()+delay;
    if (state.done || state.stopped){rememberPending();watchResults();}
    if (!state.done && !state.stopped) state.timer = setTimeout(() => checkCreation(kind), delay);
    renderCreation(state);
  }
}

let shotPlan = null;
let submittingShots = false;
function splitShots(text){
  return text.split(/\r?\n/).map(line=>line.trim()).filter(Boolean);
}
function restoreImport(){
  const saved = readStudio('shotPlan');
  if (saved?.items?.length){
    if (saved.items.every(item=>item.id)){
      saveStudio('shotPlan',null);
      renderImport('所有镜头已提交，可在任务中心按批次查看');
      return;
    }
    shotPlan = saved;
    fillDraft('video',{...draft('video'),batch:saved.batch,shot:saved.items[0].shot,
      size:saved.size,duration:saved.duration,retake_of:null});
    $('shotImport').open = true;
    $('shotLines').value = saved.items.map(item=>item.prompt).join('\n');
    renderImport();
  }
}
function renderImport(message=''){
  const plan = shotPlan;
  const done = plan?.items.filter(item=>item.id).length || 0;
  $('shotPreview').hidden = !!plan;
  $('shotConfirm').hidden = $('shotCancel').hidden = !plan;
  $('shotConfirm').disabled = $('shotCancel').disabled = submittingShots;
  $('shotLines').readOnly = !!plan;
  for (const id of ['vidBatch','vidShot','vidDur','vidSize']) $(id).disabled = !!plan;
  $('shotList').replaceChildren();
  $('shotReport').textContent = message;
  if (!plan) return;
  $('shotReport').textContent = [plan.batch,plan.size,plan.duration+' 秒 / 镜头','已提交 '+done+' / '+plan.items.length,message].filter(Boolean).join(' · ');
  $('shotConfirm').hidden = done===plan.items.length;
  $('shotCancel').textContent = done===plan.items.length ? '关闭预览' : '取消剩余提交';
  $('shotConfirm').textContent = '确认提交剩余 '+(plan.items.length-done)+' 个镜头';
  const states = {queued:'排队中',processing:'生成中',completed:'已完成',failed:'失败，待复核',missing:'文件缺失，待复核'};
  for (const item of plan.items){
    const li = document.createElement('li');
    li.textContent = '镜头 '+item.shot+' · '+(item.id?(states[item.state]||'已提交'):'待提交')+' · '+item.prompt;
    $('shotList').append(li);
  }
}
async function reconcileShots(plan){
  const shots = plan.items.map(({shot,prompt})=>({shot,prompt,size:plan.size,duration:plan.duration}));
  const result = await api('/admin/video-batch/resume',{method:'POST',
    body:JSON.stringify({batch:plan.batch,shots,dry_run:true}),signal:AbortSignal.timeout(16000)});
  if (result?.shots?.length!==shots.length || !result.dry_run) throw new Error('无法核对分镜进度');
  return {...plan,items:plan.items.map((item,index)=>{
    const row = result.shots[index];
    if (row.shot!==item.shot || !['skip','review','submit'].includes(row.action)) throw new Error('镜头状态异常');
    if (row.action==='submit') return item;
    if (!row.id) throw new Error('缺少原任务编号');
    return {...item,id:row.id,state:row.status};
  })};
}
async function previewShots(){
  const data = draft('video');
  const lines = $('shotLines').value;
  const prompts = splitShots(lines);
  if (!data.batch || !validDuration(data.duration)) return toast('请填写批次名称和 4–30 秒时长','warn');
  if (!prompts.length || prompts.length>30) return toast('请一次导入 1–30 个镜头','warn');
  if (data.retake_of || shotPlan || $('vidBtn').disabled) return toast('请先完成当前操作','warn');
  if (!globalThis.crypto?.randomUUID) return toast('当前浏览器无法生成提交编号','warn');
  $('shotPreview').disabled = true;
  try {
    const query = new URLSearchParams({batch:data.batch,limit:'1',ml:'1'});
    const info = await api('/admin/library?'+query,{cache:'no-store',signal:AbortSignal.timeout(16000)});
    if (JSON.stringify(data)!==JSON.stringify(draft('video')) || lines!==$('shotLines').value || $('vidBtn').disabled){
      return toast('内容已变更，请重新预览','warn');
    }
    if (readStudio('shotPlan')?.items?.length) return toast('已有分镜预览，请刷新页面核对','warn');
    const group = info.batches?.[data.batch];
    const first = data.shot ?? ((group?.last_shot||0)+1);
    if (!Number.isInteger(first) || first<1 || first+prompts.length-1>99999) return toast('请检查起始镜头号','warn');
    const proposed = {batch:data.batch,size:data.size,duration:Number(data.duration),
      items:prompts.map((prompt,index)=>({prompt,shot:first+index,key:crypto.randomUUID()}))};
    const checked = await reconcileShots(proposed);
    if (JSON.stringify(data)!==JSON.stringify(draft('video')) || lines!==$('shotLines').value ||
        readStudio('shotPlan')?.items?.length || $('vidBtn').disabled) return toast('内容已变更，请重新预览','warn');
    shotPlan = checked;
    saveStudio('shotPlan',shotPlan);
    renderImport('仅提交空缺镜头。失败或缺文件的镜头请到任务中心复核后补拍。');
  } catch(e){toast('预览失败 · '+safeError(e.message),'bad');}
  finally {$('shotPreview').disabled=false;}
}
function discardShots(){
  if (submittingShots || !shotPlan) return;
  if (!currentShotPlan(shotPlan)) return toast('进度已变更，请刷新页面核对','warn');
  const remaining = shotPlan.items.filter(item=>!item.id);
  if (remaining.length < shotPlan.items.length){
    $('vidShot').value = '';
    updateDraft('video');
  }
  $('shotLines').value = remaining.map(item=>item.prompt).join('\n');
  shotPlan = null;
  saveStudio('shotPlan',null);
  renderImport('已取消剩余提交，已受理的镜头可在任务中心查看');
}
async function submitShots(){
  if (submittingShots || !shotPlan || $('vidBtn').disabled) return;
  if (navigator.locks) return navigator.locks.request('studio.submit.video',{ifAvailable:true},lock=>
    lock ? sendShots() : toast('其他页面正在提交，请稍候','warn'));
  return sendShots();
}
function currentShotPlan(plan){
  return JSON.stringify(readStudio('shotPlan'))===JSON.stringify(plan);
}
async function sendShots(){
  let plan = shotPlan;
  if (!plan || submittingShots) return;
  if (readStudio('last.video')?.unknown) return creationUnknown('video');
  if (!currentShotPlan(plan)) return toast('预览已变更，请刷新页面核对','warn');
  submittingShots = true;
  $('vidBtn').disabled = true;
  renderImport();
  try {
    const checked = await reconcileShots(plan);
    if (!currentShotPlan(plan)) throw new Error('其他页面已修改进度，请刷新核对');
    plan = shotPlan = checked;
    saveStudio('shotPlan',plan);
    if (!currentShotPlan(plan)) throw new Error('保存进度失败');
    const remaining = plan.items.filter(item=>!item.id);
    renderImport(remaining.length?'':'没有空缺镜头，请在任务中心核对已有记录');
    if (!remaining.length) return;
    if (remaining.length+pendingTasks().length>30) return toast('当前跟踪任务较多，请等待部分完成后再提交','warn');
    if (!confirm('确认生成 '+remaining.length+' 个镜头，共 '+remaining.length*plan.duration+' 秒？将使用生成额度。')) return;
    for (const item of remaining){
      const data = {batch:plan.batch,shot:item.shot,duration:plan.duration,size:plan.size,prompt:item.prompt};
      const task = await api(creationPaths.video,{method:'POST',headers:{'Idempotency-Key':item.key},
        body:JSON.stringify(data),signal:AbortSignal.timeout(60000)});
      if (!task?.id) throw new Error('未收到任务编号');
      if (!currentShotPlan(plan)) throw new Error('其他页面已更改预览，请刷新并核对任务中心');
      item.id = task.id;
      saveStudio('shotPlan',plan);
      if (!currentShotPlan(plan)) throw new Error('无法保存进度，请刷新并核对任务中心');
      const last = {id:task.id,size:data.size,duration:data.duration};
      saveStudio('last.video',last);
      saveStudio('params.'+task.id,last);
      watchCreation('video',last,true,{...task,...data,kind:'video'});
      renderImport();
    }
    shotPlan = null;
    saveStudio('shotPlan',null);
    $('shotLines').value = '';
    $('vidShot').value = '';
    updateDraft('video');
    renderImport('新提交 '+remaining.length+' 个镜头，沿用已有记录 '+(plan.items.length-remaining.length)+' 个。可在任务中心按批次查看');
    loadTasks();
  } catch(e){
    renderImport('提交暂停 · '+safeError(e.message)+'。继续时会核对原提交编号。');
  } finally {
    submittingShots = false;
    $('shotConfirm').disabled = $('shotCancel').disabled = false;
    $('vidBtn').disabled = false;
  }
}

function presets(kind){
  return readStudio('presets.'+kind) || [];
}
function renderPresets(kind){
  const list = $(creators[kind]+'Presets');
  list.replaceChildren();
  for (const entry of presets(kind)){
    const row = document.createElement('div');
    const title = document.createElement('span');
    title.textContent = [entry.template?'模板':'草稿',entry.name,entry.data.size,
      entry.data.duration && entry.data.duration+' 秒'].filter(Boolean).join(' · ');
    row.append(title);
    for (const [label,action] of [['载入',()=>loadPreset(kind,entry)],['移除',()=>{
      if (!confirm('移除「'+entry.name+'」？')) return;
      saveStudio('presets.'+kind,presets(kind).filter(item=>item.id!==entry.id));
      renderPresets(kind);
    }]]){
      const button = document.createElement('button');
      button.className = 'mini ghost';
      button.textContent = label;
      button.onclick = action;
      row.append(button);
    }
    list.append(row);
  }
}
function savePreset(kind,template){
  const title = $(creators[kind]+'DraftTitle');
  const data = draft(kind);
  if (kind==='video'){
    if (shotPlan || data.retake_of) return toast('请先结束分镜预览或退出补拍','warn');
    if (template){
      delete data.batch;
      delete data.shot;
    } else data.lines = $('shotLines').value;
  }
  const name = title.value.trim() || (data.prompt.trim() || data.lines?.trim() || '').slice(0,24);
  if (!name) return toast('请填写名称或内容','warn');
  const entries = presets(kind);
  const same = entries.find(e=>e.name===name && e.template===template);
  if (same && !confirm('更新同名内容「'+name+'」？')) return;
  const id = crypto.randomUUID();
  saveStudio('presets.'+kind,[{name,id,data,template},...entries.filter(e=>e!==same)]);
  if (presets(kind)[0]?.id!==id) return;
  title.value = '';
  renderPresets(kind);
  toast(template?'模板已保存':'草稿已保存','ok');
}
function loadPreset(kind,entry){
  if (kind==='video' && (shotPlan || submittingShots || draft(kind).retake_of)) return toast('请先结束分镜预览或退出补拍','warn');
  const current = draft(kind);
  const data = entry.template ? {...current,...entry.data} : entry.data;
  if ((current.prompt.trim() || (kind==='video' && (current.batch || $('shotLines').value))) &&
      !confirm('用「'+entry.name+'」替换当前创作内容？')) return;
  fillDraft(kind,data);
  if (kind==='video' && !entry.template){
    $('shotLines').value = data.lines || '';
    $('shotImport').open = !!data.lines;
  }
  $(creators[kind]+'Prompt').focus();
}
