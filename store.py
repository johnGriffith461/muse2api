"""账号池与任务存储（JSON 落盘，原子写）。"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import tempfile
import threading
import time
import uuid

from proxy import public_proxy

_LOCK = threading.RLock()

# 登录会话存在性检查；可用性仍须经上游认证（与 engine 一致）
# hatch_vml 是可选工作区令牌，缺失不能据此拒绝会话导入
ESSENTIAL_COOKIES = ("hatch_sess",)
ONE_TAP_COOKIE = "__Host-hatch_one_tap"
DEVICE_COOKIE = "hatch_native_auth_device"

# 登录态瞬时握手 cookie（仅在 /api/auth/native/* 10 分钟窗口内使用，落盘保存会残留负有效期垃圾）
EPHEMERAL_AUTH_COOKIES = frozenset({
    "hatch_native_auth_csrf",
    "hatch_native_auth_state",
    "hatch_native_auth_temp",
    "hatch_native_auth_save_login",
    "hatch_native_auth_provider_sso",
    "hatch_native_auth_provider_disclosure",
    "hatch_native_auth_provider_completion",
    "oauth_csrf_token",
    "hatch_post_login_oauth_url",
})

# One-Tap 静默免密续签提前量：
#   - hatch_sess 寿命 30 天（/api/session 仅续签 48h hatch_vml，不延长 hatch_sess），剩 <15 天提前续签
#   - hatch_native_auth_device 寿命 30 天，剩 <15 天提前续签
#   - __Host-hatch_one_tap 寿命 90 天，剩 <30 天提前续签
# 续签阈值：原值 15 天，意味着导入后的前 15 天完全不尝试续签，
# 中途被上游踢掉只能等下次调用失败才发现。
# 实测 One-Tap 续签会把 hatch_sess 重新签成完整 30 天、one_tap 重新签成 90 天
# （29.98d -> 30.00d / 89.98d -> 90.00d），所以"越早续越赚"，没有副作用。
# 拉到 25 天：导入后第 5 天就会跑第一次续签，把自愈窗口提前 10 天。
SESS_RENEW_THRESHOLD = 25 * 86400
DEVICE_RENEW_THRESHOLD = 25 * 86400
ONETAP_RENEW_THRESHOLD = 80 * 86400


def _is_pos(v) -> bool:
    try:
        return int(v) > 0
    except (TypeError, ValueError):
        return False


def clean_auth_cookies(cookies: dict | None,
                       cookies_exp: dict | None = None) -> tuple[dict, dict]:
    """清理瞬时认证握手 cookie 与无效过期时间戳，保留有效业务及免密续签凭据。"""
    ck = {k: v for k, v in (cookies or {}).items()
          if v and k not in EPHEMERAL_AUTH_COOKIES}
    ce = {k: int(v) for k, v in (cookies_exp or {}).items()
          if _is_pos(v) and k not in EPHEMERAL_AUTH_COOKIES}
    return ck, ce


def needs_one_tap_renewal(cookies: dict | None,
                          cookies_exp: dict | None = None,
                          now: float | None = None) -> bool:
    """判断账号是否具备 __Host-hatch_one_tap 且已进入静默免密续签窗口。"""
    ck = cookies or {}
    if not ck.get(ONE_TAP_COOKIE):
        return False
    ce = cookies_exp or {}
    now_ts = int(time.time() if now is None else now)
    ot_exp = ce.get(ONE_TAP_COOKIE)
    if _is_pos(ot_exp) and int(ot_exp) <= now_ts:
        return False
    if not ck.get("hatch_sess"):
        return True
    sess_exp = ce.get("hatch_sess")
    if _is_pos(sess_exp) and (int(sess_exp) - now_ts) < SESS_RENEW_THRESHOLD:
        return True
    dev_exp = ce.get(DEVICE_COOKIE)
    if ck.get(DEVICE_COOKIE) and _is_pos(dev_exp) and (int(dev_exp) - now_ts) < DEVICE_RENEW_THRESHOLD:
        return True
    if _is_pos(ot_exp) and (int(ot_exp) - now_ts) < ONETAP_RENEW_THRESHOLD:
        return True
    return False


# hatch_vml 固定约 2 天（由 /api/session 续签），hatch_sess 固定 30 天（由 One-Tap 免密续签）。
# 账号实际可用截止时间取决于两者中较早到期的一条，避免 hatch_sess 临期时仍虚报「剩 48 小时」。
VML_TTL = 2 * 86400


def min_expiry(cookies_exp: dict | None) -> int | None:
    """核心 cookie 里最早过期的那个（通用兜底，不区分哪条决定寿命）。"""
    if not cookies_exp:
        return None
    vals = []
    for name in ESSENTIAL_COOKIES:
        v = cookies_exp.get(name)
        try:
            v = int(v)
        except (TypeError, ValueError):
            continue
        if v > 0:
            vals.append(v)
    if not vals:
        for v in cookies_exp.values():
            try:
                v = int(v)
            except (TypeError, ValueError):
                continue
            if v > 0:
                vals.append(v)
    return min(vals) if vals else None


def account_expiry(cookies_exp: dict | None,
                   base_ts: int | None = None) -> int | None:
    """账号实际失效时间。

    优先级：
      1) hatch_vml 的真实 expires（最准）；
      2) 拿不到就用 base_ts(导入/同步时刻) + VML_TTL 估算 —— 因为寿命就是 2 天；
      3) 都没有再退回核心 cookie 最早过期。
    """
    ce = cookies_exp or {}
    vml = ce.get("hatch_vml")
    sess = ce.get("hatch_sess")
    if _is_pos(vml):
        exp = int(vml)
    elif base_ts:
        exp = int(base_ts) + VML_TTL
    else:
        exp = min_expiry(ce)
    if _is_pos(sess):
        sess_ts = int(sess)
        exp = min(exp, sess_ts) if exp is not None else sess_ts
    return exp


def _read(path: str, default):
    if not os.path.isfile(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def _write(path: str, obj):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _failure_kind(note):
    """Only explicit account restrictions qualify as restricted."""
    for kind, pattern in (
        ("rate_limited", r"\b429\b|too many requests|rate.?limit|请求过于频繁|限流"),
        ("verification", r"captcha|checkpoint|identity verification|人脸|身份验证|验证身份|真人验证|人机验证"),
        ("restricted", r"account (?:is |has been )?(?:suspended|disabled|banned)|账号已被封禁|账号已停用|账号已受限"),
        ("workspace", r"未分配工作区|工作区暂未分配|工作区暂不可用|status=unavailable|vm_resolution_issue"),
        ("login", r"\b401\b|登录已失效|登录过期|会话已失效|请重新登录|要求重新登录|认证失败"),
        ("network", r"timeout|timed out|connection|network|代理异常|网络|连接失败|超时"),
    ):
        if re.search(pattern, note or "", re.I):
            return kind
    return "unknown"


def account_health(account):
    """Read old records conservatively. A check timestamp is not a failure count."""
    if account.get("health"):
        return dict(account["health"])
    ok = account.get("ok")
    checked = account.get("checked_at")
    note = account.get("note") or ""
    state = "healthy" if ok is True else "unknown"
    if ok is False or note.startswith(("保活未确认", "测试未确认", "导入验活未", "代理异常")):
        state = _failure_kind(note)
    last_success = account.get("last_keepalive") or account.get("synced_at")
    if ok is True and not note and checked:
        last_success = checked
    failed = ok is False or state not in ("healthy", "unknown") or note.startswith(
        ("保活未确认", "测试未确认", "导入验活未", "代理异常"))
    return dict(state=state, last_success=last_success, first_failure=None,
                last_failure=checked if failed else None, failures=None if failed else 0,
                paused=failed)


def _record_health(account, ok, note, now):
    health = account_health(account)
    if ok is True:
        health.update(state="healthy", last_success=now, failures=0, paused=False)
        health.pop("rate_limited_at", None)
    else:
        kind = _failure_kind(note)
        if not health["paused"]:
            health.update(first_failure=now, first_kind=kind)
        health.update(state=kind, last_failure=now, paused=True,
                      failures=(health["failures"] or 0) + 1)
        if kind == "rate_limited":
            health["rate_limited_at"] = now
    account["health"] = health


def account_paused(account):
    return account.get("ok") is False or bool(account_health(account).get("paused"))


def health_guard(accounts):
    """Keep an unresolved cluster paused across restarts, even after its time window."""
    incidents = {}
    limited = 0
    counts = {}
    batch_until = 0
    now = int(time.time())
    for a in accounts:
        if not a.get("enabled", True):
            continue
        h = account_health(a)
        kind = h["state"]
        counts[kind] = counts.get(kind, 0) + 1
        if not h["paused"]:
            continue
        if kind == "rate_limited" or h.get("rate_limited_at"):
            limited += 1
            limited_at = h.get("rate_limited_at") or h.get("last_failure") or 0
            batch_until = max(batch_until, limited_at + 900)
        stamp = h.get("first_failure") or h.get("last_failure")
        if stamp:
            incidents.setdefault(h.get("first_kind", kind), []).append(stamp)
    reason = "rate_limited" if limited else None
    affected = limited
    for kind, times in incidents.items():
        times.sort()
        left = 0
        for right, stamp in enumerate(times):
            while stamp - times[left] > 900:
                left += 1
            if right - left >= 2:
                if not limited and stamp + 900 > batch_until:
                    reason, affected = kind, right - left + 1
                batch_until = max(batch_until, stamp + 900)
    return dict(paused=bool(reason), reason=reason, affected=affected, counts=counts,
                batch_until=batch_until if batch_until > now else 0)


class Store:
    def __init__(self, cfg):
        self.cfg = cfg
        self._last_task_disk_write = 0.0
        self.accounts: list[dict] = _read(cfg.accounts_file, [])
        for a in self.accounts:
            ck, ce = clean_auth_cookies(a.get("cookies"), a.get("cookies_exp"))
            a["cookies"] = ck
            a["cookies_exp"] = ce
            if _is_pos(ce.get("hatch_vml")) or _is_pos(ce.get("hatch_sess")):
                a["expires_at"] = account_expiry(
                    ce, a.get("expiry_anchor") or a.get("created_at"))
        self.tasks: dict[str, dict] = _read(cfg.tasks_file, {})
        self.seed_video_history_from_tasks()

    # ---------- 账号 ----------
    def add_account(self, cookies: dict, label: str = "",
                    cookies_exp: dict | None = None) -> dict:
        with _LOCK:
            aid = uuid.uuid4().hex[:12]
            ck, exp = clean_auth_cookies(cookies, cookies_exp)
            now = int(time.time())
            # 同一个 muse 号重复导入会变成两个账号抢同一份会话：
            # 轮转会把它当两个号派活，实际只有一个号在扣额度，
            # 而且两边续签会互相顶掉对方的 hatch_sess。
            # 用 hatch_sess 做身份指纹，命中就原地更新而不是新增。
            fp = ck.get("hatch_sess") or ""
            if fp:
                for a in self.accounts:
                    if (a.get("cookies") or {}).get("hatch_sess") == fp:
                        a["cookies"] = ck
                        a["cookies_exp"] = exp
                        a["expires_at"] = account_expiry(exp, a.get("expiry_anchor") or a.get("created_at"))
                        if label:
                            a["label"] = label
                        a["enabled"] = True
                        _write(self.cfg.accounts_file, self.accounts)
                        return a
            acc = {"id": aid, "label": label or aid, "cookies": ck,
                   "cookies_exp": exp, "expires_at": account_expiry(exp, now),
                   "expiry_anchor": None,
                   "enabled": True, "created_at": now,
                   "last_used": None, "last_keepalive": None, "use_count": 0,
                   "ok": None, "note": "", "synced_at": None}
            # 标签只截了邮箱前 12 位，不同号很容易撞名（elizabethmil... 一类）。
            # 面板上两个同名号根本分不出哪个是哪个，所以自动加序号后缀。
            base = acc["label"]
            if any(a.get("label") == base for a in self.accounts):
                n = 2
                while any(a.get("label") == f"{base}-{n}" for a in self.accounts):
                    n += 1
                acc["label"] = f"{base}-{n}"
            self.accounts.append(acc)
            _write(self.cfg.accounts_file, self.accounts)
            return acc

    @staticmethod
    def public_account(account: dict) -> dict:
        item = {k: v for k, v in account.items() if k not in ("cookies", "proxy")}
        item["health"] = account_health(account)
        item["proxy"] = public_proxy(account.get("proxy"))
        item["cookie_count"] = len(account.get("cookies", {}))
        return item

    def list_accounts(self) -> list[dict]:
        with _LOCK:
            now = int(time.time())
            out = []
            for a in self.accounts:
                item = self.public_account(a)
                ck = a.get("cookies") or {}
                ce = a.get("cookies_exp") or {}
                if _is_pos(ce.get("hatch_vml")) or _is_pos(ce.get("hatch_sess")):
                    item["expires_at"] = account_expiry(
                        ce, a.get("expiry_anchor") or a.get("created_at"))
                item["vml_expires_at"] = int(ce["hatch_vml"]) if _is_pos(ce.get("hatch_vml")) else None
                item["sess_expires_at"] = int(ce["hatch_sess"]) if _is_pos(ce.get("hatch_sess")) else None
                item["onetap_expires_at"] = int(ce[ONE_TAP_COOKIE]) if _is_pos(ce.get(ONE_TAP_COOKIE)) else None
                item["device_expires_at"] = int(ce[DEVICE_COOKIE]) if _is_pos(ce.get(DEVICE_COOKIE)) else None
                item["one_tap_ready"] = bool(ck.get(ONE_TAP_COOKIE)) and (
                    not _is_pos(ce.get(ONE_TAP_COOKIE)) or int(ce[ONE_TAP_COOKIE]) > now
                )
                item["one_tap_due"] = needs_one_tap_renewal(ck, ce, now)
                item["cookie_count"] = len(ck)
                item["essential_ok"] = all(ck.get(n) for n in ESSENTIAL_COOKIES)
                # 有效期是 hatch_vml 的实测 expires，还是按「2 天寿命」推算的
                item["expires_estimated"] = not _is_pos(ce.get("hatch_vml"))
                vts = self._prune_video_ts(a, now)
                v_until = int(a.get("video_cooldown_until") or 0)
                item["video_24h_count"] = len(vts)
                item["video_next_slot_at"] = (min(vts) + 86400) if vts else None
                # 真实预算按秒：面板和调度都看这个，别再看「条数」。
                sec_used = self.video_seconds_used(a, now)
                item["video_sec_used"] = sec_used
                item["video_sec_budget"] = self.VIDEO_FREE_BUDGET_SEC
                item["video_sec_left"] = max(0, self.VIDEO_FREE_BUDGET_SEC - sec_used)
                clips = self._prune_video_clips(a, now)
                item["video_clip_count_7d"] = len(clips)
                item["video_next_slot_at"] = (
                    self.video_budget_wake_ts(a, self.VIDEO_ASSUMED_CLIP_SEC, now) or None
                ) if sec_used >= self.VIDEO_FREE_BUDGET_SEC else item["video_next_slot_at"]
                item["video_cooldown_until"] = v_until if v_until > now else None
                item["video_cooldown_left"] = max(0, v_until - now)
                item["video_cooldown_reason"] = (a.get("video_cooldown_reason") or "") if v_until > now else ""
                q_until = int(a.get("quota_cooldown_until") or 0)
                item["quota_cooldown_until"] = q_until if q_until > now else None
                item["quota_cooldown_left"] = max(0, q_until - now)
                item["quota_cooldown_reason"] = (
                    (a.get("quota_cooldown_reason") or "") if q_until > now else "")
                out.append(item)
            return out

    def delete_account(self, aid: str) -> bool:
        with _LOCK:
            n = len(self.accounts)
            self.accounts = [a for a in self.accounts if a["id"] != aid]
            _write(self.cfg.accounts_file, self.accounts)
            return len(self.accounts) != n

    VIDEO_WINDOW_SEC = 86400
    # 免费号当前的真实视频限额是「滚动 7 天约 120 秒」，不是「24 小时 N 条」：
    # 约等于 12 条 10 秒或 4 条 30 秒就满，而且触发时周 tokens 通常还剩 30–40%。
    # 所以必须按秒记账——否则一条 30 秒视频和一条 4 秒视频被当成等价，
    # 调度器会一直往已经满的号上派活，每次都是用户可见的硬失败。
    VIDEO_BUDGET_WINDOW_SEC = 7 * 86400
    VIDEO_FREE_BUDGET_SEC = int(os.environ.get("MUSE2API_VIDEO_WEEKLY_SECONDS", "120"))
    VIDEO_ASSUMED_CLIP_SEC = 10          # 只知道条数、不知道时长时按 10 秒保守估
    VIDEO_WEEKLY_COOLDOWN_SEC = 7 * 86400  # 命中过去/最近 7 天视频额度上限时冷却 7 天
    VIDEO_REGION_COOLDOWN_SEC = 12 * 3600  # 命中账号/出口地区不支持视频生成时冷却 12 小时（改代理自动解除）
    VIDEO_QUOTA_MIN_COOLDOWN = 1800      # 至少冷却 30 分钟
    VIDEO_QUOTA_MAX_COOLDOWN = 6 * 3600  # 普通 24h 额度单次最长冷却 6 小时后自动复探
    VIDEO_QUOTA_BUFFER_SEC = 300         # 超过 24h 最旧记录再多留 5 分钟缓冲
    VIDEO_TIMEOUT_SHORT_COOLDOWN = 1200  # 新号偶发超时冷却 20 分钟
    VIDEO_TIMEOUT_HIGH_USAGE = 25        # 24h 已跑 >=25 条再超时视为大概率额度满（旧号兼容）
    VIDEO_TIMEOUT_HIGH_RATIO = 0.75      # 7天视频秒数已用 >=75% 再超时 → 大概率额度满

    _WEEKLY_QUOTA_RE = re.compile(
        r"(?:过去|最近|近|滚动)?\s*7\s*天|一周|本周|每周|"
        r"(?:past|last|rolling)\s*7\s*days?|\b7[\s-]*days?\b|\bweekly\b",
        re.I,
    )
    _24H_QUOTA_RE = re.compile(
        r"24\s*(?:小时|h|hr|hrs|hour)|滚动\s*24|\brolling\s*24\b|\bdaily\b|当天",
        re.I,
    )
    _QUOTA_TEXT_RE = re.compile(
        r"额度已达|达(?:到)?[^。！？!?\n]{0,16}上限|额度[^。！？!?\n]{0,12}(?:耗尽|用完|用尽|上限|已满|不足)|"
        r"限额|耗尽|用完|budget_exhausted|limit\s*(?:reached|已用完|用完)|quota\s*(?:exhausted|exceeded|reached)",
        re.I,
    )

    @classmethod
    def is_weekly_video_quota_reason(cls, reason: str) -> bool:
        return bool(reason and cls._WEEKLY_QUOTA_RE.search(reason))

    # 周 tokens 额度（约 1 亿/周）与视频秒数是两套独立的墙：
    # 视频满了图片还能跑，周 tokens 满了就什么都不能跑。
    # 之前只有视频有账号级冷却，周 tokens 撞墙后账号照样被反复派活，
    # 每次都是用户可见的硬失败。
    _WEEKLY_TOKEN_RE = re.compile(
        r"(?:weekly|week)[^.\n]{0,24}(?:token|usage|quota|limit)[^.\n]{0,30}"
        r"(?:exhausted|reached|exceeded|used\s*up|limit|depleted)|"
        r"(?:token|usage)\s*(?:limit|quota)[^.\n]{0,30}(?:reached|exceeded|exhausted)|"
        r"(?:额度|配额|用量|令牌|符元)[^。！？!?\n]{0,16}(?:已|已经)?(?:耗尽|用完|用尽|已满)|"
        r"(?:本周|每周|一周)[^。！？!?\n]{0,20}(?:额度|配额|用量|令牌)[^。！？!?\n]{0,16}"
        r"(?:耗尽|用完|用尽|达(?:到)?上限|已满)|"
        r"out\s+of\s+(?:weekly\s+)?(?:tokens?|credits?)|"
        r"\binsufficient[_\s]quota\b",
        re.I,
    )

    @classmethod
    def is_weekly_token_reason(cls, reason: str) -> bool:
        """判断这次失败是不是「整周 tokens 用尽」——它要冻结账号的全部能力。"""
        if not reason:
            return False
        # 视频限额的消息里也带「额度已耗尽」，但那只挡视频，不挡图片和文本，
        # 混在一起会把还能出图的号误冻一整周。
        if re.search(r"(?:视频|影片|媒体|video|media)", reason, re.I) and not re.search(
                r"(?:文本|对话|聊天|图片|token|令牌|符元|chat|text|image)", reason, re.I):
            return False
        return bool(cls._WEEKLY_TOKEN_RE.search(reason))

    _REGION_VIDEO_RE = re.compile(
        r"(?:国家|(?:所在|当前)[^。！？!?\n]{0,8}地区)[^。！？!?\n]{0,28}(?:不支持|不提供|不可用|暂不支持|未开放|无法使用)|"
        r"返回(?:了)?地区限制|地区(?:受限|限制)|"
        r"\b(?:country|region)\b[^.\n]{0,48}\b(?:not\s+(?:supported|available)|unavailable|unsupported|restricted)\b|"
        r"\b(?:not\s+(?:supported|available)|unavailable)\s+in\s+(?:your\s+|this\s+)?(?:country|region)\b",
        re.I,
    )

    @classmethod
    def is_region_video_reason(cls, reason: str) -> bool:
        return bool(reason and cls._REGION_VIDEO_RE.search(reason))

    @staticmethod
    def format_cooldown_wake(until: int, now: int | None = None) -> str:
        cur = int(now if now is not None else time.time())
        fmt = "%m-%d %H:%M" if (until - cur) >= 20 * 3600 else "%H:%M"
        return time.strftime(fmt, time.localtime(until))

    @classmethod
    def _prune_video_ts(cls, acc: dict, now: float | None = None) -> list[int]:
        cur = int(now if now is not None else time.time())
        cutoff = cur - cls.VIDEO_WINDOW_SEC
        raw = acc.get("video_timestamps") or []
        cleaned = sorted(int(x) for x in raw if isinstance(x, (int, float)) and int(x) > cutoff)
        return cleaned

    def _prune_video_clips(self, acc: dict, now: float | None = None) -> list[dict]:
        """滚动 7 天内每条视频的 (完成时间, 时长秒)，按时间升序。

        video_clips 是权威记账；老账号只有 video_timestamps（仅保留 24h），
        缺时长时按 VIDEO_ASSUMED_CLIP_SEC 保守补记，宁可高估占用。
        """
        cur = int(now if now is not None else time.time())
        cutoff = cur - self.VIDEO_BUDGET_WINDOW_SEC
        raw = acc.get("video_clips") or []
        clips: list[dict] = []
        for c in raw:
            if not isinstance(c, dict):
                continue
            ts = c.get("ts")
            if not isinstance(ts, (int, float)):
                continue
            sec = c.get("sec")
            try:
                sec = int(sec)
            except (TypeError, ValueError):
                sec = self.VIDEO_ASSUMED_CLIP_SEC
            clips.append({"ts": int(ts), "sec": max(1, sec)})
        if not clips:
            clips = [{"ts": ts, "sec": self.VIDEO_ASSUMED_CLIP_SEC}
                     for ts in self._prune_video_ts(acc, now)]
        return sorted((c for c in clips if c["ts"] > cutoff), key=lambda c: c["ts"])

    def video_seconds_used(self, acc: dict, now: float | None = None) -> int:
        """滚动 7 天已占用的视频秒数。"""
        return sum(c["sec"] for c in self._prune_video_clips(acc, now))

    def video_budget_wake_ts(self, acc: dict, need: int = 0,
                             now: float | None = None) -> int:
        """算出还要等多久，滚动 7 天窗口才会腾出足够秒数。

        视频额度是按秒滚出的：一次拒绝对外表现为「7 天额度用尽」，
        但实际只要最旧的若干条滚出窗口就能继续，不必死等满 7 天。
        """
        cur = int(now if now is not None else time.time())
        clips = self._prune_video_clips(acc, cur)
        used = sum(c["sec"] for c in clips)
        budget = self.VIDEO_FREE_BUDGET_SEC
        need = max(int(need or 0), self.VIDEO_ASSUMED_CLIP_SEC)
        if used + need <= budget:
            return cur
        deficit = used + need - budget
        freed = 0
        for c in clips:
            freed += c["sec"]
            if freed >= deficit:
                return c["ts"] + self.VIDEO_BUDGET_WINDOW_SEC + self.VIDEO_QUOTA_BUFFER_SEC
        return cur + self.VIDEO_WEEKLY_COOLDOWN_SEC

    @staticmethod
    def _weekly_reset_ts(acc: dict) -> int:
        """Parse the account quota snapshot's weekly reset date to a timestamp."""
        quota = acc.get("quota") or {}
        text = str(quota.get("weekly_reset") or "").strip()
        if not text:
            return 0
        text = text.rstrip(".")
        now_dt = _dt.datetime.now()
        fmts = ("%b %d, %Y", "%B %d, %Y", "%b %d", "%B %d",
                "%Y-%m-%d", "%Y/%m/%d", "%m-%d", "%m/%d")
        for fmt in fmts:
            try:
                parsed = _dt.datetime.strptime(text, fmt)
            except ValueError:
                continue
            if "%Y" not in fmt:
                parsed = parsed.replace(year=now_dt.year)
                if (now_dt - parsed).days > 1:
                    parsed = parsed.replace(year=now_dt.year + 1)
            return int(parsed.timestamp())
        return 0

    def is_video_cooling(self, acc: dict, now: float | None = None) -> bool:
        cur = now if now is not None else time.time()
        return (acc.get("video_cooldown_until") or 0) > cur

    # ---- 周 tokens 额度冷却（账号级，冻结全部能力） ----
    WEEKLY_TOKEN_MIN_COOLDOWN = 1800
    WEEKLY_TOKEN_MAX_COOLDOWN = 8 * 86400

    def is_quota_cooling(self, acc: dict, now: float | None = None) -> bool:
        cur = now if now is not None else time.time()
        return (acc.get("quota_cooldown_until") or 0) > cur

    def mark_quota_cooldown(self, aid: str, reason: str) -> int:
        """周 tokens 用尽：整个账号停用到周重置，不再派任何任务。

        能读到 weekly_reset 就精确停在重置时刻；读不到才用 7 天兜底。
        周额度不会因为等一会儿就恢复，短冷却只会反复撞墙。
        """
        with _LOCK:
            now = int(time.time())
            until = now + self.WEEKLY_TOKEN_MAX_COOLDOWN
            for a in self.accounts:
                if a["id"] != aid:
                    continue
                reset_ts = self._weekly_reset_ts(a)
                if reset_ts and reset_ts > now:
                    until = min(reset_ts + self.VIDEO_QUOTA_BUFFER_SEC,
                                now + self.WEEKLY_TOKEN_MAX_COOLDOWN)
                a["quota_cooldown_until"] = int(until)
                a["quota_cooldown_reason"] = (reason or "")[:200]
                a["quota_streak"] = int(a.get("quota_streak") or 0) + 1
                # 不动 ok 字段：号本身是好的，只是这周额度用完了。
                a["note"] = (f"⏳ 周额度用尽，暂停全部调度至 "
                             f"{self.format_cooldown_wake(int(until), now)}: {(reason or '')[:120]}")
                a["checked_at"] = now
                break
            _write(self.cfg.accounts_file, self.accounts)
            return int(until)

    def clear_quota_cooldown(self, aid: str) -> bool:
        with _LOCK:
            changed = False
            for a in self.accounts:
                if a["id"] == aid:
                    a["quota_cooldown_until"] = 0
                    a["quota_cooldown_reason"] = ""
                    a["quota_streak"] = 0
                    a["quota_cooldown_cleared_at"] = int(time.time())
                    if (a.get("note") or "").startswith("⏳ 周额度"):
                        a["note"] = "已手动解除周额度冷却"
                    changed = True
                    break
            if changed:
                _write(self.cfg.accounts_file, self.accounts)
            return changed

    def earliest_quota_cooldown(self, exclude_ids: set[str] | None = None) -> int | None:
        with _LOCK:
            now = int(time.time())
            excl = set(exclude_ids or [])
            live = [a for a in self.accounts
                    if a.get("enabled", True) and a.get("cookies")
                    and not account_paused(a) and a["id"] not in excl]
            if not live:
                return None
            if any((a.get("quota_cooldown_until") or 0) <= now for a in live):
                return 0
            return min(int(a.get("quota_cooldown_until") or 0) for a in live)

    def earliest_video_cooldown(self, exclude_ids: set[str] | None = None) -> int | None:
        with _LOCK:
            now = int(time.time())
            excl = set(exclude_ids or [])
            live = [a for a in self.accounts
                    if a.get("enabled", True) and a.get("cookies")
                    and not account_paused(a) and a["id"] not in excl
                    and (a.get("quota_cooldown_until") or 0) <= now]
            if not live:
                return None
            if any((a.get("video_cooldown_until") or 0) <= now for a in live):
                return 0
            return min(int(a.get("video_cooldown_until") or 0) for a in live)

    def has_non_cooling_video_account(self, exclude_ids: set[str] | None = None) -> bool:
        with _LOCK:
            now = time.time()
            excl = set(exclude_ids or [])
            return any(
                a.get("enabled", True) and a.get("cookies")
                and not account_paused(a)
                and a["id"] not in excl
                and (a.get("quota_cooldown_until") or 0) <= now
                and (a.get("video_cooldown_until") or 0) <= now
                for a in self.accounts
            )

    def record_video_success(self, aid: str, seconds: int | None = None) -> int:
        """记一条成功出片。seconds 是这个成片的真实时长（秒）。

        视频额度按秒扣，不按条扣：一条 30 秒顶三条 10 秒。
        拿不到时长时按 VIDEO_ASSUMED_CLIP_SEC 估，宁可高估。
        """
        with _LOCK:
            now = int(time.time())
            try:
                clip_sec = max(1, int(seconds)) if seconds else self.VIDEO_ASSUMED_CLIP_SEC
            except (TypeError, ValueError):
                clip_sec = self.VIDEO_ASSUMED_CLIP_SEC
            for a in self.accounts:
                if a["id"] == aid:
                    # 先读旧的 clips，再追加时间戳：顺序反了会让兜底逻辑把本条算两遍。
                    clips = self._prune_video_clips(a, now)
                    vts = self._prune_video_ts(a, now)
                    vts.append(now)
                    a["video_timestamps"] = vts
                    clips.append({"ts": now, "sec": clip_sec})
                    a["video_clips"] = clips
                    a["video_cooldown_until"] = 0
                    a["video_cooldown_reason"] = ""
                    a["video_quota_streak"] = 0
                    a["video_timeout_streak"] = 0
                    break
            _write(self.cfg.accounts_file, self.accounts)
            return now

    def mark_video_cooldown(self, aid: str, reason: str, mode: str = "quota") -> int:
        with _LOCK:
            now = int(time.time())
            until = now + self.VIDEO_QUOTA_MIN_COOLDOWN
            for a in self.accounts:
                if a["id"] != aid:
                    continue
                vts = self._prune_video_ts(a, now)
                a["video_timestamps"] = vts
                rolling_wake = (min(vts) + self.VIDEO_WINDOW_SEC + self.VIDEO_QUOTA_BUFFER_SEC) if vts else 0

                is_weekly = (mode == "weekly") or (mode == "quota" and self.is_weekly_video_quota_reason(reason))
                if mode == "region":
                    until = now + self.VIDEO_REGION_COOLDOWN_SEC
                elif is_weekly:
                    streak = int(a.get("video_quota_streak") or 0) + 1
                    a["video_quota_streak"] = streak
                    # 视频限额是「滚动 7 天 N 秒」：自己的记账已经满了，
                    # 就按最旧的片子滚出窗口的时间精确唤醒，不必死等满 7 天。
                    # 记账没满却仍被上游拒绝，说明这个号在别处也跑过视频、
                    # 我们的记录不全，这时只能用 weekly_reset 或 7 天兜底。
                    used = self.video_seconds_used(a, now)
                    if used >= self.VIDEO_FREE_BUDGET_SEC:
                        wake = self.video_budget_wake_ts(a, self.VIDEO_ASSUMED_CLIP_SEC, now)
                        until = max(now + self.VIDEO_QUOTA_MIN_COOLDOWN,
                                    min(wake, now + self.VIDEO_WEEKLY_COOLDOWN_SEC))
                    else:
                        reset_ts = self._weekly_reset_ts(a)
                        if reset_ts and reset_ts > now:
                            until = max(now + self.VIDEO_QUOTA_MIN_COOLDOWN,
                                        min(reset_ts, now + self.VIDEO_WEEKLY_COOLDOWN_SEC))
                        else:
                            until = now + self.VIDEO_WEEKLY_COOLDOWN_SEC
                elif mode == "quota":
                    streak = int(a.get("video_quota_streak") or 0) + 1
                    a["video_quota_streak"] = streak
                    esc = (3600, 7200, 14400, 21600)[min(streak - 1, 3)]
                    if streak == 1 and rolling_wake > now:
                        until = max(now + self.VIDEO_QUOTA_MIN_COOLDOWN,
                                    min(rolling_wake, now + self.VIDEO_QUOTA_MAX_COOLDOWN))
                    else:
                        cand = max(now + esc, rolling_wake) if rolling_wake > now else (now + esc)
                        until = min(cand, now + self.VIDEO_QUOTA_MAX_COOLDOWN)
                else:
                    t_streak = int(a.get("video_timeout_streak") or 0) + 1
                    a["video_timeout_streak"] = t_streak
                    # 超时到底是「网络卡」还是「额度满了」，看 7 天秒数的占用率最准：
                    # 快满的时候再超时，基本就是额度满了，别当网络问题反复重试。
                    used_ratio = self.video_seconds_used(a, now) / max(1, self.VIDEO_FREE_BUDGET_SEC)
                    if (len(vts) >= self.VIDEO_TIMEOUT_HIGH_USAGE
                            or used_ratio >= self.VIDEO_TIMEOUT_HIGH_RATIO
                            or t_streak >= 2):
                        wake = self.video_budget_wake_ts(a, self.VIDEO_ASSUMED_CLIP_SEC, now)
                        if wake > now:
                            until = max(now + 3600, min(wake, now + self.VIDEO_QUOTA_MAX_COOLDOWN))
                        else:
                            until = now + (3600 if t_streak == 1 else 7200)
                    else:
                        until = now + self.VIDEO_TIMEOUT_SHORT_COOLDOWN

                a["video_cooldown_until"] = int(until)
                a["video_cooldown_reason"] = (reason or "")[:200]
                wake_str = self.format_cooldown_wake(int(until), now)
                if mode == "region":
                    tag = "地区受限冷却"
                elif is_weekly:
                    tag = "7天额度冷却"
                elif mode == "quota":
                    tag = "额度冷却"
                else:
                    tag = "超时冷却"
                a["ok"] = True
                a["note"] = f"⏳ 视频{tag}至 {wake_str}（24h已出 {len(vts)} 条）: {(reason or '')[:140]}"
                a["checked_at"] = now
                break
            _write(self.cfg.accounts_file, self.accounts)
            return int(until)

    def clear_video_cooldown(self, aid: str) -> bool:
        with _LOCK:
            now = int(time.time())
            changed = False
            for a in self.accounts:
                if a["id"] == aid:
                    a["video_cooldown_until"] = 0
                    a["video_cooldown_reason"] = ""
                    a["video_quota_streak"] = 0
                    a["video_timeout_streak"] = 0
                    a["video_cooldown_cleared_at"] = now
                    if (a.get("note") or "").startswith("⏳ 视频"):
                        a["note"] = "已手动解除视频冷却"
                    changed = True
                    break
            if changed:
                _write(self.cfg.accounts_file, self.accounts)
            return changed

    def seed_video_history_from_tasks(self):
        """启动时从历史 tasks.json 自动回填各账号滚动 24h 视频次数与冷却状态。"""
        with _LOCK:
            now = int(time.time())
            cutoff = now - self.VIDEO_WINDOW_SEC
            by_acc_ok: dict[str, list[tuple[int, int]]] = {}
            by_acc_latest: dict[str, dict] = {}
            tasks_iter = self.tasks.values() if isinstance(self.tasks, dict) else (self.tasks or [])
            for t in tasks_iter:
                if not isinstance(t, dict) or t.get("kind") != "video":
                    continue
                aid = t.get("account")
                if not aid:
                    continue
                created = int(t.get("created_at") or 0)
                ts = int(t.get("video_completed_at") or t.get("updated_at") or created)
                st = t.get("status")
                if st == "completed" and ts > cutoff:
                    by_acc_ok.setdefault(aid, []).append((ts, created))
                if st not in ("completed", "failed"):
                    continue
                err_s = str(t.get("error") or "")
                if st == "failed" and any(ign in err_s for ign in ("服务重启中断", "已取消", "另一路并行生成已先出片")):
                    continue
                prev = by_acc_latest.get(aid)
                if prev is None or ts > int(prev.get("video_completed_at") or prev.get("updated_at") or prev.get("created_at") or 0):
                    by_acc_latest[aid] = t

            changed = False
            for a in self.accounts:
                aid = a["id"]
                existing = self._prune_video_ts(a, now)
                # Match each success once. Older versions also seeded created_at.
                # Preserve unrelated events and distinct jobs finishing the same second.
                successes = sorted(by_acc_ok.get(aid, []))
                merged = [end for end, _ in successes]
                unmatched = list(existing)
                for end in merged:
                    if end in unmatched:
                        unmatched.remove(end)
                    else:
                        # Pre-1.6.18 completion was recorded just before updated_at.
                        near = next((v for v in reversed(unmatched) if end - 5 <= v < end), None)
                        if near is not None:
                            unmatched.remove(near)
                for end, start in successes:
                    if start < end - 5 and start in unmatched and start not in merged:
                        unmatched.remove(start)
                merged = sorted(merged + unmatched)
                if merged != (a.get("video_timestamps") or []):
                    a["video_timestamps"] = merged
                    changed = True

                cleared_at = int(a.get("video_cooldown_cleared_at") or 0)
                cur_until = int(a.get("video_cooldown_until") or 0)

                latest = by_acc_latest.get(aid)
                if latest and latest.get("status") == "failed":
                    fts = int(latest.get("updated_at") or latest.get("created_at") or 0)
                    err_txt = str(latest.get("error") or "")
                    weekly = err_txt.startswith("视频周额度已耗尽")
                    is_quota = weekly or (bool(self._QUOTA_TEXT_RE.search(err_txt)) and "已恢复" not in err_txt)
                    is_weekly = weekly or (is_quota and self.is_weekly_video_quota_reason(err_txt))
                    is_hi_timeout = ("等待生成超时" in err_txt and len(merged) >= self.VIDEO_TIMEOUT_HIGH_USAGE)
                    if is_weekly and now - fts <= self.VIDEO_WEEKLY_COOLDOWN_SEC and fts > cleared_at:
                        until = fts + self.VIDEO_WEEKLY_COOLDOWN_SEC
                        if until > now and cur_until < until - 60:
                            a["video_cooldown_until"] = int(until)
                            a["video_cooldown_reason"] = err_txt[:200]
                            a["video_quota_streak"] = max(1, int(a.get("video_quota_streak") or 0))
                            wake_str = self.format_cooldown_wake(int(until), now)
                            a["note"] = f"⏳ 视频7天额度冷却至 {wake_str}（24h已出 {len(merged)} 条）: {err_txt[:130]}"
                            cur_until = int(until)
                            changed = True
                    elif now - fts <= 6 * 3600 and fts > cleared_at and cur_until <= now:
                        if is_quota or is_hi_timeout:
                            rolling_wake = (min(merged) + self.VIDEO_WINDOW_SEC + self.VIDEO_QUOTA_BUFFER_SEC) if merged else 0
                            until = max(now + self.VIDEO_QUOTA_MIN_COOLDOWN,
                                        min(rolling_wake, now + self.VIDEO_QUOTA_MAX_COOLDOWN)) if rolling_wake > now else (fts + 2 * 3600)
                            if until > now:
                                a["video_cooldown_until"] = int(until)
                                a["video_cooldown_reason"] = err_txt[:200]
                                a["video_quota_streak"] = max(1, int(a.get("video_quota_streak") or 0))
                                wake_str = self.format_cooldown_wake(int(until), now)
                                a["note"] = f"⏳ 视频额度冷却至 {wake_str}（24h已出 {len(merged)} 条）: {err_txt[:130]}"
                                cur_until = int(until)
                                changed = True

                # 若账号自身已记录 7 天限额冷却原因（例如任务内换号成功未落入 tasks.json 失败项），
                # 且旧版本只给了 <=6h 冷却，则升级补足至 7 天。
                saved_reason = str(a.get("video_cooldown_reason") or "")
                checked_at = int(a.get("checked_at") or 0)
                if (saved_reason and self.is_weekly_video_quota_reason(saved_reason)
                        and self._QUOTA_TEXT_RE.search(saved_reason)
                        and checked_at > cleared_at and now - checked_at <= self.VIDEO_WEEKLY_COOLDOWN_SEC):
                    # 若在 checked_at 之后有成功视频，说明额度已恢复，不重复冷却
                    newest_ok = max(merged) if merged else 0
                    if newest_ok <= checked_at:
                        until = checked_at + self.VIDEO_WEEKLY_COOLDOWN_SEC
                        if until > now and cur_until < until - 60:
                            a["video_cooldown_until"] = int(until)
                            a["video_quota_streak"] = max(1, int(a.get("video_quota_streak") or 0))
                            wake_str = self.format_cooldown_wake(int(until), now)
                            a["note"] = f"⏳ 视频7天额度冷却至 {wake_str}（24h已出 {len(merged)} 条）: {saved_reason[:130]}"
                            changed = True
            if changed:
                _write(self.cfg.accounts_file, self.accounts)

    @staticmethod
    def _account_proxy_key(acc: dict) -> str:
        pr = acc.get("proxy")
        if isinstance(pr, dict):
            srv = str(pr.get("server") or pr.get("url") or "").strip().lower()
            return srv or "__direct__"
        if isinstance(pr, str) and pr.strip():
            return pr.strip().lower()
        return "__direct__"

    def pick_account(self, preferred_id: str | None = None, rotate: bool = True,
                     force_rotate: bool = False, exclude_id: str | None = None,
                     exclude_ids: set[str] | list[str] | None = None,
                     avoid_proxies: set[str] | list[str] | None = None,
                     record_use: bool = True, kind: str | None = None,
                     clip_seconds: int | None = None) -> dict | None:
        """选择可用账号：视频任务自动跳过处于 24h 额度冷却的账号，并优先按 24h 已出片数最少均摊负载。
        exclude_ids: 需要排除的账号 ID 集合（例如正在被其他并发线程占用或本次已尝试失败的账号）。"""
        with _LOCK:
            now = time.time()
            live = [a for a in self.accounts if a.get("enabled", True) and a.get("cookies")
                    and not account_paused(a)]
            if not live:
                return None
            blocked = set(exclude_ids or [])
            if exclude_id:
                blocked.add(exclude_id)
            if blocked:
                available = [a for a in live if a["id"] not in blocked]
                if available:
                    live = available
                elif exclude_ids is not None:
                    return None
                elif len(live) > 1:
                    live = [a for a in live if a["id"] != exclude_id] or live

            # 周 tokens 用尽的号，任何任务派过去都是白撞：直接摘掉。
            # 摘完一个不剩就返回 None——上层据此给出"何时恢复"的明确提示。
            # 绝不能保留原样再挑一个：那正是"反复派活、反复硬失败"的来源。
            not_quota_blocked = [a for a in live if (a.get("quota_cooldown_until") or 0) <= now]
            if not not_quota_blocked:
                return None
            live = not_quota_blocked

            is_video = (kind == "video")
            if is_video:
                ready = [a for a in live if a.get("ok") is not False and (a.get("video_cooldown_until") or 0) <= now]
                # 按秒预算预筛：这个请求要 30 秒，就派给还装得下 30 秒的号，
                # 别派给只剩十几秒、注定被上游拒的号。
                need = max(1, int(clip_seconds or self.VIDEO_ASSUMED_CLIP_SEC))
                fits = [a for a in ready
                        if self.VIDEO_FREE_BUDGET_SEC - self.video_seconds_used(a, now) >= need]
                if fits:
                    candidates = fits
                elif ready:
                    # 都不够这一次的量：挑剩得最多的那个，让上游明确拒绝后正常冷却，
                    # 而不是整个池子直接判死。
                    candidates = sorted(
                        ready,
                        key=lambda a: -(self.VIDEO_FREE_BUDGET_SEC
                                        - self.video_seconds_used(a, now)))[:1]
                else:
                    return None
            else:
                if preferred_id and not rotate and not force_rotate:
                    for a in live:
                        if a["id"] == preferred_id and a.get("ok") is not False:
                            self._sticky_id = preferred_id
                            self._sticky_count = 1
                            if record_use:
                                a["last_used"] = now
                                a["use_count"] = a.get("use_count", 0) + 1
                                _write(self.cfg.accounts_file, self.accounts)
                            return a
                candidates = live

            avoid_p = set(avoid_proxies or ())
            if is_video:
                candidates.sort(key=lambda a: (
                    1 if (avoid_p and self._account_proxy_key(a) in avoid_p) else 0,
                    a.get("last_used") or 0.0,
                    # 轮转优先（避免只打一个号），同轮转顺位下再按 7 天秒数余量均摊。
                    self.video_seconds_used(a, now),
                    a.get("use_count") or 0,
                ))
            else:
                candidates.sort(key=lambda a: (
                    1 if (avoid_p and self._account_proxy_key(a) in avoid_p) else 0,
                    a.get("last_used") or 0.0,
                    a.get("use_count") or 0,
                ))

            acc = candidates[0]
            self._sticky_id = acc["id"]
            self._sticky_count = 1
            if record_use:
                acc["last_used"] = now
                acc["use_count"] = acc.get("use_count", 0) + 1
                _write(self.cfg.accounts_file, self.accounts)
            return acc

    def touch_keepalive(self, aid: str, ok: bool | None = True, note: str = ""):
        """ok=None 仅记录未确认的检测；保留上次账号状态、成功保活时间和有效期。"""
        with _LOCK:
            now_ts = int(time.time())
            for a in self.accounts:
                if a["id"] == aid:
                    if ok is not None or note.startswith(("保活未确认", "测试未确认", "导入验活未", "代理异常")):
                        _record_health(a, ok, note, now_ts)
                    if ok is not None and (ok or a["health"]["state"] not in ("rate_limited", "network")):
                        a["ok"] = ok
                    if ok is True:
                        a["last_keepalive"] = now_ts
                        # ponytail: 只信实际 Cookie 到期时间或原导入锚点，不凭检测成功虚推 48h。
                        a["expires_at"] = account_expiry(
                            a.get("cookies_exp"), a.get("expiry_anchor") or a.get("created_at"))
                    if note:
                        a["note"] = note[:300]
                    a["checked_at"] = now_ts
            _write(self.cfg.accounts_file, self.accounts)

    def mark(self, aid: str, ok: bool, note: str = ""):
        with _LOCK:
            for a in self.accounts:
                if a["id"] == aid:
                    now = int(time.time())
                    if not ok or not note or note.startswith(("会话有效", "导入验活通过")):
                        _record_health(a, ok, note, now)
                    if ok or a["health"]["state"] not in ("rate_limited", "network"):
                        a["ok"] = ok
                    a["note"] = note[:300]
                    a["checked_at"] = now
            _write(self.cfg.accounts_file, self.accounts)

    def get_account(self, aid: str) -> dict | None:
        with _LOCK:
            for a in self.accounts:
                if a["id"] == aid:
                    return a
            return None

    def update_account(self, aid: str, **kw) -> dict | None:
        """更新标签 / 启用状态 / cookies / 有效期等；值为 None 的字段跳过。

        传了 cookies_exp 会自动重算 expires_at，不用调用方自己算。
        估算锚点 expiry_anchor 的维护规则（避免有效期被反复虚推）：
          - 读到了 hatch_vml 的真实 expires  -> 清空锚点，直接用真值；
          - 读不到且锚点为空                -> 把锚点钉在当下（只钉一次）；
          - 补入全新会话 cookie（重登）      -> 调用方显式传 expiry_anchor=now 重置。
        """
        with _LOCK:
            for a in self.accounts:
                if a["id"] == aid:
                    if "cookies" in kw and kw["cookies"] is not None:
                        kw["cookies"], _ = clean_auth_cookies(kw["cookies"], None)
                    if "cookies_exp" in kw and kw["cookies_exp"] is not None:
                        _, kw["cookies_exp"] = clean_auth_cookies(None, kw["cookies_exp"])
                    if "ok" in kw and kw["ok"] is None and a.get("health"):
                        a["health"] = dict(a["health"], state="unknown")
                    for k, v in kw.items():
                        if v is not None or k == "ok":
                            a[k] = v
                    if "cookies_exp" in kw and kw["cookies_exp"] is not None:
                        ce = a["cookies_exp"]
                        if _is_pos(ce.get("hatch_vml")):
                            a["expiry_anchor"] = None
                        elif not a.get("expiry_anchor"):
                            a["expiry_anchor"] = int(time.time())
                        a["expires_at"] = account_expiry(
                            ce, a.get("expiry_anchor") or a.get("created_at"))
                    _write(self.cfg.accounts_file, self.accounts)
                    return a
        return None

    def stats(self) -> dict:
        with _LOCK:
            now = int(time.time())
            total = len(self.accounts)
            enabled = sum(1 for a in self.accounts if a.get("enabled", True))
            guard = health_guard(self.accounts)
            bad = sum(1 for a in self.accounts if a.get("enabled", True) and account_paused(a))
            healthy = guard["counts"].get("healthy", 0)
            expiring = sum(1 for a in self.accounts
                           if a.get("enabled", True)
                           and a.get("expires_at")
                           and a["expires_at"] - now < 3 * 86400)
            expired = sum(1 for a in self.accounts
                          if a.get("enabled", True)
                          and a.get("expires_at") and a["expires_at"] <= now)
            return {"total": total, "enabled": enabled, "disabled": total - enabled,
                    "health_guard": guard,
                    "healthy": healthy, "error": bad,
                    "expiring": expiring, "expired": expired}

    # ---------- 任务 ----------
    def create_task(self, kind: str, prompt: str, **metadata) -> dict:
        with _LOCK:
            tid = "task_" + uuid.uuid4().hex[:20]
            t = {"id": tid, "object": "task", "kind": kind, "prompt": prompt,
                 "status": "queued", "created_at": int(time.time()),
                 "updated_at": int(time.time()), "result": None, "error": None}
            t.update(metadata)
            self.tasks[tid] = t
            try:
                _write(self.cfg.tasks_file, self.tasks)
            except Exception:
                del self.tasks[tid]
                raise
            self._last_task_disk_write = time.monotonic()
            return t

    def update_task(self, tid: str, **kw):
        with _LOCK:
            t = self.tasks.get(tid)
            if not t:
                return None
            old_progress = t.get("progress") or 0
            t.update(kw)
            t["updated_at"] = int(time.time())
            progress_only = bool(kw) and set(kw.keys()) <= {"progress", "queue_elapsed"}
            now_mono = time.monotonic()
            new_progress = t.get("progress") or 0
            should_flush = (
                not progress_only
                or abs(float(new_progress) - float(old_progress)) >= 10
                or (now_mono - self._last_task_disk_write) >= 3.0
            )
            if should_flush:
                _write(self.cfg.tasks_file, self.tasks)
                self._last_task_disk_write = now_mono
            return t

    def get_task(self, tid: str) -> dict | None:
        with _LOCK:
            return self.tasks.get(tid)

    def list_tasks(self, limit: int = 50) -> list[dict]:
        with _LOCK:
            items = sorted(self.tasks.values(),
                           key=lambda t: t.get("created_at") or 0, reverse=True)
            return items[:limit]

    @property
    def _media_index_path(self):
        return os.path.join(os.path.dirname(self.cfg.tasks_file), 'media-records.json')

    def _media_records(self):
        # Read strictly so a damaged index cannot be overwritten by clearing tasks.
        try:
            with open(self._media_index_path, encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    def library_tasks(self, available=None):
        """Merge file metadata into library views without reviving deleted jobs."""
        with _LOCK:
            records = self._media_records()
            if available is None:
                available = set(os.listdir(self.cfg.media_dir)) if records else set()
            tasks = []
            for tid, task in self.tasks.items():
                if tid in records:
                    task = dict(task, selected_take=records[tid].get('selected_take', False))
                tasks.append(task)
            expired = []
            for tid, record in records.items():
                if tid in self.tasks:
                    continue
                name = record['result']['filename']
                if name in available:
                    tasks.append(record)
                elif not os.path.isfile(os.path.join(self.cfg.media_dir, name)):
                    expired.append(tid)
            if expired:
                for tid in expired:
                    del records[tid]
                _write(self._media_index_path, records)
            return sorted(tasks, key=lambda t: t.get('created_at') or 0, reverse=True)

    def _preserve_media(self, removed):
        import media_library
        records = self._media_records()
        changed = False
        for task in removed:
            if task['id'] in records or media_library.status_of(task) != 'succeeded':
                continue
            name = media_library.filename(task)
            if not name or not os.path.isfile(os.path.join(self.cfg.media_dir, name)):
                continue
            records[task['id']] = media_library.media_record(task)
            changed = True
        if changed:
            _write(self._media_index_path, records)

    def choose_take(self, tid: str) -> bool:
        with _LOCK:
            import media_library
            versions = self.library_tasks()
            task = next((t for t in versions if t['id'] == tid), None)
            if not task or not task.get('batch') or not task.get('shot'):
                return False
            records = self._media_records()
            for other in versions:
                if (other.get('batch'), other.get('shot')) != (task['batch'], task['shot']):
                    continue
                if other['id'] == tid or other.get('selected_take'):
                    records[other['id']] = dict(media_library.media_record(other), selected_take=other['id'] == tid)
            _write(self._media_index_path, records)
            return True

    @staticmethod
    def _in_flight(task):
        return task.get('status') in ('queued', 'pending', 'running', 'processing', 'in_progress')

    def delete_task(self, tid: str) -> bool:
        with _LOCK:
            if tid not in self.tasks or self._in_flight(self.tasks[tid]):
                return False
            updated = dict(self.tasks)
            self._preserve_media([updated.pop(tid)])
            _write(self.cfg.tasks_file, updated)
            self.tasks = updated
            return True

    def clear_tasks(self, keep: int = 0) -> int:
        with _LOCK:
            items = sorted(self.tasks.values(), key=lambda t: t.get("created_at") or 0, reverse=True)
            keep_ids = {t["id"] for t in items[:max(keep, 0)]}
            updated = {k: v for k, v in self.tasks.items() if k in keep_ids or self._in_flight(v)}
            removed = len(self.tasks) - len(updated)
            self._preserve_media(t for k, t in self.tasks.items() if k not in updated)
            _write(self.cfg.tasks_file, updated)
            self.tasks = updated
            return removed
