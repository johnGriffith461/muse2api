/* ================= 媒体库 ================= */
let _selectedMedia = new Set();
let _mediaKind = '';
let _mediaPage = 1;
let _mediaPageSize = 24;

function releaseMediaPlayer(){
  const video = $('mediaPlayer').querySelector('video');
  if (video){
    video.pause();
    video.removeAttribute('src');
    video.load();
  }
  $('mediaPlayer').replaceChildren();
}

function closeMediaPreview(){
  releaseMediaPlayer();
  if ($('mediaDialog').open) $('mediaDialog').close();
}

$('mediaDialog').addEventListener('close', releaseMediaPlayer);
$('mediaDialog').addEventListener('click', e => {
  if (e.target === $('mediaDialog')) closeMediaPreview();
});

function openMediaPreview(name){
  const media = mediaByName.get(name);
  if (!media) return;
  releaseMediaPlayer();
  $('mediaPreviewTitle').textContent = name;
  if (media.kind === 'image'){
    const img = new Image();
    img.src = media.url;
    img.alt = media.name;
    $('mediaPlayer').append(img);
    $('mediaDialog').showModal();
    return;
  }
  const video = document.createElement('video');
  video.controls = true;
  video.playsInline = true;
  video.preload = 'none';
  // The original video URL is assigned only after an explicit click.
  video.src = media.url;
  $('mediaPlayer').appendChild(video);
  if (!$('mediaDialog').open) $('mediaDialog').showModal();
  video.play().catch(() => {}); // Controls remain available if autoplay is blocked.
}

$('mediaGrid').addEventListener('click', e => {
  const trigger = e.target.closest('[data-play-video]');
  if (!trigger || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  openMediaPreview(trigger.closest('.tile').dataset.name);
});

function filterMedia(){
  _mediaPage = 1;
  _selectedMedia.clear();
  requestPage();
}
function resetMedia(){
  $('mediaSearch').value = '';
  $('mediaDay').value = '';
  $('favoritesOnly').checked = false;
  $('unlinkedOnly').checked = false;
  $('expireOnly').checked = false;
  setMediaKind('');
}
function getFilteredMedia(){
  return (library?.mediaPage.names || []).map(name=>mediaByName.get(name)).filter(Boolean);
}
async function toggleFavorite(button){
  const name = button.closest('.tile').dataset.name;
  const media = mediaByName.get(name);
  if (!media || button.disabled) return;
  if (media.favorite && !confirm('取消收藏后将按原文件日期参与自动清理，确定继续？')) return;
  button.disabled = true;
  try {
    const result = await api('/admin/media/favorite',{method:'POST',body:JSON.stringify({name,favorite:!media.favorite})});
    toast(result.favorite?'已收藏，自动清理将跳过此文件':'已取消收藏','ok');
    await loadTasks();
  } catch (e){ toast('收藏更新失败 · '+safeError(e.message),'bad'); }
  finally { button.disabled = false; }
}
async function downloadSelectedMedia(wholeBatch=false){
  const batch = wholeBatch ? $('taskBatch').value : '';
  const names = [..._selectedMedia];
  const group = wholeBatch ? library?.batches?.[batch] : null;
  let count = wholeBatch ? group?.succeeded : names.length;
  const partial = wholeBatch && count < group?.total;
  if (!count) return;
  const button = $(wholeBatch?'downloadBatch':'downloadSelected');
  const report = $(wholeBatch?'batchReport':'downloadReport');
  const filename = (batch ? batch.replace(/[^a-zA-Z0-9一-龥_-]/g,'_') : 'muse-'+Date.now())+'.zip';
  button.disabled = true;
  try {
    const handle = window.showSaveFilePicker && $('streamToDisk').checked ? await window.showSaveFilePicker({suggestedName:filename,
      types:[{description:'ZIP 压缩包',accept:{'application/zip':['.zip']}}]}) : null;
    report.textContent = '正在打包 '+count+' 个文件…';
    const headers = {'Content-Type':'application/json'};
    if (KEY) headers.Authorization = 'Bearer '+KEY;
    const response = await fetch('/admin/media/archive',{method:'POST',headers,body:JSON.stringify(wholeBatch?{batch,partial}:{names})});
    if (!response.ok || !response.headers.get('content-type')?.startsWith('application/zip')){
      throw new Error('文件不可用或登录已过期，请刷新后重新选择');
    }
    if (wholeBatch) count = Number(response.headers.get('X-Shot-Count')) || count;
    if (handle){
      const writable = await handle.createWritable();
      let received = 0;
      const progress = new TransformStream({transform(chunk,controller){
        received += chunk.byteLength;
        report.textContent = '正在写入 ZIP · '+fmtBytes(received);
        controller.enqueue(chunk);
      }});
      await response.body.pipeThrough(progress).pipeTo(writable);
      report.textContent = '已保存 '+count+' 个文件 · '+fmtBytes(received);
    } else {
      const link = document.createElement('a');
      link.href = URL.createObjectURL(await response.blob());
      link.download = filename;
      link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),60000);
      report.textContent = '已交给浏览器保存 · '+count+' 个文件';
    }
  } catch (e){
    report.textContent = e.name==='AbortError' ? '已取消下载' : '下载失败 · '+safeError(e.message);
  } finally {button.disabled = false;}
}
function updateMediaSelectionUI(){
  const count = _selectedMedia.size;
  const list = getFilteredMedia();
  const allSelected = list.length > 0 && list.every(m => _selectedMedia.has(m.name));
  const btnSelAll = $('btnSelectAllMedia');
  const btnDel = $('btnDelSelectedMedia');
  const countEl = $('selMediaCount');

  $('downloadSelected').hidden = !count;
  $('streamOption').hidden = !count || !window.showSaveFilePicker;
  $('downloadSelected').textContent = '下载选中 ('+count+')';
  if (countEl) countEl.textContent = count;
  if (btnDel) {
    btnDel.style.display = count > 0 ? 'inline-flex' : 'none';
    const delTip = LANG === 'en' ? `Delete selected (${count})` : `删除选中 (${count})`;
    btnDel.title = delTip;
    btnDel.setAttribute('aria-label', delTip);
  }
  if (btnSelAll) {
    btnSelAll.classList.toggle('is-active', allSelected);
    const tip = allSelected
      ? (LANG === 'en' ? 'Deselect page' : '取消本页全选')
      : (LANG === 'en' ? 'Select page' : '全选本页');
    btnSelAll.title = tip;
    btnSelAll.setAttribute('aria-label', tip);
  }

  document.querySelectorAll('.tile[data-name]').forEach(el => {
    const name = el.getAttribute('data-name');
    const chk = el.querySelector('.tile-check');
    const isSel = _selectedMedia.has(name);
    if (chk) chk.checked = isSel;
    if (isSel) el.classList.add('selected');
    else el.classList.remove('selected');
  });
}

function toggleMediaSelect(name){
  if (_selectedMedia.has(name)) {
    _selectedMedia.delete(name);
  } else {
    _selectedMedia.add(name);
  }
  updateMediaSelectionUI();
}

function toggleSelectAllMedia(){
  const list = getFilteredMedia();
  if (!list.length) return;
  const allSelected = list.every(m => _selectedMedia.has(m.name));
  if (allSelected) {
    list.forEach(m => _selectedMedia.delete(m.name));
  } else {
    list.forEach(m => _selectedMedia.add(m.name));
  }
  updateMediaSelectionUI();
}

function setMediaKind(kind){
  _mediaKind = kind;
  _selectedMedia.clear();
  _mediaPage = 1;
  document.querySelectorAll('.media-seg .seg-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.mkind === kind);
  });
  requestPage();
}

function goMediaPage(p){ _mediaPage = Math.max(1, p); requestPage(); }
function onMediaPageSizeChange(){
  _mediaPageSize = Number($('mediaPageSize')?.value) || 24;
  _mediaPage = 1;
  requestPage();
}

function cleanupCutoff(){
  const rule = metrics?.cleanup;
  return rule?.next > Date.now()/1000 ? rule.next-rule.days*86400 : 0;
}
function renderSpace(){
  const stats = library?.storage;
  const valid = !!stats?.cutoff && stats.cutoff===cleanupCutoff();
  $('expireOnly').disabled = !valid && !$('expireOnly').checked;
  if (!stats) return;
  const labels = ['媒体占用 '+fmtBytes(library.mediaBytes),'收藏 '+fmtBytes(stats.favoriteBytes)];
  if (valid){
    labels.push(fmtTime(metrics.cleanup.next).slice(0,16)+' 预计清理 '+stats.count+' 份',
      '预计释放 '+fmtBytes(stats.bytes));
  } else labels.push('等待清理计划更新');
  $('spaceSummary').textContent = labels.join(' · ');
}
function renderMedia(){
  renderSpace();
  const list = getFilteredMedia();
  const total = library?.mediaPage.total || 0;
  const pages = Math.max(1, Math.ceil(total / _mediaPageSize));
  const slice = list;

  if ($('mediaPagerInfo')){
    $('mediaPagerInfo').textContent = total !== library?.mediaCount
      ? (LANG === 'en' ? `Showing ${total} of ${library?.mediaCount || 0} files` : `筛选出 ${total} / ${library?.mediaCount || 0} 个文件`)
      : (LANG === 'en' ? `${total} files total` : `共 ${total} 个文件`);
  }

  if ($('mediaPagerBtns')){
    const btns = [];
    btns.push(`<button type="button" class="pg-btn" ${_mediaPage <= 1 ? 'disabled' : ''} onclick="goMediaPage(${_mediaPage - 1})" aria-label="上一页">‹</button>`);
    const winStart = Math.max(1, Math.min(_mediaPage - 2, pages - 4));
    const winEnd = Math.min(pages, winStart + 4);
    if (winStart > 1) btns.push(`<button type="button" class="pg-btn" onclick="goMediaPage(1)">1</button>${winStart > 2 ? '<span class="pg-dots">…</span>' : ''}`);
    for (let p = winStart; p <= winEnd; p++){
      btns.push(`<button type="button" class="pg-btn ${p === _mediaPage ? 'active' : ''}" onclick="goMediaPage(${p})">${p}</button>`);
    }
    if (winEnd < pages) btns.push(`${winEnd < pages - 1 ? '<span class="pg-dots">…</span>' : ''}<button type="button" class="pg-btn" onclick="goMediaPage(${pages})">${pages}</button>`);
    btns.push(`<button type="button" class="pg-btn" ${_mediaPage >= pages ? 'disabled' : ''} onclick="goMediaPage(${_mediaPage + 1})" aria-label="下一页">›</button>`);
    $('mediaPagerBtns').innerHTML = btns.join('');
  }

  if (!library?.mediaCount){
    $('mediaGrid').innerHTML = '<div class="empty">还没有生成任何媒体文件</div>';
    updateMediaSelectionUI();
    return;
  }
  if (!slice.length){
    $('mediaGrid').innerHTML = '<div class="empty">该分类下暂无媒体文件</div>';
    updateMediaSelectionUI();
    return;
  }

  $('mediaGrid').innerHTML = slice.map(m => {
    const task = tasksByFile.get(m.name);
    const isSel = _selectedMedia.has(m.name);
    const kindLabel = m.kind === 'video' ? '视频' : '图片';
    const openTip = m.kind === 'video' ? '播放视频' : '打开';
    return `
    <div class="tile ${isSel ? 'selected' : ''}" data-name="${esc(m.name)}">
      <label class="check-tag" title="勾选以批量操作" onclick="event.stopPropagation()">
        <input type="checkbox" class="tile-check" ${isSel ? 'checked' : ''} onchange="toggleMediaSelect(this.closest('.tile').dataset.name)">
      </label>
      <span class="tile-kind ${m.kind === 'video' ? 'is-vid' : 'is-img'}">${kindLabel}</span>
      ${m.kind === 'video'
        ? `<button type="button" class="thumb" data-play-video aria-label="播放视频" title="播放视频">
            ${m.thumbnail_url ? `<img src="${esc(m.thumbnail_url)}" loading="lazy" decoding="async" alt="" onerror="this.hidden=true">` : ''}
            <span class="play-icon" aria-hidden="true">▶</span>
          </button>`
        : `<button class="thumb" data-preview="${esc(m.name)}" aria-label="预览图片"><img src="${esc(m.url)}" loading="lazy" alt=""></button>`}
      <div class="meta">
        <div class="nm" title="${esc(m.name)}">${esc(m.name)}</div>
        <div style="margin-top:3px">${fmtBytes(m.bytes)} · ${fmtTime(m.mtime)}</div>
        ${task?.batch?`<button class="ghost mini media-batch" data-batch="${esc(task.batch)}">${esc(task.batch)} · 镜头 ${Number(task.shot)} · 第 ${Number(task.take||1)} 版</button>`:''}
        <div class="clamp" data-no-i18n>${esc(task?.prompt || '未关联任务')}</div>
        <div>${m.favorite ? '长期保留 · 跳过自动清理' : cleanupTime(m)}</div>
        <button class="ghost mini favorite" aria-pressed="${m.favorite}" onclick="toggleFavorite(this)">${m.favorite?'★ 已收藏':'☆ 收藏'}</button>
        <div class="ac">
          <button class="ghost mini" data-copy-url="${esc(m.url)}">复制链接</button>
          ${task ? `<button class="ghost mini" data-id="${esc(task.id)}" data-detail>详情</button>` : ''}
          <a class="tile-ic-btn info" href="${esc(m.url)}" target="_blank" ${m.kind === 'video' ? 'data-play-video' : ''} title="${openTip}" aria-label="${openTip}">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>
          </a>
          <a class="tile-ic-btn" href="${esc(m.url)}" download title="下载" aria-label="下载">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
          </a>
          <button type="button" class="tile-ic-btn danger" onclick="delSingleMedia(this.closest('.tile').dataset.name)" title="删除" aria-label="删除">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/></svg>
          </button>
        </div>
      </div>
    </div>`;
  }).join('');
  updateMediaSelectionUI();
}

async function delSingleMedia(name){
  if (!confirm(`确定要删除媒体文件「${name}」？此操作无法撤销。`)) return;
  try{
    const r = await api('/admin/media/delete', {
      method: 'POST',
      body: JSON.stringify({ names: [name] })
    });
    if (r.removed > 0) {
      toast('删除成功', 'ok');
      _selectedMedia.delete(name);
      loadMedia();
    } else {
      toast(r.errors?.length?'请先取消收藏':'文件不存在或已被删除', 'warn');
      loadMedia();
    }
  }catch(e){
    toast('删除失败：' + e.message, 'bad');
  }
}

async function delSelectedMedia(){
  const count = _selectedMedia.size;
  if (!count) return toast('请先选择要删除的媒体文件', 'warn');
  if (!confirm(`确定要永久删除选中的 ${count} 个媒体文件？此操作无法撤销。`)) return;

  const names = Array.from(_selectedMedia);
  const btn = $('btnDelSelectedMedia');
  if (btn) btn.disabled = true;

  try{
    const r = await api('/admin/media/delete', {
      method: 'POST',
      body: JSON.stringify({ names })
    });
    toast(`已删除 ${r.removed || 0} 个文件`+(r.errors?.length?' · '+r.errors.length+' 项未删除，请检查收藏状态':''),r.errors?.length?'warn':'ok');
    _selectedMedia.clear();
    loadMedia();
  }catch(e){
    toast('批量删除失败：' + e.message, 'bad');
  }finally{
    if (btn) btn.disabled = false;
  }
}

function loadMedia(){return loadTasks();}
function syncMediaSelection(){
  $('mediaCount').textContent = library.mediaCount;
  $('sMedia').textContent = library.mediaCount;
}
