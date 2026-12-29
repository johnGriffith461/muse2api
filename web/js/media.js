/* ================= 媒体库 ================= */
let _allMedia = [];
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
  const media = _allMedia.find(m => m.name === name);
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
  renderMedia();
}
function resetMedia(){
  $('mediaSearch').value = '';
  $('mediaDay').value = '';
  setMediaKind('');
}
function getFilteredMedia(){
  const query = $('mediaSearch').value.toLowerCase().trim();
  const date = $('mediaDay').value;
  return _allMedia.filter(m=>{
    if (_mediaKind && m.kind !== _mediaKind) return false;
    if (date && day(m.mtime) !== date) return false;
    const task = tasksByFile.get(m.name);
    return [m.name, task?.prompt, task?.id].join(' ').toLowerCase().includes(query);
  });
}
// Stored ZIP entries keep already compressed videos intact and require one browser download.
const zipCrcTable = Uint32Array.from({length:256}, (_, index)=>{
  let value = index;
  for (let bit=0;bit<8;bit++) value = (value>>>1) ^ ((value&1) ? 0xedb88320 : 0);
  return value;
});
async function zipEntry(blob, media, offset){
  const name = new TextEncoder().encode(media.name);
  let crc = 0xffffffff;
  for (let start=0;start<blob.size;start+=1048576){
    const chunk = new Uint8Array(await blob.slice(start,start+1048576).arrayBuffer());
    for (const byte of chunk) crc = zipCrcTable[(crc^byte)&255] ^ (crc>>>8);
  }
  const time = new Date((media.mtime+28800)*1000);
  const local = new DataView(new ArrayBuffer(30));
  local.setUint32(0,0x04034b50,true);
  local.setUint16(4,20,true);
  local.setUint16(6,0x800,true);
  local.setUint16(10,(time.getUTCHours()<<11) | (time.getUTCMinutes()<<5) | (time.getUTCSeconds()>>1),true);
  local.setUint16(12,((time.getUTCFullYear()-1980)<<9) | ((time.getUTCMonth()+1)<<5) | time.getUTCDate(),true);
  local.setUint32(14,~crc,true);
  local.setUint32(18,blob.size,true);
  local.setUint32(22,blob.size,true);
  local.setUint16(26,name.length,true);
  const central = new DataView(new ArrayBuffer(46));
  central.setUint32(0,0x02014b50,true);
  central.setUint16(4,20,true);
  new Uint8Array(central.buffer,6,26).set(new Uint8Array(local.buffer,4));
  central.setUint32(42,offset,true);
  return {body:new Blob([local,name,blob]), index:new Blob([central,name])};
}
function saveArchive(entries,offset){
  const directory = new Blob(entries.map(entry=>entry.index));
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0,0x06054b50,true);
  end.setUint16(8,entries.length,true);
  end.setUint16(10,entries.length,true);
  end.setUint32(12,directory.size,true);
  end.setUint32(16,offset,true);
  const file = new Blob([...entries.map(entry=>entry.body),directory,end],{type:'application/zip'});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(file);
  link.download = 'muse-'+Date.now()+'.zip';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),60000);
}
async function downloadSelectedMedia(){
  const names = [..._selectedMedia];
  const button = $('downloadSelected');
  button.disabled = true;
  const report = $('downloadReport');
  report.replaceChildren();
  const entries = [];
  let offset = 0;
  try {
    for (const name of names){
      const row = document.createElement('div');
      row.textContent = name+' · 正在读取…';
      report.append(row);
      try {
        const media = mediaByName.get(name);
        if (entries.length>=65535 || offset+media.bytes+1024>=2**32){
          row.textContent = name+' · 超出 ZIP 容量，请分批选择';
          continue;
        }
        const response = await fetch(media.url,{signal:AbortSignal.timeout(120000)});
        if (!response.ok || response.headers.get('content-type')?.includes('text/html')) throw new Error();
        const blob = await response.blob();
        if (!blob.size || blob.size !== media.bytes) throw new Error();
        const entry = await zipEntry(blob,media,offset);
        entries.push(entry);
        offset += entry.body.size;
        row.textContent = name+' · 已加入 ZIP';
      } catch {
        row.textContent = name+' · 下载失败，请检查文件后重试';
      }
    }
    if (entries.length) saveArchive(entries,offset);
  } catch {
    report.append('打包失败，请分批选择');
  } finally {
    button.disabled = false;
  }
}

function updateMediaSelectionUI(){
  const count = _selectedMedia.size;
  const list = getFilteredMedia();
  const allSelected = list.length > 0 && list.every(m => _selectedMedia.has(m.name));
  const btnSelAll = $('btnSelectAllMedia');
  const btnDel = $('btnDelSelectedMedia');
  const countEl = $('selMediaCount');

  $('downloadSelected').hidden = !count;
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
      ? (LANG === 'en' ? 'Deselect all' : '取消全选')
      : (LANG === 'en' ? 'Select all' : '全选');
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
  renderMedia();
}

function goMediaPage(p){ _mediaPage = Math.max(1, p); renderMedia(); }
function onMediaPageSizeChange(){
  _mediaPageSize = Number($('mediaPageSize')?.value) || 24;
  _mediaPage = 1;
  renderMedia();
}

function renderMedia(){
  const list = getFilteredMedia();
  const total = list.length;
  const pages = Math.max(1, Math.ceil(total / _mediaPageSize));
  if (_mediaPage > pages) _mediaPage = pages;
  const start = (_mediaPage - 1) * _mediaPageSize;
  const slice = list.slice(start, start + _mediaPageSize);

  if ($('mediaPagerInfo')){
    $('mediaPagerInfo').textContent = _mediaKind
      ? (LANG === 'en' ? `Showing ${total} of ${_allMedia.length} files` : `筛选出 ${total} / ${_allMedia.length} 个文件`)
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

  if (!_allMedia.length){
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
        <div class="clamp" data-no-i18n>${esc(task?.prompt || '未关联任务')}</div>
        <div>${cleanupTime(m)}</div>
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
      toast('文件不存在或已被删除', 'warn');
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
    toast(`已成功删除 ${r.removed || 0} 个文件`, 'ok');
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
  for (const name of _selectedMedia){
    if (!mediaByName.has(name)) _selectedMedia.delete(name);
  }
  $('mediaCount').textContent = _allMedia.length;
  $('sMedia').textContent = _allMedia.length;
}
