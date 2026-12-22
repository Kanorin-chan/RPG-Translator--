# -*- coding: utf-8 -*-
"""rpgt/web/app.py without a window: drop routing, the event pump, live server autostart and the
close order, the pywebview dialogs, LiveApi. Never imports webview.
Run: cd tests && PYTHONUTF8=1 PYTHONPATH=.. python -m unittest test_web_app"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from rpgt import providers, ui_state
from rpgt.web import app as webapp
from rpgt.web.api import Api, ApiError
from rpgt.web.events import EventBus
from test_rpgmmv import build
from test_web_api_library import FakeDialogs, unity_game, write
from test_winsize import FakeWin


class FakeApi:
    """The three methods route_drop may call."""

    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail

    def _do(self, name, path):
        self.calls.append((name, path))
        if self.fail:
            raise ApiError(self.fail)

    def add_game(self, path=None):
        self._do("add_game", path)

    def open_project_file(self, path=None):
        self._do("open_project_file", path)

    def mtool_translate(self, path=None):
        self._do("mtool_translate", path)

    def set_exe(self, root, path=None):
        self._do("set_exe", (root, path))


class FakeLive:
    def __init__(self, order=None):
        self.order = order if order is not None else []
        self.host, self.port = "127.0.0.1", 4404

    def start(self):
        self.order.append("live.start")
        return {"running": True, "port": self.port}

    def stop(self):
        self.order.append("live.stop")

    def status(self):
        return {"running": True, "port": self.port}


class FakeJobs:
    def __init__(self, order):
        self.order = order

    def busy(self):
        return None

    def stop(self):
        pass

    def shutdown(self, timeout=30):
        self.order.append("jobs.shutdown")
        return True


class FakeWindow:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def create_file_dialog(self, dialog_type, directory="", allow_multiple=False,
                           save_filename="", file_types=()):
        self.calls.append((dialog_type, directory, save_filename, tuple(file_types)))
        return self.answer


class Kinds:   # stands in for webview.FileDialog
    OPEN, FOLDER, SAVE = 10, 20, 30


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = mock.patch.dict(os.environ, {"APPDATA": self.tmp})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestImport(unittest.TestCase):
    def test_app_module_does_not_import_webview(self):
        self.assertNotIn("webview", sys.modules)
        self.assertTrue(callable(webapp.run))


class TestRouteDrop(TmpCase):
    def test_folder_adds_the_game(self):
        g = os.path.join(self.tmp, "ゲーム フォルダ")
        os.makedirs(g)
        api = FakeApi()
        self.assertEqual(webapp.route_drop(api, g), "add_game")
        self.assertEqual(api.calls, [("add_game", os.path.normpath(g))])

    def test_project_json_opens_the_project(self):
        p = write(os.path.join(self.tmp, "keep", "project.json"), json.dumps(
            {"version": 1, "root": "D:\\g", "engine": "rpgmmv", "meta": {}, "lines": []}).encode())
        api = FakeApi()
        self.assertEqual(webapp.route_drop(api, p), "open_project_file")
        self.assertEqual(api.calls, [("open_project_file", p)])

    def test_other_json_is_only_selected_on_the_mtool_page(self):
        p = write(os.path.join(self.tmp, "ManualTransFile.json"),
                  json.dumps({"こんにちは": "こんにちは", "lines": "x"}, ensure_ascii=False).encode())
        api = FakeApi()
        self.assertEqual(webapp.route_drop(api, p), "mtool_select")
        self.assertEqual(api.calls, [])                                # nothing starts by itself
        for bad in (b"{not json", b'["a"]', b'{"a": 1}', b'{"a": ["b"]}'):
            q = write(os.path.join(self.tmp, "bad.JSON"), bad)
            with self.assertRaises(ApiError, msg=bad) as cm:
                webapp.route_drop(api, q)
            self.assertIn("MTool export", str(cm.exception))
        self.assertEqual(api.calls, [])

    def test_exe_adds_its_folder_and_sets_play(self):
        g = os.path.join(self.tmp, "ゲーム フォルダ")
        exe = write(os.path.join(g, "ゲーム.EXE"))
        api = FakeApi()
        self.assertEqual(webapp.route_drop(api, exe), "add_game")
        self.assertEqual(api.calls, [("add_game", os.path.normpath(g)),
                                     ("set_exe", (os.path.normpath(g), os.path.normpath(exe)))])
        self.assertIn(".exe", webapp.DROP_HELP)

    def test_exe_below_a_game_adds_the_game(self):
        g = os.path.normpath(build(os.path.join(self.tmp, "MV ゲーム")))
        for rel in (("nw", "Game.exe"), ("a", "b", "Game.exe")):           # 1 and 2 levels down
            exe = write(os.path.join(g, *rel))
            api = FakeApi()
            self.assertEqual(webapp.route_drop(api, exe), "add_game")
            self.assertEqual(api.calls, [("add_game", g), ("set_exe", (g, os.path.normpath(exe)))])
        exe = write(os.path.join(g, "a", "b", "c", "Game.exe"))           # 3 down: not walked
        api = FakeApi()
        webapp.route_drop(api, exe)
        self.assertEqual(api.calls[0], ("add_game", os.path.dirname(exe)))

    def test_exe_below_a_unity_game_adds_the_game(self):
        g = os.path.normpath(unity_game(os.path.join(self.tmp, "u")))
        exe = write(os.path.join(g, "tools", "launcher.exe"))
        api = FakeApi()
        webapp.route_drop(api, exe)
        self.assertEqual(api.calls[0], ("add_game", g))

    def test_a_folder_beside_a_unity_game_is_not_that_game(self):
        # detect_game also looks one level down: a parent holding a game is not the game
        unity_game(os.path.join(self.tmp, "shelf", "u"))
        exe = write(os.path.join(self.tmp, "shelf", "other", "bin", "x.exe"))
        api = FakeApi()
        webapp.route_drop(api, exe)
        self.assertEqual(api.calls[0], ("add_game", os.path.dirname(exe)))

    def test_exe_below_a_game_is_stored_relative_to_it(self):
        g = os.path.normpath(build(os.path.join(self.tmp, "g")))
        exe = write(os.path.join(g, "nw", "Game.exe"))
        api = Api(EventBus(), FakeDialogs())
        self.assertEqual(webapp.route_drop(api, exe), "add_game")
        row = [r for r in api.list_games() if os.path.normcase(r["root"]) == os.path.normcase(g)]
        self.assertEqual(len(row), 1)
        self.assertEqual(row[0]["exe"], os.path.join("nw", "Game.exe"))

    def test_anything_else_is_refused(self):
        api = FakeApi()
        txt = write(os.path.join(self.tmp, "readme.txt"))
        for p in (txt, os.path.join(self.tmp, "gone"), os.path.join(self.tmp, "gone.exe")):
            with self.assertRaises(ApiError):
                webapp.route_drop(api, p)
        self.assertEqual(api.calls, [])

    def test_on_drop_emits_per_file(self):
        g = os.path.join(self.tmp, "g")
        os.makedirs(g)
        bus = EventBus()
        event = {"type": "drop", "dataTransfer": {"files": [
            {"name": "g", "pywebviewFullPath": g},
            {"name": "web-only.txt"},                                  # no full path: ignored
            {"name": "x.txt", "pywebviewFullPath": os.path.join(self.tmp, "x.txt")}]}}
        webapp.on_drop(FakeApi(), bus, event)
        evs = bus.drain()
        self.assertEqual([(e["type"], e.get("action")) for e in evs],
                         [("drop.done", "add_game"), ("drop.error", None)])
        self.assertEqual(evs[0]["path"], g)
        self.assertTrue(evs[1]["message"])
        webapp.on_drop(FakeApi(fail="busy"), bus, {"dataTransfer": {"files": [
            {"pywebviewFullPath": g}]}})
        self.assertEqual(bus.drain(), [{"type": "drop.error", "path": g, "message": "busy"}])
        webapp.on_drop(FakeApi(), bus, {})                             # no dataTransfer at all
        self.assertEqual(bus.drain(), [])


class TestPump(unittest.TestCase):
    def test_tick_sends_a_batch_as_js(self):
        bus, sent = EventBus(), []
        pump = webapp.Pump(bus, lambda js: sent.append(js) or True)
        self.assertEqual(pump.tick(), 0)                               # nothing queued: no call
        self.assertEqual(sent, [])
        bus.emit("live.line", source="今日も", translation="今天也")
        bus.emit("job.done", job="ab", result=None)
        self.assertEqual(pump.tick(), 2)
        self.assertEqual(sent, ["window.rpgt && window.rpgt.events(%s)" % json.dumps(
            [{"type": "live.line", "source": "今日も", "translation": "今天也"},
             {"type": "job.done", "job": "ab", "result": None}])])
        self.assertTrue(sent[0].isascii())

    def test_lone_surrogate_goes_as_ascii(self):
        bus, sent = EventBus(), []
        pump = webapp.Pump(bus, lambda js: sent.append(js) or True)
        bus.emit("translate.line", source="壊れ\ud800た", translation="x")  # valid in game JSON
        self.assertEqual(pump.tick(), 1)
        self.assertTrue(sent[0].isascii())
        sent[0].encode("utf-8")                                        # what pythonnet needs
        self.assertIn("\\ud800", sent[0])
        payload = sent[0][len("window.rpgt && window.rpgt.events("):-1]
        self.assertEqual(json.loads(payload)[0]["source"], "壊れ\ud800た")

    def test_swallowed_error_counts_once_the_page_is_up(self):
        bus, answers = EventBus(), [None, True]
        pump = webapp.Pump(bus, lambda js: answers.pop(0) if answers else None)
        bus.emit("games.changed")
        self.assertEqual(pump.tick(), 0)                               # not loaded: no count
        self.assertEqual(pump.tick(), 1)                               # loaded now
        bus.emit("providers.changed")
        for _ in range(webapp.RETRIES - 1):
            self.assertEqual(pump.tick(), 0)                           # None now = a failure
        self.assertEqual(pump.tick(), 0)
        self.assertEqual(bus.drain(), [])
        self.assertEqual(pump.tick(), 0)                               # dropped, not resent

    def test_halt_stops_sending(self):
        bus, sent = EventBus(), []
        pump = webapp.Pump(bus, lambda js: sent.append(js) or True)
        pump.halt()
        bus.emit("games.changed")
        self.assertEqual(pump.tick(), 0)
        self.assertEqual(sent, [])

    def test_batch_kept_until_the_page_takes_it(self):
        bus, answers, sent = EventBus(), [None, RuntimeError("closed"), True], []

        def evaluate(js):
            sent.append(js)
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a

        pump = webapp.Pump(bus, evaluate)
        bus.emit("games.changed")
        self.assertEqual(pump.tick(), 0)                               # page not ready yet
        bus.emit("providers.changed")
        self.assertEqual(pump.tick(), 0)                               # evaluate failed
        self.assertEqual(pump.tick(), 1)                               # same batch, then taken
        self.assertEqual(sent[0], sent[1])
        self.assertEqual(sent[1], sent[2])
        sent.clear()
        answers.append(True)
        self.assertEqual(pump.tick(), 1)                               # the next event follows
        self.assertIn("providers.changed", sent[0])

    def test_batch_the_page_keeps_throwing_on_is_dropped(self):
        bus, calls = EventBus(), []

        def evaluate(js):
            calls.append(js)
            raise RuntimeError("handler threw")

        pump = webapp.Pump(bus, evaluate)
        bus.emit("games.changed")
        for _ in range(webapp.RETRIES):
            pump.tick()
        self.assertEqual(len(calls), webapp.RETRIES)
        self.assertEqual(pump.tick(), 0)                               # dropped: nothing to send
        self.assertEqual(len(calls), webapp.RETRIES)

    def test_thread_delivers_and_stops(self):
        bus, sent = EventBus(), []
        pump = webapp.Pump(bus, lambda js: sent.append(js) or True, interval=0.01)
        pump.start()
        try:
            bus.emit("games.changed")
            end = time.time() + 3
            while not sent and time.time() < end:
                time.sleep(0.01)
        finally:
            pump.stop()
        self.assertEqual(len(sent), 1)
        self.assertFalse(pump.alive())
        pump.stop()                                                    # twice is fine


class TestLiveWiring(TmpCase):
    def test_make_live_uses_config_host_port(self):
        live = webapp.make_live(EventBus(), lambda: "gemma",
                                config={"xunity_host": "127.0.0.9", "xunity_port": "4500"})
        self.assertEqual((live.host, live.port), ("127.0.0.9", 4500))
        self.assertEqual(live.server_argv()[-2:], ["--provider", "gemma"])
        with mock.patch.object(webapp.core, "load_config", return_value={}):
            live = webapp.make_live(EventBus(), lambda: None)
        self.assertEqual((live.host, live.port), ("127.0.0.1", 4404))  # the server's defaults

    def test_autostart_follows_the_setting(self):
        order = []
        app = webapp.App(FakeDialogs(), live=FakeLive(order))
        app.started(lambda js: True)
        try:
            self.assertEqual(order, ["live.start"])
        finally:
            app.shutdown()
        app.api.set_settings({"live_server_autostart": False})
        order2 = []
        app2 = webapp.App(FakeDialogs(), live=FakeLive(order2))
        app2.started(lambda js: True)
        app2.shutdown()
        self.assertEqual(order2, ["live.stop"])                       # not started, still stopped

    def test_close_stops_jobs_then_live(self):
        order = []
        app = webapp.App(FakeDialogs(), jobs=FakeJobs(order), live=FakeLive(order))
        app.started(lambda js: True)
        self.assertTrue(app.pump.alive())
        app.shutdown()
        self.assertEqual(order, ["live.start", "jobs.shutdown", "live.stop"])
        self.assertFalse(app.pump.alive())

    def test_shutdown_before_start(self):
        order = []
        app = webapp.App(FakeDialogs(), jobs=FakeJobs(order), live=FakeLive(order))
        app.shutdown()
        app.started(lambda js: True)                                   # late: no orphan server
        self.assertEqual(order, ["jobs.shutdown", "live.stop"])
        self.assertIsNone(app.pump)

    def test_closing_halts_the_pump(self):
        app = webapp.App(FakeDialogs(), live=FakeLive())
        app.closing()                                                  # before start: no-op
        app.started(lambda js: True)
        try:
            app.closing()
            app.bus.emit("games.changed")
            self.assertEqual(app.pump.tick(), 0)
        finally:
            app.shutdown()

    def test_live_provider_is_the_run_provider(self):
        items = [providers.new_provider(id="off", label="Off", kind="local", enabled=False),
                 providers.new_provider(id="mero", label="Mero", kind="local"),
                 providers.new_provider(id="glm", label="GLM", kind="cloud")]
        app = webapp.App(FakeDialogs(), live=FakeLive())
        with mock.patch.object(providers, "load_providers", return_value=items):
            self.assertEqual(app.provider_id(), "mero")                # first enabled
            app.api.set_settings({"default_provider": "glm"})
            self.assertEqual(app.provider_id(), "glm")
        with mock.patch.object(providers, "load_providers", return_value=[]):
            self.assertIsNone(app.provider_id())


class TestWindowShape(TmpCase):
    def test_window_sizes_have_the_design_ratio(self):
        self.assertEqual(webapp.SIZE, (1280, 720))
        self.assertEqual(webapp.MIN_SIZE, (960, 540))

    def wait_saved(self, size):
        end = time.time() + 3
        while time.time() < end:
            if ui_state.web_window_size(ui_state.load_ui_state()) == size:
                return
            time.sleep(0.01)
        self.fail("ui.json has %r" % (ui_state.web_window_size(ui_state.load_ui_state()),))

    def test_shape_snaps_and_saves_the_size(self):
        app = webapp.App(FakeDialogs(), live=FakeLive())
        win = FakeWin(w=1504, h=700)
        win.snapper = snap = app.keep_shape(win, win.resize, win.move)
        try:
            snap.kick()
            self.wait_saved((1504, 876))
            self.assertEqual(win.calls, [("resize", 1504, 876)])
        finally:
            app.shutdown()
        self.assertFalse(snap.alive())

    def test_closing_stops_snapping(self):
        app = webapp.App(FakeDialogs(), live=FakeLive())
        win = FakeWin()
        win.snapper = snap = app.keep_shape(win, win.resize, win.move)
        app.closing()                                                  # GUI thread: no wait
        win.drag(1400, 760)
        self.assertFalse(snap.pending())
        app.shutdown()
        self.assertFalse(snap.alive())
        self.assertEqual(win.calls, [])

    def test_no_shape_after_close(self):
        app = webapp.App(FakeDialogs(), live=FakeLive())
        app.shutdown()
        win = FakeWin()
        self.assertIsNone(app.keep_shape(win, win.resize, win.move))


class TestCloseDuringRun(TmpCase):
    def test_project_saved_when_the_job_does_not_stop(self):
        from rpgt import project as project_mod
        root = os.path.join(self.tmp, "g")
        path = os.path.join(root, "_rpgt", "project.json")
        line = project_mod.Line(id="a#1", file="f", scene="s", order=0, kind="dialogue",
                                source="猫")
        app = webapp.App(FakeDialogs(), live=FakeLive())
        app.api._set_current({"root": root, "name": "g"},
                             project_mod.Project(root, "rpgmmv", [line], {}), path, None)
        gate, began = threading.Event(), threading.Event()

        def work(job):
            line.translation, line.status = "貓", "ok"
            began.set()
            gate.wait(5)                 # stuck in a model call: never sees the stop flag
        app.jobs.start("translate", work)
        self.assertTrue(began.wait(5))
        try:
            app.shutdown(job_wait=0.1)
        finally:
            gate.set()
        self.assertEqual(project_mod.Project.load(path).lines[0].translation, "貓")


class TestLiveApi(TmpCase):
    def test_without_a_live_server(self):
        api = Api(EventBus(), FakeDialogs())
        self.assertEqual(api.live_status(), {"running": False})
        with self.assertRaises(ApiError):
            api.live_start()
        self.assertIsNone(api.live_stop())

    def test_start_stop_status(self):
        order = []
        api = Api(EventBus(), FakeDialogs(), live=FakeLive(order))
        self.assertEqual(api.live_start(), {"running": True, "port": 4404})
        self.assertEqual(api.live_status(), {"running": True, "port": 4404})
        api.live_stop()
        self.assertEqual(order, ["live.start", "live.stop"])


class TestDialogs(unittest.TestCase):
    def test_maps_to_pywebview_dialogs(self):
        d = webapp.PywebviewDialogs(Kinds)
        d.window = w = FakeWindow(("D:\\ゲーム\\a",))
        self.assertEqual(d.pick_folder("Add a game folder", directory="D:\\"), "D:\\ゲーム\\a")
        self.assertEqual(d.pick_file("Open", ["Project (*.json)", "All files (*.*)"]), "D:\\ゲーム\\a")
        self.assertEqual(d.save_file("Save", "project.json", directory="D:\\x"), "D:\\ゲーム\\a")
        self.assertEqual(w.calls, [
            (Kinds.FOLDER, "D:\\", "", ()),
            (Kinds.OPEN, "", "", ("Project (*.json)", "All files (*.*)")),
            (Kinds.SAVE, "D:\\x", "project.json", ())])
        d.window = FakeWindow(None)
        self.assertIsNone(d.pick_folder("x"))                          # cancelled
        d.window = FakeWindow("D:\\one.json")                          # some backends: a str
        self.assertEqual(d.save_file("x", "a.json"), "D:\\one.json")


class TestQuietApiErrors(unittest.TestCase):
    @staticmethod
    def rec(msg):
        import logging
        return logging.LogRecord("pywebview", logging.ERROR, __file__, 1, msg, None, None)

    @staticmethod
    def tb(exc_line):
        return ("Traceback (most recent call last):\n  File \"x.py\", line 1, in _call\n"
                "    raise\n" + exc_line + "\n")

    def test_api_error_traceback_is_dropped_others_kept(self):
        f = webapp.ApiErrorQuiet()
        self.assertFalse(f.filter(self.rec(self.tb("rpgt.web.api_base.ApiError: network: URLError(1)"))))
        self.assertTrue(f.filter(self.rec(self.tb("ValueError: boom"))))
        self.assertTrue(f.filter(self.rec("plain message")))


if __name__ == "__main__":
    unittest.main()
