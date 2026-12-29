let metrics;
let keyStats;
async function loadKeyStats(){
  try {
    const response = await fetch('/console/call-sources.json',{cache:'no-store',signal:AbortSignal.timeout(7000)});
    if (!response.ok) throw new Error();
    keyStats = await response.json();
  } catch { keyStats = null; }
  renderMetrics();
}
async function loadMetrics(){
  if (!navButton('video-latency')) return;
  try {
    const response = await fetch('/console/console-metrics.json',{cache:'no-store',signal:AbortSignal.timeout(7000)});
    if (!response.ok) throw new Error();
    metrics = await response.json();
    for (const page of ['usage','calls','storage']) navButton(page).hidden = false;
    renderMetrics();
  } catch {
    for (const id of ['usageSummary','storageInfo','callSummary']) $(id).textContent = '统计暂时不可用';
  }
}
function cleanupTime(media){
  const rule = metrics?.cleanup;
  if (!rule || !/^[0-9a-f]{32}\.(mp4|mov|webm|jpg|jpeg|webp|png|gif|heic|heif|avif)$/i.test(media.name)) return '清理时间未知';
  let tick = rule.next;
  const period = rule.days*86400;
  if (tick <= media.mtime+period) tick += period;
  return '最早清理 '+fmtTime(tick).slice(0,16);
}
function renderMetrics(){
  if (!metrics) return;
  const calls = metrics.calls;
  const total = rows => rows.reduce((n,r)=>n+r.count,0);
  const rate = (n,d)=> d ? (100*n/d).toFixed(1)+'%' : '未知';
  const success = allTasks.filter(t=>matchStatus(t,'succeeded'));
  const failed = allTasks.filter(t=>matchStatus(t,'failed'));
  const videos = [...latency.values()].filter(t=>t.status==='completed' && Number.isFinite(t.seconds));
  const coverage = `北京时间 · ${calls.at(-1)?.day || '暂无调用'} 至 ${fmtTime(metrics.asOf)} · 当前日志最近 32 MiB 内的模型与任务接口`;
  $('usageSummary').innerHTML = `<h3>任务 · 当前保留记录</h3><p>${allTasks.length} 条任务 · 成功 ${success.length} · 失败 ${failed.length} · 终态成功率 ${rate(success.length,success.length+failed.length)}</p>
    <p>已测成片 ${secondsText(videos.reduce((n,r)=>n+r.seconds,0))} · ${videos.length} 条视频</p>
    <h3>HTTP 调用</h3><p>共 ${total(calls)} 次 · 其中任务查询 ${total(calls.filter(r=>r.route.endsWith('/{id}')))} 次 · HTTP 2xx 占比 ${rate(total(calls.filter(r=>r.status>=200 && r.status<300)),total(calls))}</p>
    <p class="subtle">${coverage}</p><button onclick="goTab('calls')">查看调用记录</button>`;
  const keyed = $('callScope').value === 'keys';
  const items = keyed ? (keyStats?.rows || []) : calls;
  const select = $('callSource');
  const sources = [...new Set(items.map(r=>r.client || '未知'))].sort();
  if (select.dataset.keys !== JSON.stringify(sources)){
    const saved = select.value;
    select.replaceChildren(new Option('全部来源',''),...sources.map(v=>new Option(v,v)));
    if (sources.includes(saved)) select.value = saved;
    select.dataset.keys = JSON.stringify(sources);
  }
  $('callHint').textContent = keyed ? '同一标识可由多个应用共用。' : '历史客户端按请求声明归类，无法确定具体应用。';
  const range = keyed ? (keyStats ? '北京时间 · 从 '+fmtTime(keyStats.since)+' 起 · 最长保留 7 天，服务重启后重新计数' : '按标识统计暂时不可用') : coverage;
  const rows = items.filter(r=>(!select.value || r.client===select.value) && (!$('callDay').value || r.day===$('callDay').value) && r.route.includes($('callRoute').value.trim()) && String(r.status).startsWith($('callStatus').value));
  $('callSummary').textContent = range+' · 筛选结果 '+total(rows)+' 次';
  $('callBody').innerHTML = rows.map(r=>`<tr><td>${esc(r.day)}</td><td>${esc(r.client || '未知')}</td><td>${esc(r.route)}</td><td>${r.status}</td><td>${r.count}</td></tr>`).join('') || '<tr><td colspan="5">暂无符合条件的调用</td></tr>';
  const gib = bytes => (bytes / 2**30).toFixed(1)+' GiB';
  function disk(label, d){
    const available = `<strong>剩余可用 ${gib(d.free)}</strong> · 总容量 ${gib(d.total)}`;
    if (!Number.isFinite(d.used)) return `<h3>${label}</h3><p>${available}</p>`;
    const reserved = Math.max(0,d.total-d.used-d.free);
    const percent = Math.ceil(100*d.used/(d.used+d.free || 1));
    return `<h3>${label} · 已用 ${percent}%</h3>
      <progress aria-label="${label}使用率" value="${percent}" max="100" style="width:100%;height:12px;accent-color:var(--accent)"></progress>
      <p>已用 ${gib(d.used)} · ${available}${reserved ? ' · 文件系统预留 '+gib(reserved) : ''}</p>`;
  }
  const cleanup = metrics.cleanup;
  $('storageInfo').innerHTML = `${disk('系统盘',metrics.system)}${disk('数据盘',metrics.data)}
    <h3>媒体占用</h3><p>${mediaReady ? fmtBytes(_allMedia.reduce((n,m)=>n+m.bytes,0))+' · '+_allMedia.length+' 个文件' : '未知'}</p>
    <h3>自动清理</h3><p>${cleanup?`每 3 天清理一次，保留最近 72 小时的生成文件。上次执行 ${cleanup.last}，下次预计 ${fmtTime(cleanup.next)}。`:'清理时间未知'}</p>
    <p class="subtle">北京时间 · 更新于 ${fmtTime(metrics.asOf)}</p><button onclick="goTab('media')">查看媒体库</button>`;
}
