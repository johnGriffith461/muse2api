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
  if (kind === 'video') data.duration = $('vidDur').value;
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
  if (kind === 'video') $('vidDur').value = data.duration ?? 5;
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
function notifyResult(state,task){
  if (!state.tracking || state.done) return;
  state.tracking = false;
  const failed = _normTaskStatus(task.status)==='failed';
  const message = videoResultUncertain(task) ? '未取回成片，请先核对原任务' :
    failed?'任务失败，请查看详情':'任务已完成，可预览或下载';
  toast(message,failed?'warn':'ok');
  if (!readStudio('notify') || typeof Notification==='undefined' || Notification.permission!=='granted') return;
  try {
    const notice = new Notification('Muse2API · '+(state.kind==='video'?'视频':'图片'),{body:message,tag:task.id});
    notice.onclick = ()=>{window.focus();showTasks('',task.id);notice.close();};
  } catch {toast('此浏览器仅支持页面内提醒','warn');}
}
function initCreators(){
  for (const item of readStudio('pending') || []){
    if (creators[item.kind] && item.id) backgroundTasks.set(item.id,{...item,tracking:true});
  }
  for (const [kind,key] of Object.entries(creators)){
    fillDraft(kind, readStudio('draft.'+kind) || {});
    $('tab-'+kind).addEventListener('input', () => updateDraft(kind));
    const last = readStudio('last.'+kind);
    if (last?.id) watchCreation(kind, last, backgroundTasks.has(last.id));
    else if (last?.unknown) creationUnknown(kind);
  }
  watchResults();
}
function creationUnknown(kind){
  const key = creators[kind];
  const box = $(key+'Res');
  box.hidden = false;
  box.innerHTML = `提交结果未知，请先核对任务，避免重复生成。 <button onclick="showTasks()">查看任务中心</button>
    <button class="ghost" onclick="unlockCreation('${kind}')">已核对，允许重新提交</button>`;
  $(key+'Btn').disabled = true;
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
  if (btn.disabled) return;
  const data = draft(kind);
  data.prompt = data.prompt.trim();
  if (!data.prompt) return toast('请输入提示词','warn');
  if (kind === 'video'){
    if (!validDuration(data.duration)) return toast('时长须为 4–30 秒的整数','warn');
    data.duration = Number(data.duration);
  } else data.timeout = 600;
  if (!data.size) return toast('请选择画幅','warn');
  const lastSaved = readStudio('last.'+kind);
  if (lastSaved?.unknown) return creationUnknown(kind);
  if (lastSaved?.id && watches.get(kind)?.id !== lastSaved.id){
    toast('发现其他页面提交的任务，正在查询','warn');
    return watchCreation(kind,lastSaved);
  }
  const previous = watches.get(kind)?.task;
  const uncertain = [previous,...allTasks].find(t=>t?.kind===kind && t.prompt?.trim()===data.prompt && videoResultUncertain(t));
  const recent = [...pendingTasks().map(state=>state.task).filter(Boolean),...allTasks].find(t=>t.kind===kind && t.prompt?.trim()===data.prompt &&
    (['processing','queued','running','pending'].includes(t.status) || Date.now()/1000-t.created_at<300));
  if (uncertain){
    if (!confirm('同一提示词的上次任务尚未确认成片，再次生成可能重复消耗额度。仍要提交吗？')) return;
  } else if (recent && !confirm('近期已有相同提示词的任务，仍要再次生成吗？')) return;
  if (pendingTasks().length >= 30) return toast('当前跟踪的任务较多，请等部分任务完成后再提交','warn');
  moveToBackground(kind);
  btn.disabled = true;
  const box = $(key+'Res');
  box.hidden = false;
  box.textContent = '正在提交…';
  saveStudio('last.'+kind,{unknown:true});
  let task;
  try {
    task = await api(creationPaths[kind], {method:'POST',body:JSON.stringify(data),signal:AbortSignal.timeout(60000)});
    if (!task?.id) throw new Error();
  } catch (e){
    if (![400,401,403,413,422,429].includes(e.status)) return creationUnknown(kind);
    saveStudio('last.'+kind,null);
    box.textContent = '提交失败 · '+safeError(e.message);
    btn.disabled = false;
    return;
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
  $(creators[kind]+'Btn').disabled = false;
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
