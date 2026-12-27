# -*- coding: utf-8 -*-
"""The desktop window around the web Api: native dialogs, file drop, the event pump, and the live
server (started with the app when Settings say so, stopped on close).
`webview` is imported in run() only: tests import this module without it."""
import json
import logging
import os
import sys
import threading
import time

from rpgt import core, readers, ui_state
from rpgt.unity import active_game, install_game
from rpgt.web import winsize
from rpgt.web.api import Api, ApiError
from rpgt.web.events import EventBus
from rpgt.web.jobs import SHUTDOWN_S, JobRunner
from rpgt.web.livesrv import LiveServer
from rpgt.web.running import RunningGame
from rpgt.web.winsize import MIN_SIZE, SIZE

UI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "index.html")
TITLE = "RPG-Translator"
BACKGROUND = "#17181c"   # app.css --ink-0, so the window does not flash white before the page
PUMP_S = 0.1
RETRIES = 20             # a batch the page keeps throwing on is dropped after this many tries
JS_EVENTS = "window.rpgt && window.rpgt.events(%s)"   # true once the page took the batch
JS_PROBE = "window.rpgt && window.rpgt.probe ? window.rpgt.probe() : null"
SMOKE_S, SMOKE_MAX_S = 2.0, 10.0
DROP_HELP = "Drop a game folder, its .exe, a project file or an MTool export (.json)"
EXE_WALK_UP = 2          # a dropped .exe's game may be this many folders above it (MV: <game>/nw)
NO_WEBVIEW = ("pywebview is not installed for %s.\n"
              "Start the app with run-ui.bat, or install it:  py -3.14 -m pip install pywebview\n"
              "The classic window still works:  python -m rpgt.gui")


# ---------------------------------------------------------------- file drop
def is_project_file(path) -> bool:
    """A project.json (any name): a JSON object with "lines" and "engine"."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(d, dict) and isinstance(d.get("lines"), list) \
        and isinstance(d.get("engine"), str)


def is_mtool_export(path) -> bool:
    """An MTool text export: a JSON object of text to text."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return False
    return isinstance(d, dict) and all(isinstance(v, str) for v in d.values())


def is_game_root(folder) -> bool:
    """A reader or the Unity installer recognises `folder` itself (not a game inside it)."""
    if readers.detect(folder) is not None:
        return True
    u = install_game.detect_game(folder)
    return bool(u["ok"]) and os.path.normcase(os.path.abspath(u["root"])) == \
        os.path.normcase(os.path.abspath(folder))


def exe_game_root(exe) -> str:
    """The game a dropped .exe belongs to: its folder, or the first recognised folder at most
    EXE_WALK_UP above it; its folder when none is."""
    folder = here = os.path.dirname(exe)
    for _ in range(EXE_WALK_UP + 1):
        if is_game_root(here):
            return here
        up = os.path.dirname(here)
        if up == here:
            break
        here = up
    return folder


def route_drop(api, path) -> str:
    """Do what dropping `path` means; returns the action for the page.
    Folder -> add_game; .exe -> add_game(its game, see exe_game_root) + set_exe; project .json ->
    open_project_file; an MTool export -> "mtool_select" (the MTool page shows it; Translate starts it)."""
    p = os.path.normpath(path)
    if os.path.isdir(p):
        api.add_game(p)
        return "add_game"
    if os.path.isfile(p) and p.lower().endswith(".exe"):
        folder = exe_game_root(p)
        api.add_game(folder)
        api.set_exe(folder, p)
        return "add_game"
    if os.path.isfile(p) and p.lower().endswith(".json"):
        if is_project_file(p):
            api.open_project_file(p)
            return "open_project_file"
        if is_mtool_export(p):
            return "mtool_select"
        raise ApiError("Not a project file or an MTool export (a JSON object of text): %s"
                       % os.path.basename(p))
    raise ApiError("%s: %s" % (DROP_HELP, os.path.basename(p)))


class ApiErrorQuiet(logging.Filter):
    """pywebview logs a full traceback for every exception from a js_api method; an ApiError is
    an expected, user-facing failure (the page still gets the rejection), so drop only those."""

    def filter(self, record) -> bool:
        try:
            msg = record.getMessage().rstrip()
        except Exception:
            return True
        last = msg.rsplit("\n", 1)[-1]
        return not (msg.startswith("Traceback") and
                    (last.startswith("rpgt.web.api_base.ApiError") or last.startswith("ApiError")))


def drop_paths(event) -> list:
    """Full paths of the files in a pywebview drop event (pywebview >= 5 adds them)."""
    files = ((event or {}).get("dataTransfer") or {}).get("files") or []
    return [f["pywebviewFullPath"] for f in files
            if isinstance(f, dict) and f.get("pywebviewFullPath")]


def on_drop(api, bus, event) -> None:
    """Route each dropped path; tell the page with drop.done / drop.error."""
    for path in drop_paths(event):
        try:
            bus.emit("drop.done", action=route_drop(api, path), path=path)
        except Exception as e:  # noqa: BLE001 - runs on pywebview's thread: report, never raise
            bus.emit("drop.error", path=path, message=str(e) or type(e).__name__)


# ---------------------------------------------------------------- events -> page
class Pump:
    """Delivers the bus to the page every `interval` s. A batch the page did not take
    (not loaded yet, or evaluate failed) goes again before anything newer."""

    def __init__(self, bus, evaluate, interval=PUMP_S):
        self._bus, self._evaluate, self._interval = bus, evaluate, interval
        self._held, self._fails = [], 0
        self._loaded = False     # the page took a batch once: a falsy answer is now a failure
        self._halt = threading.Event()
        self._thread = None

    def tick(self) -> int:
        """Send one batch; returns how many events the page took."""
        batch = self._held or self._bus.drain()
        if not batch:
            return 0
        if self._halt.is_set():
            self._held = batch
            return 0
        try:   # ASCII-only script: lone surrogates from game text cannot reach pythonnet
            took = bool(self._evaluate(JS_EVENTS % json.dumps(batch)))
        except Exception:  # noqa: BLE001 - window closing, or the page threw
            took = False
            self._fails += 1
        else:
            if not took and self._loaded:   # edgechromium swallows script errors as None
                self._fails += 1
        self._loaded = self._loaded or took
        if took or self._fails >= RETRIES:
            self._held, self._fails = [], 0
            return len(batch) if took else 0
        self._held = batch
        return 0

    def start(self) -> None:
        self._halt.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="rpgt-event-pump")
        self._thread.start()

    def _loop(self):
        while not self._halt.wait(self._interval):
            self.tick()

    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def halt(self) -> None:
        """Stop sending without waiting (the window's closing event runs on the GUI thread)."""
        self._halt.set()

    def stop(self, timeout=1.0) -> None:
        self._halt.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)


# ---------------------------------------------------------------- dialogs
class PywebviewDialogs:
    """api_base.Dialogs on the window's native dialogs (pywebview 6 takes no title)."""

    def __init__(self, kinds, window=None):
        self.kinds = kinds      # webview.FileDialog
        self.window = window    # set once the window exists

    @staticmethod
    def _first(res):
        if not res:
            return None
        return str(res) if isinstance(res, str) else str(res[0])

    def pick_folder(self, title, directory=""):
        return self._first(self.window.create_file_dialog(self.kinds.FOLDER,
                                                          directory=directory or ""))

    def pick_file(self, title, patterns, directory=""):
        return self._first(self.window.create_file_dialog(
            self.kinds.OPEN, directory=directory or "", file_types=tuple(patterns or ())))

    def save_file(self, title, name, directory=""):
        return self._first(self.window.create_file_dialog(
            self.kinds.SAVE, directory=directory or "", save_filename=name or ""))


# ---------------------------------------------------------------- the app
def make_live(bus, provider_id, config=None) -> LiveServer:
    """The live server on config.json's xunity_host / xunity_port."""
    if config is None:
        try:
            config = core.load_config()
        except (OSError, ValueError):
            config = {}
    return LiveServer(bus, provider_id, config.get("xunity_host", "127.0.0.1"),
                      int(config.get("xunity_port", 4404)))


class App:
    """Everything the window needs except the window itself (tests build it with fakes)."""

    def __init__(self, dialogs, *, bus=None, jobs=None, running=None, live=None):
        self.bus = bus if bus is not None else EventBus()
        self.jobs = jobs if jobs is not None else JobRunner(self.bus)
        self.running = running if running is not None else RunningGame(self.bus)
        self.live = live if live is not None else make_live(self.bus, self.provider_id)
        self.api = Api(self.bus, dialogs, jobs=self.jobs, running=self.running, live=self.live)
        self.pump = None
        self.snapper = None
        self._lock = threading.Lock()   # started() vs shutdown(): no server started after close
        self._closed = False

    def provider_id(self):
        return self.api._live_provider_id()

    def started(self, evaluate) -> None:
        """The window is up: deliver events to the page, autostart the live server."""
        with self._lock:
            if self._closed:
                return
            self.pump = Pump(self.bus, evaluate)
            self.pump.start()
            self.api._live_autostart()

    def keep_shape(self, native, resize, move):
        """The window is shown: snap it to the UI's ratio from now on, its size saved in ui.json.
        Returns the started winsize.Snapper (feed it the resized event), None after close."""
        with self._lock:
            if self._closed:
                return None
            self.snapper = winsize.Snapper(native, resize, move, save=self.api._save_window_size)
            self.snapper.start()
            return self.snapper

    def drop(self, event) -> None:
        on_drop(self.api, self.bus, event)

    def closing(self) -> None:
        """The window is closing: no more evaluate_js, no more snaps (runs on the GUI thread)."""
        pump, snapper = self.pump, self.snapper
        if pump is not None:
            pump.halt()
        if snapper is not None:
            snapper.stop(wait=False)

    def shutdown(self, job_wait=SHUTDOWN_S) -> None:
        """Window closed: stop the pump, stop the job (it saves), kill the live server.
        A job that does not stop in time: the open project is saved as it is now."""
        with self._lock:
            self._closed = True
            pump, snapper = self.pump, self.snapper
        if snapper is not None:
            snapper.stop()
        if pump is not None:
            pump.stop()
        if not self.jobs.shutdown(job_wait):
            self.api._save_on_exit()
        self.live.stop()


def _smoke(window):
    """RPGT_WEB_SMOKE=1: print what the page shows, then close the window."""
    time.sleep(SMOKE_S)
    end, probe = time.time() + SMOKE_MAX_S, None
    while True:
        try:
            probe = window.evaluate_js(JS_PROBE)
        except Exception as e:  # noqa: BLE001
            probe = {"error": repr(e)}
        if (isinstance(probe, dict) and probe.get("ready")) or time.time() > end:
            break
        time.sleep(0.25)
    try:
        print("smoke:", json.dumps(probe, ensure_ascii=False), flush=True)
    except UnicodeEncodeError:
        print("smoke:", json.dumps(probe), flush=True)
    window.destroy()


def run(smoke=None) -> None:
    """Open the window; returns when it is closed."""
    try:
        import webview
        from webview.dom import DOMEventHandler
    except ImportError:
        raise SystemExit(NO_WEBVIEW % sys.executable) from None
    if smoke is None:
        smoke = os.environ.get("RPGT_WEB_SMOKE") == "1"
    logging.getLogger("pywebview").addFilter(ApiErrorQuiet())
    dialogs = PywebviewDialogs(webview.FileDialog)
    active_game.clear()     # left behind by a session that did not see its game close
    app = App(dialogs)
    saved = ui_state.web_window_size(ui_state.load_ui_state())
    x, y, width, height = winsize.start_window(saved, winsize.primary_work_area())
    window = webview.create_window(TITLE, UI, js_api=app.api, width=width, height=height, x=x, y=y,
                                   min_size=MIN_SIZE, background_color=BACKGROUND)
    dialogs.window = window

    def shown():
        native = winsize.Win32Window.of(window)
        snapper = app.keep_shape(native, window.resize, window.move) if native else None
        if snapper is not None:
            window.events.resized += snapper.on_resized
            snapper.kick(fill=None if saved else winsize.FIRST_SHARE)   # safety net: the window already opens at its final size

    def bind_drop():
        # a loaded handler runs after pywebview's own, which forgets earlier DOM bindings
        window.dom.document.events.drop += DOMEventHandler(app.drop, True, True)

    window.events.loaded += bind_drop
    window.events.shown += shown
    window.events.closing += app.closing

    def started():
        app.started(window.evaluate_js)
        if smoke:
            _smoke(window)

    try:
        webview.start(started, debug=os.environ.get("RPGT_WEB_DEBUG") == "1")
    finally:
        app.shutdown()
