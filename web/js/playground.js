const creators = {image:'img', video:'vid'};
const watches = new Map();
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
function initCreators(){
  for (const [kind,key] of Object.entries(creators)){
    fillDraft(kind, readStudio('draft.'+kind) || {});
    $('tab-'+kind).addEventListener('input', () => updateDraft(kind));
    const last = readStudio('last.'+kind);
    if (last?.id) watchCreation(kind, last);
    else if (last?.unknown) creationUnknown(kind);
  }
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
async function submitCreation(kind){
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
  watches.delete(kind);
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
  watchCreation(kind,last);
}
function watchCreation(kind,last){
  clearTimeout(watches.get(kind)?.timer);
  const state = {kind, id:last.id, failures:0};
  watches.set(kind,state);
  $(creators[kind]+'Btn').disabled = true;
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
  box.innerHTML = notice + (task ? taskRow(task) : '');
}
async function checkCreation(kind){
  const state = watches.get(kind);
  if (!state || state.busy || state.done) return;
  $(creators[kind]+'Btn').disabled = true;
  clearTimeout(state.timer);
  state.busy = true;
  state.stopped = '';
  renderCreation(state);
  let delay = 4000;
  try {
    const task = await api(creationPaths[kind]+'/'+encodeURIComponent(state.id), {signal:AbortSignal.timeout(16000)});
    if (task?.id !== state.id || !task.status) throw new Error();
    state.task = task;
    state.failures = 0;
    state.done = ['succeeded','failed'].includes(_normTaskStatus(task.status));
    mergeTask(task);
    if (state.done){
      const pending = loadTasks();
      if (pending && task.result?.filename && !mediaByName.has(task.result.filename)){
        pending.then(()=>{if (!mediaByName.has(task.result.filename)) loadTasks();});
      }
    }
  } catch (e){
    if ([401,403,404].includes(e.status)){
      state.stopped = e.status === 404 ? '任务记录已移除' : '无权查看，请核对登录状态';
    } else {
      state.failures++;
      delay = Math.min(60000, 4000 * 2 ** (state.failures-1));
    }
  } finally {
    state.busy = false;
    state.next = Date.now()+delay;
    $(creators[kind]+'Btn').disabled = !(state.done || state.stopped);
    if (!state.done && !state.stopped) state.timer = setTimeout(() => checkCreation(kind), delay);
    renderCreation(state);
  }
}
