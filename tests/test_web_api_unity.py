# -*- coding: utf-8 -*-
"""Unity Api: info, install jobs, Lines seen. Fake local HTTP server for /failures and /cache.
Run: cd tests && PYTHONUTF8=1 PYTHONPATH=.. python -m unittest test_web_api_unity"""
import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from rpgt.unity import xunity_cache as X
from rpgt.web.api import Api, ApiError
from rpgt.web.running import RunningGame
from test_web_api_library import ApiCase, unity_game


class Fake(BaseHTTPRequestHandler):
    posts = []       # every {to, source, translation} the server was sent
    bodies = 0       # POST requests
    failures = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps(self.failures, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        Fake.bodies += 1
        Fake.posts += body if isinstance(body, list) else [body]
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")


class FakeLive:
    def __init__(self, port):
        self.host, self.port = "127.0.0.1", port

    def status(self):
        return {"running": True, "port": self.port}


class UnityCase(ApiCase):
    LANG = "zh-Hant"

    def setUp(self):
        Fake.posts, Fake.failures, Fake.bodies = [], [], 0
        self.srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        super().setUp()
        self.root = os.path.normpath(unity_game(os.path.join(self.tmp, "u")))
        os.makedirs(os.path.join(self.root, "_rpgt"), exist_ok=True)
        with open(os.path.join(self.root, "_rpgt", "unity_install.json"), "w") as f:
            f.write("{}")
        self.api = self.new_api()
        self.path = X.path_for(self.root, self.LANG)
        X.write(self.path, [("あ", "A"), ("い", "B"), ("う", "C")])

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def new_api(self):
        return Api(self.bus, self.dialogs, running=RunningGame(self.bus, poll_s=0.02),
                   live=FakeLive(self.srv.server_address[1]))

    def lang(self, lang):
        return mock.patch("rpgt.web.api_unity.install_game.load_manifest",
                          return_value={"lang": lang})


class TestUnityApi(UnityCase):
    def test_save_seen_writes_file_and_posts_cache(self):
        with self.lang(self.LANG):
            row = self.api.save_seen(self.root, "い", "B=2")
        self.assertEqual(X.read(self.path)[1], ("い", "B=2"))
        self.assertEqual(Fake.posts, [{"to": self.LANG, "source": "い", "translation": "B=2",
                                       "root": self.root}])
        self.assertTrue(row["edited"])
        with open(os.path.join(self.root, "_rpgt", "lines_seen.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"edited": ["い"]})

    def test_save_seen_offline_still_writes_file(self):
        self.srv.shutdown()
        self.srv.server_close()
        with self.lang(self.LANG):
            row = self.api.save_seen(self.root, "あ", "Z")
        self.assertEqual(X.read(self.path)[0], ("あ", "Z"))
        self.assertIs(row["posted"], False)

    def test_lines_seen_filters(self):
        Fake.failures = [{"time": "1", "source": "う", "reason": "language_drift",
                          "rejected": "ふぁ", "to": self.LANG},
                         {"time": "2", "source": "あ", "reason": "refusal",
                          "rejected": "", "to": "zh-Hans"}]
        with self.lang(self.LANG):
            self.api.save_seen(self.root, "い", "BB")
            r = self.api.lines_seen(self.root, "all", "", 0, 50)
            self.assertEqual([x["source"] for x in r["rows"]], ["う", "あ", "い"])  # kept first
            self.assertEqual(r["total"], 3)
            self.assertTrue(r["rows"][0]["kept"])
            self.assertIn("Japanese left", r["rows"][0]["reason"])
            k = self.api.lines_seen(self.root, "kept", "", 0, 50)
            self.assertEqual([x["source"] for x in k["rows"]], ["う"])
            e = self.api.lines_seen(self.root, "edited", "", 0, 50)
            self.assertEqual([x["source"] for x in e["rows"]], ["い"])
            t = self.api.lines_seen(self.root, "all", "BB", 0, 50)
            self.assertEqual(t["total"], 1)
            p = self.api.lines_seen(self.root, "all", "", 1, 1)
            self.assertEqual((p["total"], len(p["rows"])), (3, 1))

    def test_lines_seen_offline_server(self):
        self.srv.shutdown()
        self.srv.server_close()
        with self.lang(self.LANG):
            r = self.api.lines_seen(self.root, "all", "", 0, 50)
        self.assertEqual(r["server"], "offline")
        self.assertEqual(r["total"], 3)

    def test_replace_preview_all_and_undo(self):
        with self.lang(self.LANG):
            self.api.save_seen(self.root, "あ", "A \\C[2]x")
            self.assertEqual(self.api.seen_replace_preview(self.root, "x", "y"),
                             {"lines": 1, "places": 1})
            self.assertEqual(self.api.seen_replace_preview(self.root, "C", "D"),
                             {"lines": 1, "places": 1})  # "C" line (う); code \C[2] untouched
            self.assertEqual(self.api.seen_replace_all(self.root, "x", "y"),
                             {"lines": 1, "places": 1, "posted": True})
            self.assertEqual(X.read(self.path)[0], ("あ", "A \\C[2]y"))
            self.assertIn({"to": self.LANG, "source": "あ", "translation": "A \\C[2]y",
                           "root": self.root},
                          Fake.posts)
            self.assertEqual(self.api.seen_undo(self.root), 1)
            self.assertEqual(X.read(self.path)[0], ("あ", "A \\C[2]x"))
            self.assertEqual(self.api.seen_undo(self.root), 0)
        self.assertEqual(Fake.bodies, 3)                         # save, replace, undo: one each

    def test_edits_refused_while_busy(self):
        with mock.patch.object(self.api._jobs, "busy", return_value={"kind": "x"}):
            with self.assertRaises(ApiError):
                self.api.save_seen(self.root, "あ", "Z")

    def test_info_and_jobs(self):
        with self.lang(self.LANG):
            i = self.api.unity_info(self.root)
        self.assertTrue(i["detected"]["ok"])
        self.assertEqual(i["lang"], self.LANG)
        self.assertEqual(i["lines_file"], self.path)
        self.assertIn("font_fallback", i)
        calls = []
        with mock.patch("rpgt.web.api_unity.install_game.install",
                        side_effect=lambda r, l, on_log=None: (calls.append(("i", l)), on_log("hi"), 0)[2]):
            jid = self.api.unity_install(self.root, "zh-Hans")
        self.assertTrue(jid)
        self.wait_event("job.done")
        self.assertEqual(calls, [("i", "zh-Hans")])


class TestBigFile(UnityCase):
    def test_replace_all_on_10k_lines_is_fast_and_posts_once(self):
        X.write(self.path, [("行%d" % i, ("名前%d" if i % 5 == 0 else "文%d") % i)
                            for i in range(10000)])
        with self.lang(self.LANG):
            t0 = time.perf_counter()
            r = self.api.seen_replace_all(self.root, "名前", "Name")
            dt = time.perf_counter() - t0
        self.assertEqual(r["lines"], 2000)
        self.assertLess(dt, 2.0)
        self.assertEqual(Fake.bodies, 1)                         # one batched cache update
        self.assertEqual(len(Fake.posts), 2000)
        self.assertEqual(X.read(self.path)[5], ("行5", "Name5"))
        with self.lang(self.LANG):
            self.assertEqual(self.api.seen_undo(self.root), 2000)
        self.assertEqual(X.read(self.path)[5], ("行5", "名前5"))

    def test_big_cache_update_is_split_under_the_server_cap(self):
        from rpgt import unity
        with self.lang(self.LANG), mock.patch.object(unity, "CACHE_POST_MAX", 300):
            X.write(self.path, [("行%d" % i, "名前%d" % i) for i in range(20)])
            self.api.seen_replace_all(self.root, "名前", "Name")
        self.assertGreater(Fake.bodies, 1)
        self.assertEqual(len(Fake.posts), 20)

    def test_state_is_not_blocked_while_lines_seen_writes(self):
        gate, entered = threading.Event(), threading.Event()

        def slow_post(*a, **k):
            entered.set()
            gate.wait(5)
            return True
        with self.lang(self.LANG), mock.patch.object(self.api, "_un_post", side_effect=slow_post):
            t = threading.Thread(target=self.api.seen_replace_all, args=(self.root, "A", "AA"))
            t.start()
            try:
                self.assertTrue(entered.wait(5))
                t0 = time.perf_counter()
                self.api.get_state()
                self.assertLess(time.perf_counter() - t0, 0.5)
            finally:
                gate.set()
                t.join(5)


class TestSeenListing(UnityCase):
    def test_counts_come_with_the_page_and_search_ignores_case(self):
        Fake.failures = [{"time": "1", "source": "う", "reason": "refusal", "rejected": "",
                          "to": self.LANG}]
        with self.lang(self.LANG):
            self.api.save_seen(self.root, "い", "Bb")
            r = self.api.lines_seen(self.root, "edited", "", 0, 0)
            self.assertEqual(r["counts"], {"all": 3, "kept": 1, "edited": 1, "offlist": 0})
            self.assertEqual(r["total"], 1)
            self.assertEqual(self.api.lines_seen(self.root, "all", " bB ", 0, 50)["total"], 1)

    def test_info_counts_this_games_lines(self):
        with self.lang(self.LANG):
            self.assertEqual(self.api.unity_info(self.root)["seen"], 3)
        os.remove(self.path)
        with self.lang(self.LANG):
            self.assertEqual(self.api.unity_info(self.root)["seen"], 0)


class TestInstallJobs(UnityCase):
    def run_job(self, start):
        jid = start()
        end, seen = time.time() + 5, []
        while time.time() < end:
            seen += self.bus.drain()
            hit = [e for e in seen if e.get("job") == jid and e["type"] in ("job.done", "job.error")]
            if hit:
                return hit[0], [e["text"] for e in seen if e["type"] == "job.log"]
            time.sleep(0.01)
        self.fail("job never finished")

    def test_reinstall_uninstalls_then_installs(self):
        calls = []
        with mock.patch("rpgt.web.api_unity.install_game.load_manifest", return_value={"lang": "x"}), \
                mock.patch("rpgt.web.api_unity.install_game.uninstall",
                           side_effect=lambda g, on_log=None: calls.append(("u", g)) or 0), \
                mock.patch("rpgt.web.api_unity.install_game.install",
                           side_effect=lambda g, l, on_log=None: calls.append(("i", g, l)) or 0):
            ev, _ = self.run_job(lambda: self.api.unity_reinstall(self.root, "zh-Hans"))
        self.assertEqual(ev["type"], "job.done")
        self.assertEqual(ev["result"], {"root": self.root, "lang": "zh-Hans"})
        self.assertEqual(calls, [("u", self.root), ("i", self.root, "zh-Hans")])
        calls.clear()
        with mock.patch("rpgt.web.api_unity.install_game.load_manifest", return_value=None), \
                mock.patch("rpgt.web.api_unity.install_game.uninstall",
                           side_effect=lambda g, on_log=None: calls.append(("u", g)) or 0), \
                mock.patch("rpgt.web.api_unity.install_game.install",
                           side_effect=lambda g, l, on_log=None: calls.append(("i", g, l)) or 0):
            self.run_job(lambda: self.api.unity_reinstall(self.root))
        self.assertEqual(calls, [("i", self.root, "zh-Hant")])      # nothing to uninstall first

    def test_reinstall_stops_when_uninstall_fails(self):
        with mock.patch("rpgt.web.api_unity.install_game.load_manifest", return_value={}), \
                mock.patch("rpgt.web.api_unity.install_game.uninstall", return_value=2), \
                mock.patch("rpgt.web.api_unity.install_game.install") as inst:
            ev, logs = self.run_job(lambda: self.api.unity_reinstall(self.root))
        self.assertEqual(ev["type"], "job.error")
        self.assertIn("Uninstall failed (exit code 2)", ev["message"])
        inst.assert_not_called()

    def test_reconfigure_logs_changes(self):
        with mock.patch("rpgt.web.api_unity.install_game.reconfigure",
                        return_value={"changes": ["Language: zh-Hant -> en"],
                                      "url": "http://127.0.0.1:4404/translate"}) as rc:
            ev, logs = self.run_job(lambda: self.api.unity_reconfigure(self.root, "en"))
        rc.assert_called_once_with(self.root, "en")
        self.assertEqual(ev["result"], {"root": self.root, "lang": "en",
                                        "url": "http://127.0.0.1:4404/translate"})
        self.assertIn("Language: zh-Hant -> en", logs)
        with mock.patch("rpgt.web.api_unity.install_game.reconfigure",
                        side_effect=ValueError("not installed")):
            ev, _ = self.run_job(lambda: self.api.unity_reconfigure(self.root, "en"))
        self.assertEqual((ev["type"], ev["message"]), ("job.error", "not installed"))

    def test_uninstall(self):
        with mock.patch("rpgt.web.api_unity.install_game.uninstall", return_value=0) as un:
            ev, _ = self.run_job(lambda: self.api.unity_uninstall(self.root))
        un.assert_called_once()
        self.assertEqual(ev["result"], {"root": self.root})
        with mock.patch("rpgt.web.api_unity.install_game.uninstall", return_value=1):
            ev, _ = self.run_job(lambda: self.api.unity_uninstall(self.root))
        self.assertEqual(ev["type"], "job.error")
        with mock.patch.object(self.api._jobs, "busy", return_value={"kind": "x"}):
            with self.assertRaises(ApiError):
                self.api.unity_uninstall(self.root)


class TestUndoAfterSave(UnityCase):
    def test_save_seen_clears_replace_undo(self):
        with self.lang(self.LANG):
            self.api.seen_replace_all(self.root, "A", "AA")
            self.api.save_seen(self.root, "い", "B2")
            self.assertEqual(self.api.seen_undo(self.root), 0)
