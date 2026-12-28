#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""调试用：连到本机已开的 Chrome，打印当前页面状态。"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from get_muse_cookie import WS, wait_cdp  # noqa: E402
from import_accounts import Page, open_page, SITE, classify  # noqa: E402


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9444
    ws = WS(wait_cdp(port, 10))
    targets = ws.call("Target.getTargets", {})
    pages = [t for t in targets.get("targetInfos", []) if t.get("type") == "page"]
    print("pages:", [t.get("url", "")[:70] for t in pages])
    if not pages:
        sess, _ = open_page(ws, SITE)
        time.sleep(5)
    else:
        sess = None
        for t in pages:
            if "muse.ai" in (t.get("url") or ""):
                r = ws.call("Target.attachToTarget",
                            {"targetId": t["targetId"], "flatten": True})
                from import_accounts import Session
                sess = Session(ws, r["sessionId"])
                break
        if sess is None:
            r = ws.call("Target.attachToTarget",
                        {"targetId": pages[0]["targetId"], "flatten": True})
            from import_accounts import Session
            sess = Session(ws, r["sessionId"])
    p = Page(sess)
    print("URL:", p.url())
    print("CLASS:", classify(p))
    print("TXT:", p.text(900).replace("\n", " | ")[:900])
    print("INPUTS:", p.ev(
        "JSON.stringify(Array.from(document.querySelectorAll('input'))"
        ".map(e=>[e.type,e.name,e.placeholder,"
        "Math.round(e.getBoundingClientRect().width)]))"))
    print("BTNS:", p.ev(
        "JSON.stringify(Array.from(document.querySelectorAll('button'))"
        ".map(e=>(e.innerText||'').trim()).filter(Boolean).slice(0,15))"))
    ws.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
