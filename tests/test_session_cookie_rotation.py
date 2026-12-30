"""Offline regression for cookies rotated by non-assigned /api/session responses."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["MUSE2API_HOME"] = tempfile.mkdtemp(prefix="m2a-rotation-")
import app  # noqa: E402
import engine as engine_mod  # noqa: E402

OLD, NEW = "sess-old", "sess-new"


def response(status_json, set_cookies=None, code=200):
    r = requests.Response()
    r.status_code = code
    r._content = json.dumps(status_json).encode()
    r.headers["Content-Type"] = "application/json"
    for name, value in (set_cookies or {}).items():
        r.cookies.set(name, value, domain=".muse.ai", path="/",
                      expires=int(time.time()) + 30 * 86400)
    return r


def fake_session_server(rotate_to=NEW, status="unavailable"):
    """Rotate once: the first request carrying OLD gets NEW back."""
    seen = []

    def get(url, headers=None, **kw):
        cookie = headers.get("Cookie", "")
        seen.append("hatch_sess=" + (NEW if f"hatch_sess={NEW}" in cookie else OLD))
        if f"hatch_sess={OLD}" in cookie:
            return response({"status": status, "vm_resolution_issue": {"kind": "retryable"}},
                            {"hatch_sess": rotate_to, "hatch_gw": "gw-new"})
        return response({"status": status, "vm_resolution_issue": {"kind": "retryable"}})

    return get, seen


# Engine: the specialized error carries merged, rotated cookies.
get, _ = fake_session_server()
with patch("requests.get", side_effect=get):
    try:
        engine_mod.MuseEngine.renew_session_http(
            {"hatch_sess": OLD, "datr": "d"}, {}, wake_vm=False)
    except engine_mod.MuseSessionUnavailable as exc:
        assert exc.rotated
        assert exc.cookies["hatch_sess"] == NEW and exc.cookies["hatch_gw"] == "gw-new"
        assert exc.cookies["datr"] == "d" and exc.cookies_exp.get("hatch_sess")
        assert isinstance(exc, engine_mod.MuseGenerationError)
    else:
        raise AssertionError("unavailable session should raise MuseSessionUnavailable")
print("PASS engine keeps rotated cookies on an unavailable session")

def assert_workspace_unavailable(operation, *args, **kwargs):
    try:
        operation(*args, **kwargs)
    except engine_mod.MuseSessionUnavailable:
        return
    raise AssertionError("unavailable workspace must stop the request")


acc = app.store.add_account({"hatch_sess": OLD, "datr": "d"}, label="rot", cookies_exp={})
aid = acc["id"]
get, seen = fake_session_server()
with patch("requests.get", side_effect=get):
    assert_workspace_unavailable(app._renew_and_persist, aid, wake_vm=False)
    stored = app.store.get_account(aid)
    assert stored["cookies"]["hatch_sess"] == NEW and stored["cookies"]["datr"] == "d"
    assert not app.engine._last_http_renew.get(aid)
assert seen == ["hatch_sess=" + OLD], seen
print("PASS unavailable workspace stops after one request")

# Keepalive probe persists rotation without confirming the session.
acc2 = app.store.add_account({"hatch_sess": OLD}, label="rot2", cookies_exp={})
get, _ = fake_session_server()
with patch("requests.get", side_effect=get):
    result = app._probe_account_sync(acc2["id"])
assert result.get("cookies_rotated") is True, result
assert app.store.get_account(acc2["id"])["cookies"]["hatch_sess"] == NEW
print("PASS keepalive persists rotation")

eng = app.MuseEngine(SimpleNamespace(profile_dir=os.environ["MUSE2API_HOME"], login_wait=1))
reported, applied = [], []
eng.cookie_sink = lambda account_id, cookies, expires: reported.append(
    (account_id, cookies["hatch_sess"]))
page = SimpleNamespace(js=lambda script: "ready" if "readyState" in script else False,
                       send=lambda *args, **kwargs: {}, close=lambda: None)
get, _ = fake_session_server()
with patch("requests.get", side_effect=get), \
        patch.object(eng, "_open_page", return_value=page), \
        patch.object(eng, "_apply_cookies",
                     side_effect=lambda page_, cookies, expires: applied.append(cookies["hatch_sess"])), \
        patch.object(eng, "_wait_ws_ready", return_value=True), patch("time.sleep"):
    assert_workspace_unavailable(eng.ensure_page, {"hatch_sess": OLD}, {}, account_id="acc-x")
assert not applied
assert reported == [("acc-x", NEW)], reported
print("PASS no browser fallback for unavailable workspace")

# A non-assigned response with no changed cookie stays a non-auth failure.
# 必须用一个新的会话值：同一个 hatch_sess 代表同一个 muse 号，
# 导入去重会把重复导入原地合并（这是有意为之，另见导入去重测试）。
STEADY = "sess-steady"
acc3 = app.store.add_account({"hatch_sess": STEADY}, label="steady", cookies_exp={})
get, _ = fake_session_server()
with patch("requests.get", side_effect=get):
    assert_workspace_unavailable(app._renew_and_persist, acc3["id"], wake_vm=False, force=True)
after = app.store.get_account(acc3["id"])
assert after["cookies"]["hatch_sess"] == STEADY and after.get("ok") is not False
print("PASS steady session untouched")
print("ALL SESSION COOKIE ROTATION TESTS PASSED")
