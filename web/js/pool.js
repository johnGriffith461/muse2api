/* ================= 额度显示 ================= */
function fmtCooldownLeft(sec){
  const s = Math.max(0, Number(sec) || 0);
  if (s < 60) return '<1m';
  const h = Math.floor(s / 3600);
  const m = Math.ceil((s % 3600) / 60);
  return h > 0 ? `${h}h${m}m` : `${m}m`;
}
function videoUsageLine(a){
  if (a.video_sec_used == null) return '';
  const used = Number(a.video_sec_used || 0);
  const budget = Number(a.video_sec_budget || 120);
  const cnt = Number(a.video_clip_count_7d || 0);
  const ratio = budget > 0 ? used / budget : 0;
  // 免费号的视频限额是「滚动 7 天约 N 秒」，按秒算不按条算：
  // 一条 30 秒顶三条 10 秒，所以只看条数会误判。
  const cls = ratio >= 1 ? 'color:var(--bad)'
            : ratio >= 0.75 ? 'color:var(--warn)' : 'color:var(--muted)';
  const nextStr = a.video_next_slot_at ? `\n最早的在 ${fmtTime(a.video_next_slot_at)} 后滚出 7 天窗口` : '';
  const tip = `近7天已用 ${used}/${budget} 秒（${cnt} 条）。\n` +
    '视频额度按秒扣，不按条扣：一条 30 秒等于三条 10 秒。' + nextStr;
  return `<div class="mono" style="font-size:11px;margin-top:2px;${cls}" title="${esc(tip)}">7天视频: ${used}/${budget}秒</div>`;
}
function quotaBadge(a){
  const q = a.quota;
  const vline = videoUsageLine(a);
  if (!q || !q.found){
    return '<span class="badge mute" title="还没查过。点「操作」里的「额度」实时查询">未查</span>' + vline;
  }
  const pct = (q.weekly_used_pct != null) ? q.weekly_used_pct : null;
  const cls = pct == null ? 'info' : pct < 50 ? 'ok' : pct < 80 ? 'warn' : 'bad';
  const plan = (q.plan || '').replace(/\s*plan\s*$/i, '') || '—';
  let title = `计划：${q.plan || '?'}`;
  if (q.weekly_reset) title += `\n周限额重置：${q.weekly_reset}`;
  if (pct != null) title += `\n周用量：已用 ${pct}%`;
  if (q.extra_left) title += `\n额外代币：剩 ${q.extra_left}（已用 ${q.extra_used_pct ?? '?'}%）`;
  if (q.checked_at) title += `\n查询时间：${fmtTime(q.checked_at)}`;
  if (q.checked_at && Date.now()/1000 - q.checked_at > 3600) title += '\n额度数据已超过 1 小时，需重新查询';
  const main = pct != null ? `${plan} · 已用 ${pct}%` : plan;
  const age = q.checked_at ? `<div class="mono" style="font-size:10px;color:var(--muted);margin-top:2px">查询 ${ago(q.checked_at)}</div>` : '';
  const sub = (q.extra_left ? `<div class="mono" style="font-size:11px;color:var(--muted);margin-top:2px">+${esc(q.extra_left)}</div>` : '') + age;
  return `<span class="badge ${cls}" title="${esc(title)}">${esc(main)}</span>${sub}${vline}`;
}

async function queryQuota(aid, btn){
  if (btn){ btn.disabled = true; btn.textContent = '查询中…'; }
  try{
    const q = await api(`/admin/accounts/${aid}/quota`, {method:'POST'});
    if (q.found){
      const extra = q.extra_left ? `，额外剩 ${q.extra_left}` : '';
      toast(`额度：${q.plan || '?'}，周用量已用 ${q.weekly_used_pct ?? '?'}%${extra}`, 'ok');
    }else{
      toast('设置面板里没有读到额度数据（可能是页面结构变了）', 'warn');
    }
    loadPool();
  }catch(e){
    toast('额度查询失败：' + e.message, 'bad');
    if (btn){ btn.disabled = false; btn.textContent = '额度'; }
  }
}

/* ================= 有效期显示 ================= */
function expiryBadge(a){
  const nowSec = Math.floor(Date.now() / 1000);
  // 账号真实可用期 = 登录会话(hatch_sess)，约 30 天，靠 One-Tap 自动续。
  // hatch_vml 只有约 2 天，但它只是工作区租约，程序会自动重新唤醒；
  // 拿它当"保质期"显示会让人误以为号只能用两天。
  const life = a && (a.sess_expires_at || a.expires_at);
  if (!life) return '<span class="badge mute" title="未记录有效期">未知</span>';
  let tip = `账号可用至：${fmtTime(life)}（登录会话 hatch_sess）`;
  if (a.vml_expires_at) tip += `\n工作区租约 (hatch_vml)：${fmtTime(a.vml_expires_at)}（到期自动续，不影响账号）`;
  if (a.device_expires_at) tip += `\n设备信任：${fmtTime(a.device_expires_at)}`;
  if (a.onetap_expires_at) tip += `\n免密续签 (One-Tap)：${fmtTime(a.onetap_expires_at)}（到期前自动续）`;
  else if (a.one_tap_ready) tip += `\n免密续签 (One-Tap)：已就绪`;
  const left = life - nowSec;
  if (left <= 0) return `<span class="badge bad" title="${esc(tip)}">已过期</span>`;
  const days = left / 86400;
  const txt = days >= 1
    ? `剩 ${days >= 10 ? Math.round(days) : days.toFixed(1)} 天`
    : `剩 ${Math.max(1, Math.floor(left / 3600))} 小时`;
  const cls = days < 1 ? 'bad' : days < 3 ? 'warn' : 'ok';
  let sub = '';
  if (a.vml_expires_at){
    const vHours = Math.max(0, Math.round((a.vml_expires_at - nowSec) / 3600));
    const ot = a.one_tap_ready ? ' · 免密✓' : '';
    sub = `<div class="mono" style="font-size:10px;color:var(--muted);margin-top:2px">租约 ${vHours}h${ot}</div>`;
  }
  return `<span class="badge ${cls}" title="${esc(tip)}">${txt}</span>${sub}`;
}

/* ================= 账号池 ================= */
let accounts = [];

function proxyStatus(account){
  if (!account.proxy) return '';
  const status = account.proxy_status;
  const label = !status?.checked_at ? '代理未测试'
    : status.proxy_reachable === true ? '代理已连通'
    : status.proxy_reachable === false ? '代理未通过' : '代理未确认';
  const title = status?.checked_at ? fmtTime(status.checked_at) : '';
  return '<div class="proxy-summary" title="' + esc(title) + '">' + esc(t(label)) + '</div>';
}

const healthLabels = {
  healthy:'正常', login:'需要重新登录', rate_limited:'请求受限', verification:'需要人工验证',
  restricted:'账号受限', network:'网络异常', workspace:'工作区暂不可用', unknown:'状态未知'
};

function healthDetails(h){
  if (!h) return '';
  const stamp = seconds => seconds ? esc(fmtTime(seconds)) : '未知';
  const times = ['最近成功 ' + stamp(h.last_success)];
  if (h.last_failure) {
    times.push('首次异常 ' + stamp(h.first_failure), '最近异常 ' + stamp(h.last_failure),
      '连续异常 ' + (h.failures == null ? '未知' : h.failures + ' 次'));
    if (h.first_kind) times.push('首次原因 ' + (healthLabels[h.first_kind] || '未知'));
  }
  return '<details><summary>检查记录</summary>' + times.join('<br>') + '</details>';
}

function renderHealth(guard){
  const cooling = !!guard?.batch_until;
  const paused = cooling || accounts.some(account => account.enabled && account.health?.paused);
  const badge = $('keepaliveBadge');
  badge.textContent = cooling ? '批量检查冷却中' : paused ? '异常账号已暂停' : '自动检查 · 每 15 分钟';
  badge.className = 'badge ' + (paused ? 'warn' : 'ok');
  $('btnKeepaliveAll').disabled = cooling;
  const counts = Object.entries(guard?.counts || {}).filter(([kind]) => kind !== 'healthy')
    .map(([kind,n]) => (healthLabels[kind] || '状态未知') + ' ' + n);
  const cause = guard?.reason === 'rate_limited' ? '检测到请求受限（429）'
    : '多个账号集中出现“' + (healthLabels[guard?.reason] || '状态未知') + '”';
  const alert = $('accountHealth');
  alert.style.display = counts.length || paused ? '' : 'none';
  const notice = cooling ? cause + '，批量检查暂停至 ' + fmtTime(guard.batch_until)
    : paused ? '异常账号已暂停自动检查和任务分配，请先在官网核实' : '';
  alert.textContent = [counts.join(' · '), notice]
    .filter(Boolean).join('。');
}

async function loadPool(){
  try{
    const d = await api('/admin/accounts');
    accounts = d.accounts || [];
    const st = d.stats || {};
    $('sTotal').textContent = st.total ?? accounts.length;
    const guard = st.health_guard;
    renderHealth(guard);
    const healthy = guard ? guard.counts.healthy || 0 : st.healthy ?? 0;
    $('sOk').textContent = healthy;
    $('sBad').textContent = guard ? st.enabled - healthy : st.error ?? 0;
    $('sDis').textContent   = st.disabled ?? 0;
    $('poolCount').textContent = accounts.length;
    $('pAcc').className = 'pill ' + (accounts.length ? 'on' : 'off');
    $('pAcc').innerHTML = `<span class="led"></span>账号 <b>${accounts.length}</b>`;

    // 快过期 / 已过期提醒。hatch_vml 只有约 2 天寿命，且不会因为使用而延长，
    // 所以这里是刚需提醒，不是锦上添花。
    const now = Math.floor(Date.now() / 1000);
    // 用登录会话(sess)判断，不用 hatch_vml：租约 2 天到期是正常的，
    // 拿它告警会天天误报。只有登录会话真的要没了才需要重新登录。
    const lifeOf = (a) => a.sess_expires_at || a.expires_at;
    const soon = accounts.filter(a => a.enabled && lifeOf(a) &&
                                      lifeOf(a) - now < 3 * 86400);
    const bar = $('expWarn');
    if (soon.length){
      const dead = soon.filter(a => lifeOf(a) <= now).length;
      const names = soon.slice(0, 4).map(a => esc(a.label)).join('、') +
                    (soon.length > 4 ? ` 等 ${soon.length} 个` : '');
      $('expWarnText').innerHTML = dead
        ? `⚠️ <b>${dead} 个账号已过期</b>，${soon.length - dead ? `另有 ${soon.length - dead} 个即将过期（${names}）` : names}。` +
          `过期的账号无法生成，请重新登录一次（约 30 秒）。`
        : `⏳ <b>${names}</b> 的登录会话将在 3 天内到期。请在官网核对，` +
          `若到期后仍未续上，需要重新登录一次。`;
      bar.style.display = '';
    }else{
      bar.style.display = 'none';
    }

    if (!accounts.length){
      $('poolBody').innerHTML = '<tr><td colspan="10" class="empty">还没有账号。去「获取 Cookie」页签按三步导入一个</td></tr>';
      return;
    }
    $('poolBody').innerHTML = accounts.map(a => {
      const health = a.health;
      const state = health?.state || (a.ok === true ? 'healthy' : 'unknown');
      const color = state==='healthy' ? 'ok' : state==='restricted' ? 'bad' : 'warn';
      const badge = !a.enabled ? '<span class="badge mute">已禁用</span>'
        : '<span class="badge '+color+'">'+(healthLabels[state] || '状态未知')+'</span>';
      const stopped = !!health?.paused || !!guard?.batch_until || !a.enabled;
      // 两套独立的墙：周 tokens 用尽会冻结全部能力，视频秒数只挡视频。
      // 分开显示，否则用户看到一个"冷却"根本不知道还能不能出图。
      const qcool = (a.enabled && a.quota_cooldown_left > 0)
                  ? ` <span class="badge bad" title="周 tokens 额度用尽，全部任务暂停至 ${fmtTime(a.quota_cooldown_until)}\n到点自动恢复，也可手动解除\n原因：${esc(a.quota_cooldown_reason || '')}">⏳ 周额度满 ${fmtCooldownLeft(a.quota_cooldown_left)}</span>`
                  : '';
      const cool = (a.enabled && a.video_cooldown_left > 0)
                  ? ` <span class="badge warn" title="视频自动冷却至 ${fmtTime(a.video_cooldown_until)}（期间自动跳过该号发视频，图片/对话不受影响）\n原因：${esc(a.video_cooldown_reason || '')}">⏳ 视频冷却 ${fmtCooldownLeft(a.video_cooldown_left)}</span>`
                  : '';
      const miss = a.essential_ok ? '' : ' <span class="badge bad" title="缺少核心 cookie，无法生成">缺核心</span>';
      return `<tr>
        <td><b>${esc(a.label)}</b><div class="mono ellip proxy-summary" title="${esc(a.proxy?.server || '默认网络')}">${esc(a.proxy?.server || '默认网络')}</div>${proxyStatus(a)}</td>
        <td class="mono">${esc(a.id)}</td>
        <td>${badge}${qcool}${cool}${miss}${healthDetails(health)}</td>
        <td>${expiryBadge(a)}</td>
        <td>${quotaBadge(a)}</td>
        <td><label class="switch" title="${a.enabled ? '点击禁用' : '点击启用'}"><input type="checkbox" ${a.enabled ? 'checked' : ''} onchange="toggleAcc('${a.id}', this.checked)"><span class="slider"></span></label></td>
        <td class="mono">${a.cookie_count}</td>
        <td class="mono" title="${a.last_used ? fmtTime(a.last_used) : ''}">${ago(a.last_used)}</td>
        <td class="mono ellip" title="${esc(a.note||'')}"><div class="note-ellip" title="${esc(a.note||'')}">${esc(a.note || '—')}</div></td>
        <td><div class="acts">
          <button class="ghost mini act-btn" onclick="testAcc('${a.id}')"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="6 4 20 12 6 20 6 4"/></svg><span>测试</span></button>
          <button class="ghost mini act-btn" ${stopped ? 'disabled' : ''} onclick="keepaliveOne('${a.id}')" title="${stopped ? '检查已暂停' : '保活'}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg><span>保活</span></button>
          <button class="ghost mini act-btn" onclick="queryQuota('${a.id}', this)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg><span>额度</span></button>
          <div class="more-wrap">
            <button class="ghost mini more-trigger" type="button" aria-label="更多操作" aria-expanded="false" onclick="toggleRowMenu(event, this)">···</button>
            <div class="more-menu" role="menu">
              <button type="button" role="menuitem" onclick="closeRowMenus();openProxy('${a.id}')">代理</button>
              <button type="button" role="menuitem" onclick="closeRowMenus();renameAcc('${a.id}','${esc(a.label)}')">改名</button>
              <button type="button" role="menuitem" onclick="closeRowMenus();updateCookies('${a.id}')">更新Cookie</button>${(a.video_cooldown_left > 0 || a.quota_cooldown_left > 0) ? `
              <button type="button" role="menuitem" onclick="closeRowMenus();clearCooldown('${a.id}')">解除全部冷却</button>` : ''}
              <div class="menu-sep"></div>
              <button type="button" role="menuitem" class="danger-item" onclick="closeRowMenus();delAcc('${a.id}','${esc(a.label)}')">删除</button>
            </div>
          </div>
        </div></td>
      </tr>`;
    }).join('');
  }catch(e){
    $('poolBody').innerHTML = authOK === false
      ? '<tr><td colspan="10" class="empty">🔑 请先在右上角填入 API Key 并点「保存」</td></tr>'
      : `<tr><td colspan="10" class="empty">加载失败：${esc(e.message)}</td></tr>`;
  }
}

async function clearCooldown(aid){
  try{
    await api(`/admin/accounts/${aid}/clear-cooldown`, {method:'POST'});
    toast('已解除该账号的全部冷却', 'ok');
    loadPool();
  }catch(e){
    toast('解除冷却失败：' + e.message, 'bad');
  }
}
function closeRowMenus(){
  document.querySelectorAll('.more-menu.open').forEach(m => m.classList.remove('open'));
  document.querySelectorAll('.more-trigger[aria-expanded="true"]').forEach(b => b.setAttribute('aria-expanded', 'false'));
}
function toggleRowMenu(ev, btn){
  ev.stopPropagation();
  const menu = btn.nextElementSibling;
  const wasOpen = menu.classList.contains('open');
  closeRowMenus();
  if (wasOpen) return;
  menu.classList.add('open');
  btn.setAttribute('aria-expanded', 'true');
  const r = btn.getBoundingClientRect();
  const mw = menu.offsetWidth || 142;
  const mh = menu.offsetHeight || 160;
  let left = r.right - mw;
  if (left < 8) left = 8;
  let top = r.bottom + 6;
  if (top + mh > window.innerHeight - 8) top = Math.max(8, r.top - mh - 6);
  menu.style.left = left + 'px';
  menu.style.top = top + 'px';
}
document.addEventListener('click', closeRowMenus);
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeRowMenus(); });
window.addEventListener('scroll', closeRowMenus, true);

async function addAccount(fromManual){
  const labelEl = $(fromManual ? 'mLabel' : 'newLabel');
  const ckEl    = $(fromManual ? 'mCookie' : 'newCookie');
  const label = labelEl.value.trim();
  const raw = ckEl.value.trim();
  if (!raw) return toast('请先粘贴 Cookie', 'warn');
  const lines = raw.split('\n').map(s => s.trim()).filter(Boolean);
  const body = (lines.length > 1) ? {batch: raw} : {label: label, cookie_header: raw};
  try{
    const r = await api('/admin/accounts', {method:'POST', body: JSON.stringify(body)});
    if (r.warning) toast(r.warning, 'warn');
    else toast(`成功导入 ${r.count} 个账号`, 'ok');
    ckEl.value = ''; labelEl.value = '';
    loadPool();
  }catch(e){
    // 请求失败后立即重新读取后端，避免页面继续显示旧的账号数量。
    await loadPool();
    toast('导入失败：' + e.message, 'bad');
  }
}

async function testAcc(id){
  toast('正在真实打开 muse.ai 校验会话…');
  try{
    const r = await api(`/admin/accounts/${id}/test`, {method:'POST'});
    const quotaStatus = r.quota_error ? `；额度读取失败：${r.quota_error}` : r.quota ? `；额度已刷新：${r.quota.weekly_used_pct ?? '?'}%` : '';
    toast((r.ok ? '✓ ' : '✗ ') + r.message + quotaStatus, r.ok && !r.quota_error ? 'ok' : 'warn');
    loadPool();
  }catch(e){ toast('测试失败：' + e.message, 'bad'); }
}

let proxyAccountId = null;
let proxyBusy = false;
function updateProxyMode(){
  const enabled = $('proxyMode').value === 'proxy';
  $('proxyFields').hidden = !enabled;
  for (const id of ['proxyServer', 'proxyUsername', 'proxyPassword']) $(id).disabled = !enabled || proxyBusy;
  $('proxyServer').required = enabled;
  $('proxyMode').disabled = proxyBusy;
  $('proxySave').disabled = proxyBusy;
  const saved = accounts.find(a => a.id === proxyAccountId)?.proxy;
  $('proxyRemove').disabled = proxyBusy || !saved;
  $('proxyTest').disabled = proxyBusy || !enabled || !$('proxyServer').value.trim();
}
function proxyHasChanges(){
  const saved = accounts.find(a => a.id === proxyAccountId)?.proxy;
  if ($('proxyMode').value !== (saved ? 'proxy' : 'default')) return true;
  return !!saved && ($('proxyServer').value.trim() !== saved.server
    || $('proxyUsername').value !== (saved.username || '') || !!$('proxyPassword').value);
}
function openProxy(id){
  const account = accounts.find(a => a.id === id);
  if (!account) return;
  proxyAccountId = id;
  proxyBusy = false;
  $('proxyForm').reset();
  $('proxyMode').value = account.proxy ? 'proxy' : 'default';
  $('proxyServer').value = account.proxy?.server || '';
  $('proxyUsername').value = account.proxy?.username || '';
  $('proxyError').textContent = '';
  $('proxyResult').textContent = '';
  updateProxyMode();
  $('proxyDialog').showModal();
  $(account.proxy ? 'proxyServer' : 'proxyMode').focus();
}
$('proxyDialog').addEventListener('close', () => {
  $('proxyForm').reset();
  proxyAccountId = null;
  proxyBusy = false;
});
$('proxyMode').addEventListener('change', updateProxyMode);
$('proxyForm').addEventListener('input', () => {
  $('proxyResult').textContent = '';
  $('proxyError').textContent = '';
  updateProxyMode();
});
async function saveProxy(remove){
  const id = proxyAccountId;
  if (!id || proxyBusy) return;
  let proxy = null;
  if (!remove && $('proxyMode').value === 'proxy'){
    proxy = {server: $('proxyServer').value.trim(), username: $('proxyUsername').value};
    if ($('proxyPassword').value) proxy.password = $('proxyPassword').value;
  }
  proxyBusy = true;
  updateProxyMode();
  $('proxyError').textContent = '';
  $('proxyResult').textContent = '';
  try{
    await api('/admin/accounts/' + encodeURIComponent(id), {method:'PATCH', body:JSON.stringify({proxy})});
    if (proxyAccountId === id) $('proxyDialog').close();
    toast(proxy ? '代理已保存，下次请求生效' : '代理已移除，恢复默认网络', 'ok');
    await loadPool();
  }catch(e){
    if (proxyAccountId === id) $('proxyError').textContent = e.message;
  }finally{
    if (proxyAccountId === id) { proxyBusy = false; updateProxyMode(); }
  }
}
async function testProxy(){
  const id = proxyAccountId;
  if (!id || proxyBusy) return;
  $('proxyError').textContent = '';
  if (!$('proxyServer').value.trim()) {
    $('proxyError').textContent = '请输入代理链接';
    return;
  }
  const proxy = {server: $('proxyServer').value.trim(), username: $('proxyUsername').value};
  if ($('proxyPassword').value) proxy.password = $('proxyPassword').value;
  proxyBusy = true;
  updateProxyMode();
  $('proxyResult').textContent = '正在通过当前输入的代理检测出口与 Muse 会话…';
  try{
    const r = await api('/admin/accounts/' + encodeURIComponent(id) + '/proxy/test', {method:'POST', body:JSON.stringify({proxy})});
    const label = value => value === true ? '已确认' : value === false ? '未通过' : '未确认';
    const lines = ['代理连通：' + label(r.proxy_reachable)];
    if (r.exit_ip) lines.push('出口 IP：' + r.exit_ip);
    if ('session_ok' in r) lines.push('Muse 会话：' + label(r.session_ok));
    if (r.workspace_status) lines.push('工作区状态：' + r.workspace_status);
    if (r.message) lines.push(r.message);
    if (proxyAccountId === id) {
      $('proxyResult').textContent = lines.join('\n');
      $('proxyResult').style.color = r.ok ? 'var(--ok)' : 'var(--warn)';
    }
    await loadPool();
  }catch(e){
    if (proxyAccountId === id) {
      $('proxyResult').textContent = '';
      $('proxyError').textContent = e.message;
    }
  }finally{
    if (proxyAccountId === id) { proxyBusy = false; updateProxyMode(); }
  }
}
$('proxyForm').addEventListener('submit', event => { event.preventDefault(); saveProxy(false); });
$('proxyRemove').addEventListener('click', () => saveProxy(true));
$('proxyTest').addEventListener('click', testProxy);

async function keepaliveOne(id){
  toast('正在为该账号执行会话静默续期…');
  try{
    const r = await api(`/admin/accounts/${id}/keepalive`, {method:'POST'});
    toast(r.ok ? `✓ 账号保活成功，新到期时间已更新` : `✗ 保活失败: ${r.error||'未知错误'}`, r.ok ? 'ok' : 'bad');
    loadPool();
  }catch(e){ toast('保活失败：' + e.message, 'bad'); }
}

async function keepaliveAll(){
  const btn = $('btnKeepaliveAll');
  if (btn) { btn.disabled = true; btn.innerText = '保活执行中…'; }
  toast('正在唤醒无头浏览器，为账号池执行静默续期与保活…', 'warn');
  try{
    const r = await api('/admin/accounts/keepalive?force=true', {method:'POST'});
    if (r.status === 'busy') {
      toast('保活任务正在后台运行中，请稍候查看', 'warn');
    } else if (r.health_guard?.batch_until) {
      toast('批量检查暂停至 ' + fmtTime(r.health_guard.batch_until), 'warn');
    } else if (r.health_guard?.paused) {
      toast(`异常账号已暂停；健康号已检查 ${r.success_count || 0} 个，跳过 ${r.skipped_count || 0} 个`, 'warn');
    } else {
      toast(`检查成功 ${r.success_count || 0} 个，跳过 ${r.skipped_count || 0} 个`, 'ok');
    }
  }catch(e){ toast('保活执行失败：' + e.message, 'bad'); }
  finally{
    if (btn) { btn.disabled = false; btn.innerText = '批量检查'; }
    await loadPool();
  }
}

async function toggleAcc(id, enabled){
  try{
    await api(`/admin/accounts/${id}`, {method:'PATCH', body: JSON.stringify({enabled})});
    toast(enabled ? '已启用' : '已禁用', 'ok'); loadPool();
  }catch(e){ toast('操作失败：' + e.message, 'bad'); }
}

async function renameAcc(id, old){
  const label = prompt('新的账号标签：', old);
  if (label === null || !label.trim()) return;
  try{
    await api(`/admin/accounts/${id}`, {method:'PATCH', body: JSON.stringify({label: label.trim()})});
    toast('标签已更新', 'ok'); loadPool();
  }catch(e){ toast('改名失败：' + e.message, 'bad'); }
}

async function updateCookies(id){
  const v = prompt('粘贴该账号最新的 Cookie 字符串：');
  if (!v || !v.trim()) return;
  try{
    const r = await api(`/admin/accounts/${id}/cookies`, {method:'POST', body: JSON.stringify({cookie_header: v.trim()})});
    toast(`Cookie 已更新（${r.cookie_count} 条）`, 'ok'); loadPool();
  }catch(e){ toast('更新失败：' + e.message, 'bad'); }
}

async function delAcc(id, label){
  if (!confirm(`确定删除账号「${label}」？此操作不可撤销。`)) return;
  try{
    await api(`/admin/accounts/${id}`, {method:'DELETE'});
    toast('已删除', 'ok'); loadPool();
  }catch(e){ toast('删除失败：' + e.message, 'bad'); }
}

