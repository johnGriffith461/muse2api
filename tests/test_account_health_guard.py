"""Offline safety checks for health reporting and batch suspension."""
import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
root = tempfile.TemporaryDirectory()
os.environ.update(MUSE2API_HOME=root.name, MUSE2API_KEY="fixture")
import app
from config import Config
from store import Store, account_health, health_guard


class GuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cfg = Config(base_dir=temp.name)
        self.cfg.ensure_dirs()
        self.store = Store(self.cfg)
        self.store.accounts = [dict(id=str(i), enabled=True, ok=True) for i in range(5)]

    def run_batch(self, message):
        calls = []

        def probe(aid, *_):
            calls.append(aid)
            self.store.touch_keepalive(aid, False, message)
            return dict(ok=False)

        with patch.object(app, "store", self.store), patch.object(app, "_probe_account_sync", probe), \
                patch.object(app.asyncio, "sleep"):
            result = asyncio.run(app.run_keepalive_all(force=True))
        self.assertEqual(result["success_count"], 0)
        return calls

    def test_legacy_cluster(self):
        rows = [dict(ok=False, checked_at=100+i, note="HTTP 401") for i in range(15)]
        self.assertEqual(health_guard(rows)["affected"], 15)
        self.assertIsNone(account_health(rows[0])["first_failure"])
        self.assertIsNone(account_health(rows[0])["failures"])
        rows[2]["checked_at"] = 1100
        self.assertFalse(health_guard(rows[:3])["paused"])

    def test_pause_and_restart(self):
        self.assertEqual(self.run_batch("HTTP 401"), ["0", "1", "2"])
        self.store = Store(self.cfg)
        self.assertEqual(self.run_batch("HTTP 401"), [])
        with patch("time.time", return_value=time.time() + 901):
            self.assertEqual(self.run_batch("HTTP 401"), ["3", "4"])
        for i in range(5):
            self.store.mark(str(i), True)
        self.assertFalse(self.store.stats()["health_guard"]["paused"])

    def test_rate_and_history(self):
        self.assertEqual(self.run_batch("HTTP 429"), ["0"])
        self.assertTrue(self.store.get_account("0")["ok"])
        self.store.touch_keepalive("0", None, "保活未确认 timeout")
        h = account_health(self.store.get_account("0"))
        self.assertEqual((h["state"], h["first_kind"], h["failures"]), ("network", "rate_limited", 2))
        self.assertEqual(self.run_batch("HTTP 429"), [])
        for i in range(5):
            self.store.mark(str(i), True)
        self.assertFalse(self.store.stats()["health_guard"]["paused"])

    def test_classification(self):
        for note, state in [("captcha", "verification"), ("account suspended", "restricted"),
                            ("工作区暂未分配", "workspace"), ("status=unavailable", "workspace"),
                            ("页面要求重新登录", "login"), ("人机验证", "verification"),
                            ("invalidNonce", "unknown"), ("HTTP 401", "login"), ("timeout", "network")]:
            self.assertEqual(account_health(dict(ok=False, note=note))["state"], state)

    def test_paused_account_cannot_be_scheduled(self):
        self.store.accounts = [dict(id="only", ok=True, enabled=True, cookies={"fixture":"test"})]
        self.store.touch_keepalive("only", None, "保活未确认：工作区暂未分配")
        self.assertEqual(self.store.stats()["healthy"], 0)
        self.assertEqual(self.store.stats()["error"], 1)
        for kind in ("video", "image", None):
            self.assertIsNone(self.store.pick_account(kind=kind))
        with self.assertRaises(app.MuseAuthError):
            app.AccountPoolManager(self.store).acquire(account_id="only", timeout=1)
        self.store.mark("only", False, "HTTP 401")
        self.assertIsNone(self.store.pick_account(rotate=False, preferred_id="only"))

    def test_no_reauthentication_or_browser_fallback(self):
        for code, error in [(401, app.MuseAuthError), (429, app.MuseSessionCheckError)]:
            with patch("requests.get") as request, patch.object(app.engine, "_open_page") as browser, \
                    patch.object(type(app.engine), "_renew_one_tap_with_proxy") as login:
                request.return_value.status_code = code
                with self.assertRaises(error):
                    app.engine.ensure_page({"hatch_sess":"fixture", "__Host-hatch_one_tap":"fixture"})
                request.assert_called_once()
                login.assert_not_called()
                browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
