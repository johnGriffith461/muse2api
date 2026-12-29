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

function updateTaskStats(ts){
  let done = 0, run = 0, queue = 0, fail = 0;
  for (const item of ts){
    const s = _normTaskStatus(item.status);
    if (s === 'succeeded') done++;
    else if (s === 'processing') run++;
    else if (s === 'queued') queue++;
    else if (s === 'failed') fail++;
  }
  if ($('tTotal')) $('tTotal').textContent = ts.length;
  if ($('tDone'))  $('tDone').textContent  = done;
  if ($('tRun'))   $('tRun').textContent   = run;
  if ($('tQueue')) $('tQueue').textContent = queue;
  if ($('tFail'))  $('tFail').textContent  = fail;
}

function getFilteredTasks(){
  const q = ($('taskSearch')?.value || '').trim().toLowerCase();
  const st = $('taskStatusFilter')?.value || '';
  const kind = $('taskKindFilter')?.value || '';
  const dFrom = $('taskDateFrom')?.value || '';
  const dTo = $('taskDateTo')?.value || '';
  const fromTs = dFrom ? new Date(dFrom + 'T00:00:00+08:00').getTime() / 1000 : 0;
  const toTs = dTo ? new Date(dTo + 'T23:59:59.999+08:00').getTime() / 1000 : 0;

  const hasFilter = !!(q || st || kind || dFrom || dTo);
  if ($('taskFilterReset')) $('taskFilterReset').style.display = hasFilter ? '' : 'none';

  const list = allTasks.filter(item => {
    if (!matchStatus(item,st)) return false;
    if (kind && (item.kind || '') !== kind) return false;
    if (fromTs && (item.created_at || 0) < fromTs) return false;
    if (toTs && (item.created_at || 0) > toTs) return false;
    if (q){
      const hay = `${item.id || ''} ${item.prompt || ''} ${item.account || ''} ${item.error || ''}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  list.sort((a, b) => {
    const da = a.created_at || 0, db = b.created_at || 0;
    return taskSortDesc ? (db - da) : (da - db);
  });
  return { list, hasFilter };
}

function renderTasks(){
  const { list, hasFilter } = getFilteredTasks();
  const total = list.length;
  const pages = Math.max(1, Math.ceil(total / taskPageSize));
  if (taskPage > pages) taskPage = pages;
  const start = (taskPage - 1) * taskPageSize;
  const slice = list.slice(start, start + taskPageSize);

  if ($('taskSortArrow')) $('taskSortArrow').textContent = taskSortDesc ? '↓' : '↑';
  if ($('taskPagerInfo')){
    $('taskPagerInfo').textContent = hasFilter
      ? (LANG === 'en' ? `Showing ${total} of ${allTasks.length} tasks` : `筛选出 ${total} / ${allTasks.length} 条任务`)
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

  const empty = allTasks.length ? '没有符合筛选条件的任务' : '暂无任务记录';
  const notice = taskError && allTasks.length ? '<p class="problem">查询暂时中断 · 显示上次结果，将自动重试</p>' : '';
  $('taskBody').innerHTML = notice + (slice.map(taskRow).join('') || taskError || empty);
}

function onTaskFilterChange(){ taskPage = 1; renderTasks(); }
function resetTaskFilters(){
  if ($('taskSearch')) $('taskSearch').value = '';
  if ($('taskStatusFilter')) $('taskStatusFilter').value = '';
  if ($('taskKindFilter')) $('taskKindFilter').value = '';
  if ($('taskDateFrom')) $('taskDateFrom').value = '';
  if ($('taskDateTo')) $('taskDateTo').value = '';
  taskPage = 1;
  renderTasks();
}
function toggleTaskSort(){ taskSortDesc = !taskSortDesc; taskPage = 1; renderTasks(); }
function goTaskPage(p){ taskPage = Math.max(1, p); renderTasks(); }
function onTaskPageSizeChange(){
  taskPageSize = Number($('taskPageSize')?.value) || 20;
  taskPage = 1;
  renderTasks();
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
