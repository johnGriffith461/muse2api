#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交互式调试：接管现有 muse.ai 标签页，逐段跑登录并打印每步状态。"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from get_muse_cookie import WS, find_chrome, wait_cdp  # noqa: E402
from import_accounts import (  # noqa: E402
    CDP_PORT, EMAIL_SELECTORS, Page, browser_alive, classify,
    click_button, new_page, start_browser, try_type,
)


def cur_page(ws: WS) -> Page:
    targets = ws.call("Target.getTargets", {})
    tid = ""
    for t in targets.get("targetInfos", []):
        if t.get("type") == "page" and "muse.ai" in (t.get("url") or ""):
            tid = t["targetId"]
            break
    if not tid:
        raise RuntimeError("没有 muse.ai 标签页")
    return Page(ws, target_id=tid)


def dump(p: Page, tag: str = "") -> None:
    if tag:
        print(f"--- {tag}")
    try:
        print("URL:", p.url()[:110])
        print("CLASS:", classify(p))
        print("TXT:", p.text(240).replace("\n", " | "))
        print("VALUES:", p.ev(
            "JSON.stringify(Array.from(document.querySelectorAll('input'))"
            ".map(e=>e.value))"))
    except Exception as exc:  # noqa: BLE001
        print("dump 失败:", exc)


def main() -> int:
    port = CDP_PORT
    if not browser_alive(port):
        from import_accounts import detect_system_proxy
        start_browser(find_chrome(), port, detect_system_proxy())
        time.sleep(1.5)
    ws = WS(wait_cdp(port, 45))
    print("已连接 CDP")

    email = "johngarcia395998@fexpost.com"
    page = cur_page(ws)
    page.call("Page.reload", {"ignoreCache": False})
    time.sleep(7)
    dump(page, "刷新后")

    print("清空并填邮箱:", try_type(page, EMAIL_SELECTORS, email))
    dump(page, "填完后")

    print("点继续:", click_button(page, ["continue", "next"]))
    time.sleep(2)
    print("表单错误:", page.ev(
        "(()=>{const f=document.querySelector('form');"
        "return JSON.stringify({"
        "invalid:Array.from(document.querySelectorAll('input'))"
        ".map(e=>[e.name||e.placeholder,e.validity&&e.validity.valid,"
        "e.getAttribute('aria-invalid'),e.getAttribute('required')]),"
        "text:document.body.innerText.split('\\n').filter(x=>"
        "/必填|错误|重试|无效|invalid|required/i.test(x)).slice(0,5)});})()"))
    print("监听提交:", page.ev(
        "(()=>{const f=document.querySelector('form');if(!f)return 'no-form';"
        "window.__sub=0;f.addEventListener('submit',()=>{window.__sub++;});"
        "return 'ok';})()"))
    print("装点击探针:", page.ev(
        "(()=>{const b=Array.from(document.querySelectorAll('button'))"
        ".find(e=>(e.innerText||'').trim()==='继续');"
        "if(!b)return 'no-btn';window.__clk=0;window.__pd=0;window.__pu=0;"
        "b.addEventListener('click',()=>{window.__clk++;});"
        "b.addEventListener('pointerdown',()=>{window.__pd++;});"
        "b.addEventListener('pointerup',()=>{window.__pu++;});"
        "document.addEventListener('pointerdown',()=>{window.__docpd="
        "(window.__docpd||0)+1;},true);"
        "return 'ok';})()"))
    time.sleep(1)
    click_button(page, ["continue", "next"])
    time.sleep(3)
    print("submit 事件次数:", page.ev("window.__sub"))
    print("click/pointerdown/pointerup/docpd:", page.ev(
        "JSON.stringify([window.__clk,window.__pd,window.__pu,window.__docpd])"))
    print("点后 URL:", page.url()[:100])
    print("点后错误:", page.ev(
        "document.body.innerText.split('\\n')"
        ".filter(x=>/必填|错误|重试|无效|验证/i.test(x)).slice(0,6).join(' / ')"))
    print("坐标/命中:", page.ev(
        "(()=>{const b=Array.from(document.querySelectorAll('button'))"
        ".find(e=>(e.innerText||'').trim()==='继续');"
        "if(!b)return 'no-btn';const r=b.getBoundingClientRect();"
        "const cx=r.x+r.width/2, cy=r.y+r.height/2;"
        "const top=document.elementFromPoint(cx,cy);"
        "return JSON.stringify({rect:[Math.round(r.x),Math.round(r.y),"
        "Math.round(r.width),Math.round(r.height)],cx:Math.round(cx),"
        "cy:Math.round(cy),top:top?(top.tagName+'|'+(top.innerText||'').trim().slice(0,20)):'null',"
        "disabled:b.disabled,aria:b.getAttribute('aria-disabled'),"
        "dpr:devicePixelRatio,sx:window.scrollX,sy:window.scrollY,"
        "iw:innerWidth,ih:innerHeight});})()"))
    for i in range(6):
        time.sleep(2)
        dump(page, f"等 {2 * (i + 1)}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
