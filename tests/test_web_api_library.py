# -*- coding: utf-8 -*-
"""Web Api core: settings, the games list, open, play. No window, no real game, no LLM:
fake dialogs, a private APPDATA, synthetic games, subprocess.Popen mocked.
Run: cd tests && PYTHONUTF8=1 PYTHONPATH=.. python -m unittest test_web_api_library"""
import base64
import inspect
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from rpgt import library, paths, project_ops, ui_state
from rpgt.readers import rpgmmv
from rpgt.web import api_library
from rpgt.web.api import Api, ApiError
from rpgt.web.events import EventBus
from rpgt.web.running import RunningGame
from test_rpgmmv import build

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


class FakeDialogs:
    """Answers queued per kind; records every call (title, directory)."""

    def __init__(self):
        self.answers = {"folder": [], "file": [], "save": []}
        self.calls = []

    def _next(self, kind, title, directory):
        self.calls.append((kind, title, directory))
        q = self.answers[kind]
        return q.pop(0) if q else None

    def pick_folder(self, title, directory=""):
        return self._next("folder", title, directory)

    def pick_file(self, title, patterns, directory=""):
        return self._next("file", title, directory)

    def save_file(self, title, name, directory=""):
        return self._next("save", title, directory)


def write(path, data=b""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def unity_game(root, name="Kokage"):
    """The files install_game.detect_game looks for: <name>_Data, UnityPlayer.dll, the exe."""
    os.makedirs(os.path.join(root, name + "_Data"), exist_ok=True)
    for f in ("UnityPlayer.dll", name + ".exe", "UnityCrashHandler64.exe"):
        write(os.path.join(root, f))
    return root


def fake_proc(pid=4321):
    p = mock.MagicMock()
    p.pid = pid
    p.poll.return_value = None
    return p


class ApiCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = mock.patch.dict(os.environ, {"APPDATA": self.tmp})
        self._env.start()
        data = mock.patch.object(paths, "DATA_DIR", os.path.join(self.tmp, "data"))
        data.start()
        self.addCleanup(data.stop)
        self.bus = EventBus()
        self.dialogs = FakeDialogs()
        self.api = self.new_api()

    def new_api(self):
        return Api(self.bus, self.dialogs, running=RunningGame(self.bus, poll_s=0.02))

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def mv_game(self, name="g"):
        return os.path.normpath(build(os.path.join(self.tmp, name)))

    def wait_event(self, type_, timeout=3.0):
        end = time.time() + timeout
        seen = []
        while time.time() < end:
            seen += self.bus.drain()
            hit = [e for e in seen if e["type"] == type_]
            if hit:
                return hit[0]
            time.sleep(0.01)
        self.fail("no %s event; got %r" % (type_, [e["type"] for e in seen]))


class TestSettings(ApiCase):
    def test_settings_defaults_and_patch(self):
        self.assertEqual(self.api.get_state()["languages"][0], ["Traditional Chinese", "zh-Hant"])
        s = self.api.get_state()["settings"]
        self.assertEqual((s["log_level"], s["live_server_autostart"], s["library_view"],
                          s["library_sort"]), ("normal", True, "grid", "recent"))
        for k in ("target_language", "mode", "context_window", "batch_size", "theme",
                  "projects_dir", "backups_dir", "default_provider"):
            self.assertIn(k, s)
        with mock.patch.object(ui_state.core, "load_config", return_value={}):
            defaults = ui_state.default_settings()
        for k, v in defaults.items():                                 # every key settable
            self.assertEqual(ui_state.clean_setting(k, v), v, k)
        ui = os.path.join(self.tmp, "RPG-Translator", "ui.json")
        write(ui, json.dumps({"geometry": "900x600+30+30"}).encode("utf-8"))  # the Tk UI's keys

        out = self.api.set_settings({"library_view": "list", "batch_size": 17, "log_level": "full",
                                     "live_server_autostart": False, "projects_dir": "  D:\\ゲーム  "})
        self.assertEqual((out["library_view"], out["batch_size"], out["log_level"],
                          out["live_server_autostart"], out["projects_dir"]),
                         ("list", 17, "full", False, "D:\\ゲーム"))
        with open(ui, encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["geometry"], "900x600+30+30")       # kept
        self.assertEqual(saved["settings"]["library_view"], "list")
        self.assertEqual(self.new_api().get_state()["settings"]["batch_size"], 17)  # reloaded

        self.assertEqual(self.api.set_settings({"batch_size": 999})["batch_size"], 200)  # clamped
        for bad in ({"library_view": "huge"}, {"library_sort": "size"}, {"log_level": "loud"},
                    {"nope": 1}, {"batch_size": "many"}, {"live_server_autostart": "yes"},
                    {"target_language": "Klingon"}):
            with self.assertRaises(ApiError, msg=bad):
                self.api.set_settings(bad)
        self.assertEqual(self.api.get_state()["settings"]["library_view"], "list")  # untouched

    def test_state_lists_the_modes(self):
        self.assertEqual(self.api.get_state()["modes"], list(ui_state.CHOICES["mode"]))
        self.assertEqual(self.api.set_settings({"mode": "strict_ja"})["mode"], "strict_ja")

    def test_only_methods_are_public(self):
        # pywebview exposes every public attribute of the js_api object to JS, walking into
        # objects: state must stay private so only these methods are reachable
        for name in dir(self.api):
            if not name.startswith("_"):
                self.assertTrue(inspect.ismethod(getattr(self.api, name)), name)


class TestGames(ApiCase):
    def test_add_open_remove_game(self):
        g = self.mv_game()
        self.assertIsNone(self.api.add_game())                      # dialog cancelled
        self.dialogs.answers["folder"].append(g)
        r = self.api.add_game()
        self.assertTrue(r["opened"])
        self.assertEqual((r["current"]["kind"], r["current"]["engine"], r["current"]["root"]),
                         ("rpg", "rpgmmv", g))
        self.assertFalse(r["current"]["has_project"])
        self.assertEqual(r["game"]["kind"], "rpg")
        rows = self.api.list_games()
        self.assertEqual([(x["root"], x["engine"], x["kind"], x["missing"]) for x in rows],
                         [(g, "rpgmmv", "rpg", False)])
        self.assertEqual(set(rows[0]), {"root", "name", "engine", "label", "kind", "lines", "done",
                                        "patched", "opened", "exe", "missing", "icon"})
        self.assertEqual(rows[0]["label"], rpgmmv.Reader.label)
        self.assertIn("games.changed", [e["type"] for e in self.bus.drain()])

        # a saved project is loaded on open; the games list gets its counts
        proj, _log = project_ops.extract_project(rpgmmv.Reader, g, project_ops.project_path(g),
                                                 None, None)
        cur = self.api.open_game(g)
        self.assertTrue(cur["has_project"])
        self.assertEqual(cur["lines"], len(proj.lines))
        self.assertEqual(cur["project_path"], project_ops.project_path(g))
        row = self.api.list_games()[0]
        self.assertEqual((row["lines"], row["done"]),
                         (sum(1 for l in proj.lines if l.status != "skipped"), 0))
        self.assertEqual(self.api.get_state()["current"]["root"], g)
        json.dumps(self.api.get_state())                            # everything JSON-able

        self.api.remove_game(g)
        self.assertEqual(self.api.list_games(), [])
        self.assertEqual(library.load(), [])
        self.assertTrue(os.path.isdir(g))                           # only the entry is gone

    def test_open_refuses_while_busy(self):
        g = self.mv_game()
        gate = threading.Event()
        self.api._jobs.start("translate", lambda job: gate.wait(5) and None)
        try:
            with self.assertRaises(ApiError) as cm:
                self.api.open_game(g)
            self.assertEqual(str(cm.exception), "busy")
            with self.assertRaises(ApiError):
                self.api.open_project_file(os.path.join(g, "x.json"))
            r = self.api.add_game(g)                                 # remembered, not opened
            self.assertFalse(r["opened"])
            self.assertIsNone(self.api.get_state()["current"])
            self.assertEqual([x["root"] for x in self.api.list_games()], [g])
            self.assertEqual(self.api.get_state()["busy"]["kind"], "translate")
        finally:
            gate.set()
        end = time.time() + 3
        while self.api._jobs.busy() and time.time() < end:
            time.sleep(0.01)
        self.assertEqual(self.api.open_game(g)["kind"], "rpg")

    def test_unity_game_detected_as_unity(self):
        u = unity_game(os.path.join(self.tmp, "Kokage ASMR"))
        cur = self.api.open_game(u)
        self.assertEqual((cur["kind"], cur["engine"]), ("unity", "unity"))
        self.assertTrue(cur["unity"]["ok"])
        self.assertEqual(cur["label"], cur["unity"]["label"])
        self.assertEqual(library.load()[0]["engine"], "unity")
        self.assertEqual(self.api.list_games()[0]["kind"], "unity")
        self.assertEqual(self.api.list_games()[0]["label"], api_library.UNITY_LABEL)
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        cur = self.api.open_game(empty)
        self.assertEqual(cur["kind"], "unknown")
        self.assertTrue(cur["warning"])

    def test_encrypted_archive_says_why(self):
        g = os.path.join(self.tmp, "vxace")
        write(os.path.join(g, "Game.rgss3a"), b"RGSSAD\x00\x03")
        self.assertEqual(project_ops.archive_status_of(g), "archive-encrypted")
        cur = self.api.open_game(g)
        self.assertEqual(cur["kind"], "unknown")
        self.assertIn("encrypted archive", cur["warning"])

    def test_missing_folder_is_flagged(self):
        g = self.mv_game()
        write(os.path.join(g, "icon", "icon.png"), PNG)
        self.api.add_game(g)
        shutil.rmtree(g)
        row = self.api.list_games()[0]
        self.assertTrue(row["missing"])
        self.assertIsNone(row["icon"])
        for call in (lambda: self.api.open_game(g), lambda: self.api.play(g),
                     lambda: self.api.show_folder(g)):
            with mock.patch.object(api_library.paths, "open_path"), \
                    self.assertRaises(ApiError) as cm:
                call()
            self.assertIn("not found", str(cm.exception))

    def test_icon_data_url(self):
        g = self.mv_game()
        self.assertIsNone(library.find_icon(g))
        www = write(os.path.join(g, "www", "icon", "icon.png"), PNG)
        self.assertEqual(library.find_icon(g), www)
        top = write(os.path.join(g, "icon", "icon.png"), PNG + b"top")
        self.assertEqual(library.find_icon(g), top)                 # icon/ first
        self.api.add_game(g)
        url = self.api.list_games()[0]["icon"]
        prefix = "data:image/png;base64,"
        self.assertTrue(url.startswith(prefix))
        self.assertEqual(base64.b64decode(url[len(prefix):]), PNG + b"top")
        # cached per root and mtime: same mtime -> cached, new mtime -> read again
        st = os.stat(top)
        write(top, PNG + b"new")
        os.utime(top, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(self.api.list_games()[0]["icon"], url)
        os.utime(top, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        self.assertEqual(base64.b64decode(self.api.list_games()[0]["icon"][len(prefix):]),
                         PNG + b"new")

    def test_open_project_file_and_save_copy(self):
        g = self.mv_game()
        elsewhere = os.path.join(self.tmp, "kept elsewhere", "mine.json")
        proj, _ = project_ops.extract_project(rpgmmv.Reader, g, elsewhere, None, None)
        self.assertIsNone(self.api.open_project_file())               # dialog cancelled
        self.dialogs.answers["file"].append(elsewhere)
        cur = self.api.open_project_file()
        self.assertEqual((cur["root"], cur["kind"], cur["project_path"], cur["lines"]),
                         (g, "rpg", os.path.normpath(elsewhere), len(proj.lines)))
        self.assertEqual(library.load()[0]["project"], os.path.normpath(elsewhere))
        # opening the folder again uses the project file kept outside <game>/_rpgt
        self.assertEqual(self.api.open_game(g)["project_path"], os.path.normpath(elsewhere))

        copy = os.path.join(self.tmp, "copies", "copy.json")
        self.assertEqual(self.api.save_project_copy(copy), os.path.normpath(copy))
        self.assertTrue(os.path.isfile(copy))
        self.assertEqual(self.api.get_state()["current"]["project_path"],
                         os.path.normpath(elsewhere))                 # still working on the original
        self.dialogs.answers["save"].append(os.path.join(self.tmp, "copies", "two.json"))
        self.assertTrue(self.api.save_project_copy().endswith("two.json"))
        self.assertEqual(self.dialogs.calls[-1][2], os.path.dirname(os.path.normpath(elsewhere)))
        with self.assertRaises(ApiError):
            self.api.open_project_file(os.path.join(self.tmp, "nothing.json"))


class TestFindFolder(ApiCase):
    def test_find_folder_keeps_exe_and_project(self):
        old = self.mv_game("old")
        self.api.add_game(old)
        elsewhere = os.path.join(self.tmp, "keep", "p.json")
        self.api._touch(old, exe="bin\\Game.exe", project=elsewhere, lines=10, done=4)
        shutil.rmtree(old)                                            # moved away
        new = self.mv_game("new home")
        self.assertIsNone(self.api.find_folder(old))                  # dialog cancelled
        self.dialogs.answers["folder"].append(new)
        row = self.api.find_folder(old)
        self.assertEqual((row["root"], row["exe"], row["missing"]), (new, "bin\\Game.exe", False))
        self.assertEqual([e["root"] for e in library.load()], [new])
        e = library.find(library.load(), new)
        self.assertEqual((e["project"], e["lines"], e["done"]), (elsewhere, 10, 4))
        self.assertIn("games.changed", [x["type"] for x in self.bus.drain()])

    def test_project_inside_the_old_folder_moves_with_it(self):
        old = self.mv_game("old")
        self.api.add_game(old)
        self.api._touch(old, project=os.path.join(old, "mine", "p.json"),
                        exe=os.path.join(self.tmp, "tools", "run.exe"))
        new = self.mv_game("new")
        row = self.api.find_folder(old, new)
        e = library.find(library.load(), row["root"])
        self.assertEqual(e["project"], os.path.join(new, "mine", "p.json"))
        self.assertEqual(e["exe"], os.path.join(self.tmp, "tools", "run.exe"))   # outside: kept
        with self.assertRaises(ApiError):
            self.api.find_folder("C:\\not\\in\\list", new)


class TestPlay(ApiCase):
    def test_play_tracks_one_game(self):
        g = self.mv_game()
        write(os.path.join(g, "Game.exe"))
        write(os.path.join(g, "notification_helper.exe"))
        h = self.mv_game("other")
        write(os.path.join(h, "Game.exe"))
        self.api.add_game(g)
        self.api.add_game(h)
        proc = fake_proc()
        with mock.patch.object(library.subprocess, "Popen", return_value=proc) as po:
            r = self.api.play(g)
            self.assertEqual(r, {"root": g, "name": "g", "kind": "rpg", "pid": 4321})
            self.assertEqual(po.call_args[0][0], [os.path.join(g, "Game.exe")])
            self.assertEqual(po.call_args[1]["cwd"], g)
            self.assertEqual(self.api.get_state()["running"], r)
            self.assertEqual(library.find(library.load(), g)["exe"], "Game.exe")  # remembered
            for other in (g, h):
                with self.assertRaises(ApiError):
                    self.api.play(other)
            self.assertEqual(po.call_count, 1)
            proc.poll.return_value = 0                              # the game closes
            self.assertEqual(self.wait_event("game.exited")["root"], g)
            self.assertIsNone(self.api.get_state()["running"])
            self.api.play(h)
            self.assertEqual(po.call_count, 2)
            proc.poll.return_value = 0

    def test_play_asks_when_unsure_and_set_exe(self):
        g = self.mv_game()
        write(os.path.join(g, "alpha.exe"))
        write(os.path.join(g, "beta.exe"))
        self.api.add_game(g)
        self.assertIsNone(self.api.play(g))                           # asked, cancelled
        self.assertEqual(self.dialogs.calls[-1][2], g)               # dialog opens in the game
        self.dialogs.answers["file"].append(os.path.join(g, "beta.exe"))
        with mock.patch.object(library.subprocess, "Popen", return_value=fake_proc(9)) as po:
            self.assertEqual(self.api.play(g)["pid"], 9)
        self.assertEqual(po.call_args[0][0], [os.path.join(g, "beta.exe")])
        self.assertEqual(self.api.set_exe(g, os.path.join(g, "alpha.exe")), "alpha.exe")
        outside = write(os.path.join(self.tmp, "tools", "launcher.exe"))
        self.assertEqual(self.api.set_exe(g, outside), os.path.normpath(outside))
        self.assertEqual(library.load()[0]["exe"], os.path.normpath(outside))

    def test_paths_with_japanese_and_spaces(self):
        g = self.mv_game("ゲーム 体験 v1")
        write(os.path.join(g, "Game.exe"))
        write(os.path.join(g, "www", "icon", "icon.png"), PNG)
        self.dialogs.answers["folder"].append(g)
        cur = self.api.add_game()["current"]
        self.assertEqual((cur["root"], cur["name"], cur["kind"]), (g, "ゲーム 体験 v1", "rpg"))
        row = self.api.list_games()[0]
        self.assertEqual(row["name"], "ゲーム 体験 v1")
        self.assertTrue(row["icon"].startswith("data:image/png;base64,"))
        with open(library.games_path(), encoding="utf-8") as f:
            self.assertIn("ゲーム 体験 v1", f.read())                  # stored as text, not escapes
        self.assertEqual(self.api.set_exe(g, os.path.join(g, "Game.exe")), "Game.exe")
        with mock.patch.object(library.subprocess, "Popen", return_value=fake_proc()) as po:
            self.api.play(g)
        self.assertEqual(po.call_args[0][0], [os.path.join(g, "Game.exe")])
        self.assertEqual(po.call_args[1]["cwd"], g)
        with mock.patch.object(api_library.paths, "open_path") as sf:
            self.api.show_folder(g)
        sf.assert_called_once_with(g)
        self.api._running._cur = None                                 # forget the fake process

    def test_play_on_a_unity_game_starts_the_live_server_first(self):
        order = []

        class Live:
            host, port = "127.0.0.1", 4404

            def start(self):
                order.append("live.start")
                return {"running": True}

            def status(self):
                return {"running": False}
        u = unity_game(os.path.join(self.tmp, "Kokage"))
        g = self.mv_game()
        write(os.path.join(g, "Game.exe"))
        api = Api(self.bus, self.dialogs, running=RunningGame(self.bus, poll_s=0.02), live=Live())
        api.open_game(u)
        api.add_game(g)
        proc = fake_proc()
        with mock.patch.object(library.subprocess, "Popen",
                               side_effect=lambda *a, **k: order.append("launch") or proc):
            api.play(u)
            self.assertEqual(order, ["live.start", "launch"])
            proc.poll.return_value = 0
            self.wait_event("game.exited")
            proc.poll.return_value = None
            api.play(g)                                          # an RPG game: no live server
        self.assertEqual(order, ["live.start", "launch", "launch"])
        api._running._cur = None

    def test_running_game_emits_exit_once(self):
        bus = EventBus()
        proc = fake_proc(7)
        rg = RunningGame(bus, launch=lambda e: proc, poll_s=0.01)
        info = rg.start({"root": "C:\\g", "name": "g"}, "unity")
        self.assertEqual(info, {"root": "C:\\g", "name": "g", "kind": "unity", "pid": 7})
        self.assertEqual(rg.current()["kind"], "unity")
        self.assertEqual([e for e in bus.drain() if e["type"] == "game.started"],
                         [dict(info, type="game.started")])           # the top bar shows it
        proc.poll.return_value = 0
        end = time.time() + 3
        while rg.current() is not None and time.time() < end:
            time.sleep(0.01)
        time.sleep(0.05)
        self.assertEqual([e for e in bus.drain() if e["type"] == "game.exited"],
                         [{"type": "game.exited", "root": "C:\\g"}])


if __name__ == "__main__":
    unittest.main()
