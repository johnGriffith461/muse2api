/* ================= 任务记录 ================= */
let allTasks = [];
let taskPage = 1;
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
function renderTasks(){
  const hasFilter = ['taskSearch','taskStatusFilter','taskKindFilter','taskDateFrom','taskDateTo'].some(id=>$(id).value);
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

  const empty = count ? '没有符合筛选条件的任务' : '暂无任务记录';
  const notice = taskError && allTasks.length ? '<p class="problem">查询暂时中断 · 显示上次结果，将自动重试</p>' : '';
  $('taskBody').innerHTML = notice + (slice.map(taskRow).join('') || taskError || empty);
}

function onTaskFilterChange(){ taskPage = 1; requestPage(); }
function resetTaskFilters(){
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
  if (!confirm('确定清空全部任务记录？（已生成的媒体文件不会被删除）')) return;
  try{
    const r = await api('/admin/tasks/clear', {method:'POST', body: JSON.stringify({keep: 0})});
    toast(`已清空 ${r.removed} 条记录`, 'ok'); loadTasks();
  }catch(e){ toast('清空失败：' + e.message, 'bad'); }
}
