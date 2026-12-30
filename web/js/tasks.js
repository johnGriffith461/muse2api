/* ================= 任务记录 ================= */
let allTasks = [];
let taskPage = 1;
let boardPage = 1;
let taskPageSize = 20;
let taskSortDesc = true;

function _normTaskStatus(st){
  if (st === 'completed' || ['succeeded','success','done'].includes(st)) return 'succeeded';
  if (st === 'processing' || st === 'running') return 'processing';
  if (st === 'queued' || st === 'pending') return 'queued';
  if (st === 'failed' || st === 'error') return 'failed';
  return st || '';
}

let library;
let filterTimer;
function requestPage(){
  clearTimeout(filterTimer);
  filterTimer = setTimeout(loadTasks,160);
}
function updateTaskStats(){
  const counts = library?.counts || {};
  $('tTotal').textContent = counts.total || 0;
  $('tDone').textContent = counts.succeeded || 0;
  $('tRun').textContent = counts.processing || 0;
  $('tQueue').textContent = counts.queued || 0;
  $('tFail').textContent = counts.failed || 0;
}
function renderBatch(){
  const select = $('taskBatch');
  const selected = select.value;
  const groups = library?.batches || {};
  const names = Object.keys(groups);
  const options = names.map(name=>`<option value="${esc(name)}">${esc(name)}</option>`).join('');
  if ($('batchNames').innerHTML !== options){
    $('batchNames').innerHTML = options;
    select.innerHTML = '<option value="">全部批次</option>'+options;
    select.value = selected;
  }
  const group = Object.hasOwn(groups,select.value) ? groups[select.value] : null;
  $('taskSort').hidden = !!group;
  $('downloadBatch').hidden = !group?.succeeded;
  $('downloadBatch').textContent = group?.total === group?.succeeded ? '按镜头顺序下载整批' : '下载已完成镜头（'+(group?.succeeded || 0)+'）';
  $('batchSummary').textContent = group ? [select.value+' · 按镜头号排序','共 '+group.total+' 个镜头',
    '可下载 '+(group.succeeded||0),'进行中 '+((group.queued||0)+(group.processing||0)),
    '待处理 '+(group.failed||0),'文件缺失 '+(group.missing||0),group.retaking?'另有 '+group.retaking+' 个镜头补拍中':''].filter(Boolean).join(' · ') : '';
  renderShotBoard(group);
  const missing = library?.counts.missing || 0;
  $('missingTasks').hidden = !missing;
  $('missingTasks').textContent = '文件缺失 '+missing;
  $('unlinkedCount').textContent = library?.counts.unlinked || 0;
}
function renderTasks(){
  renderBatch();
  const hasFilter = ['taskSearch','taskBatch','taskStatusFilter','taskKindFilter','taskDateFrom','taskDateTo'].some(id=>$(id).value);
  $('taskFilterReset').style.display = hasFilter ? '' : 'none';
  const total = library?.taskPage.total || 0;
  const pages = Math.max(1, Math.ceil(total / taskPageSize));
  const slice = (library?.taskPage.ids || []).map(findTask).filter(Boolean);
  const count = library?.counts.total || 0;

  if ($('taskSortArrow')) $('taskSortArrow').textContent = taskSortDesc ? '↓' : '↑';
  if ($('taskPagerInfo')){
    $('taskPagerInfo').textContent = hasFilter
      ? (LANG === 'en' ? `Showing ${total} of ${count} tasks` : `筛选出 ${total} / ${count} 条任务`)
      : (LANG === 'en' ? `${total} tasks total` : `共 ${total} 条任务`);
  }

  // Render pagination buttons
  if ($('taskPagerBtns')){
    const btns = [];
    btns.push(`<button type="button" class="pg-btn" ${taskPage <= 1 ? 'disabled' : ''} onclick="goTaskPage(${taskPage - 1})" aria-label="上一页">‹</button>`);
    const winStart = Math.max(1, Math.min(taskPage - 2, pages - 4));
    const winEnd = Math.min(pages, winStart + 4);
    if (winStart > 1) btns.push(`<button type="button" class="pg-btn" onclick="goTaskPage(1)">1</button>${winStart > 2 ? '<span class="pg-dots">…</span>' : ''}`);
    for (let p = winStart; p <= winEnd; p++){
      btns.push(`<button type="button" class="pg-btn ${p === taskPage ? 'active' : ''}" onclick="goTaskPage(${p})">${p}</button>`);
    }
    if (winEnd < pages) btns.push(`${winEnd < pages - 1 ? '<span class="pg-dots">…</span>' : ''}<button type="button" class="pg-btn" onclick="goTaskPage(${pages})">${pages}</button>`);
    btns.push(`<button type="button" class="pg-btn" ${taskPage >= pages ? 'disabled' : ''} onclick="goTaskPage(${taskPage + 1})" aria-label="下一页">›</button>`);
    $('taskPagerBtns').innerHTML = btns.join('');
  }

  const empty = $('taskBatch').value && library?.board?.total && !count ? '任务记录已清除，已有成片可在上方查看' : count ? '没有符合筛选条件的任务' : '暂无任务记录';
  const notice = taskError && allTasks.length ? '<p class="problem">查询暂时中断 · 显示上次结果，将自动重试</p>' : '';
  $('taskBody').innerHTML = notice + (slice.map(taskRow).join('') || taskError || empty);
}

function onTaskFilterChange(){ boardPage = 1; taskPage = 1; requestPage(); }
function resetTaskFilters(){
  boardPage = 1;
  $('taskBatch').value = '';
  if ($('taskSearch')) $('taskSearch').value = '';
  if ($('taskStatusFilter')) $('taskStatusFilter').value = '';
  if ($('taskKindFilter')) $('taskKindFilter').value = '';
  if ($('taskDateFrom')) $('taskDateFrom').value = '';
  if ($('taskDateTo')) $('taskDateTo').value = '';
  taskPage = 1;
  requestPage();
}
function toggleTaskSort(){ taskSortDesc = !taskSortDesc; taskPage = 1; requestPage(); }
function goTaskPage(p){ taskPage = Math.max(1, p); requestPage(); }
function onTaskPageSizeChange(){
  taskPageSize = Number($('taskPageSize')?.value) || 20;
  taskPage = 1;
  requestPage();
}

async function delTask(id){
  try{ await api('/admin/tasks/' + id, {method:'DELETE'}); loadTasks(); }
  catch(e){ toast('删除失败：' + e.message, 'bad'); }
}
async function clearTasks(){
  if (!confirm('清除全部已结束的任务记录？已有文件的提示词和镜头信息会随文件保留，排队和处理中的任务将继续。')) return;
  try{
    const r = await api('/admin/tasks/clear', {method:'POST', body: JSON.stringify({keep: 0})});
    toast(`已清除 ${r.removed} 条已结束记录`, 'ok'); loadTasks();
  }catch(e){ toast('清空失败：' + e.message, 'bad'); }
}

function openBatch(name){
  resetTaskFilters();
  $('taskBatch').value = name;
  goTab('tasks');
  loadTasks();
}
function turnBoard(page){
  boardPage = page;
  loadTasks();
}
function renderShotBoard(group){
  const board = library?.board;
  const grid = $('boardGrid');
  const pager = $('boardPager');
  pager.replaceChildren();
  const batches = Object.entries(library?.batches || {});
  if (!group){
    grid.innerHTML = batches.map(([name,g])=>`<button class="ghost batch-link" data-batch="${esc(name)}">
      <b>${esc(name)}</b><span>${g.succeeded||0} / ${g.total} 可下载 · ${g.failed||0} 失败</span>
      <progress value="${g.succeeded||0}" max="${g.total}"></progress></button>`).join('') ||
      '<div class="actions"><span class="subtle">填写批次名称后，可在这里按镜头查看进度和对比版本。</span><button class="ghost mini" data-new-batch>创建批次</button></div>';
    return;
  }
  if (!board || board.batch!==$('taskBatch').value){
    grid.textContent = '正在加载镜头…';
    return;
  }
  boardPage = board.page;
  const pages = Math.ceil(board.total/12);
  pager.innerHTML = `<button class="ghost mini" data-batch="">全部批次</button>`;
  if (pages>1) pager.innerHTML += `<button class="mini ghost" data-board="${board.page-1}" ${board.page<=1?'disabled':''}>上一页</button>
    <span>${board.page} / ${pages}</span><button class="mini ghost" data-board="${board.page+1}" ${board.page>=pages?'disabled':''}>下一页</button>`;
  const states = {queued:'排队中',processing:'处理中',failed:'失败',missing:'文件缺失',succeeded:'可下载'};
  grid.innerHTML = board.shots.map(row=>{
    const task = findTask(row.selected);
    const m = mediaByName.get(fileOf(task));
    const version = m ? ' · 第 '+(task.take||1)+' 版'+(task.selected_take?'已选用':'默认导出') : '';
    const latest = findTask(row.latest);
    const note = row.active && m ? '补拍中' : m && matchStatus(latest,'failed') ? '最近补拍失败' : '';
    return `<article class="shot-cell" data-id="${esc(task.id)}">
      <div class="studio-head"><b>镜头 ${Number(row.shot)}</b><span>${states[row.state]||'待核对'}${version}</span></div>
      ${m?previewImage(m):''}<div class="clamp">${esc(task.prompt||'')}</div>
      <div class="actions">${note?'<span>'+note+'</span>':''}
        ${row.versions.length>1?' <button class="mini" data-compare="'+row.shot+'">对比 '+row.versions.length+' 版</button>':''}
        ${row.active?'':shotActions(task,m)}
        ${m?`<a class="save-file" download href="${esc(m.url)}">下载</a>`:''}
        <button class="mini ghost" data-detail>详情</button>
      </div></article>`;
  }).join('');
}
let comparison = [];
function openComparison(number){
  const row = library.board.shots.find(item=>item.shot===number);
  if (!row) return;
  comparison = row.versions.map(findTask).filter(Boolean).map(task=>({task,media:mediaByName.get(fileOf(task))}))
    .filter(entry=>entry.media).sort((a,b)=>Number(b.task.id===row.selected)-Number(a.task.id===row.selected));
  if (comparison.length<2) return toast('可播放版本不足，请刷新','warn');
  $('takeTitle').textContent = library.board.batch+' · 镜头 '+number+' · 版本对比';
  $('takePair').innerHTML = [0,1].map(side=>`<div>
    <select aria-label="${side?'右':'左'}侧版本" onchange="swapTake(${side})">${comparison.map(({task},i)=>
      `<option value="${i}" ${side===i?'selected':''}>第 ${task.take||1} 版${task.selected_take?' · 已选用':task.export_take?' · 默认导出':''}</option>`).join('')}</select>
    <video controls muted playsinline preload="metadata"></video><p class="clamp"></p>
    <button class="mini" onclick="pickCompared(${side},this)">选用此版</button></div>`).join('');
  swapTake(0);
  swapTake(1);
  $('takeDialog').showModal();
}
function swapTake(side){
  const box = $('takePair').children[side];
  const {task,media} = comparison[Number(box.querySelector('select').value)];
  box.querySelector('video').src = media.url;
  box.querySelector('p').textContent = task.prompt;
  box.querySelector('button').disabled = !!task.selected_take;
  $('takeMessage').textContent = '';
}
async function pickCompared(side,button){
  const item = comparison[Number($('takePair').children[side].querySelector('select').value)];
  if (await selectTake(item.task,button)) $('takeDialog').close();
  else $('takeMessage').textContent = '选用失败，请刷新后重试';
}
function pausePair(){
  for (const video of $('takePair').querySelectorAll('video')) video.pause();
}
async function playPair(){
  try {
    await Promise.all([...$('takePair').querySelectorAll('video')].map(video=>{
      video.currentTime = 0;
      return video.play();
    }));
  } catch {
    pausePair();
    $('takeMessage').textContent = '播放中断，请检查成片是否可用';
  }
}
function releaseTakes(){
  pausePair();
  $('takePair').replaceChildren();
  comparison = [];
}
