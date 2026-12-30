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


def parse_cards(text: str) -> list[dict]:
    """解析卡密 → [{email, code_url, invite}, ...]，按邮箱去重保序。

    只认「邮箱 + 取码网址」两样硬信息，其余（邀请码、教程）当成可选元数据，
    行尾那一大段教程不会影响解析。
    """
    out: list[dict] = []
    seen: set[str] = set()
    for raw in (text or "").splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        em = EMAIL_RE.search(line)
        um = URL_RE.search(line)
        if not em or not um:
            continue
        email, url = em.group(1), um.group(1).rstrip("）)】]")
        key = email.lower()
        if key in seen:
            continue
        seen.add(key)
        iv = INVITE_RE.search(line)
        out.append({"email": email, "code_url": url,
                    "invite": iv.group(1) if iv else ""})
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
        "status": str(data.get("status") or obj.get("status") or ""),
    }


def wait_code(email: str, code_url: str, since: float) -> str:
    """轮询直到拿到一个 since 之后到达的 6 位码。"""
    deadline = time.time() + CODE_WAIT_SEC
    last_note = 0.0
    while time.time() < deadline:
        try:
            info = fetch_code(email, code_url)
        except Exception as exc:  # noqa: BLE001
            say(f"    取码接口出错：{exc}")
            time.sleep(CODE_POLL_SEC)
            continue
        code = info["code"]
        if re.fullmatch(r"\d{4,8}", code):
            say(f"    拿到验证码：{code}（{info['received_at'] or '时间未知'}）")
            return code
        now = time.time()
        if now - last_note > 15:
            last_note = now
            say(f"    等待邮件… 剩 {int(deadline - now)}s（{info['status'] or 'pending'}）")
        time.sleep(CODE_POLL_SEC)
    raise TimeoutError("等验证码超时")


# ---------------------------------------------------------------- CDP 工具
class Page:
    """页面句柄。跨导航会话会失效，这里自动重新挂载，调用方无感。"""

    def __init__(self, ws: WS, session_id: str = "", target_id: str = ""):
        self.ws = ws
        self.sid = session_id
        self.tid = target_id
        self._session_epoch = 0
        self.focus_emulated = False

    # closeTarget / 崩溃后按 targetId 重新 attach 也可能失败：
    # 那就新建一个标签页并把导航目标接过来。
    def _rebuild(self) -> None:
        created = self.ws.call("Target.createTarget", {"url": "about:blank"})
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
                self.call("Network.setUserAgentOverride",
                          {"userAgent": ua,
                           "acceptLanguage": f"{locale},{locale.split('-')[0]}"})
                applied["lang"] = self.ev("navigator.language")
            except RuntimeError:
                pass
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
        """React 受控组件：先清空，再逐字符真实键盘输入。

        insertText 虽然能改变 DOM 值，但不产生 keydown/keypress，
        React 的 onChange 有时收不到 → 表单校验不通过、提交按钮无效。
        """
        if not self.ev("(()=>{const e=" + selector_js +
                       ";if(!e)return false;"
                       "e.scrollIntoView({block:'center'});"
                       "e.focus();return true;})()"):
            return False
        # 双保险：先原生 setter（让 React state 落值），再真实键盘敲一遍
        # 触发 keydown/keyup 让表单的 user-gesture 校验通过。
        self.set_value(selector_js, value)
        self.ev("(()=>{const e=" + selector_js + ";"
                "if(!e)return false;"
                "e.scrollIntoView({block:'center'});e.focus();"
                "const n=e.value.length;e.setSelectionRange(n,n);"
                "return true;})()")
        time.sleep(0.15)
        got = self.ev("(()=>{const e=" + selector_js + ";"
                      "return e?e.value:'';})()")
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
                    "确认你的身份", "两步验证")
# 正常登录的邮箱验证码页（不是风控），要能区分出来
OTP_HINTS = ("输入安全码并登录", "安全码", "重发安全码", "试试其他方式",
             "Enter the code", "security code", "Didn't get the code",
             "Resend code", "Try another way")
CARD_HINTS = ("Add card", "Add a card", "card number", "Payment method",
              "add payment", "Billing", "添加银行卡", "添加卡片", "卡号",
              "付款方式", "添加付款", "账单")
LOGGED_IN_HINTS = ("New video", "Generate", "My library", "Log out",
                   "Sign out", "credits", "退出登录", "登出", "新视频",
                   "我的资料库", "额度", "发送消息")


def classify(page: Page) -> str:
    url = page.url().lower()
    body = page.text(2500)
    low = body.lower()
    # URL 优先：auth.meta.com/checkpoints 一定是风控，不管页面文字是什么
    if "/checkpoints" in url or "/recover/success" in url:
        return "checkpoint"
    if "add card" in low or "/billing" in url or "checkout" in url:
        return "card"
    if any(h.lower() in low for h in CARD_HINTS):
        return "card"
    if any(h.lower() in low for h in CHECKPOINT_HINTS):
        return "checkpoint"
    if any(h.lower() in low for h in OTP_HINTS):
        return "otp"
    # 登录卡片出现「登录或创建账户」说明还在登录前
    if "登录或创建账户" in body or "手机号或邮箱" in body:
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
    """
    params = {"browserContextId": ctx_id} if ctx_id else {}
    try:
        res = ws.call("Storage.getCookies", params)
    except RuntimeError:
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
    "document.querySelector('input[name=\"email\"]')",
    "document.querySelector('input[type=\"email\"]')",
    "document.querySelector('input[autocomplete=\"username\"]')",
    "Array.from(document.querySelectorAll('input')).find(e=>"
    "/手机|邮箱|email|phone|mobile/i.test(e.placeholder||''))",
    "document.querySelector('input[type=\"text\"]')",
]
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


def login_one(page: Page, email: str, code_url: str, ws: WS,
              geo: dict | None = None, ctx_id: str = "") -> dict:
    """跑单个账号的登录流程。返回 {'status': ok|card|fail, 'note': str}。"""
    say(f"  → 打开 {SITE}")
    page.call("Page.navigate", {"url": SITE})
    time.sleep(6)
    page.ensure_focus()
    if geo:
        got = page.apply_geo(geo.get("tz", ""), geo.get("locale", ""))
        if got:
            say(f"  → 指纹对齐：{got}")

    # 已经登录过就直接收
    if logged_in(ws, ctx_id):
        return {"status": "ok", "note": "已是登录态"}

    if not wait_login_form(page, 12):
        # 首页可能只有「登录」按钮，点开登录卡片
        click_button(page, ["log in", "sign in"])
        time.sleep(3)
    if not wait_login_form(page, 20):
        return {"status": "fail", "note": "登录表单没出现"}

    if not try_type(page, EMAIL_SELECTORS, email):
        return {"status": "fail", "note": "找不到邮箱输入框"}
    say(f"  → 填入邮箱 {email}")
    time.sleep(0.4)
    # 必须用 requestSubmit：这个表单的「继续」按钮点不出提交
    page.submit_form()
    time.sleep(6)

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
            return {"status": "ok", "note": "登录成功"}
        if state != "otp":
            if stage == "email":
                continue
            time.sleep(3)
            continue

        say("  → 等待邮箱验证码")
        try:
            code = wait_code(email, code_url, time.time())
        except Exception as exc:  # noqa: BLE001
            return {"status": "fail", "note": f"取码失败：{exc}"}
        if not try_type(page, CODE_SELECTORS, code):
            return {"status": "fail", "note": "找不到验证码输入框"}
        page.submit_form()
        time.sleep(8)
        if logged_in(ws, ctx_id):
            return {"status": "ok", "note": "登录成功"}

    # 兜底：再等一会儿，可能还在跳转
    time.sleep(8)
    if logged_in(ws, ctx_id):
        return {"status": "ok", "note": "登录成功"}
    state = classify(page)
    if state == "ok" or logged_in(ws, ctx_id):
        return {"status": "ok", "note": "登录成功"}
    if state == "card":
        return {"status": "card", "note": "出现绑卡页面，已中止"}
    if state == "checkpoint":
        return {"status": "marked", "note": f"风控（{page.url()[:60]}）"}
    return {"status": "fail", "note": f"未识别登录结果（{page.url()[:80]}）"}


# ---------------------------------------------------------------- 主流程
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
    "US": ("America/New_York", "en-US"),
    "GB": ("Europe/London", "en-GB"),
    "DE": ("Europe/Berlin", "de-DE"),
    "SG": ("Asia/Singapore", "en-SG"),
    "HK": ("Asia/Hong_Kong", "zh-HK"),
    "TW": ("Asia/Taipei", "zh-TW"),
    "KR": ("Asia/Seoul", "ko-KR"),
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

  // 1) hardwareConcurrency / deviceMemory：常见真实值里挑一组
  const cores = pick([4, 6, 8, 8, 12, 16], "cores");
  const mem = pick([4, 8, 8, 16], "mem");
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

  // 3) WebGL：替换 vendor/renderer 字符串
  const gpus = [
    ["Google Inc. (Intel)", "ANGLE (Intel, Intel(R) UHD Graphics 630 (0x00003E92) Direct3D11 vs_5_0 ps_5_0, D3D11)"],
    ["Google Inc. (NVIDIA)", "ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0, D3D11)"],
    ["Google Inc. (Intel)", "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)"],
    ["Google Inc. (AMD)", "ANGLE (AMD, AMD Radeon RX 580 Direct3D11 vs_5_0 ps_5_0, D3D11)"]
  ];
  const gpu = pick(gpus, "gpu");
  const patchGL = (proto) => {
    if (!proto) return;
    const orig = proto.getParameter;
    proto.getParameter = function (p) {
      try {
        if (p === 37445) return gpu[0];
        if (p === 37446) return gpu[1];
      } catch (e) {}
      return orig.call(this, p);
    };
  };
  patchGL(window.WebGLRenderingContext && WebGLRenderingContext.prototype);
  patchGL(window.WebGL2RenderingContext && WebGL2RenderingContext.prototype);

  // 4) 音频指纹：轻微扰动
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


def new_isolated_page(ws: WS, seed: str) -> tuple[Page, str, str]:
    """开一个独立 BrowserContext（隔离 cookie/存储）+ 注入账号专属指纹。

    为什么要独立 context：同一个浏览器里多个号共用 cookie 库，
    Storage.clearCookies 又会把上一个号刚抓到的会话一起清掉。
    """
    ctx = ws.call("Target.createBrowserContext", {"disposeOnDetach": False})
    ctx_id = ctx.get("browserContextId", "")
    created = ws.call("Target.createTarget",
                      {"url": "about:blank", "browserContextId": ctx_id})
    tid = created["targetId"]
    page = Page(ws, target_id=tid)
    page.ensure_focus()
    try:
        page.call("Page.enable", {})
        page.call("Page.addScriptToEvaluateOnNewDocument",
                  {"source": fingerprint_script(seed)})
    except RuntimeError:
        pass
    return page, tid, ctx_id

def start_browser(chrome: str, port: int, proxy: str = "") -> subprocess.Popen:
    os.makedirs(PROFILE_DIR, exist_ok=True)
    cmd = [
        chrome,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={PROFILE_DIR}",
        "--no-first-run", "--no-default-browser-check",
        "--disable-blink-features=AutomationControlled",
        "--lang=zh-CN",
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
    args = ap.parse_args()

    global ALLOW_MANUAL
    ALLOW_MANUAL = bool(args.manual)

    raw = args.text
    if args.file:
        with open(args.file, "r", encoding="utf-8-sig", errors="replace") as f:
            raw += "\n" + f.read()
    cards = parse_cards(raw)
    if not cards:
        say("✗ 没解析到任何卡密。格式应为：邮箱----取码网址")
        return 2
    say(f"解析到 {len(cards)} 个账号：")
    for c in cards:
        say(f"  · {c['email']}" + (f"（邀请码 {c['invite']}）" if c["invite"] else ""))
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
        ok = card = fail = marked = 0
        for idx, item in enumerate(cards, 1):
            email, code_url = item["email"], item["code_url"]
            # 一个号一个独立 BrowserContext：cookie/存储彻底隔离，
            # 也不再需要 clear_all_cookies（那会把刚抓到的会话清掉）。
            seed = f"{email}|{item.get('invite') or ''}"
            say("=" * 66)
            say(f"[{idx}/{len(cards)}] {email}")
            page, tid, ctx_id = new_isolated_page(ws, seed)
            time.sleep(3)
            try:
                r = login_one(page, email, code_url, ws, geo, ctx_id)
            except Exception as exc:  # noqa: BLE001
                r = {"status": "fail", "note": f"异常：{exc}"}

            if r["status"] == "ok":
                try:
                    got = read_context_cookies(ws, ctx_id)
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
                        for v in (res.get("verified") or []):
                            if v.get("id") == aid:
                                if v.get("ok"):
                                    say("  ✓ 服务端验活通过（会话有效）")
                                else:
                                    say("  ⚠ 服务端验活未通过："
                                        f"{str(v.get('message'))[:90]}")
                        ok += 1
                        r["account_id"] = aid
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
        say(f"完成：成功 {ok} / 风控跳过 {marked} / 绑卡中止 {card} / 失败 {fail}")
        say("=" * 66)
        path = os.path.join(os.path.dirname(PROFILE_DIR), "import-result.json")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(results, f, ensure_ascii=False, indent=2)
            say(f"明细已写入 {path}")
        except Exception:  # noqa: BLE001
            pass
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
