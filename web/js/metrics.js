let metrics;
let filteredCalls = [];
function exportCalls(){
  if (!filteredCalls.length) return toast('没有可导出的记录','warn');
  const lines = ['日期,来源,接口,HTTP 状态,次数'];
  for (const r of filteredCalls) lines.push([r.day,r.client,r.route,r.status,r.count].join(','));
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob(['\ufeff',lines.join('\r\n')],{type:'text/csv;charset=utf-8'}));
  link.download = 'muse-calls-'+Date.now()+'.csv';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}
function diskPercent(d){return Math.ceil(100*d.used/(d.used+d.free || 1));}
function renderResources(){
  const data = metrics.resources;
  if (!data) return;
  const strip = $('healthStrip');
  const system = diskPercent(metrics.system), storage = diskPercent(metrics.data);
  const peak = Math.max(system,storage);
  const stale = Date.now()/1000-metrics.asOf>180;
  strip.hidden = false;
  strip.className = 'ghost '+(peak>=90?'critical':peak>=80 || stale?'warning':'');
  const warning = stale?'采样延迟':peak>=90?'磁盘空间紧张':peak>=80?'磁盘使用率偏高':'服务器监控';
  strip.innerHTML = `<b>${warning}</b><span>CPU ${data.cpu}%</span><span>内存 ${data.ram}%</span><span>系统盘 ${system}%</span><span>数据盘 ${storage}%</span><span>${fmtTime(metrics.asOf).slice(11)} →</span>`;
  const since = metrics.asOf - Number($('resourceRange').value)*3600;
  const history = data.history.filter(row=>row[0]>=since);
  const chart = (label,value,index,limit)=>{
    const values = history.map(r=>r[index]);
    const max = limit || Math.max(1,...values);
    const min = index>=5 ? Math.min(...values) : 0;
    const points = values.map((v,i)=>[i*300/Math.max(1,values.length-1),52-48*(v-min)/Math.max(1,max-min)]);
    const line = points.map(([x,y],i)=> (i && history[i][0]-history[i-1][0]<620?'L':'M')+x.toFixed(1)+' '+y.toFixed(1)).join(' ');
    return `<div class="resource"><span>${label}</span><strong>${value}</strong>${points.length>1 ? `<svg viewBox="0 0 300 56" preserveAspectRatio="none" aria-hidden="true"><path d="${line}" fill="none" stroke="currentColor" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>`:'<small>正在积累趋势样本</small>'}</div>`;
  };
  const hours = Math.floor(data.uptime/3600);
  const interval = history.length ? fmtTime(history[0][0])+' 至 '+fmtTime(metrics.asOf) : '暂无样本';
  $('resourceInfo').innerHTML = `<p class="subtle">北京时间 · ${interval} · 开机 ${Math.floor(hours/24)} 天 ${hours%24} 小时${stale?' · 采样延迟':''}</p>
    <div class="resource-grid">${chart('CPU 使用率',data.cpu+'%',1,100)}${chart('内存使用率',data.ram+'%',2,100)}
    ${chart('网络接收',fmtBytes(data.rx)+'/s',3)}${chart('网络发送',fmtBytes(data.tx)+'/s',4)}
    ${chart('系统盘已用',(metrics.system.used/2**30).toFixed(1)+' GiB',5)}${chart('数据盘已用',(metrics.data.used/2**30).toFixed(1)+' GiB',6)}</div>
    <p class="subtle">每分钟采样 · 每 5 分钟汇总 CPU 和内存均值、网络和磁盘峰值 · 共 ${history.length} 组</p>`;
}
async function loadMetrics(){
  if (!navButton('video-latency')) return;
  try {
    const response = await fetch('/console/console-metrics.json',{cache:'no-store',signal:AbortSignal.timeout(7000)});
    if (!response.ok) throw new Error();
    metrics = await response.json();
    if (activePage() !== 'storage') renderResources();
    for (const page of ['usage','calls','storage']) navButton(page).hidden = false;
    renderMetrics();
  } catch {
    $('healthStrip').textContent = '服务器采样暂时不可用';
    $('resourceInfo').replaceChildren();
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
  if (activePage()==='storage') renderResources();
  const period = Number($('usageRange').value);
  const first = day(metrics.asOf-86400*(period ? period-1 : 1));
  const last = period ? day(metrics.asOf) : first;
  const inRange = d=>d>=first && d<=last;
  const calls = metrics.calls.filter(r=>inRange(r.day));
  const daily = Object.entries(library?.daily || {}).filter(([d])=>inRange(d));
  const taskCount = key=>daily.reduce((sum,[,values])=>sum+(values[key] || 0),0);
  const total = rows => rows.reduce((n,r)=>n+r.count,0);
  const rate = (n,d)=> d ? (100*n/d).toFixed(1)+'%' : '未知';
  const success = taskCount('succeeded');
  const failed = taskCount('failed');
  const videos = [...latency.values()].filter(t=>inRange(day(t.created)) && t.status==='completed' && Number.isFinite(t.seconds));
  const coverage = `北京时间 · ${metrics.calls.at(-1)?.day || '暂无调用'} 至 ${fmtTime(metrics.asOf)} · 最多保留 30 天`;
  $('usageSummary').innerHTML = `<h3>任务 · ${first} 至 ${last} · 按创建日期</h3><p>${taskCount('image')+taskCount('video')} 条任务 · 成功 ${success} · 失败 ${failed} · 终态成功率 ${rate(success,success+failed)}</p>
    <p>图片 ${taskCount('image')} 条 · 视频 ${taskCount('video')} 条</p>
    <p>已测成片 ${secondsText(videos.reduce((n,r)=>n+r.seconds,0))} · ${videos.length} 条视频</p>
    <h3>HTTP 调用</h3><p>共 ${total(calls)} 次 · 其中任务查询 ${total(calls.filter(r=>r.route.endsWith('/{id}')))} 次 · HTTP 2xx 占比 ${rate(total(calls.filter(r=>r.status>=200 && r.status<300)),total(calls))}</p>
    <p class="subtle">${coverage}</p><button onclick="goTab('calls')">查看调用记录</button>`;
  const keyed = $('callScope').value === 'keys';
  const items = keyed ? (metrics.keyed || []) : metrics.calls;
  const select = $('callSource');
  const sources = [...new Set(items.map(r=>r.client || '未知'))].sort();
  if (select.dataset.keys !== JSON.stringify(sources)){
    const saved = select.value;
    select.replaceChildren(new Option('全部来源',''),...sources.map(v=>new Option(v,v)));
    if (sources.includes(saved)) select.value = saved;
    select.dataset.keys = JSON.stringify(sources);
  }
  $('callHint').textContent = keyed ? '同一标识可由多个应用共用。' : '历史客户端按请求声明归类，无法确定具体应用。';
  const range = keyed ? `北京时间 · ${items.at(-1)?.day || '暂无记录'} 至 ${fmtTime(metrics.asOf)} · 最多保留 30 天` : coverage;
  const rows = items.filter(r=>(!select.value || r.client===select.value) && (!$('callDay').value || r.day===$('callDay').value) && r.route.includes($('callRoute').value.trim()) && String(r.status).startsWith($('callStatus').value));
  filteredCalls = rows;
  $('callSummary').textContent = range+' · 筛选结果 '+total(rows)+' 次';
  $('callBody').innerHTML = rows.map(r=>`<tr><td>${esc(r.day)}</td><td>${esc(r.client || '未知')}</td><td>${esc(r.route)}</td><td>${r.status}</td><td>${r.count}</td></tr>`).join('') || '<tr><td colspan="5">暂无符合条件的调用</td></tr>';
  const gib = bytes => (bytes / 2**30).toFixed(1)+' GiB';
  function disk(label, d){
    const available = `<strong>剩余可用 ${gib(d.free)}</strong> · 总容量 ${gib(d.total)}`;
    if (!Number.isFinite(d.used)) return `<h3>${label}</h3><p>${available}</p>`;
    const reserved = Math.max(0,d.total-d.used-d.free);
    const percent = diskPercent(d);
    return `<h3>${label} · 已用 ${percent}%</h3>
      <progress aria-label="${label}使用率" value="${percent}" max="100" style="width:100%;height:12px;accent-color:${percent>=90?'var(--bad)':percent>=80?'var(--warn)':'var(--accent)'}"></progress>
      <p>已用 ${gib(d.used)} · ${available}${reserved ? ' · 文件系统预留 '+gib(reserved) : ''}</p>`;
  }
  const cleanup = metrics.cleanup;
  $('storageInfo').innerHTML = `${disk('系统盘',metrics.system)}${disk('数据盘',metrics.data)}
    <h3>媒体占用</h3><p>${mediaReady ? fmtBytes(library.mediaBytes)+' · '+library.mediaCount+' 个文件' : '未知'}</p>
    <h3>相关目录占用（磁盘分配空间）</h3><div class="size-grid">${Object.entries(metrics.sizes || {}).map(([name,bytes])=>`<div>${esc(name)} <b>${fmtBytes(bytes)}</b></div>`).join('')}</div>
    <h3>自动清理</h3><p>${cleanup?`每 3 天清理一次，保留最近 72 小时的生成文件。上次执行 ${cleanup.last}，下次预计 ${fmtTime(cleanup.next)}。`:'清理时间未知'}</p>
    <p class="subtle">北京时间 · 更新于 ${fmtTime(metrics.asOf)}</p><button onclick="goTab('media')">查看媒体库</button>`;
}
