# -*- coding: utf-8 -*-
"""Shared core of the web Api: ApiError, the Dialogs it needs, and the state every mixin uses.
pywebview exposes every public attribute of the Api to JS (walking into objects), so all state
here is private and only the mixins' public methods are reachable from JS."""
import os
import threading
from typing import Protocol

from rpgt import library, project_ops, providers, runner, ui_state
from rpgt.ui_logic import summary_counts
from rpgt.web.events import EventBus
from rpgt.web.jobs import JobRunner
from rpgt.web.running import RunningGame

BUSY = "busy"  # ApiError message while a job runs
UNITY_RUNNING = "A Unity game is running and is using the model. Close it first."
PROGRESS_STEPS = 10    # a `less` log milestone every 100 / PROGRESS_STEPS percent
SHOW_CHARS = 60        # a source / translation in a `full` log line


def first_line(text, n=SHOW_CHARS):
    return (text or "").strip().split("\n")[0][:n]


class ApiError(Exception):
    """A refusal or failure for the user; pywebview rejects the JS promise with str(e).
    `code` (optional) lets the UI offer a follow-up, e.g. "changed" -> Overwrite anyway."""

    def __init__(self, message="", code=""):
        super().__init__(message)
        self.code = code


class Dialogs(Protocol):
    """Native dialogs; each returns the chosen path, or None when cancelled.
    patterns: pywebview file types, e.g. ["Project (*.json)", "All files (*.*)"]."""

    def pick_folder(self, title: str, directory: str = "") -> "str | None": ...

    def pick_file(self, title: str, patterns: list, directory: str = "") -> "str | None": ...

    def save_file(self, title: str, name: str, directory: str = "") -> "str | None": ...


class ApiBase:
    def __init__(self, bus: EventBus, dialogs: Dialogs, *, jobs: "JobRunner | None" = None,
                 running: "RunningGame | None" = None, live=None):
        self._bus = bus
        self._dialogs = dialogs
        self._jobs = jobs if jobs is not None else JobRunner(bus)
        self._running = running if running is not None else RunningGame(bus)
        self._live = live              # LiveServer once it exists, else None
        self._lock = threading.RLock()  # pywebview runs each JS call on its own thread
        self._settings = ui_state.settings_from(ui_state.load_ui_state())
        self._games = library.load()
        self._icons = {}               # normcase(root) -> (icon path, mtime_ns, data URL)
        self._game = None              # the open game's info (see _current), or None
        self._project = None           # its Project, or None
        self._project_path = None      # where that project is saved
        self._reader = None            # its reader class (RPG games)

    # ---------------------------------------------------------------- guards
    def _require_idle(self):
        if self._jobs.busy():
            raise ApiError(BUSY)

    def _require_no_unity(self):
        """A running Unity game uses the model through the live server: no other model job."""
        cur = self._running.current()
        if cur and cur.get("kind") == "unity":
            raise ApiError(UNITY_RUNNING)

    def _run_setup(self, unity_ok=False):
        """(provider, cfgs, concurrency) for a model run, or ApiError. unity_ok: a single short
        request, allowed while a Unity game uses the model."""
        if not unity_ok:
            self._require_no_unity()
        items = providers.load_providers()
        prov = project_ops.default_provider(self._settings, items)
        problem = project_ops.provider_problem(prov)
        if problem:
            raise ApiError(problem[1])
        cfgs = project_ops.build_cfgs(self._settings, items, prov)
        return prov, cfgs, int(prov.get("concurrency") or 1)

    @staticmethod
    def _folder(path):
        """normpath of an existing folder, else ApiError."""
        if not isinstance(path, str) or not path.strip():
            raise ApiError("No folder given")
        p = os.path.normpath(path)
        if not os.path.isdir(p):
            raise ApiError("Folder not found: %s" % p)
        return p

    @staticmethod
    def _inside(path, root):
        """`path` is in the folder `root` (any case, either slash)."""
        try:
            return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == \
                os.path.abspath(root)
        except ValueError:      # another drive
            return False

    # ---------------------------------------------------------------- games.json / ui.json
    def _touch(self, root, opened=False, **info):
        """Remember a game folder and update its entry. Returns a copy of the entry."""
        with self._lock:
            e, changed = library.remember(self._games, root, opened=opened, **info)
            e = dict(e)
        if changed:
            self._bus.emit("games.changed")
        return e

    def _save_games(self):
        try:
            library.save(self._games)
        except OSError as e:
            raise ApiError("Could not write games.json: %s" % e) from None

    def _save_settings(self):
        with self._lock:
            state = ui_state.load_ui_state()  # keeps what the Tk UI stores there
            state["settings"] = dict(self._settings)
            if not ui_state.save_ui_state(state):
                raise ApiError("Could not write ui.json")

    def _save_window_size(self, width, height):
        """The web window's size for the next start (top-level ui.json key, not a setting)."""
        with self._lock:
            state = ui_state.load_ui_state()
            state[ui_state.WEB_WINDOW] = {"width": int(width), "height": int(height)}
            if not ui_state.save_ui_state(state):
                raise ApiError("Could not write ui.json")

    def _backup_dir(self, root):
        return project_ops.backup_dir(self._settings, root)

    # ---------------------------------------------------------------- the open game
    def _set_current(self, game, project, project_path, reader):
        with self._lock:
            self._game, self._project = game, project
            self._project_path, self._reader = project_path, reader

    def _current(self):
        """JSON info of the open game, or None."""
        with self._lock:
            if self._game is None:
                return None
            d = dict(self._game)
            d.update(project_path=self._project_path, has_project=self._project is not None,
                     lines=len(self._project.lines) if self._project is not None else 0)
            return d

    def _sync_counts(self):
        """The games list shows the open project's progress."""
        with self._lock:
            proj, game = self._project, self._game
        if proj is not None and game is not None:
            c = summary_counts(proj)
            self._touch(game["root"], lines=c["translatable"], done=c["done"])

    def _save_project(self):
        with self._lock:
            proj, path = self._project, self._project_path
        if proj is None or not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            proj.save(path)
        except OSError as e:
            raise ApiError("Could not save the project: %s" % e) from None
        self._sync_counts()

    def _save_on_exit(self):
        """App closing while a job still runs: save the open project as it is in memory."""
        try:
            self._save_project()
        except ApiError:
            pass

    def _adopt(self):
        """A project just opened: flag refusals older runs accepted, save. Returns log lines."""
        with self._lock:
            proj = self._project
        if proj is None:
            return []
        hit = runner.flag_refusals(proj)
        if not hit:
            self._sync_counts()
            return []
        log = ["Flagged %d line(s) where the model refused instead of translating "
               "(Review, status kept)." % len(hit)]
        try:
            self._save_project()
        except ApiError as e:
            log.append(str(e))
        return log
