# -*- coding: utf-8 -*-
"""Api mixin: settings, the games list, opening a game folder or project file, Play."""
import base64
import os

from rpgt import library, paths, project_ops, readers, ui_logic, ui_state
from rpgt import project as project_mod
from rpgt.unity import install_game
from rpgt.web.api_base import BUSY, ApiBase, ApiError
from rpgt.web.running import AlreadyRunning

UNITY = "unity"  # games.json engine of a folder install_game.detect_game recognises
UNITY_LABEL = "Unity"
PROJECT_FILES = ["Project (*.json)", "All files (*.*)"]
EXE_FILES = ["Programs (*.exe)"]


def game_kind(engine):
    """"rpg" (a reader reads it), "unity" or "unknown", from a games.json engine."""
    if engine == UNITY:
        return "unity"
    return "rpg" if engine in readers.READERS else "unknown"


def engine_label(engine):
    """The engine as the UI names it ("" when unknown)."""
    if engine == UNITY:
        return UNITY_LABEL
    cls = readers.READERS.get(engine)
    return cls.label if cls else ""


class LibraryApi(ApiBase):
    # ---------------------------------------------------------------- state, settings
    def get_state(self) -> dict:
        return {"settings": dict(self._settings), "games": self.list_games(),
                "current": self._current(), "busy": self._jobs.busy(),
                "running": self._running.current(),
                "live": self._live.status() if self._live is not None else None,
                "languages": [[c[0], c[2]] for c in ui_logic.LANG_CHOICES],
                "modes": list(ui_state.CHOICES["mode"])}

    def set_settings(self, patch: dict) -> dict:
        """Validate and save the given keys (ui.json). Returns all settings."""
        if not isinstance(patch, dict):
            raise ApiError("settings must be an object")
        try:
            clean = {k: ui_state.clean_setting(k, v) for k, v in patch.items()}
        except ValueError as e:
            raise ApiError(str(e)) from None
        with self._lock:
            self._settings.update(clean)
            self._save_settings()
            return dict(self._settings)

    # ---------------------------------------------------------------- games list
    def list_games(self) -> list:
        """Most recently opened first."""
        with self._lock:
            items = [dict(e) for e in library.ordered(self._games)]
        return [self._row(e) for e in items]

    def _row(self, e):
        root = e["root"]
        missing = not os.path.isdir(root)
        engine = e.get("engine") or ""
        return {"root": root, "name": e.get("name") or root, "engine": engine,
                "label": engine_label(engine), "kind": game_kind(engine),
                "lines": int(e.get("lines") or 0),
                "done": int(e.get("done") or 0), "patched": bool(e.get("patched")),
                "opened": e.get("opened") or "", "exe": e.get("exe") or "",
                "missing": missing, "icon": None if missing else self._icon(root)}

    def _icon(self, root):
        """The game's icon as a data URL, read again only when the file changes."""
        path = library.find_icon(root)
        if path is None:
            return None
        try:
            mtime = os.stat(path).st_mtime_ns
        except OSError:
            return None
        key = os.path.normcase(root)
        with self._lock:
            hit = self._icons.get(key)
        if hit is not None and hit[:2] == (path, mtime):
            return hit[2]
        try:
            with open(path, "rb") as f:
                url = "data:image/png;base64," + base64.b64encode(f.read()).decode("ascii")
        except OSError:
            return None
        with self._lock:
            self._icons[key] = (path, mtime, url)
        return url

    def _entry(self, root):
        with self._lock:
            e = library.find(self._games, root) if isinstance(root, str) and root else None
            if e is None:
                raise ApiError("Not in the games list: %s" % root)
            return dict(e)

    def add_game(self, path: "str | None" = None) -> "dict | None":
        """Remember a folder (None: ask) and open it; while a job runs it is only remembered.
        Returns {game: list_games row, opened: bool, current: open_game result | None}."""
        if path is None:
            path = self._dialogs.pick_folder("Add a game folder",
                                             directory=self._settings.get("projects_dir") or "")
            if not path:
                return None
        root = self._folder(path)
        try:
            cur = self.open_game(root)
        except ApiError as e:
            if str(e) != BUSY:
                raise
            cur = None
            self._touch(root, opened=True)
        return {"game": self._row(self._entry(root)), "opened": cur is not None, "current": cur}

    def find_folder(self, root: str, path: "str | None" = None) -> "dict | None":
        """A moved game: point its entry at `path` (None: ask). Its .exe and project settings
        come along; one inside the old folder moves with it. Returns the list_games row."""
        e = self._entry(root)
        old = e["root"]
        if path is None:
            near = os.path.dirname(old)
            path = self._dialogs.pick_folder(
                "Where is %s now?" % (e.get("name") or old),
                directory=near if os.path.isdir(near) else self._settings.get("projects_dir") or "")
            if not path:
                return None
        new = self._folder(path)
        info = {k: v for k, v in e.items() if k not in ("root", "name")}
        for k in ("exe", "project"):
            v = info.get(k) or ""
            if os.path.isabs(v) and self._inside(v, old):
                info[k] = os.path.join(new, os.path.relpath(v, old))
        with self._lock:
            library.remove(self._games, old)
            library.touch(self._games, new, **info)
            self._save_games()
        self._bus.emit("games.changed")
        return self._row(self._entry(new))

    def remove_game(self, root: str) -> None:
        """Forget the entry only; the game, its project and backups stay."""
        if not isinstance(root, str) or not root:
            raise ApiError("No folder given")
        with self._lock:
            library.remove(self._games, root)
            self._save_games()
        self._bus.emit("games.changed")

    # ---------------------------------------------------------------- open
    def open_game(self, root: str) -> dict:
        """Detect the folder, load its project if saved, make it the current game.
        Returns the current game info plus log (list of str)."""
        self._require_idle()
        root = self._folder(root)
        e = self._touch(root, opened=True)
        proj_path = e.get("project") or ""
        if not os.path.isfile(proj_path):
            proj_path = project_ops.project_path(root)
        found = project_ops.detect_folder(root, proj_path, self._backup_dir(root))
        cls, unity, warning = found["reader"], None, ""
        if cls is not None:
            engine, label = cls.name, cls.label
        else:
            unity = install_game.detect_game(root)
            if unity["ok"]:
                engine, label = UNITY, unity["label"]
            else:
                engine, label, unity = "", "", None
                warning = project_ops.no_reader_warning(found["archive"])
        if found["project"] is None and os.path.isfile(proj_path):
            warning = " ".join(w for w in (warning, project_ops.UNREADABLE) if w)
        info = {"engine": engine}
        if found["patched"] is not None:
            info["patched"] = found["patched"]
        self._touch(root, **info)
        proj = found["project"]
        self._set_current(
            {"root": root, "name": e["name"], "kind": game_kind(engine), "engine": engine,
             "label": label, "patched": found["patched"], "warning": warning, "unity": unity},
            proj, proj_path if (cls is not None or proj is not None) else None, cls)
        log = list(found["log"])
        if proj is not None:
            log.append("Loaded existing project (%d lines)." % len(proj.lines))
            log += self._adopt()
        return dict(self._current(), log=log)

    def open_project_file(self, path: "str | None" = None) -> "dict | None":
        """Open a project.json (None: ask), wherever it is kept. Returns like open_game."""
        self._require_idle()
        if path is None:
            path = self._dialogs.pick_file("Open a project file", PROJECT_FILES,
                                           directory=self._settings.get("projects_dir") or "")
            if not path:
                return None
        path = os.path.normpath(path)
        try:
            proj = project_mod.Project.load(path)
        except Exception as e:
            raise ApiError("Could not load %s: %s" % (path, e)) from None
        root = os.path.normpath(proj.root)
        here = os.path.isdir(root)
        default = project_ops.project_path(root)
        own = os.path.isfile(default) and os.path.samefile(path, default)
        patched = project_ops.patched_state(root, self._backup_dir(root)) if here else None
        info = {"engine": proj.engine, "project": "" if own else path}  # opened again from here
        if patched is not None:
            info["patched"] = patched
        e = self._touch(root, opened=True, **info)
        cls = readers.READERS.get(proj.engine)
        self._set_current(
            {"root": root, "name": e["name"], "kind": game_kind(proj.engine), "engine": proj.engine,
             "label": cls.label if cls else proj.engine, "patched": patched,
             "warning": "" if here else "The game folder in this project no longer exists.",
             "unity": None},
            proj, path, cls)
        log = ["Loaded project %s (%d lines)." % (path, len(proj.lines))] + self._adopt()
        return dict(self._current(), log=log)

    def save_project_copy(self, path: "str | None" = None) -> "str | None":
        """Write the open project to another file (None: ask); keep working on the original."""
        self._require_idle()
        with self._lock:
            proj, cur_path = self._project, self._project_path
        if proj is None:
            raise ApiError("No project is open")
        if path is None:
            path = self._dialogs.save_file("Save a copy of the project", "project.json",
                                           directory=os.path.dirname(cur_path or ""))
            if not path:
                return None
        path = os.path.normpath(path)
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            proj.save(path)
        except OSError as e:
            raise ApiError("Could not save %s: %s" % (path, e)) from None
        return path

    # ---------------------------------------------------------------- play
    def play(self, root: str) -> "dict | None":
        """Start the game's exe (guessed, or asked when unsure). One running game at a time.
        Returns {root, name, kind, pid}, or None when the exe dialog was cancelled."""
        try:
            self._running.check()  # before asking for an exe
        except AlreadyRunning as err:
            raise ApiError(str(err)) from None
        e = self._entry(root)
        self._folder(e["root"])
        exe = e.get("exe")
        if not exe or not os.path.isfile(os.path.join(e["root"], exe)):
            exe = library.best_exe(e["root"]) or self._ask_exe(e)
            if not exe:
                return None
            e = self._touch(e["root"], exe=exe)
        kind = game_kind(e.get("engine") or "")
        if kind == "unity" and self._live is not None:
            self._live.start()   # the game asks it for every line; a no-op when it runs
        try:
            return self._running.start(e, kind)
        except AlreadyRunning as err:
            raise ApiError(str(err)) from None
        except OSError as err:
            raise ApiError("Could not start %s: %s" % (exe, err)) from None

    def _ask_exe(self, e):
        f = self._dialogs.pick_file("Which .exe starts %s?" % e.get("name"), EXE_FILES,
                                    directory=e["root"])
        return library.exe_value(e["root"], f) if f else None

    def set_exe(self, root: str, path: "str | None" = None) -> "str | None":
        """Choose the .exe Play starts (None: ask). Returns it as stored."""
        e = self._entry(root)
        if path is None:
            exe = self._ask_exe(e)
            if not exe:
                return None
        else:
            full = path if os.path.isabs(path) else os.path.join(e["root"], path)
            if not os.path.isfile(full):
                raise ApiError("Not a file: %s" % full)
            exe = library.exe_value(e["root"], full)
        self._touch(e["root"], exe=exe)
        return exe

    def show_folder(self, root: str) -> None:
        paths.open_path(self._folder(root))
