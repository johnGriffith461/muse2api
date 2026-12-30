let latency = new Map();
let mediaReady = false;
let mediaError = '';
let taskError = '';
let libraryRequest;
let mediaByName = new Map();
let tasksByFile = new Map();
const boardPath = '/console/video-latency';
function activePage(){ return document.querySelector('nav.tabs button.active')?.dataset.t; }
function navButton(name){return [...document.querySelectorAll('nav.tabs button')].find(b => b.dataset.t === name);}
function onStudioPage(button){
  const page = button.dataset.t;
  saveStudio('page',page);
  if (location.hash !== '#'+page) history.replaceState(null,'','#'+page);
  button.scrollIntoView({block:'nearest',inline:'nearest'});
  window.scrollTo(0,0);
  if (['calls','storage','usage'].includes(page)) loadMetrics();
  if (page === 'pool') loadPool();
  if (page === 'media' && mediaReady) renderMedia();
  if (['home','media','tasks','usage'].includes(page)) loadTasks();
}
function restorePage(){
  const hash = location.hash.slice(1).replace(/^(tab[-=]|\/)/,'');
  for (let name of [hash, new URLSearchParams(location.search).get('tab'), readStudio('page'),'home']){
    if (name === 'play') name = 'image';
    const button = navButton(name);
    if (button && !button.hidden) return button.click();
  }
}
function startStudio(){
  initCreators();
  notificationLabel();
  document.querySelectorAll('#tab-docs .s').forEach(el=>{
    el.textContent = el.textContent.replaceAll('BASE/v1',location.origin+'/v1');
  });
  window.addEventListener('hashchange',restorePage);
  window.addEventListener('online',()=>{
    for (const kind of watches.keys()) checkCreation(kind);
    loadTasks();
  });
  window.addEventListener('DOMContentLoaded',()=>{
    if ($('m2aKeysPanel')){
      $('tab-keys').append($('m2aKeysPanel'));
      navButton('keys').hidden = false;
    }
    const target = location.hash.slice(1) || readStudio('page');
    const stats = loadMetrics();
    stats.then(()=>{
      if (cleanupCutoff() && library?.storage?.cutoff!==cleanupCutoff()) loadTasks();
    });
    if (['calls','usage','storage'].includes(target) || new URLSearchParams(location.search).has('tab')) stats.then(restorePage);
    else restorePage();
    loadTasks();
    setInterval(async ()=>{
      if (document.hidden) return;
      await loadMetrics();
      if (activePage()==='media' && library?.storage?.cutoff!==cleanupCutoff()) loadTasks();
    },60000);
  });
}
function loadProblem(e){
  return [401,403].includes(e.status) ? '无权查看，请核对登录状态' : '加载失败，请重试';
}
function safeError(value){
  return String(value || '未提供错误信息').split(/\b(?:cookie|authorization|bearer|api[_-]?key|token|password|request body|prompt)\b/i)[0]
    .replace(/https?:\/\/\S+|\S+@\S+|[a-z0-9_-]{24,}/gi,'[已隐藏]').slice(0,500);
}
function secondsText(n){return Number.isFinite(n) ? n.toFixed(1)+' 秒' : '未知';}
function day(ts){return fmtTime(ts).slice(0,10);}
function completionTime(task){return task.video_completed_at || task.completed_at || task.updated_at;}
function matchStatus(task, filter){
  const status = _normTaskStatus(task.status);
  if (filter === 'active') return ['queued','processing'].includes(status);
  if (filter === 'today') return status === 'succeeded' && day(completionTime(task)) === day(Date.now()/1000);
  if (filter === 'missing') return isMissing(task);
  return !filter || status === filter;
}
function fileOf(task){
  if (task.result?.filename) return task.result.filename.split('/').pop();
  const url = task.result?.url || task.url || task.data?.[0]?.url;
  if (!url) return '';
  try {return decodeURIComponent(new URL(url,location.origin).pathname.split('/').pop());}
  catch {return '';}
}
function isMissing(task){
  const name = fileOf(task);
  return mediaReady && matchStatus(task,'succeeded') && !mediaByName.has(name);
}
function params(task){
  const saved = readStudio('params.'+task.id);
  const fields = {size:task.size || saved?.size, duration:task.duration ?? saved?.duration};
  if (task.kind !== 'video' || !task.api_prompt || !task.prompt?.trim()) return fields;
  // Read only the service template immediately before the original user text.
  const instruction = task.api_prompt;
  if (!/^(全新文生视频创作|基于我本次上传的)/.test(instruction)) return fields;
  const match = /生成(?:一个)?(?:严格)?(?:(21:9|16:9|4:3|1:1|3:4|9:16)[^（）\n]*?|动态)?(?:图生)?视频（[^（）\n]*?时长严格为 (\d+) 秒）：/.exec(instruction);
  if (!match || !instruction.slice(match.index+match[0].length).startsWith(task.prompt.trim())) return fields;
  if (!fields.duration && validDuration(match[2])) fields.duration = Number(match[2]);
  fields.size ||= match[1];
  if (!fields.size) fields.automatic = true;
  return fields;
}
function showVideoMetadata(media){
  const output = $('videoDimensions');
  if (!output || !media) return;
  const video = document.createElement('video');
  video.preload = 'metadata';
  video.onloadedmetadata = ()=>{
    if (video.videoWidth && video.videoHeight){
      output.textContent = '成片尺寸 '+video.videoWidth+' × '+video.videoHeight+' · '+secondsText(video.duration);
    }
    video.removeAttribute('src');
    video.load();
  };
  video.src = media.url;
}
function fileActions(m){
  const url = esc(m.url);
  return `<div class="actions"><button class="mini" data-preview="${esc(m.name)}">${m.kind==='video'?'播放':'预览'}</button>
    <a class="save-file" download="${esc(m.name)}" href="${url}">下载</a>
    <button class="ghost mini" data-copy-url="${url}">复制链接</button></div>`;
}
function previewImage(m){
  const src = m.kind === 'video' ? m.thumbnail_url : m.url;
  return `<button class="cover" data-preview="${esc(m.name)}" aria-label="预览">${src ? `<img src="${esc(src)}" loading="lazy" alt="" onerror="this.hidden=true">` : ''}${m.kind === 'video' ? '<span>▶</span>' : ''}</button>`;
}
function remainingLabel(task, duration){
  if (task.kind!=='video' || _normTaskStatus(task.status)!=='processing' || !task.started_at || !validDuration(duration)) return '';
  const estimate = library?.estimates?.[duration<=12 ? 12 : duration<=20 ? 20 : 30];
  if (!estimate) return ' · 同类样本不足';
  const left = Math.ceil(estimate.seconds - Math.max(0,Date.now()/1000-task.started_at));
  if (left<=0) return ' · 已超过同类任务的中位耗时';
  const minutes = Math.floor(left/60);
  return ' · 预计还需 '+(minutes?minutes+' 分 ':'')+(left%60)+' 秒（参考 '+estimate.count+' 条）';
}
function shotActions(task,media){
  if (!task.batch || !task.shot || matchStatus(task,'active')) return '';
  const version = media && matchStatus(task,'succeeded');
  const select = version && !task.selected_take ? '<button class="mini ghost" data-select-take>选用此版</button>' : '';
  return select+'<button class="mini ghost" data-retake>'+(version?'再拍一版':'补拍')+'</button>';
}
function taskRow(task){
  const status = _normTaskStatus(task.status);
  const m = mediaByName.get(fileOf(task));
  const labels = {succeeded:'已完成', processing:'处理中', queued:'排队中', failed:'失败'};
  const running = matchStatus(task,'active');
  const elapsed = running && task.created_at ? Math.max(0,Date.now()/1000-task.created_at) : task.total_elapsed;
  const {size,duration,automatic} = params(task);
  const meta = [task.batch && task.batch+' · 镜头 '+task.shot+' · 第 '+(task.take||1)+' 版',task.batch && task.export_take && m && (task.selected_take?'已选用':'默认导出'),task.kind === 'video'?'视频':'图片',automatic?'未指定画幅':size,duration && duration+' 秒',fmtTime(task.created_at)].filter(Boolean);
  const warning = durationWarning(task);
  if (warning) meta.push(warning);
  const slow = running && elapsed>180 ? ' · 耗时较长' : '';
  const watch = watches.get(task.kind);
  const lost = running && watch?.id === task.id && watch.failures;
  const checking = running && task.diagnostics?.attempts?.some(a=>a.events?.checking && !a.end);
  const review = running && task.diagnostics?.attempts?.find(a=>a.duration_check && !a.end && !a.events?.duration_selected)?.duration_check;
  let label = labels[status] || '状态未知';
  if (lost) label = '查询暂时中断';
  else if (review) label = '已收到 '+Number(review.best_seconds)+' 秒，正在等待 '+Number(review.requested_seconds)+' 秒完整版';
  else if (checking) label = '正在核对原任务成片';
  else if (videoResultUncertain(task)) label = '未取回成片 · 结果待核实';
  const tone = status === 'failed' ? 'bad' : running || warning ? 'warn' : 'ok';
  if (warning) label = task.quality.status==='short'?'片长不足 · 请核对原片':'已出片 · 片长需核对';
  const result = matchStatus(task,'succeeded') && mediaError ? mediaError : m ? fileActions(m) : isMissing(task) ? '文件缺失' : '';
  return `<article class="task-row" data-id="${esc(task.id)}">
    ${m ? previewImage(m) : ''}<div class="task-info"><strong class="clamp" data-no-i18n>${esc(task.prompt || '无提示词')}</strong>
    <div class="subtle">${esc(meta.join(' · '))}</div>
    <span class="badge ${tone}">${label}</span> ${secondsText(elapsed)}${slow}${remainingLabel(task,duration)}</div>
    <div class="actions">${result}${shotActions(task,m)}${running?'<button class="mini" data-resume>继续查看</button>':''}
    <button class="ghost mini" data-detail>详情</button><button class="ghost mini" data-reuse>带回创作</button></div></article>`;
}
function findTask(id){return allTasks.find(t=>t.id===id) || [...watches.values()].find(w=>w.id===id)?.task;}
function taskTimeline(task){
  const status = _normTaskStatus(task.status);
  const events = [['已提交',task.created_at],['开始处理',task.started_at],['写入文件',latency.get(task.id)?.saved]];
  if (status==='succeeded' || status==='failed'){
    const end = task.completed_at || task.video_completed_at;
    events.push([end ? (status==='failed'?'失败':'已完成') : '最后更新',end || task.updated_at]);
  }
  return '<ol class="timeline">'+events.filter(([,ts])=>ts>0).sort((a,b)=>a[1]-b[1]).map(([name,ts])=>
    `<li>${name}<time>${fmtTime(ts)}</time></li>`).join('')+'</ol>';
}
function failureKind(message){
  if (/timed?\s*out|超时/i.test(message)) return '处理超时';
  if (/network|connection|网络|连接/i.test(message)) return '网络异常';
  if (/参数|invalid|422/i.test(message)) return '参数异常';
  if (/服务|HTTP 5\d\d/i.test(message)) return '服务异常';
  return '生成失败';
}
function diagnosticPanel(task){
  const data = task.diagnostics;
  const failed = _normTaskStatus(task.status)==='failed';
  if (task.kind!=='video' || (!data && !failed)) return '';
  const labels = {duration_check:'片长不足，等待原任务更新',duration_selected:'已选定原片',video_card:'发现视频卡片',progress_note:'收到生成进度提示',completion_claim:'上游报告已生成',stalled:'连续 180 秒未见新进展',progress_resumed:'进度提示已更新',viewer:'打开视频预览',native_file:'浏览器直存完成',buffered_file:'附件读取完成',native_fallback:'切换到兼容读取',receipt:'完成校验并记录回执',published:'文件可用',awaiting_file:'上游回复已生成，继续等待视频附件',retry_read:'重新读取原任务附件',checking:'进入附加等待，仅核对原任务成片',channel_busy:'上游回复通道繁忙',reported_retry:'上游称已重试，受理情况未知',waiting:'开始等待附件',activity:'观察到处理活动',reply:'检测到新回复',candidate:'发现候选附件',read_failed:'附件读取失败',reference:'排除重复的参考素材',download:'尝试下载文件',success:'成功取回',busy:'上游反馈繁忙',no_result:'等待超时，未检测到新成片',retrieval:'发现附件，取回失败',delivery:'未确认送达',timeout:'处理超时',quota:'上游反馈额度耗尽',queue:'排队超时',cancelled:'已取消',deadline:'生成时限已到',limit:'已达到尝试次数上限',short:'剩余时间不足',rejected:'请求被拒绝',unavailable:'无法开始下一次尝试',other:'其他异常'};
  const outcome = task.recovered ? '<p>已按任务回执核对文件并恢复成片。</p>' :
    videoResultUncertain(task) ? '<p>服务未取回成片，上游最终结果未知。请先查看媒体库，再决定是否重新生成。</p>' : '';
  const legacy = value=>{
    const msg = String(value?.message || value || '');
    if (msg.includes('未出现新的生成结果')) return labels.no_result;
    if (msg.includes('未能取回文件')) return labels.retrieval;
    if (msg.includes('媒体服务暂时不可用')) return labels.busy;
    return msg ? failureKind(msg) : '无记录';
  };
  if (!data){
    const final = legacy(task.last_error);
    const summary = legacy(task.error);
    return `<section class="diagnosis"><b>历史诊断 · ${Number(task.attempt)||'未知'} 次尝试</b>${outcome}
      <p>任务摘要 · ${summary}</p>${final!==summary?`<p>最后一次尝试 · ${final}</p>`:''}
      <small>历史任务未保存各次起止时间和停止原因。</small></section>`;
  }
  const delayed = data.attempts.some(a=>a.events.reported_retry) && failed;
  const parallel = data.attempts.some(item=>item.lane>1);
  const lane = n=>parallel?'并行 '+Number(n)+' · ':'';
  const rows = data.attempts.map(item=>{
    const e = item.events;
    const stages = [];
    function span(label,from,to){
      if (Number.isFinite(from) && Number.isFinite(to) && to>=from) stages.push(label+' '+secondsText(to-from));
    }
    span('提交准备',item.start,e.waiting);
    span('等待首次回复',e.waiting,e.reply);
    span('回复至发现附件',e.reply,e.video_card || e.viewer || e.candidate);
    span('预览至可取回',e.video_card || e.viewer,e.candidate);
    span('等待并核对片长',e.duration_check,e.duration_selected);
    span('读取并保存',e.duration_selected || e.candidate,e.published);
    span('取回至结束',e.duration_selected || e.candidate,item.end);
    const samples = item.duration_check?.samples?.map(s=>s.seconds==null?'未知':Number(s.seconds)+' 秒');
    if (samples?.length) stages.push('候选片长 '+samples.join(' → '));
    if (Number.isFinite(item.browser_read)) stages.push('浏览器读取 '+secondsText(item.browser_read));
    if (!e.duration_check) span('校验与保存',e.native_file || e.buffered_file,e.published);
    const result = item.result ? labels[item.result] : data.finished?'结束状态未知':'处理中';
    const marks = Object.entries(item.events).map(([key,ts])=>`<li>${esc(labels[key])}<time>${fmtTime(ts).slice(11)}</time></li>`).join('');
    return `<p><b>${lane(item.lane)}第 ${Number(item.number)} 次 · ${esc(result)}</b></p>
      <div>${fmtTime(item.start)} → ${item.end?fmtTime(item.end):'—'}</div>
      <div>开始时剩余 ${secondsText(item.remaining)} · 本次耗时 ${secondsText(item.elapsed)}</div>
      ${stages.length?`<div>${stages.join(' · ')}</div>`:''}
      ${item.extra_seconds?`<div>额外核对时限 ${secondsText(item.extra_seconds)}</div>`:''}
      ${marks?`<ol class="timeline">${marks}</ol>`:''}`;
  }).join('');
  const stops = Object.entries(data.stops).map(([n,reason])=>`<div>${lane(n)}停止原因 · ${esc(labels[reason])}</div>`).join('');
  return `<section class="diagnosis"><b>生成诊断 · 基础时限 ${secondsText(data.budget)}</b>${outcome}${rows}${stops}
    ${delayed?'<p>上游曾回复正在重试。请先核对原任务结果，避免重复生成。</p>':''}</section>`;
}
function timingBreakdown(task){
  if (task.kind!=='video') return '';
  const events = task.diagnostics?.attempts?.find(a=>a.events?.published)?.events;
  const ready = events?.duration_selected || events?.candidate;
  const saved = events?.published;
  const elapsed = task.elapsed;
  const transfer = saved-ready;
  const measured = Number.isFinite(transfer) && transfer>=0 && transfer<=elapsed;
  const stages = [['排队',task.queue_elapsed]];
  if (measured) stages.push(['处理与等待成片',Math.max(0,elapsed-transfer)],['取回与保存',transfer]);
  else stages.push(['处理合计',elapsed]);
  const total = stages.reduce((sum,[,seconds])=>sum+(Number.isFinite(seconds)?seconds:0),0);
  if (!total) return '';
  return `<section class="stage-time"><b>耗时分解</b>${stages.map(([label,seconds])=>
    `<div><span>${label}</span><progress value="${Number(seconds)||0}" max="${total}"></progress>
    <span>${secondsText(seconds)}</span></div>`).join('')}
    ${measured?'':'<small>缺少附件起止时间，取回耗时计入处理合计。</small>'}</section>`;
}
function taskDetails(task){
  const view = {id:task.id,kind:task.kind,status:task.status,prompt:task.prompt,...params(task),created_at:task.created_at,
    queue_elapsed:task.queue_elapsed,elapsed:task.elapsed,total_elapsed:task.total_elapsed,filename:fileOf(task),progress:task.progress};
  const error = task.error ? safeError(task.error.message || task.error) : '';
  const actual = latency.get(task.id)?.seconds;
  $('taskDetails').innerHTML = `<div data-id="${esc(task.id)}">
    <p class="subtle">任务 ID · ${esc(task.id)}</p><p class="prompt-full" data-no-i18n>${esc(task.prompt)}</p>
    <p>画幅 ${esc(view.automatic ? '未指定' : view.size || '未知')} ${task.kind==='video'?` · 生成时长 ${secondsText(view.duration)}</p><p id="videoDimensions">成片 ${secondsText(actual)}`:''}</p>
    <p>排队 ${secondsText(task.queue_elapsed)} · 处理 ${secondsText(task.elapsed)} · 总耗时 ${secondsText(task.total_elapsed)}</p>
    ${task.progress===40?'<p>40% · 已检测到新回复，渲染进度未知</p>':''}
    ${durationWarning(task)?`<p class="problem">${esc(durationWarning(task))}</p>`:''}
    ${timingBreakdown(task)}
    ${taskTimeline(task)}
    ${diagnosticPanel(task)}
    ${_normTaskStatus(task.status)==='failed' && (task.kind!=='video' || task.diagnostics || !task.last_error)?`<p class="problem">${task.kind==='video'?'任务摘要':'错误详情'} · ${esc(error.split('本次未生成媒体:')[0] || '暂无错误详情')}</p>`:''}
    <details><summary>任务 JSON（业务字段）</summary><pre data-no-i18n>${esc(JSON.stringify(view,null,2))}</pre></details>
    <div class="actions"><button data-reuse>带回创作</button>${task.archived?'<span>媒体信息 · 任务记录已清除</span>':'<button class="ghost" data-recheck>重新查询状态</button>'}${task.archived || matchStatus(task,'active')?'':'<button class="danger" data-remove>删除记录</button>'}</div></div>`;
  $('taskDialog').showModal();
  if (task.kind==='video') showVideoMetadata(mediaByName.get(view.filename));
}
document.addEventListener('click',e=>{
  const target = e.target.closest('button');
  if (!target) return;
  if (target.hasAttribute('data-new-batch')){
    goTab('video');
    $('vidBatch').focus();
    return;
  }
  if (target.hasAttribute('data-batch')) return openBatch(target.dataset.batch);
  if (target.dataset.board) return turnBoard(Number(target.dataset.board));
  if (target.dataset.compare) return openComparison(Number(target.dataset.compare));
  if (target.dataset.preview) return openMediaPreview(target.dataset.preview);
  if (target.dataset.copyUrl) return copyText(new URL(target.dataset.copyUrl,location.origin).href);
  const id = target.closest('[data-id]')?.dataset.id;
  if (!id) return;
  const task = findTask(id);
  if (!task) return;
  if (target.hasAttribute('data-detail')) return taskDetails(task);
  if (target.hasAttribute('data-recheck')){
    const kind = task.kind;
    if ($(creators[kind]+'Btn').disabled) return toast('请先核对当前创作任务','warn');
    $('taskDialog').close();
    saveStudio('last.'+kind,{id});
    goTab(kind);
    watchCreation(kind,{id});
    return;
  }
  if (target.hasAttribute('data-remove') && confirm('确定删除这条任务记录？')){
    $('taskDialog').close();
    delTask(id);
  }
  if (target.hasAttribute('data-resume')){
    if (watches.get(task.kind)?.id === id){goTab(task.kind); checkCreation(task.kind);}
    else {showTasks('',id); loadTasks();}
  }
  if (target.hasAttribute('data-select-take')) return selectTake(task,target);
  if (task.kind==='video' && (target.hasAttribute('data-retake') || target.hasAttribute('data-reuse')) && shotPlan){
    goTab('video');
    $('shotImport').open = true;
    return toast('请先完成或取消分镜预览','warn');
  }
  if (target.hasAttribute('data-retake')){
    if ((task.has_reference || task.api_prompt?.startsWith('基于我本次上传的')) && !confirm('原镜头含参考素材。控制台补拍仅使用文字，继续打开草稿吗？')) return;
    if (videoResultUncertain(task) && !confirm('原镜头结果待核实，请先查看媒体库。继续打开补拍草稿吗？')) return;
    if (draft('video').prompt && draft('video').prompt!==task.prompt && !confirm('用原镜头替换当前视频草稿？')) return;
    goTab('video');
    const data = params(task);
    fillDraft('video',{...data,prompt:task.prompt,batch:task.batch,shot:task.shot,retake_of:task.id});
    if (!data.duration || !data.size) toast('部分原参数未知，请核对画幅和时长','warn');
    $('vidPrompt').focus();
    return;
  }
  if (target.hasAttribute('data-reuse')){
    const kind = task.kind;
    const current = draft(kind);
    if (current.prompt && current.prompt !== task.prompt && !confirm('用这条提示词替换现有草稿？')) return;
    $('taskDialog').close();
    goTab(kind);
    const data = params(task);
    fillDraft(kind,{prompt:task.prompt,...data});
    if (!data.size || (kind==='video' && !data.duration)) toast('部分原参数未知，请核对画幅和时长','warn');
    $(creators[kind]+'Prompt').focus();
  }
});
async function selectTake(task,button){
  button.disabled = true;
  try {
    await api('/admin/tasks/'+encodeURIComponent(task.id)+'/select-take',{method:'POST'});
    await loadTasks();
    toast('镜头 '+task.shot+' 将导出第 '+(task.take||1)+' 版','ok');
    return true;
  } catch(e){toast('选用失败 · '+safeError(e.message),'bad');}
  finally {button.disabled=false;}
}
function showTasks(status='',query=''){
  resetTaskFilters();
  $('taskStatusFilter').value = status;
  $('taskSearch').value = query;
  goTab('tasks');
  renderTasks();
}
function metric(label,value,action){
  return `<button class="number" onclick="${action}"><span>${label}</span><strong>${value}</strong></button>`;
}
function renderHome(){
  const running = allTasks.filter(t=>matchStatus(t,'active'));
  const count = filter => library?.counts[filter] || 0;
  const activeCount = library?.running || 0;
  $('navRunning').hidden = !activeCount;
  $('navRunning').textContent = activeCount;
  const videos = [...latency.values()].filter(t=>t.status==='completed' && Number.isFinite(t.total));
  const average = videos.length ? secondsText(videos.reduce((sum,v)=>sum+v.total,0)/videos.length) : '未知';
  const stats = [metric('进行中',activeCount,"showTasks('active')"),metric('今日完成',count('today'),"showTasks('today')"),metric('失败待处理',count('failed'),"showTasks('failed')")];
  if (navButton('video-latency')) stats.push(metric('视频平均耗时 · '+videos.length+' 条',average,"goTab('video-latency')"));
  $('homeMetrics').innerHTML = taskError && !allTasks.length ? taskError : stats.join('');
  const since = library?.since ? day(library.since)+' 至今' : '暂无任务';
  $('coverage').textContent = taskError ? (allTasks.length ? '查询暂时中断 · 显示上次结果' : '') : '北京时间 · '+since+' · '+count('total')+' 条任务 · 今日按完成日期统计';
  $('activeArea').hidden = !activeCount;
  $('activeList').innerHTML = running.slice(0,3).map(taskRow).join('');
  $('recent').innerHTML = mediaError || (library?.recent || []).map(name=>mediaByName.get(name)).filter(Boolean).map(m=>{
    const task = tasksByFile.get(m.name);
    return `<article class="work">${previewImage(m)}<div class="caption">
      <strong class="clamp" data-no-i18n>${esc(task?.prompt || m.name)}</strong>
      <p class="subtle">${fmtTime(m.mtime)} · ${fmtBytes(m.bytes)}</p>${fileActions(m)}</div></article>`;
  }).join('') || '<p class="subtle">暂无作品</p>';
}
function mergeTask(task){
  const index = allTasks.findIndex(t=>t.id===task.id);
  if (index === -1) allTasks.unshift(task);
  else allTasks[index] = task;
  renderStudio();
}
function renderStudio(){
  tasksByFile = new Map(allTasks.map(t=>[fileOf(t),t]));
  $('taskCount').textContent = library?.counts.total || 0;
  updateTaskStats(allTasks);
  const focused = document.activeElement;
  const owner = focused.closest('[data-id],[data-name]');
  const index = owner ? [...owner.querySelectorAll('a,button,input')].indexOf(focused) : -1;
  renderMetrics();
  renderHome();
  renderTasks();
  if (activePage()==='media' && mediaReady) renderMedia();
  for (const state of watches.values()) renderCreation(state);
  if (index>=0 && !focused.isConnected){
    const key = owner.dataset.id ? 'id' : 'name';
    const row = [...document.querySelectorAll('.tab.active [data-'+key+']')].find(el=>el.dataset[key]===owner.dataset[key]);
    row?.querySelectorAll('a,button,input')[index]?.focus({preventScroll:true});
  }
}
let boardPending = false;
let nextBoardRefresh = 0;
async function refreshBoard(){
  if (boardPending || Date.now() < nextBoardRefresh || !navButton('video-latency')) return;
  boardPending = true;
  try {
    const response = await fetch(boardPath+'/summary.json',{cache:'no-store',signal:AbortSignal.timeout(12000)});
    if (!response.ok) return;
    const board = await response.json();
    if (Array.isArray(board?.rows)){
      latency = new Map(board.rows.map(row=>[row.id,row]));
      if (library && activePage()==='home') renderHome();
    }
  } catch {
    // The task list remains usable with the last available timing snapshot.
  } finally {
    nextBoardRefresh = Date.now()+15000;
    boardPending = false;
  }
}
async function loadTasks(){
  refreshBoard();
  libraryRequest?.abort();
  const controller = new AbortController();
  libraryRequest = controller;
  const requestedIds = [...watches.values(),...backgroundTasks.values()].map(w=>w.id).slice(0,32);
  const query = new URLSearchParams({page:taskPage,limit:taskPageSize,asc:taskSortDesc?'0':'1',
    bp:boardPage,
    cleanupBefore:cleanupCutoff(),expiring:$('expireOnly')?.checked?'1':'0',
    batch:$('taskBatch').value,unlinked:$('unlinkedOnly').checked?'1':'0',
    q:$('taskSearch').value,status:$('taskStatusFilter').value,kind:$('taskKindFilter').value,
    start:$('taskDateFrom').value,end:$('taskDateTo').value,mp:_mediaPage,ml:_mediaPageSize,
    search:$('mediaSearch').value,date:$('mediaDay').value,type:_mediaKind,
    favorite:$('favoritesOnly').checked?'1':'0',watch:requestedIds.join(',')});
  const timer = setTimeout(()=>controller.abort(),16000);
  const options = {signal:controller.signal,cache:'no-store'};
  const snapshot = await api('/admin/library?'+query,options).then(value=>({value}),reason=>({reason}));
  clearTimeout(timer);
  if (libraryRequest !== controller) return;
  libraryRequest = null;
  if (!snapshot.value?.taskPage){
    taskError = mediaError = loadProblem(snapshot.reason || {});
    if ([401,403].includes(snapshot.reason?.status)){
      library = null;
      mediaByName.clear();
      allTasks = [];
    }
    mediaReady = false;
    $('mediaGrid').textContent = mediaError;
    renderStudio();
    return;
  }
  library = snapshot.value;
  taskError = mediaError = '';
  mediaReady = true;
  taskPage = library.taskPage.page;
  _mediaPage = library.mediaPage.page;
  allTasks = library.tasks;
  mediaByName = new Map(library.media.map(m=>[m.name,m]));
  for (const [id,state] of backgroundTasks){
    if (!requestedIds.includes(id)) continue;
    const record = allTasks.find(t=>t.id===id);
    if (record && !['succeeded','failed'].includes(_normTaskStatus(record.status))){
      state.task = record;
      continue;
    }
    if (record) notifyResult(state,record);
    backgroundTasks.delete(id);
  }
  for (const state of watches.values()){
    const record = allTasks.find(t=>t.id===state.id);
    if (!record || state.done || state.busy || !['succeeded','failed'].includes(_normTaskStatus(record.status))) continue;
    clearTimeout(state.timer);
    notifyResult(state,record);
    state.done = true;
    state.task = record;
    state.failures = 0;
    state.stopped = '';
  }
  rememberPending();
  watchResults();
  syncMediaSelection();
  renderStudio();
}
