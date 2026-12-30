"""Offline safety checks for health reporting and batch suspension."""
import asyncio
import os
import sys
import tempfile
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
        # 健康号在一轮里都会检查完；触发保护后只冻结已异常的账号。
        self.assertEqual(len(self.run_batch("HTTP 401")), 5)
        self.store = Store(self.cfg)
        self.assertEqual(self.run_batch("HTTP 401"), [])
        for i in range(5):
            self.store.mark(str(i), True)
        self.assertFalse(self.store.stats()["health_guard"]["paused"])

    def test_rate_and_history(self):
        self.assertEqual(len(self.run_batch("HTTP 429")), 5)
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
                            ("invalidNonce", "unknown"), ("HTTP 401", "login"), ("timeout", "network")]:
            self.assertEqual(account_health(dict(ok=False, note=note))["state"], state)


if __name__ == "__main__":
    unittest.main()
