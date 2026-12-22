# -*- coding: utf-8 -*-
"""Web Api providers + speed test, against the fake HTTP server of test_providers.
Run: cd tests && PYTHONUTF8=1 PYTHONPATH=.. python -m unittest test_web_api_providers"""
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from rpgt import providers
from rpgt.web.api import Api, ApiError
from rpgt.web.events import EventBus
from rpgt.web.running import RunningGame
from test_providers import Fake
from test_web_api_library import FakeDialogs

KEY = "sk-secret-key-123456"


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = Fake()
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.srv.latency, self.srv.script, self.srv.slots, self.srv.cap429 = 0.0, [], None, None
        self.tmp = tempfile.mkdtemp()
        self._env = mock.patch.dict(os.environ, {"APPDATA": self.tmp})
        self._env.start()
        self.bus = EventBus()
        self.api = Api(self.bus, FakeDialogs(), running=RunningGame(self.bus, poll_s=0.02))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(self._env.stop)

    def seed(self, *ids):
        items = [providers.new_provider(id=i, label=i.upper(), kind="cloud", style="openai",
                                        base_url=self.srv.base + "/v1", model="m", api_key=KEY)
                 for i in ids]
        providers.save_providers(items)

    def wait_done(self, timeout=20.0):
        end, seen = time.time() + timeout, []
        while time.time() < end:
            seen += self.bus.drain()
            hit = [e for e in seen if e["type"] in ("job.done", "job.error")]
            if hit:
                return hit[0], seen
            time.sleep(0.02)
        self.fail("job did not finish")

    def item(self, pid):
        return next(p for p in providers.load_providers() if p["id"] == pid)


class TestProviders(Case):
    def test_key_masked_and_preserved(self):
        self.seed("a")
        row = self.api.list_providers()["items"][0]
        self.assertEqual(row["api_key"], providers.mask_key(KEY))
        self.assertEqual(row["status"], "unknown")
        self.assertIn("describe", row)
        self.assertIn("server", row)
        row["label"] = "Renamed"
        self.api.save_provider(row)                      # masked key comes back
        self.assertEqual(self.item("a")["api_key"], KEY)
        self.assertEqual(self.item("a")["label"], "Renamed")
        row["api_key"] = "sk-new-key-abcdefgh"
        self.api.save_provider(row)
        self.assertEqual(self.item("a")["api_key"], "sk-new-key-abcdefgh")
        row["api_key"] = ""
        self.api.save_provider(row)
        self.assertEqual(self.item("a")["api_key"], "")
        self.assertNotIn(KEY, repr(self.api.list_providers()))

    def test_add_dup_delete_default(self):
        self.seed("a", "b")
        new = self.api.add_provider()
        self.assertEqual(new["label"], "New provider")
        self.assertEqual(self.api.add_provider()["id"], "new-provider-2")
        dup = self.api.duplicate_provider("a")
        self.assertEqual((dup["id"], dup["label"]), ("a-copy", "A copy"))
        self.assertEqual(self.item("a-copy")["api_key"], KEY)
        b = self.api.list_providers()["items"][1]
        b["fallback"] = ["a"]
        self.api.save_provider(b)
        self.api.set_default_provider("a")
        self.assertEqual(self.api.list_providers()["default"], "a")
        self.api.delete_provider("a")
        self.assertEqual(self.item("b")["fallback"], [])
        out = self.api.list_providers()
        self.assertNotIn("a", [p["id"] for p in out["items"]])
        self.assertEqual(out["default"], out["items"][0]["id"])  # default gone: first one
        with self.assertRaises(ApiError):
            self.api.set_default_provider("nope")
        with self.assertRaises(ApiError):
            self.api.delete_provider("nope")
        self.assertIn("thinking", out)
        self.assertTrue(out["servers"])
        self.assertEqual(set(out["servers"][0]), {"name", "style", "thinking_off"})
        self.assertEqual(out["servers"][0]["name"], "llama.cpp / vLLM")

    def test_list_models_and_connection(self):
        self.seed("a")
        self.assertEqual(self.api.list_models("a"), ["Alpha", "zeta"])
        r = self.api.test_connection("a")
        self.assertTrue(r["ok"])
        self.assertIn("ms", r)
        self.seed("a")
        providers.save_providers([providers.new_provider(
            id="a", kind="cloud", base_url="http://127.0.0.1:1", api_key=KEY)])
        r = self.api.test_connection("a")
        self.assertFalse(r["ok"])
        self.assertNotIn(KEY, r["message"])

    def test_speed_test_result_saved_per_provider(self):
        self.seed("a", "b")
        self.srv.latency = 0.02
        self.srv.cap429 = 4
        jid = self.api.speed_test("a")
        ev, seen = self.wait_done()
        self.assertEqual(ev["type"], "job.done")
        lv = [e for e in seen if e["type"] == "speed.level"]
        self.assertTrue(lv)
        self.assertEqual(set(lv[0]) - {"type", "job"},
                         {"n", "ok", "errors", "rate_limited", "lines_per_sec", "median",
                          "verdict"})
        self.assertEqual(lv[0]["job"], jid)
        a = self.item("a")["speed_test"]
        self.assertEqual(a["best"], 4)
        self.assertEqual(len(a["levels"]), len(lv))
        self.assertRegex(a["date"], r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
        self.assertIsNone(self.item("b")["speed_test"])
        self.srv.cap429 = 2
        self.api.speed_test("b")
        self.wait_done()
        self.assertEqual(self.item("b")["speed_test"]["best"], 2)
        self.assertEqual(self.item("a")["speed_test"]["best"], 4)
        self.assertEqual(self.api.list_providers()["items"][0]["speed_test"]["best"], 4)

    def test_apply_speed(self):
        self.seed("a")
        with self.assertRaises(ApiError):
            self.api.apply_speed("a")                    # nothing tested yet
        p = self.item("a")
        p["speed_test"] = {"date": "2026-12-21 10:00", "levels": [], "best": 3}
        providers.save_providers([p])
        self.assertEqual(self.api.apply_speed("a"), 3)
        got = self.item("a")
        self.assertEqual(got["concurrency"], 3)
        self.assertTrue(got["concurrency_tested"])

    def test_list_has_what_the_setup_tab_offers(self):
        from rpgt import probe
        self.seed("a")
        out = self.api.list_providers()
        self.assertEqual(out["kinds"], list(providers.KINDS))
        self.assertEqual(out["agent_styles"], list(providers.AGENT_STYLES))
        self.assertEqual(out["http_styles"], list(providers.HTTP_STYLES))
        self.assertEqual(out["max_requests"], probe.max_requests())
        row = out["items"][0]
        row.update(kind="agent", style="agy", concurrency="3", rpm=60, enabled=False)
        self.api.save_provider(row)
        got = self.item("a")
        self.assertEqual((got["kind"], got["style"], got["concurrency"], got["rpm"], got["enabled"]),
                         ("agent", "agy", 3, 60, False))

    def test_default_is_the_first_enabled_like_a_run(self):
        from rpgt import project_ops
        items = [providers.new_provider(id="off", label="Off", kind="local", enabled=False),
                 providers.new_provider(id="on", label="On", kind="local")]
        providers.save_providers(items)
        self.assertEqual(self.api.list_providers()["default"], "on")
        self.assertEqual(project_ops.default_provider(self.api._settings, items)["id"], "on")

    def test_speed_test_refused_while_a_unity_game_runs(self):
        from rpgt.web.api_base import UNITY_RUNNING
        self.seed("a")
        with mock.patch.object(self.api._running, "current", return_value={"kind": "unity"}):
            with self.assertRaises(ApiError) as cm:
                self.api.speed_test("a")
        self.assertEqual(str(cm.exception), UNITY_RUNNING)
        self.assertIsNone(self.api._jobs.busy())

    def test_stopped_speed_test_is_not_saved(self):
        self.seed("a")
        self.srv.latency = 0.2
        self.api.speed_test("a")
        self.api.stop()
        ev, _ = self.wait_done()
        self.assertEqual(ev["type"], "job.done")
        self.assertTrue(ev["result"]["stopped"])
        self.assertIsNone(self.item("a")["speed_test"])

    def test_speed_test_refused_while_busy(self):
        self.seed("a")
        self.srv.latency = 0.3
        self.api.speed_test("a")
        with self.assertRaises(ApiError):
            self.api.speed_test("a")
        self.api._jobs.shutdown()


if __name__ == "__main__":
    unittest.main()
