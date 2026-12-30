#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""muse2api 批量开户 —— 卡密文本一键导入。

输入是你从卡网买到的成品号文本，一行一个账号：

    johngarcia395998@fexpost.com----https://xingxuanai.shop/a/johngarcia395998@fexpost.com
    patriciagarcia148340@mailto.plus----https://xingxuanai.shop/a/patriciagarcia148340@mailto.plus

脚本做四件事：
    1. 解析每一行的「邮箱 ---- 取码网址」
    2. 用**你本机真实的 Chrome**（独立常驻 profile）打开 muse.ai，填邮箱
    3. 从取码网址轮询 6 位登录码，填进去提交
    4. 登录成功后从 CDP 读 httpOnly cookie，上传到 muse2api 账号池

为什么必须在本地跑而不是服务器上跑：
    服务器机房 IP + 无头浏览器指纹（HeadlessChrome UA / SwiftShader / 缺字体）
    会被 Meta 直接判定高风险，把「输验证码」升级成「自拍人脸」。
    本机真实 Chrome + 住宅出口只需要输验证码，登录完 cookie 上传即可。

遇到 Meta 人机验证 / 自拍验证时：脚本会**停下来等你**，你在弹出的窗口里
手动过一次，通过后脚本自动继续抓 cookie。

遇到 Add card（绑卡）页面：脚本**立即中止该账号**并跳过，绝不填写任何卡信息。

用法：
    python tools/import_accounts.py --file D:\\Backup\\Downloads\\FF261228828197.txt
    python tools/import_accounts.py --text "邮箱----取码网址" --base https://museapi.lovie.me --key m2a_xxx

只依赖 Python 标准库（3.8+）。
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from get_muse_cookie import (  # noqa: E402
    ESSENTIAL,
    SITE,
    WS,
    find_chrome,
    read_cookies,
    upload,
    wait_cdp,
)

PROFILE_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
    "muse2api", "chrome-profile")
CDP_PORT = 9444
CODE_POLL_SEC = 6
CODE_WAIT_SEC = 240


def say(msg: str = "") -> None:
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:
        print(msg.encode("utf-8", "replace").decode("utf-8", "replace"), flush=True)


def init_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- 卡密解析
# 卡网两种写法都要吃得下：
#   简版：johngarcia395998@fexpost.com----https://xingxuanai.shop/a/xxx
#   详版：账号：a@b.com----验证码网址：https://xingxuanai.shop/a/xxx
#         ----本号自带邀请码(...)：ABC123----【登录必看教程...】
EMAIL_RE = re.compile(r"([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})")
URL_RE = re.compile(r"(https?://[^\s\-]+?/a/[^\s\-]+)")
INVITE_RE = re.compile(r"邀请码[^：:]*[：:]\s*([A-Z0-9]{4,12})")
# 卡网新增「邮箱密码直登」格式：账号：a@b.com----密码：Muse#xxx!----备用验证码网址：...
# 密码必须贪到下一个 `----` 或行尾，不能按空格切（密码里可能有特殊字符）。
PWD_RE = re.compile(r"密码[：:]\s*([^\s\-]+(?:-[^\s\-]+)*?)(?=----|\s*$)")


def parse_cards(text: str) -> list[dict]:
    """解析卡密 → [{email, code_url, invite, password}, ...]，按邮箱去重保序。

    硬信息是「邮箱」，另外两样可选：
      - code_url：取码网址（旧格式只有这个）
      - password：登录密码（新格式有，可免接码直接登）
    邀请码和教程当成可选元数据，行尾那一大段教程不会影响解析。
    """
    out: list[dict] = []
    seen: set[str] = set()
    for raw in (text or "").splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        em = EMAIL_RE.search(line)
        if not em:
            continue
        um = URL_RE.search(line)
        email = em.group(1)
        url = um.group(1).rstrip("）)】]") if um else ""
        pm = PWD_RE.search(line)
        password = pm.group(1).rstrip("）)】]") if pm else ""
        # 邮箱、密码、取码网址全都没有的行走不到这里（有邮箱就够了），
        # 但至少要有一个能登进来的凭据，否则这条记录无意义。
        if not url and not password:
            continue
        key = email.lower()
        if key in seen:
            continue
        seen.add(key)
        iv = INVITE_RE.search(line)
        out.append({"email": email, "code_url": url,
                    "invite": iv.group(1) if iv else "",
                    "password": password})
    return out


# ---------------------------------------------------------------- 取码
def fetch_code(email: str, code_url: str) -> dict:
    """从取码站拉最新邮件。返回 {'code','subject','received_at','status'}。"""
    base = code_url.split("/a/")[0].rstrip("/")
    api = f"{base}/api/v1/code/{urllib.parse.quote(email, safe='')}?format=json"
    req = urllib.request.Request(api, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/131.0.0.0 Safari/537.36",
        "Accept": "application/json",
    })
    # 走系统代理时偶发 SSL UNEXPECTED_EOF，重试几次即可
    last: Exception | None = None
    obj = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                obj = json.load(r)
            break
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.5 * (attempt + 1))
    if obj is None:
        raise RuntimeError(str(last))
    data = obj.get("data") or {}
    return {
        "code": str(data.get("code") or "").strip(),
        "subject": str(data.get("subject") or ""),
        "received_at": str(data.get("received_at") or ""),
        "checked_at": str(data.get("checked_at") or ""),
        "status": str(data.get("status") or obj.get("status") or ""),
    }


def _parse_received_at(raw: str) -> float:
    """把取码接口的 received_at 解析成 epoch 秒；解析不了返回 0。

    实测取码站有两种回法，都必须按 UTC 解释：
    - 带 Z 的 ISO 8601：'2026-12-29T20:21:56.449Z'
    - 不带时区的裸时间：'2026-12-30 12:05:15'（就是 UTC）
    用 time.mktime 按**本地时区**解释裸时间，会得到比真实时间早 8 小时
    的结果，于是每封刚到的新邮件都被判成「旧验证码」跳过，最后必然等到
    超时——这个坑已经实际踩过两次。
    """
    s = (raw or "").strip()
    if not s:
        return 0.0
    if re.fullmatch(r"\d{10,13}", s):
        v = float(s)
        return v / 1000.0 if v > 1e11 else v
    iso = s.replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d %H:%M:%S",
                "%Y-%m-%d %H:%M", "%a, %d %b %Y %H:%M:%S %z"):
        try:
            dt = datetime.datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt.timestamp()
        except (ValueError, OverflowError):
            continue
    return 0.0


def wait_code(email: str, code_url: str, since: float,
              baseline: str = "") -> str:
    """轮询直到拿到一个 since 之后到达的 6 位码。

    since 必须真正参与判断：取码接口返回的是「最新一封邮件」，
    如果不比较时间，这个邮箱历史上的旧验证码会被当成新码填进去，
    白跑一轮并且可能触发一次失败尝试。时间为空/无法解析时放行
    （宁可退回旧行为，也不要卡死在永远等不到码上）。

    baseline 是「提交邮箱之前」取到的最新验证码。取码站的 received_at
    并不总是 UTC：实测有比真实 UTC 快 2 小时的情况（13:08:21 实际是
    11:08:21），只靠时间戳比较会把上一轮的旧码当成新码填进去，直接把
    这次登录废掉。所以优先用「码变了没有」判断，时间戳只作兜底。
    """
    deadline = time.time() + CODE_WAIT_SEC
    last_note = 0.0
    stale_hits = 0
    while time.time() < deadline:
        try:
            info = fetch_code(email, code_url)
        except Exception as exc:  # noqa: BLE001
            say(f"    取码接口出错：{exc}")
            time.sleep(CODE_POLL_SEC)
            continue
        code = info["code"]
        if re.fullmatch(r"\d{4,8}", code):
            if baseline and code == baseline:
                stale_hits += 1
                if stale_hits == 1:
                    say(f"    验证码还是上一轮的（{info['received_at'] or '时间未知'}），继续等新邮件…")
                time.sleep(CODE_POLL_SEC)
                continue
            if not baseline:
                # 没有基线时才退回时间戳判断；取码站时钟偏快时
                # got_at 会明显大于当前时间，此时不能拿它比。
                got_at = _parse_received_at(info["received_at"])
                skew_ok = bool(got_at) and got_at <= time.time() + 60
                if skew_ok and since and got_at < since - 5:
                    stale_hits += 1
                    if stale_hits == 1:
                        say(f"    跳过一封旧验证码（{info['received_at']}），继续等待新邮件…")
                    time.sleep(CODE_POLL_SEC)
                    continue
            # 日志只印掩码：明文验证码一旦随日志外流，等于把号送人
            say(f"    拿到验证码：{code[:2]}****（{info['received_at'] or '时间未知'}）")
            return code
        now = time.time()
        if now - last_note > 15:
            last_note = now
            say(f"    等待邮件… 剩 {int(deadline - now)}s（{info['status'] or 'pending'}）")
        time.sleep(CODE_POLL_SEC)
    raise TimeoutError("等验证码超时")


def _ua_metadata(ua: str, locale: str = "") -> dict:
    """从真实 UA 反推出 Chromium 的 userAgentMetadata。

    CDP 的 setUserAgentOverride 只要带了这个字段，navigator.userAgentData
    就会按它重建；不带则 brands 变空数组。
    版本号从 UA 里取，保证 UA 与 brands 的自报版本一致（不一致同样被抓）。
    """
    m = re.search(r"Chrome/(\d+)\.(\d+)\.(\d+)\.(\d+)", ua or "")
    major = m.group(1) if m else "131"
    full = f"{m.group(1)}.{m.group(2)}.{m.group(3)}.{m.group(4)}" if m else "131.0.0.0"
    lang = locale or "en-US"
    platform = "Windows" if "Windows" in (ua or "") else (
        "macOS" if "Macintosh" in (ua or "") else "Linux")
    return {
        "brands": [
            {"brand": "Chromium", "version": major},
            {"brand": "Google Chrome", "version": major},
            {"brand": "Not_A Brand", "version": "24"},
        ],
        "fullVersion": full,
        "fullVersionList": [
            {"brand": "Chromium", "version": full},
            {"brand": "Google Chrome", "version": full},
            {"brand": "Not_A Brand", "version": "24.0.0.0"},
        ],
        "platform": platform,
        "platformVersion": "10.0.0" if platform == "Windows" else "",
        "architecture": "x86",
        "model": "",
        "mobile": False,
        "bitness": "64",
        "wow64": False,
    }


# ---------------------------------------------------------------- CDP 工具
class Page:
    """页面句柄。跨导航会话会失效，这里自动重新挂载，调用方无感。"""

    def __init__(self, ws: WS, session_id: str = "", target_id: str = "",
                 ctx_id: str = ""):
        self.ws = ws
        self.sid = session_id
        self.tid = target_id
        # 记住所属的 BrowserContext：重建标签页时必须留在原 context，
        # 否则页面会落到默认 context，后续读到的 cookie 与这个号无关。
        self.ctx_id = ctx_id
        self._session_epoch = 0
        self.focus_emulated = False
        # 记录时区/语言是否已下发。Network.setUserAgentOverride 会触发
        # 页面重新导航，重复下发会把刚渲染好的登录表单冲掉。
        self.geo_applied = False

    # closeTarget / 崩溃后按 targetId 重新 attach 也可能失败：
    # 那就新建一个标签页并把导航目标接过来。
    def _rebuild(self) -> None:
        params: dict = {"url": "about:blank"}
        if self.ctx_id:
            params["browserContextId"] = self.ctx_id
        created = self.ws.call("Target.createTarget", params)
        self.tid = created["targetId"]
        self.sid = ""
        self._attach()

    def ensure_focus(self) -> None:
        """后台/无头标签页收不到鼠标事件。

        实测：标签不是前台活跃状态时，Input.dispatchMouseEvent 派发出去
        页面完全不响应（pointerdown 计数恒为 0）。开启焦点模拟 +
        bringToFront 之后事件才真正送达。
        """
        if self.focus_emulated:
            return
        try:
            self.call("Page.bringToFront", {})
        except RuntimeError:
            pass
        try:
            self.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        except RuntimeError:
            pass
        self.focus_emulated = True

    def apply_geo(self, tz: str, locale: str) -> dict:
        """把浏览器时区/语言对齐到出口 IP 所在地区。

        注意顺序：setTimezoneOverride 只影响 JS 侧；语言必须走
        Network.setUserAgentOverride 的 acceptLanguage，否则
        navigator.language 不会变。
        """
        applied: dict = {}
        if tz:
            try:
                self.call("Emulation.setTimezoneOverride",
                          {"timezoneId": tz})
                applied["tz"] = self.ev(
                    "Intl.DateTimeFormat().resolvedOptions().timeZone")
            except RuntimeError:
                pass
        if locale:
            try:
                ua = self.ev("navigator.userAgent")
                self.call("Network.enable", {})
                # 只传 userAgent + acceptLanguage 会把 navigator.userAgentData.brands
                # 清成空数组 []。真实 Chrome 是三条（Chromium / Google Chrome /
                # Not?A_Brand），空数组是极强的自动化特征——比 WebRTC 泄漏还容易被抓。
                # 必须把 userAgentMetadata 一起下发，brands 才会保持完整。
                self.call("Network.setUserAgentOverride",
                          {"userAgent": ua,
                           "acceptLanguage": f"{locale},{locale.split('-')[0]}",
                           "userAgentMetadata": _ua_metadata(ua, locale)})
                applied["lang"] = self.ev("navigator.language")
                brands = self.ev(
                    "JSON.stringify((navigator.userAgentData&&"
                    "navigator.userAgentData.brands)||null)")
                if brands and brands not in ("null", "[]"):
                    applied["brands"] = "ok"
            except RuntimeError:
                pass
        if applied:
            self.geo_applied = True
        return applied

    def _attach(self) -> None:
        last = None
        for _ in range(3):
            try:
                res = self.ws.call("Target.attachToTarget",
                                   {"targetId": self.tid, "flatten": True})
                self.sid = res["sessionId"]
                self._session_epoch += 1
                self.focus_emulated = False
                return
            except RuntimeError as exc:
                last = exc
                time.sleep(0.5)
        self._rebuild()

    def call(self, method: str, params: dict | None = None, timeout: float = 30):
        if not self.sid:
            self._attach()
        epoch = self._session_epoch
        try:
            return self.ws.call(method, params or {}, timeout=timeout,
                                session_id=self.sid)
        except RuntimeError as exc:
            msg = str(exc)
            if "Session with given id not found" not in msg \
                    and "Session closed" not in msg \
                    and "Not attached" not in msg:
                raise
            if self._session_epoch != epoch:
                return self.call(method, params, timeout)
            self._attach()
            return self.ws.call(method, params or {}, timeout=timeout,
                                session_id=self.sid)

    def ev(self, expr: str):
        r = self.call("Runtime.evaluate",
                      {"expression": expr, "returnByValue": True}, timeout=30)
        res = r.get("result") or {}
        if res.get("subtype") == "error":
            raise RuntimeError(res.get("description") or "JS 错误")
        return res.get("value")

    def url(self) -> str:
        return self.ev("location.href") or ""

    def text(self, n: int = 1200) -> str:
        return self.ev(f"document.body ? document.body.innerText.slice(0,{n}) : ''") or ""

    def click(self, x: float, y: float) -> None:
        self.ensure_focus()
        for t in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent",
                      {"type": t, "x": x, "y": y,
                       "button": "left", "clickCount": 1})
        time.sleep(0.35)

    def submit_form(self) -> bool:
        """直接 requestSubmit()：绕开被 React 吞掉的按钮 click。"""
        return bool(self.ev(
            "(()=>{const f=document.querySelector('form');"
            "if(f&&f.requestSubmit){f.requestSubmit();return true;}"
            "const b=Array.from(document.querySelectorAll('button'));"
            "const t=b.find(e=>/继续|下一步|Continue|Next/i.test("
            "(e.innerText||'').trim()));"
            "if(t){t.click();return true;}return false;})()"))

    def click_xy_of(self, selector_js: str) -> bool:
        """selector_js 返回 [x,y] 时点击它。"""
        pos = self.ev("(()=>{const e=" + selector_js +
                      ";if(!e)return null;"
                      "const r=e.getBoundingClientRect();"
                      "return [r.x+r.width/2, r.y+r.height/2];})()")
        if not pos:
            return False
        self.click(pos[0], pos[1])
        return True

    def js_click(self, selector_js: str) -> bool:
        """直接在元素上派发 click，绕开坐标命中问题。"""
        return bool(self.ev("(()=>{const e=" + selector_js +
                            ";if(!e)return false;e.click();return true;})()"))

    def clear_input(self, selector_js: str) -> bool:
        """清空 React 受控输入框：原生 setter + input/change 事件。"""
        return bool(self.ev(
            "(()=>{const el=" + selector_js + ";if(!el)return false;"
            "const proto=el instanceof HTMLTextAreaElement"
            "?window.HTMLTextAreaElement.prototype"
            ":window.HTMLInputElement.prototype;"
            "const d=Object.getOwnPropertyDescriptor(proto,'value');"
            "d.set.call(el,'');"
            "el.dispatchEvent(new Event('input',{bubbles:true}));"
            "el.dispatchEvent(new Event('change',{bubbles:true}));"
            "return true;})()"))

    def set_value(self, selector_js: str, value: str) -> bool:
        """React 兼容赋值：原生 setter 写值 + 派发 input/change。

        这是让 React 的 onChange 真正收到事件的可靠方式；
        纯 insertText 只改 DOM 值，React state 仍是空的。
        """
        ok = self.ev(
            "(()=>{const el=" + selector_js + ";if(!el)return false;"
            "const proto=el instanceof HTMLTextAreaElement"
            "?window.HTMLTextAreaElement.prototype"
            ":window.HTMLInputElement.prototype;"
            "const d=Object.getOwnPropertyDescriptor(proto,'value');"
            "d.set.call(el," + json.dumps(value) + ");"
            "el.dispatchEvent(new Event('input',{bubbles:true}));"
            "el.dispatchEvent(new Event('change',{bubbles:true}));"
            "return el.value;})()")
        time.sleep(0.3)
        return bool(ok)

    def type_into(self, selector_js: str, value: str) -> bool:
        """React 受控组件输入 —— 必须真实键盘敲。

        实测（muse.ai 登录页）：用 native setter 写 value 再派发 input 事件，
        React 的 state 仍是空，提交按钮保持 disabled:true，点「次へ」毫无反应。
        只有 Input.dispatchKeyEvent 逐字符键入才会让按钮解锁。
        所以：坐标点击聚焦 → 先试真实键盘 → 校验 value → 失败再用 setter 兜底。
        """
        # 坐标点击聚焦：JS 的 e.focus() 有时不算 user gesture，键盘输入会被丢
        pos = self.ev("(()=>{const e=" + selector_js +
                      ";if(!e)return null;"
                      "e.scrollIntoView({block:'center'});"
                      "const r=e.getBoundingClientRect();"
                      "if(r.width<=0||r.height<=0)return null;"
                      "return [r.x+r.width/2, r.y+r.height/2];})()")
        if not pos:
            return False
        self.clear_input(selector_js)
        self.click(pos[0], pos[1])
        time.sleep(0.15)
        self._type_keys(value)
        time.sleep(0.25)
        got = self.ev("(()=>{const e=" + selector_js +
                      ";return e?e.value:'';})()")
        if got == value:
            return True
        if not got:
            # 键盘被拦（元素未真正聚焦）时退回 setter，至少值能进 DOM
            self.set_value(selector_js, value)
            time.sleep(0.2)
            got = self.ev("(()=>{const e=" + selector_js +
                          ";return e?e.value:'';})()")
        return bool(got)

    def press_enter(self) -> None:
        base = {"key": "Enter", "code": "Enter",
                "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13}
        self.call("Input.dispatchKeyEvent", {"type": "keyDown", **base})
        self.call("Input.dispatchKeyEvent", {"type": "keyUp", **base})
        time.sleep(0.3)

    # 需要 shift 的符号
    _SHIFTED = set('~!@#$%^&*()_+{}|:"<>?')
    _CODES = {
        "@": ("Digit2", 50), ".": ("Period", 190), "-": ("Minus", 189),
        "_": ("Minus", 189), "+": ("Equal", 187), " ": ("Space", 32),
    }

    def _key_for(self, ch: str) -> tuple[str, int, int]:
        if ch in self._CODES:
            code, vk = self._CODES[ch]
            return code, vk, 2 if ch in self._SHIFTED else 0
        if ch.isdigit():
            return f"Digit{ch}", 48 + int(ch), 0
        if ch.isalpha():
            up = ch.isupper()
            return (f"Key{ch.upper()}", ord(ch.upper()), 8 if up else 0)
        return "", ord(ch) if ord(ch) < 128 else 0, 0

    def _type_keys(self, text: str) -> None:
        for ch in text:
            code, vk, mods = self._key_for(ch)
            base = {"key": ch, "code": code, "modifiers": mods,
                    "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
            if mods:
                base["text"] = ch
            self.call("Input.dispatchKeyEvent", {"type": "keyDown", **base})
            if mods == 0 and len(ch) == 1:
                self.call("Input.dispatchKeyEvent",
                          {"type": "char", "text": ch, "modifiers": 0})
            self.call("Input.dispatchKeyEvent", {"type": "keyUp", **base})
            time.sleep(0.012)


def attach_page(ws: WS) -> Page:
    """把浏览器级连接挂到第一个页面 target 上。"""
    targets = ws.call("Target.getTargets", {})  # browser 级调用
    page_id = None
    for t in targets.get("targetInfos", []):
        if t.get("type") == "page":
            page_id = t["targetId"]
            break
    if not page_id:
        raise RuntimeError("浏览器里没有可用标签页")
    res = ws.call("Target.attachToTarget",
                  {"targetId": page_id, "flatten": True})
    return res.get("sessionId"), page_id


class Session:
    """扁平化的 CDP 会话：所有命令都带 sessionId。"""

    def __init__(self, ws: WS, session_id: str):
        self.ws = ws
        self.sid = session_id

    def call(self, method: str, params: dict | None = None, timeout: float = 30):
        return self.ws.call(method, params or {}, timeout=timeout,
                            session_id=self.sid)


def open_page(browser_ws: WS, url: str) -> tuple[Session, str]:
    created = browser_ws.call("Target.createTarget", {"url": url})
    tid = created["targetId"]
    res = browser_ws.call("Target.attachToTarget", {"targetId": tid, "flatten": True})
    return Session(browser_ws, res["sessionId"]), tid


def new_page(browser_ws: WS, url: str) -> tuple[Page, str]:
    """创建标签页并返回自愈 Page。"""
    created = browser_ws.call("Target.createTarget", {"url": url})
    tid = created["targetId"]
    return Page(browser_ws, target_id=tid), tid


def reattach(browser_ws: WS, target_id: str) -> Session:
    """跨进程导航会 detach 扁平会话，失效后重新挂载。"""
    res = browser_ws.call("Target.attachToTarget",
                          {"targetId": target_id, "flatten": True})
    return Session(browser_ws, res["sessionId"])


def navigate(browser_ws: WS, page: Page, target_id: str, url: str) -> Page:
    """导航并自动重新挂载，返回可继续使用的 Page。"""
    try:
        page.call("Page.navigate", {"url": url})
    except RuntimeError:
        page = Page(reattach(browser_ws, target_id))
        page.call("Page.navigate", {"url": url})
    return page


# ---------------------------------------------------------------- 页面识别
# 是否允许人工介入（--manual）。默认关闭：被风控的号直接跳过，不卡住批量。
ALLOW_MANUAL = False
PENDING_HUMAN: list[dict] = []

CHECKPOINT_HINTS = ("checkpoints", "Confirm you're human", "security check",
                    "verification selfie", "two-factor", "Enter your code",
                    "confirm your identity", "We need to confirm",
                    "确认你是真人", "安全验证", "上传一张验证自拍", "人脸",
                    "确认你的身份", "两步验证",
                    # 日语
                    "本人確認", "セキュリティチェック", "あなたはロボットではありません",
                    "確認してください", "セルフィー", "二段階認証")
# 正常登录的邮箱验证码页（不是风控），要能区分出来
OTP_HINTS = ("输入安全码并登录", "安全码", "重发安全码", "试试其他方式",
             "Enter the code", "security code", "Didn't get the code",
             "Resend code", "Try another way",
             # 日语界面（出口 IP 在日本时 muse.ai 全站日文，实测）
             "コードを入力して登録してください", "コードを再送信",
             "このデバイスを記憶する", "コードが届かない",
             "認証コード", "確認コード")
CARD_HINTS = ("Add card", "Add a card", "card number", "Payment method",
              "add payment", "Billing", "添加银行卡", "添加卡片", "卡号",
              "付款方式", "添加付款", "账单")
LOGGED_IN_HINTS = ("New video", "Generate", "My library", "Log out",
                   "Sign out", "credits", "退出登录", "登出", "新视频",
                   "我的资料库", "额度", "发送消息")


def classify(page: Page) -> str:
    """判定页面状态。

    顺序要求：**绑卡必须最先判**。
    铁律是「遇到 Add card 立即中止且绝不填卡」。如果让 checkpoint（风控）
    先命中，走人工分支后返回 marked，日志里就看不出「其实出现过绑卡」，
    运维会以为是风控而不是付款页——这条事实不能丢。
    """
    url = page.url().lower()
    body = page.text(2500)
    low = body.lower()
    # 绑卡最高优先：URL 或文案命中付款/绑卡就直接中止，不给任何后续机会
    if "add card" in low or "/billing" in url or "checkout" in url:
        return "card"
    if any(h.lower() in low for h in CARD_HINTS):
        return "card"
    # 其次是风控：auth.meta.com/checkpoints 一定是风控，不管页面文字是什么
    if "/checkpoints" in url or "/recover/success" in url:
        return "checkpoint"
    if any(h.lower() in low for h in CHECKPOINT_HINTS):
        return "checkpoint"
    if any(h.lower() in low for h in OTP_HINTS):
        return "otp"
    # 登录卡片出现「登录或创建账户」说明还在登录前
    if ("登录或创建账户" in body or "手机号或邮箱" in body
            or "ログインまたはアカウントを作成" in body
            or "携帯電話番号またはメールアドレス" in body):
        return "login"
    if "muse.ai" in url and "auth.meta.com" not in url:
        if any(h.lower() in low for h in LOGGED_IN_HINTS):
            return "ok"
    return "unknown"


def session_cookies(ws: WS) -> dict[str, dict]:
    """只取 muse.ai 的 cookie（判定是否登录的唯一依据）。"""
    try:
        res = ws.call("Storage.getCookies", {})
    except RuntimeError:
        return {}
    out: dict[str, dict] = {}
    for c in res.get("cookies", []):
        domain = (c.get("domain") or "").lstrip(".")
        if "muse.ai" not in domain:
            continue
        name = c.get("name")
        if not name:
            continue
        try:
            exp = int(float(c.get("expires", -1)))
        except (TypeError, ValueError):
            exp = -1
        out[name] = {"value": c.get("value", ""), "expires": exp,
                     "httpOnly": bool(c.get("httpOnly"))}
    return out


def logged_in(ws: WS, ctx_id: str = "") -> bool:
    """有 hatch_sess 就是登录成功。

    实测：登录成功后页面常常还停在 www 首页的落地页（DOM 上没有
    「退出登录」之类字样），靠文字判定会漏。cookie 才是硬证据。
    """
    ck = read_context_cookies(ws, ctx_id) if ctx_id else session_cookies(ws)
    return all(n in ck for n in ESSENTIAL)


def read_context_cookies(ws: WS, ctx_id: str) -> dict[str, dict]:
    """只读指定 BrowserContext 的 muse.ai cookie。

    普通 Storage.getCookies 拿的是整个浏览器的 cookie 库，多号并行会串。

    读指定 context 失败时**必须报错，不能回退到全浏览器 cookie**：
    回退会把上一个号（或默认 context）的 hatch_sess 当成这个号的会话，
    结果是把 A 号的 cookie 写进 B 号标签，A 号当场作废。
    """
    params = {"browserContextId": ctx_id} if ctx_id else {}
    try:
        res = ws.call("Storage.getCookies", params)
    except RuntimeError as exc:
        if ctx_id:
            raise RuntimeError(
                f"读取账号独立上下文 cookie 失败，已中止以免串号：{exc}") from exc
        return session_cookies(ws)
    out: dict[str, dict] = {}
    for c in res.get("cookies", []):
        domain = (c.get("domain") or "").lstrip(".")
        if "muse.ai" not in domain:
            continue
        name = c.get("name")
        if not name:
            continue
        try:
            exp = int(float(c.get("expires", -1)))
        except (TypeError, ValueError):
            exp = -1
        out[name] = {"value": c.get("value", ""), "expires": exp,
                     "httpOnly": bool(c.get("httpOnly"))}
    return out


EMAIL_SELECTORS = [
    # 实测 muse.ai 日文页给的是 autocomplete="username webauthn"，
    # 精确等值匹配会漏 → 必须用 *=（包含）匹配。
    'document.querySelector(\'input[name="email"]\')',
    'document.querySelector(\'input[type="email"]\')',
    'document.querySelector(\'input[autocomplete*=username]\')',
    'document.querySelector(\'input[autocomplete*=email]\')',
    'document.querySelector(\'form input[type="text"]\')',
    'document.querySelector(\'input[inputmode="email"]\')',
    'document.querySelector(\'input[type="text"]\')',
    'document.querySelector(\'input\')',
]
CODE_SELECTORS = [
    'document.querySelector(\'input[name="_r_d_"]\')',
    'document.querySelector(\'input[autocomplete="one-time-code"]\')',
    'document.querySelector(\'input[autocomplete*=one-time-code]\')',
    'document.querySelector(\'input[inputmode="numeric"]\')',
    'document.querySelector(\'input[type="tel"]\')',
    'document.querySelector(\'form input[type="text"]\')',
    'document.querySelector(\'input[type="text"]\')',
]

# 提交按钮：必须真实鼠标点击。requestSubmit() 在 muse.ai 上被 React 吞掉，
# setter 写的值不触发 onChange，按钮一直 disabled:true。
SUBMIT_BUTTON_JS = (
    "(()=>{const f=document.querySelector('form');"
    "if(f){const b=f.querySelector('button[type=submit]')"
    "||Array.from(f.querySelectorAll('button')).find(x=>x.offsetParent!==null);"
    "if(b)return b;}"
    "return Array.from(document.querySelectorAll('button'))"
    ".find(x=>x.offsetParent!==null&&x.getBoundingClientRect().width>150)||null;})()"
)
CODE_SELECTORS = [
    "document.querySelector('input[name=\"_r_d_\"]')",
    "document.querySelector('input[autocomplete=\"one-time-code\"]')",
    "document.querySelector('input[inputmode=\"numeric\"]')",
    "Array.from(document.querySelectorAll('input')).find(e=>"
    "/验证码|code/i.test(e.placeholder||''))",
    "document.querySelector('input[type=\"text\"]')",
    "document.querySelector('input')",
]


def try_type(page: Page, selectors: list[str], value: str) -> bool:
    for sel in selectors:
        if page.ev(f"!!{sel}"):
            if page.type_into(sel, value):
                return True
    return False


def _otp_page(page: Page) -> bool:
    """结构判据：存在 one-time-code / numeric 输入框就是验证码页。

    日语/英语/中文界面文案全不一样，靠文字匹配会漏；DOM 结构最稳。
    """
    try:
        expr = (
            "!!(document.querySelector('input[autocomplete*=one-time-code]')"
            " || !!document.querySelector('input[inputmode=\"numeric\"]')"
            " || !!document.querySelector('input[name=\"_r_d_\"]'))"
        )
        return bool(page.ev(expr))
    except Exception:  # noqa: BLE001
        return False


def click_submit(page: Page, timeout: float = 8.0) -> bool:
    """真实鼠标点击表单提交按钮（不依赖按钮文案语言）。

    实测：muse.ai 的 React 表单 requestSubmit() 无效，且按钮在输入生效前
    是 disabled:true。这里先等按钮解除 disabled，再坐标点击。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        pos = page.ev(
            "(()=>{const e=" + SUBMIT_BUTTON_JS + ";"
            "if(!e||e.disabled)return null;"
            "e.scrollIntoView({block:'center'});"
            "const r=e.getBoundingClientRect();"
            "if(r.width<=0||r.height<=0)return null;"
            "return [r.x+r.width/2, r.y+r.height/2];})()")
        if pos:
            page.click(pos[0], pos[1])
            return True
        time.sleep(0.3)
    return False


_OTP_CONFIRMING_HINTS = ("正在确认", "确认中", "正在验证", "验证中",
                         "verifying", "confirming", "checking")


def _otp_auto_submitting(page: Page, code: str = "") -> bool:
    """6 位安全码填满后 muse.ai 会自动提交，按钮保持 disabled。

    实测（2026-12-30）：输入框是 input[autocomplete="one-time-code"]，
    敲满 6 位后页面立刻显示「正在确认安全码…」，提交按钮始终 disabled:true。
    此时再等按钮可点必然超时，会把已经成功的登录误判成
    「验证码确认按钮不可点」。判据：输入框已填满 + 页面出现确认中文案。
    """
    try:
        body = (page.text(1200) or "").lower()
        if not any(h in body for h in _OTP_CONFIRMING_HINTS):
            return False
        filled = page.ev(
            "(()=>{const e=document.querySelector("
            "'input[autocomplete*=one-time-code],input[inputmode=\"numeric\"]');"
            "return e?String(e.value||'').trim().length:0;})()")
        return int(filled or 0) >= 6
    except Exception:  # noqa: BLE001
        return False


def wait_state(page: Page, targets: tuple[str, ...], timeout: float = 20) -> str:
    """轮询页面状态直到命中期望之一（页面跳转有延迟，不能只采样一次）。"""
    deadline = time.time() + timeout
    last = "unknown"
    while time.time() < deadline:
        try:
            last = classify(page)
        except Exception:  # noqa: BLE001
            time.sleep(1)
            continue
        if last in targets:
            return last
        time.sleep(1)
    return last


def click_button(page: Page, labels: list[str]) -> bool:
    all_labels = list(labels) + ["继续", "登录", "下一步", "确定", "提交",
                                 "验证", "确认"]
    js = ("(()=>{const t=" + json.dumps(all_labels) + ";"
          "const els=Array.from(document.querySelectorAll("
          "'button,[role=button],a,input[type=submit]'));"
          "for(const e of els){const s=(e.innerText||'').trim().toLowerCase();"
          "if(!s||e.offsetParent===null)continue;"
          "for(const x of t){if(s===x||s.includes(x))return e;}}"
          "return null;})()")
    # 真实鼠标点击：React 会忽略脚本合成的 click()
    pos = page.ev(f"(()=>{{const e={js};if(!e)return null;"
                  "e.scrollIntoView({block:'center'});"
                  "const r=e.getBoundingClientRect();"
                  "return [r.x+r.width/2, r.y+r.height/2,"
                  "document.elementFromPoint(r.x+r.width/2,"
                  "r.y+r.height/2)===e||e.contains(document.elementFromPoint("
                  "r.x+r.width/2,r.y+r.height/2))];})()")
    if not pos:
        return False
    page.click(pos[0], pos[1])
    if not pos[2]:
        # 坐标被遮挡时退回 JS click
        page.js_click(js)
    return True


def wait_login_form(page: Page, timeout: float = 30) -> bool:
    """等登录卡片渲染出来（输入框出现）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for sel in EMAIL_SELECTORS:
            if page.ev(f"!!{sel}"):
                return True
        time.sleep(1)
    return False


def human_wait(page: Page, note: str, timeout: int = 600) -> str:
    """停下来等人在可见窗口里手动操作，直到页面变成 ok / card。"""
    if not ALLOW_MANUAL:
        return "marked"
    say()
    say("  " + "!" * 62)
    say(f"  {note}")
    say("  请在已弹出的 Chrome 窗口里手动完成，脚本会自动继续…")
    say("  " + "!" * 62)
    deadline = time.time() + timeout
    last = 0.0
    while time.time() < deadline:
        state = classify(page)
        if state in ("ok", "card"):
            return state
        if time.time() - last > 15:
            last = time.time()
            say(f"    仍在等待… 当前页面：{page.url()[:90]}")
        time.sleep(3)
    return "timeout"


# 「改用密码登录」按钮的文案（卡网教程原话是 Enter password instead）
PASSWORD_SWITCH_LABELS = [
    "enter password instead", "use password instead", "password instead",
    "改用密码登录", "使用密码登录", "用密码", "密码登录",
]
PASSWORD_SELECTORS = [
    'document.querySelector(\'input[name="pass"]\')',
    'document.querySelector(\'input[type="password"]\')',
    'document.querySelector(\'input[autocomplete="current-password"]\')',
    'document.querySelector(\'input[autocomplete="new-password"]\')',
]


def switch_to_password(page: Page) -> bool:
    """把「输入验证码」页面切到「输入密码」。

    卡网的号是「邮箱 + 密码」直登，不需要接码。muse.ai 在提交邮箱后
    默认给验证码页，但页面上有一行「Enter password instead」。
    找不到这行、密码框也没出现，就返回 False，交回验证码流程。
    """
    if any(page.ev(f"!!{s}") for s in PASSWORD_SELECTORS):
        return True
    for label in PASSWORD_SWITCH_LABELS:
        if click_button(page, [label]):
            time.sleep(1.2)
            if any(page.ev(f"!!{s}") for s in PASSWORD_SELECTORS):
                return True
    return any(page.ev(f"!!{s}") for s in PASSWORD_SELECTORS)


def login_with_password(page: Page, ws: WS, password: str, ctx_id: str) -> dict:
    """在已切到密码页的界面上填密码提交。"""
    if not try_type(page, PASSWORD_SELECTORS, password):
        return {"status": "fail", "note": "找不到密码输入框"}
    say("  → 填入密码并提交")
    page.submit_form()
    # 密码登录通常比验证码快，用轮询代替死等
    deadline = time.time() + 25
    while time.time() < deadline:
        state = classify(page)
        if state == "card":
            return {"status": "card", "note": "出现绑卡页面，已中止"}
        if state == "checkpoint":
            state = human_wait(page, "需要人工过验证（人机验证/自拍）")
            if state == "card":
                return {"status": "card", "note": "出现绑卡页面，已中止"}
            if state == "marked":
                return {"status": "marked",
                        "note": f"被 Meta 标记风控（{page.url()[:60]}）"}
            if state != "ok":
                return {"status": "fail", "note": "人工验证未通过"}
            return {"status": "ok", "note": "人工过验证后登录"}
        if logged_in(ws, ctx_id):
            # 登录成功也要再确认一次不是绑卡页
            if classify(page) == "card":
                return {"status": "card", "note": "登录后出现绑卡页面，已中止"}
            return {"status": "ok", "note": "密码登录成功"}
        time.sleep(1.0)
    return {"status": "fail", "note": f"密码登录未完成（{page.url()[:70]}）"}


def login_one(page: Page, email: str, code_url: str, ws: WS,
              geo: dict | None = None, ctx_id: str = "",
              password: str = "") -> dict:
    """跑单个账号的登录流程。返回 {'status': ok|card|fail, 'note': str}。

    有 password 时优先走密码直登，失败再退回验证码；没有 password
    就是原来的纯验证码流程。
    """
    # 页面可能已经由 new_isolated_page 用 createTarget(url=SITE) 打开。
    # 已经在 muse.ai 上就不再重复导航（实测 Page.navigate 会阻塞约 3.9 秒）。
    cur = ""
    try:
        cur = page.url() or ""
    except Exception:  # noqa: BLE001
        cur = ""
    if "muse.ai" not in cur:
        say(f"  → 打开 {SITE}")
        page.call("Page.navigate", {"url": SITE})
        time.sleep(2)
    else:
        say(f"  → 已在 {SITE}，跳过重复导航")
    page.ensure_focus()
    # 等页面真正就绪，而不是死等固定秒数。
    # 注意：createTarget(url=...) 刚返回时页面可能还停在 about:blank，
    # 此时 readyState 已经是 complete，只看它会导致提前放行。
    # 必须同时确认 URL 已经落到 muse.ai。
    deadline = time.time() + 25
    while time.time() < deadline:
        try:
            if page.ev("document.readyState") == "complete" and \
                    "muse.ai" in (page.url() or ""):
                break
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.3)
    # 只在页面**还没对齐过**时才补。new_isolated_page 已经调用过 apply_geo 时
    # 绝不能再来一次：Network.setUserAgentOverride 会让页面重新导航，
    # 刚渲染出来的登录表单会被冲掉，表现为「登录表单没出现」。
    if geo and not page.geo_applied:
        got = page.apply_geo(geo.get("tz", ""), geo.get("locale", ""))
        if got:
            say(f"  → 指纹对齐：{got}")
    elif geo:
        say("  → 指纹已对齐（复用上一步设置，不重复下发 UA 覆盖）")

    # 已经登录过就直接收——但必须先排除绑卡页。
    # Meta 系产品在登录成功后常常紧接着弹付款引导，只看 cookie 会把
    # 「已登录 + 正弹绑卡」当成成功入池上传。
    if logged_in(ws, ctx_id):
        if classify(page) == "card":
            return {"status": "card", "note": "已是登录态但出现绑卡页面，已中止"}
        return {"status": "ok", "note": "已是登录态"}

    if not wait_login_form(page, 12):
        # 首页可能只有「登录」按钮，点开登录卡片
        click_button(page, ["log in", "sign in"])
        wait_login_form(page, 8)
    if not wait_login_form(page, 20):
        return {"status": "fail", "note": "登录表单没出现"}

    # 提交邮箱之前先记下邮箱里「当前最新的一封验证码」。
    # 之后只要码没变，就说明新邮件还没到——比拿收到的邮件时间戳
    # 和本机时钟比更可靠（取码站时钟实测会快 2 小时）。
    baseline = ""
    if code_url:
        try:
            baseline = fetch_code(email, code_url).get("code") or ""
        except Exception:  # noqa: BLE001
            baseline = ""
        if baseline:
            say(f"  → 当前最新验证码（旧）：{baseline[:2]}****，等新邮件")

    if not try_type(page, EMAIL_SELECTORS, email):
        return {"status": "fail", "note": "找不到邮箱输入框"}
    say(f"  → 填入邮箱 {email}")
    # 必须真实鼠标点击：requestSubmit() 在 muse.ai 上被 React 吞掉，
    # 且按钮未解锁时 disabled:true，脚本点击无效（实测）。
    if not click_submit(page, 6):
        return {"status": "fail", "note": "邮箱提交按钮不可点"}
    # 提交后立刻轮询状态，通常 2-3 秒就进入下一步，不必死等 6 秒
    wait_state(page, ("ok", "card", "checkpoint", "otp", "login"), 10)

    # 两轮：邮箱提交 → 验证码提交。风控页随时可能出现，每轮都检查。
    for stage in ("email", "otp", "otp"):
        state = wait_state(page, ("ok", "card", "checkpoint", "otp"), 20)
        if state == "card":
            return {"status": "card", "note": "出现绑卡页面，已中止"}
        if state == "checkpoint":
            state = human_wait(page, "需要人工过验证（人机验证/自拍）")
            if state == "card":
                return {"status": "card", "note": "出现绑卡页面，已中止"}
            if state == "marked":
                return {"status": "marked",
                        "note": f"被 Meta 标记风控（{page.url()[:60]}）"}
            if state != "ok":
                return {"status": "fail", "note": "人工验证未通过"}
            return {"status": "ok", "note": "人工过验证后登录"}
        if state == "ok" or logged_in(ws, ctx_id):
            if classify(page) == "card":
                return {"status": "card", "note": "登录后出现绑卡页面，已中止"}
            return {"status": "ok", "note": "登录成功"}
        if state != "otp" and _otp_page(page):
            state = "otp"
        if state != "otp":
            if stage == "email":
                continue
            time.sleep(3)
            continue

        # 有密码的号优先走「改用密码登录」，避免等邮件。
        # 卡网的号是邮箱+密码直登，验证码只是二次校验的备用手段。
        if password and stage != "email":
            if switch_to_password(page):
                say("  → 已切到密码登录")
                res = login_with_password(page, ws, password, ctx_id)
                if res["status"] == "ok":
                    return res
                if res["status"] in ("card", "marked"):
                    return res
                say(f"  ⚠ 密码登录未成功（{res['note']}），改走验证码")
            elif stage == "otp" and not code_url:
                return {"status": "fail", "note": "密码框没出现且没有取码网址"}

        say("  → 等待邮箱验证码")
        try:
            code = wait_code(email, code_url, time.time(), baseline=baseline)
        except Exception as exc:  # noqa: BLE001
            return {"status": "fail", "note": f"取码失败：{exc}"}
        if not try_type(page, CODE_SELECTORS, code):
            return {"status": "fail", "note": "找不到验证码输入框"}
        # 6 位码填满后 muse.ai 会自动提交（按钮保持 disabled，页面显示
        # 「正在确认安全码…」）。这时不能再等按钮可点，否则必然误报失败。
        if not _otp_auto_submitting(page, code) and not click_submit(page, 8):
            if not _otp_auto_submitting(page, code):
                return {"status": "fail", "note": "验证码确认按钮不可点"}
        # 轮询代替固定 8 秒：登录成功通常 2-4 秒内 cookie 就到位
        poll_deadline = time.time() + 8
        while time.time() < poll_deadline:
            if classify(page) == "card":
                return {"status": "card", "note": "登录后出现绑卡页面，已中止"}
            if logged_in(ws, ctx_id):
                if classify(page) == "card":
                    return {"status": "card", "note": "登录后出现绑卡页面，已中止"}
                return {"status": "ok", "note": "登录成功"}
            time.sleep(0.8)

    # 兜底：再等一会儿，可能还在跳转
    poll_deadline = time.time() + 8
    while time.time() < poll_deadline:
        if classify(page) == "card":
            return {"status": "card", "note": "登录后出现绑卡页面，已中止"}
        if logged_in(ws, ctx_id):
            if classify(page) == "card":
                return {"status": "card", "note": "登录后出现绑卡页面，已中止"}
            return {"status": "ok", "note": "登录成功"}
        time.sleep(0.8)
    state = classify(page)
    if state == "ok" or logged_in(ws, ctx_id):
        if state == "card" or classify(page) == "card":
            return {"status": "card", "note": "出现绑卡页面，已中止"}
        return {"status": "ok", "note": "登录成功"}
    if state == "card":
        return {"status": "card", "note": "出现绑卡页面，已中止"}
    if state == "checkpoint":
        return {"status": "marked", "note": f"风控（{page.url()[:60]}）"}
    return {"status": "fail", "note": f"未识别登录结果（{page.url()[:80]}）"}


# ---------------------------------------------------------------- 主流程
RESULT_PATH = os.path.join(os.path.dirname(PROFILE_DIR), "import-result.json")


def save_result(results: list[dict], note: str = "") -> None:
    """增量原子写：先写临时文件再 os.replace，任何时刻断电/崩溃都不留半截文件。

    以前是脚本跑完统一 json.dump 覆盖写，跑到第 18 个崩掉时，
    import-result.json 会被截成 0 字节，前面成功的号全部没有记录，
    断点续跑也无从谈起。现在每处理完一个号就落盘一次。
    """
    tmp = RESULT_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, RESULT_PATH)   # 同分区原子替换
    except Exception:  # noqa: BLE001
        try:
            os.remove(tmp)
        except OSError:
            pass
    if note:
        say(f"    （{note}）")


def load_done_emails() -> set[str]:
    """读回上次的明细，用于 --resume 跳过已经成功的号。"""
    try:
        with open(RESULT_PATH, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        return set()
    done = set()
    for item in old if isinstance(old, list) else []:
        if item.get("status") == "ok" and item.get("email"):
            done.add(str(item["email"]).lower())
    return done


def detect_system_proxy() -> str:
    """读 Windows 系统代理（Clash/v2ray 等常见 127.0.0.1:7890）。"""
    try:
        import winreg
    except ImportError:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion"
                            r"\Internet Settings") as k:
            enable = winreg.QueryValueEx(k, "ProxyEnable")[0]
            server = winreg.QueryValueEx(k, "ProxyServer")[0]
    except OSError:
        return ""
    if not enable or not server:
        return ""
    server = str(server).strip()
    if "=" in server:                     # http=..;https=.. 形式
        parts = dict(p.split("=", 1) for p in server.split(";") if "=" in p)
        server = parts.get("https") or parts.get("http") or ""
    if not server:
        return ""
    if "://" not in server:
        server = "http://" + server
    return server


def probe_exit_geo(proxy: str = "") -> dict:
    """探测出口 IP 的地区，用来对齐时区/语言。

    为什么必须对齐：浏览器时区是 Asia/Shanghai、语言 zh-CN，而出口 IP 在
    日本或美国，这三个信号互相矛盾，是最容易被风控抓的破绽。
    """
    handlers: list = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy,
                                                     "https": proxy}))
    op = urllib.request.build_opener(*handlers)
    url = ("http://ip-api.com/json/?fields=status,country,countryCode,"
           "regionName,city,timezone,isp,org,query")
    for _ in range(3):
        try:
            with op.open(url, timeout=15) as r:
                d = json.load(r)
            if d.get("status") == "success":
                return d
        except Exception:  # noqa: BLE001
            time.sleep(1)
    return {}


# 出口地区 → (时区, 语言)
GEO_LOCALE = {
    "JP": ("Asia/Tokyo", "ja-JP"),
    # 美国跨多个时区，不能一律按纽约算。按探测到的城市细化；
    # 时区与 IP 所在城市对不上，本身就是一条可疑信号。
    "US": ("America/New_York", "en-US"),   # 兜底：东部
    "GB": ("Europe/London", "en-GB"),
    "DE": ("Europe/Berlin", "de-DE"),
    "SG": ("Asia/Singapore", "en-SG"),
    "HK": ("Asia/Hong_Kong", "zh-HK"),
    "TW": ("Asia/Taipei", "zh-TW"),
    "KR": ("Asia/Seoul", "ko-KR"),
}

# 美国按城市细化时区（城市名小写匹配探测结果）
US_CITY_TZ = {
    "phoenix": "America/Phoenix",
    "los angeles": "America/Los_Angeles",
    "san francisco": "America/Los_Angeles",
    "san jose": "America/Los_Angeles",
    "santa clara": "America/Los_Angeles",
    "seattle": "America/Los_Angeles",
    "san diego": "America/Los_Angeles",
    "las vegas": "America/Los_Angeles",
    "portland": "America/Los_Angeles",
    "denver": "America/Denver",
    "salt lake city": "America/Denver",
    "chicago": "America/Chicago",
    "dallas": "America/Chicago",
    "houston": "America/Chicago",
    "austin": "America/Chicago",
    "new york": "America/New_York",
    "newark": "America/New_York",
    "boston": "America/New_York",
    "washington": "America/New_York",
    "miami": "America/New_York",
    "atlanta": "America/New_York",
    "ashburn": "America/New_York",
}


# ---------------------------------------------------------------- 指纹隔离
# 注入到每个页面、在站点脚本之前执行。
# 目标不是"随机"，而是"同一账号每次稳定、不同账号之间互不相同"：
# 指纹每次刷新都变，比固定指纹更容易被判定为自动化。
FP_SCRIPT = r"""
(() => {
  const SEED = __SEED__;
  const h = (s) => { let x = 2166136261 >>> 0;
    for (let i = 0; i < s.length; i++) { x ^= s.charCodeAt(i); x = Math.imul(x, 16777619) >>> 0; }
    return x >>> 0; };
  const pick = (arr, salt) => arr[h(SEED + "|" + salt) % arr.length];

  // 1) hardwareConcurrency / deviceMemory：按真实机型**成套**挑，不要各自独立抽。
  //    独立抽会抽出「4 核 + 8GB + 独显」这种现实里几乎不存在的组合。
  //    这里以整机配置为单位，抽中哪一组就两个字段一起用。
  const machines = [
    [8, 8],    // 轻薄本入门
    [8, 16],   // 轻薄本主流
    [12, 16],  // 高性能轻薄本
    [12, 32],  // 游戏本
    [16, 32],  // 台式工作站
  ];
  const machine = pick(machines, "machine");
  const cores = machine[0];
  const mem = machine[1];
  const def = (obj, key, val) => {
    try { Object.defineProperty(obj, key, { get: () => val, configurable: true }); } catch (e) {}
  };
  def(Navigator.prototype, "hardwareConcurrency", cores);
  def(Navigator.prototype, "deviceMemory", mem);

  // 2) canvas：toDataURL / getImageData 双出口都掺入种子相关的像素
  const cvSeed = h(SEED + "|canvas");
  const cvNoise = (cvSeed % 200) + 20;          // 20..219，扰动量足够大
  const cvX = (cvSeed >>> 3) % 128;
  const cvY = (cvSeed >>> 11) % 128;
  const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
  const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
  const origPutImageData = CanvasRenderingContext2D.prototype.putImageData;
  const stamp = (canvas) => {
    try {
      if (!canvas || canvas.width < 8 || canvas.height < 8) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      // 改一小块（不是单像素）：单像素会被 PNG 的滤波/压缩吃掉，
      // 表现在 toDataURL 上就是哈希不变。改成 2x2 块才稳定可见。
      const id = origGetImageData.call(ctx, cvX % canvas.width,
                                       cvY % canvas.height, 2, 2);
      if (!id || !id.data || !id.data.length) return;
      for (let i = 0; i < id.data.length; i += 4) {
        id.data[i] = (id.data[i] + cvNoise + 256) % 256;
        id.data[i + 1] = (id.data[i + 1] + cvNoise + 256) % 256;
        id.data[i + 2] = (id.data[i + 2] + (cvNoise * 2) + 256) % 256;
        // 关键：透明像素改 RGB 等于没改 —— PNG 会把 alpha=0 的 RGB 丢掉，
        // 表现在哈希上就是"怎么改都不变"。必须让它不透明。
        id.data[i + 3] = 255;
      }
      origPutImageData.call(ctx, id, cvX % canvas.width, cvY % canvas.height);
    } catch (e) {}
  };
  HTMLCanvasElement.prototype.toDataURL = function (...a) {
    stamp(this);
    return origToDataURL.apply(this, a);
  };
  // 读像素的指纹脚本也必须看到扰动后的值
  CanvasRenderingContext2D.prototype.getImageData = function (x, y, w, h) {
    stamp(this.canvas.resize ? this.canvas : this.canvas);
    return origGetImageData.call(this, x, y, w, h);
  };

  // 3) WebGL：只统一 vendor 与 renderer 的**前缀**，绝不伪造成别的型号。
  //
  // 曾经的写法是把 renderer 改成「AMD Radeon RX 580」，但同一个 context 下
  // getSupportedExtensions() / MAX_TEXTURE_SIZE / ALIASED_* / getShaderPrecisionFormat
  // 仍是本机真实显卡的值。结果是「声称 AMD，硬件参数全是 Intel」——这种
  // 自相矛盾比不伪装更容易被指纹一致性检测咬住。
  //
  // 现在的策略：保留真实型号与全部真实参数，只显式提供 debug_renderer_info 扩展，
  // 让 vendor/renderer 可被读取（部分真实浏览器默认隐藏），保持整套参数自洽。
  const patchGL = (proto) => {
    if (!proto) return;
    const origGetParameter = proto.getParameter;
    const origGetExt = proto.getSupportedExtensions;
    const origGetExtOne = proto.getExtension;
    // 确保 WEBGL_debug_renderer_info 可获取，返回真实值而非伪造值
    proto.getExtension = function (name) {
      const r = origGetExtOne.call(this, name);
      if (r) return r;
      if (name === "WEBGL_debug_renderer_info") {
        return { UNMASKED_VENDOR_WEBGL: 37445, UNMASKED_RENDERER_WEBGL: 37446 };
      }
      return r;
    };
    proto.getParameter = function (p) {
      try {
        if (p === 37445 || p === 37446) {
          // 回落到真实值，不做替换
          return origGetParameter.call(this, p);
        }
      } catch (e) {}
      return origGetParameter.call(this, p);
    };
  };
  patchGL(window.WebGLRenderingContext && WebGLRenderingContext.prototype);
  patchGL(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype);

  // 4) window.chrome.runtime：真实 Chrome 一定存在这个对象。
  //    实测本机走 CDP 时 window.chrome 存在但 chrome.runtime 是 undefined，
  //    页面一句 typeof window.chrome.runtime 就能看出来。这里补成空壳，
  //    只提供真机上始终存在的字段，不伪造任何可被调用出结果的能力。
  try {
    if (window.chrome && !window.chrome.runtime) {
      window.chrome.runtime = {
        id: undefined,
        connect: function () { throw new Error("Could not establish connection."); },
        sendMessage: function () { throw new Error("Could not establish connection."); },
        onConnect: { addListener: function () {}, removeListener: function () {},
                     hasListener: function () { return false; } },
        onMessage: { addListener: function () {}, removeListener: function () {},
                     hasListener: function () { return false; } },
      };
    }
  } catch (e) {}

  // 5) 音频指纹：轻微扰动
  const auNoise = (h(SEED + "|audio") % 100) / 1e7;
  const origGetFloat = AnalyserNode.prototype.getFloatFrequencyData;
  AnalyserNode.prototype.getFloatFrequencyData = function (arr) {
    origGetFloat.call(this, arr);
    for (let i = 0; i < arr.length; i++) arr[i] += auNoise;
  };
})();
"""


def fingerprint_script(seed: str) -> str:
    return FP_SCRIPT.replace("__SEED__", json.dumps(seed))


def wait_ready(page: Page, timeout: float = 25) -> bool:
    """等到页面真正就绪：readyState=complete 且 URL 已落在目标站点。

    只看 readyState 不够——createTarget(url=...) 刚返回时页面还停在
    about:blank，它的 readyState 也已经是 complete。
    setUserAgentOverride 触发的重新导航同样需要重新等一次。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if page.ev("document.readyState") == "complete" and \
                    "muse.ai" in (page.url() or ""):
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.3)
    return False


def new_isolated_page(ws: WS, seed: str, url: str = "", geo: dict | None = None
                      ) -> tuple[Page, str, str]:
    """开一个独立 BrowserContext（隔离 cookie/存储）+ 注入账号专属指纹。

    为什么要独立 context：同一个浏览器里多个号共用 cookie 库，
    Storage.clearCookies 又会把上一个号刚抓到的会话一起清掉。

    时区/语言在这里就对齐，而不是等 login_one 再补。apply_geo 以前只在
    login_one 调用，任何绕过它的路径（探活、复查）都会带着真实时区裸奔。

    url 直接交给 createTarget 而不是建 about:blank 再 Page.navigate：
    实测 createTarget(url=...) 约 0.02 秒，Page.navigate 要阻塞约 3.9 秒，
    而且 about:blank 上的注入不生效（addScript 只对后续导航起作用），
    直接带 URL 就没有「裸奔窗口」。
    """
    ctx = ws.call("Target.createBrowserContext", {"disposeOnDetach": False})
    ctx_id = ctx.get("browserContextId", "")
    created = ws.call("Target.createTarget", {"url": url or "about:blank",
                                              "browserContextId": ctx_id})
    tid = created["targetId"]
    page = Page(ws, target_id=tid, ctx_id=ctx_id)
    page.ensure_focus()
    try:
        page.call("Page.enable", {})
        page.call("Page.addScriptToEvaluateOnNewDocument",
                  {"source": fingerprint_script(seed)})
    except RuntimeError:
        pass
    if geo:
        got = page.apply_geo(geo.get("tz", ""), geo.get("locale", ""))
        if got:
            say(f"  → 指纹对齐：{got}")
            # setUserAgentOverride 会让页面重新导航，必须等它重新渲染完，
            # 否则调用方一上来就去等登录表单，会撞在空白/加载中的页面上。
            wait_ready(page, timeout=25)
    return page, tid, ctx_id

def start_browser(chrome: str, port: int, proxy: str = "") -> subprocess.Popen:
    os.makedirs(PROFILE_DIR, exist_ok=True)
    cmd = [
        chrome,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={PROFILE_DIR}",
        "--no-first-run", "--no-default-browser-check",
        # 不要加 --disable-blink-features=AutomationControlled：
        # 实测 Chrome 159 已不认这个开关，会弹「不受支持的命令行标记」提示条，
        # 反而把自动化暴露给页面；而 navigator.webdriver 本来就已是 false
        # （只有 --enable-automation 才会置 true），加不加结果一样。
        "--lang=zh-CN",
        # --proxy-server 只代理 HTTP/TCP，不代理 WebRTC 的 UDP。
        # 不加这条时，页面的 STUN 请求会从真实公网出口发出，把本机真实 IP
        # 直接送到 muse.ai（实测泄漏中国联通地址），而 HTTP 却走代理，
        # 形成「HTTP 在 A 国、WebRTC 在 B 国」的强矛盾信号。
        # 实测：带 --force- 前缀的同名参数无效，必须用这个不带前缀的写法。
        "--webrtc-ip-handling-policy=disable_non_proxied_udp",
    ]
    if proxy:
        cmd.append(f"--proxy-server={proxy}")
        cmd.append("--proxy-bypass-list=<-loopback>")
    cmd += ["--new-window", SITE]
    # 独立进程组：脚本退出后浏览器继续活着（窗口别关，下次还能复用设备信任）
    kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                    "stdin": subprocess.DEVNULL}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED | NEW_GROUP
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def browser_alive(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version",
                                    timeout=2) as r:
            return bool(json.load(r).get("webSocketDebuggerUrl"))
    except Exception:  # noqa: BLE001
        return False


def close_stale_tabs(ws: WS, keep: int = 1) -> None:
    """关掉上次遗留的标签页。

    不关会串号：上一个号停在 auth.meta.com/checkpoints 时，
    下一个号新开页面直接继承同一站点会话，看起来像「登录表单没出现」。
    """
    targets = ws.call("Target.getTargets", {})
    pages = [t for t in targets.get("targetInfos", []) if t.get("type") == "page"]
    for t in pages[keep:]:
        try:
            ws.call("Target.closeTarget", {"targetId": t["targetId"]})
        except RuntimeError:
            pass


def clear_all_cookies(ws: WS) -> int:
    """清空浏览器全部 cookie，保证每个账号从零开始。"""
    try:
        ws.call("Storage.clearCookies", {})
    except RuntimeError:
        try:
            ws.call("Network.clearBrowserCookies", {})
        except RuntimeError:
            return 0
    try:
        left = len(ws.call("Storage.getCookies", {}).get("cookies", []))
    except RuntimeError:
        left = 0
    return left


def main() -> int:
    init_console()
    ap = argparse.ArgumentParser(description="muse2api 卡密批量开户")
    ap.add_argument("--file", default="", help="卡密文本文件路径")
    ap.add_argument("--text", default="", help="直接给卡密文本")
    ap.add_argument("--base", default=os.environ.get("MUSE2API_BASE", ""))
    ap.add_argument("--key", default=os.environ.get("MUSE2API_KEY", ""))
    ap.add_argument("--label-prefix", default="muse", help="账号标签前缀")
    ap.add_argument("--port", type=int, default=CDP_PORT)
    ap.add_argument("--dry-run", action="store_true", help="只解析卡密，不登录")
    ap.add_argument("--manual", action="store_true",
                    help="遇到风控时停在窗口里等你手动处理（默认直接跳过）")
    ap.add_argument("--chrome", default="", help="指定浏览器可执行文件")
    ap.add_argument("--limit", type=int, default=0,
                    help="本次最多处理几个号（0=全部）。用来防止一次性烧光所有号")
    ap.add_argument("--resume", action="store_true",
                    help="断点续跑：跳过 import-result.json 里已成功的号")
    args = ap.parse_args()

    global ALLOW_MANUAL
    ALLOW_MANUAL = bool(args.manual)

    raw = args.text
    if args.file:
        with open(args.file, "r", encoding="utf-8-sig", errors="replace") as f:
            raw += "\n" + f.read()
    cards = parse_cards(raw)
    if not cards:
        say("✗ 没解析到任何卡密。格式应为：邮箱----密码/取码网址")
        return 2
    total_parsed = len(cards)
    if args.limit and args.limit > 0:
        if total_parsed > args.limit:
            say(f"⚠ --limit {args.limit}：共解析到 {total_parsed} 个，"
                f"本次只处理前 {args.limit} 个（剩下 {total_parsed - args.limit} 个保留）")
        cards = cards[:args.limit]
    if args.resume:
        done = load_done_emails()
        if done:
            before = len(cards)
            kept = [c for c in cards if c["email"].lower() not in done]
            skipped = before - len(kept)
            if skipped:
                say(f"↻ --resume：跳过 {skipped} 个已成功的号，"
                    f"剩 {len(kept)} 个待处理")
            cards = kept
            if not cards:
                say("✓ 全部号都已导入完成，无需再跑")
                return 0
    say(f"解析到 {total_parsed} 个账号，本次处理 {len(cards)} 个：")
    for c in cards:
        cred = "密码" if c.get("password") else ("取码" if c["code_url"] else "无凭据")
        say(f"  · {c['email']}（{cred}）" +
            (f"（邀请码 {c['invite']}）" if c["invite"] else ""))
    if args.dry_run:
        return 0

    if not args.base or not args.key:
        say()
        say("✗ 缺少 --base / --key（也可用环境变量 MUSE2API_BASE / MUSE2API_KEY）")
        return 2

    chrome = args.chrome or find_chrome()
    if not chrome:
        say("✗ 没找到 Chrome / Edge")
        return 3
    say(f"\n浏览器：{chrome}")
    say(f"配置目录：{PROFILE_DIR}（常驻，下次复用可累积设备信任）\n")

    proxy = detect_system_proxy()
    if proxy:
        say(f"使用系统代理：{proxy}\n")

    geo: dict = {}
    info = probe_exit_geo(proxy)
    if info:
        cc = info.get("countryCode") or ""
        tz, loc = GEO_LOCALE.get(cc, ("", ""))
        # 美国跨 4 个时区，按探测到的城市细分，避免「IP 在凤凰城、
        # 浏览器时区报纽约」这种明显错配。
        if cc == "US":
            city = (info.get("city") or "").strip().lower()
            for name, city_tz in US_CITY_TZ.items():
                if name in city or city in name:
                    tz = city_tz
                    break
        say(f"出口 IP：{info.get('query')} / {info.get('country')} "
            f"{info.get('city') or ''} / {info.get('isp')}")
        if tz:
            geo = {"tz": tz, "locale": loc}
            say(f"指纹对齐目标：{tz} + {loc}\n")
        else:
            say(f"（{cc} 未在映射表内，跳过指纹对齐）\n")

    if browser_alive(args.port):
        say("复用已打开的浏览器（调试端口已在监听）\n")
    else:
        start_browser(chrome, args.port, proxy)
        time.sleep(1.5)
    ws = None
    results: list[dict] = []
    try:
        ws = WS(wait_cdp(args.port, 45))
        close_stale_tabs(ws)
        clear_all_cookies(ws)
        ok = card = fail = marked = unverified = 0
        for idx, item in enumerate(cards, 1):
            email, code_url = item["email"], item["code_url"]
            # 一个号一个独立 BrowserContext：cookie/存储彻底隔离，
            # 也不再需要 clear_all_cookies（那会把刚抓到的会话清掉）。
            seed = f"{email}|{item.get('invite') or ''}"
            say("=" * 66)
            say(f"[{idx}/{len(cards)}] {email}")
            # 直接带 URL 建标签页：省掉 about:blank 阶段（注入不生效的窗口）
            # 和一次阻塞式 navigate（实测 3.9 秒）。
            page, tid, ctx_id = new_isolated_page(ws, seed, url=SITE, geo=geo)
            try:
                r = login_one(page, email, code_url, ws, geo, ctx_id,
                              password=item.get("password") or "")
            except Exception as exc:  # noqa: BLE001
                r = {"status": "fail", "note": f"异常：{exc}"}

            if r["status"] == "ok":
                # 登录成功 ≠ 会话已完全落地：OIDC 回调后 muse.ai 还要再发一轮
                # hatch_vml / __Host-hatch_one_tap。实测只抓 hatch_sess 就上传，
                # 服务端 /api/session 会返回 unavailable（工作区未分配），
                # 号看起来"登录成功"却验活失败。这里等关键 cookie 到齐再抓。
                # 同时保留「含 hatch_sess 的最全快照」：OIDC 跳转过程中
                # hatch_sess 可能被短暂清掉，只读最后一刻会抓空。
                best: dict = {}
                settle_deadline = time.time() + 25
                while time.time() < settle_deadline:
                    try:
                        probe = read_context_cookies(ws, ctx_id)
                    except Exception:  # noqa: BLE001
                        probe = {}
                    if probe and "hatch_sess" in probe and len(probe) >= len(best):
                        best = probe
                    if all(n in probe for n in ("hatch_sess", "hatch_vml",
                                                "__Host-hatch_one_tap")):
                        best = probe
                        break
                    time.sleep(1.0)
                try:
                    got = best or read_context_cookies(ws, ctx_id)
                except Exception as exc:  # noqa: BLE001
                    got = {}
                    r = {"status": "fail", "note": f"读 cookie 失败：{exc}"}
                if got and all(n in got for n in ESSENTIAL):
                    label = f"{args.label_prefix}-{email.split('@')[0][:12]}"
                    try:
                        res = upload(args.base, args.key, label, got)
                        aid = res["added"][0]["id"]
                        say(f"  ✓ 已入池：{label} / {aid} / {len(got)} 条 cookie")
                        if res.get("warning"):
                            say(f"  ⚠ {res['warning']}")
                        # 服务端已做导入验活，这里把结论直接读出来告诉用户，
                        # 免得"导入成功"实际不可用。
                        # 验活未通过不能计入 ok：上传成功只代表 cookie 存进去了，
                        # 不代表这个会话能用。分开计数，成功数才可信。
                        verified_ok = None
                        for v in (res.get("verified") or []):
                            if v.get("id") == aid:
                                verified_ok = bool(v.get("ok"))
                                if v.get("ok"):
                                    say("  ✓ 服务端验活通过（会话有效）")
                                else:
                                    say("  ⚠ 服务端验活未通过："
                                        f"{str(v.get('message'))[:90]}")
                        if verified_ok is False:
                            unverified += 1
                        else:
                            ok += 1
                        r["account_id"] = aid
                        r["verified"] = verified_ok
                    except Exception as exc:  # noqa: BLE001
                        say(f"  ✗ 上传失败：{exc}")
                        fail += 1
                        r = {"status": "fail", "note": f"上传失败：{exc}"}
                elif got:
                    say(f"  ✗ cookie 不全，缺 {[n for n in ESSENTIAL if n not in got]}")
                    fail += 1
                    r = {"status": "fail", "note": "cookie 不全"}
            elif r["status"] == "card":
                say(f"  ⛔ {r['note']}（跳过该账号）")
                card += 1
            elif r["status"] == "marked":
                say(f"  ⚠ {r['note']}（跳过，换下一个号）")
                marked += 1
            else:
                say(f"  ✗ {r['note']}")
                fail += 1

            results.append({"email": email, **r})
            save_result(results)
            try:
                ws.call("Target.closeTarget", {"targetId": tid})
            except Exception:  # noqa: BLE001
                pass
            if ctx_id:
                try:
                    ws.call("Target.disposeBrowserContext",
                            {"browserContextId": ctx_id})
                except RuntimeError:
                    pass
            time.sleep(1.5)

        say()
        say("=" * 66)
        say(f"完成：成功 {ok} / 待确认 {unverified} / 风控跳过 {marked} "
            f"/ 绑卡中止 {card} / 失败 {fail}")
        if unverified:
            say("  「待确认」= cookie 已入池但服务端验活未通过，"
                "交给保活自愈，不要当成可用号计数。")
        say("=" * 66)
        save_result(results)
        say(f"明细已写入 {RESULT_PATH}（每个号处理完即刻落盘，中途崩溃也不丢）")
        return 0 if ok else 1
    finally:
        if ws:
            ws.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("\n已中断。")
        sys.exit(130)
