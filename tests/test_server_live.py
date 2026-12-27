"""Live server: provider wiring and failure caching (stdlib unittest, no LLM)."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from rpgt import core
from rpgt import providers
from rpgt import unity
from rpgt.unity import server


class ServerProviderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = mock.patch.dict(os.environ, {"APPDATA": self.tmp})
        self._env.start()
        providers.save_providers([providers.new_provider(
            id="mero", kind="local", base_url="http://h:8000/v1", model="gemma",
            thinking_off="enable_thinking_false", thinking="all")])
        self._cfg = server.CFG

    def tearDown(self):
        server.CFG = self._cfg
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_provider_cfg_uses_profile(self):
        cfg = server.provider_cfg("mero", {"endpoint_url": "http://127.0.0.1:8123/v1",
                                           "model": "x", "xunity_port": 4404})
        self.assertEqual(cfg["endpoint_url"], "http://h:8000/v1/chat/completions")
        self.assertEqual(cfg["model"], "gemma")
        self.assertEqual(cfg["provider"]["thinking_off"], "enable_thinking_false")
        self.assertEqual(cfg["provider"]["thinking"], "off")  # on-screen text cannot wait for thinking
        self.assertEqual(cfg["xunity_port"], 4404)

    def test_unknown_provider_raises(self):
        with self.assertRaises(ValueError):
            server.provider_cfg("nope", {})

    def test_configure_flag_sets_cfg(self):
        server.configure(["--provider", "mero"])
        self.assertEqual(server.CFG["provider"]["id"], "mero")

    def test_configure_without_flag_keeps_config_json(self):
        server.configure([])
        self.assertIs(server.CFG, self._cfg)


class ServerFailureCacheTest(unittest.TestCase):
    def test_failed_line_is_not_cached(self):
        dead = dict(server.CFG, endpoint_url="http://127.0.0.1:1/v1/chat/completions",
                    network_retries=1)
        dead.pop("provider", None)
        with mock.patch.object(server, "CFG", dead), \
                mock.patch.object(server, "_cache", {}) as cache, \
                mock.patch.object(server, "_save_cache"), \
                mock.patch.object(server, "_log"), \
                mock.patch.object(core, "log_failure"):
            out = server.translate_one("ja", "zh-Hant", "こんにちは、元気？")
            self.assertEqual(out, "こんにちは、元気？")
            self.assertEqual(cache, {})


class ServerEndpointsTest(unittest.TestCase):
    def setUp(self):
        import threading
        from http.server import ThreadingHTTPServer
        self.tmp = tempfile.mkdtemp()
        self.patches = [
            mock.patch.object(server, "_cache", {}),
            mock.patch.object(server, "CACHE_PATH", os.path.join(self.tmp, "c.json")),
            mock.patch.object(server, "_log"),
            mock.patch.object(core, "log_failure"),
        ]
        for p in self.patches:
            p.start()
        server._reset_stats()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _get(self, path):
        import urllib.request
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (self.port, path)) as r:
            return r.headers.get("Content-Type"), json.loads(r.read().decode("utf-8"))

    def _post(self, path, raw, headers=None):
        import urllib.request, urllib.error
        h = {"Content-Type": "application/json; charset=utf-8"}
        h.update(headers or {})
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path),
                                     data=raw, method="POST", headers=h)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def test_stats_counts_hits_and_misses(self):
        with mock.patch.object(core, "translate_text_ex", return_value=("你好", "ok", "", "")):
            server.translate_one("ja", "zh-Hant", "こんにちは")
            server.translate_one("ja", "zh-Hant", "こんにちは")
            server.translate_one("ja", "zh-Hant", "さようなら")
        ctype, st = self._get("/stats")
        self.assertEqual(ctype, "application/json; charset=utf-8")
        self.assertEqual((st["hits"], st["misses"], st["cached"]), (1, 2, 2))
        self.assertIsInstance(st["avg_ms_new"], int)
        self.assertEqual(st["provider"], core.brain_of(server.CFG))

    def test_cache_hit_is_logged_in_parseable_form(self):
        from rpgt.web import livesrv
        with mock.patch.object(core, "translate_text_ex", return_value=("你好", "ok", "", "")):
            server.translate_one("ja", "zh-Hant", "こんにちは")
            server._log.reset_mock()
            server.translate_one("ja", "zh-Hant", "こんにちは")
        line = server._log.call_args[0][0]
        ev = livesrv.parse_line("[10:00:00] " + line)
        self.assertEqual((ev["cached"], ev["ms"], ev["status"]), (True, 0, "ok"))
        self.assertEqual((ev["source"], ev["translation"]), ("こんにちは", "你好"))

    def test_post_cache_with_root_is_what_that_game_reads(self):
        from rpgt import paths, terms
        from rpgt.unity import active_game
        with mock.patch.object(paths, "DATA_DIR", self.tmp):
            root = os.path.join(self.tmp, "g")
            terms.put(root, "zh-Hant", "聖剣", "聖劍")
            body = [{"to": "zh-Hant", "source": "聖剣だ", "translation": "是聖劍", "root": root}]
            self.assertEqual(self._post("/cache", json.dumps(body).encode("utf-8"))[0], 200)
            self.assertNotIn("zh-Hant|聖剣だ", server._cache)       # other games never see it
            active_game.set_active(root)
            with mock.patch.object(core, "translate_text_ex", side_effect=AssertionError):
                self.assertEqual(server.translate_one("ja", "zh-Hant", "聖剣だ"), "是聖劍")
        bad = json.dumps({"to": "zh-Hant", "source": "a", "translation": "b", "root": 5}).encode()
        self.assertEqual(self._post("/cache", bad)[0], 400)

    def test_stats_empty_average_is_zero(self):
        self.assertEqual(self._get("/stats")[1]["avg_ms_new"], 0)

    def test_failures_ring_keeps_last_50(self):
        with mock.patch.object(core, "translate_text_ex", side_effect=lambda c, g, t, **k: (t, "fail", "refusal", "no")):
            for i in range(55):
                server.translate_one("ja", "zh-Hant", "行%d" % i)
        _, fl = self._get("/failures")
        self.assertEqual(len(fl), 50)
        self.assertEqual(fl[-1]["source"], "行54")
        self.assertEqual(fl[0]["source"], "行5")
        self.assertEqual(set(fl[0]), {"time", "source", "reason", "rejected", "to"})
        self.assertEqual(fl[0]["to"], "zh-Hant")
        self.assertEqual((fl[0]["reason"], fl[0]["rejected"]), ("refusal", "no"))
        self.assertEqual(server._cache, {})

    def test_failure_carries_real_reason_and_rejected(self):
        drift = "これはテストですか"  # kana left behind -> language_drift
        cfg = dict(server.CFG, target_language="Traditional Chinese")
        cfg.pop("provider", None)
        with mock.patch.object(server, "CFG", cfg), \
                mock.patch.object(core, "translate_solo", return_value=drift):
            server.translate_one("ja", "zh-Hant", "こんにちは、元気ですか？")
        _, fl = self._get("/failures")
        self.assertEqual(fl[-1]["reason"], "language_drift_after_retry")
        self.assertEqual(fl[-1]["rejected"], drift)

    def test_post_cache_updates_and_persists(self):
        body = json.dumps({"to": "zh-Hant", "source": "猫", "translation": "貓"}).encode("utf-8")
        code, _ = self._post("/cache", body)
        self.assertEqual(code, 200)
        self.assertEqual(server._cache[server._cache_key("zh-Hant", "猫")], "貓")
        with open(server.CACHE_PATH, encoding="utf-8") as f:
            self.assertEqual(json.load(f)[server._cache_key("zh-Hant", "猫")], "貓")
        with mock.patch.object(core, "translate_text_ex", side_effect=AssertionError):
            self.assertEqual(server.translate_one("ja", "zh-Hant", "猫"), "貓")

    def test_post_cache_bad_body_is_400(self):
        for raw in (b"not json", b"[]", b"[1]", json.dumps({"to": "x", "source": "a"}).encode(),
                    json.dumps([{"to": "x", "source": "a", "translation": "b"}, {}]).encode()):
            code, msg = self._post("/cache", raw)
            self.assertEqual(code, 400, raw)
            self.assertTrue(msg)
        self.assertEqual(server._cache, {})                 # a bad list changes nothing

    def test_post_cache_takes_a_list_and_saves_once(self):
        body = json.dumps([{"to": "zh-Hant", "source": "猫", "translation": "貓"},
                           {"to": "zh-Hant", "source": "犬", "translation": "狗"}]).encode("utf-8")
        with mock.patch.object(server, "_save_cache", wraps=server._save_cache) as save:
            code, _ = self._post("/cache", body)
        self.assertEqual(code, 200)
        self.assertEqual(save.call_count, 1)
        self.assertEqual(server._cache, {server._cache_key("zh-Hant", "猫"): "貓",
                                         server._cache_key("zh-Hant", "犬"): "狗"})

    def test_post_cache_refuses_browsers_and_big_bodies(self):
        body = json.dumps({"to": "zh-Hant", "source": "猫", "translation": "貓"}).encode("utf-8")
        self.assertEqual(self._post("/cache", body, {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self._post("/cache", body, {"Origin": "http://evil.example"})[0], 403)
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:                                  # the header alone is refused: the body is never read
            conn.putrequest("POST", "/cache")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(unity.CACHE_POST_MAX + 1))
            conn.endheaders()
            r = conn.getresponse()
            self.assertEqual(r.status, 413)
            r.read()
        finally:
            conn.close()
        self.assertEqual(server._cache, {})


if __name__ == "__main__":
    unittest.main()
