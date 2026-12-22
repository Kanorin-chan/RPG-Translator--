#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The games Kano has opened, remembered across runs (games.json next to providers.json),
and starting a game's .exe. Standard library only; used by the Tk Games page and the web Api."""

import json
import os
import re
import subprocess
import sys
import time
import traceback

from rpgt import core, paths

# .exe files in a game folder that are not the game: crash reporters, uninstallers, setup and
# config tools, runtime installers, nw.js / Electron helpers
_NOT_GAME = re.compile(r"crash|helper|unins|setup|config|update|redist|dxweb|nwjc|notification",
                       re.I)
_PREFERRED = ("game.exe", "gamepro.exe")  # RPG Maker and Wolf name their exe this way
_DETACHED = (0x00000008 | 0x00000200) if sys.platform == "win32" else 0  # outlives the app


def games_path():
    base = os.environ.get("APPDATA")
    d = os.path.join(base, "RPG-Translator") if base else paths.DATA_DIR
    return os.path.join(d, "games.json")


def load():
    try:
        with open(games_path(), encoding="utf-8") as f:
            items = json.load(f)
        return [e for e in items if isinstance(e, dict) and e.get("root")]
    except (OSError, ValueError):
        return []


def save(items):
    p = games_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    core.atomic_write_json(p, items, indent=1)


def _key(root):
    return os.path.normcase(os.path.normpath(root))


def find(items, root):
    k = _key(root)
    return next((e for e in items if _key(e["root"]) == k), None)


def touch(items, root, opened=False, **info):
    """Remember `root` (once per folder) and update its info. opened=True stamps it as just opened."""
    e = find(items, root)
    if e is None:
        root = os.path.normpath(root)
        e = {"root": root, "name": os.path.basename(root) or root, "added": time.strftime("%Y-%m-%d %H:%M"),
             "opened": time.strftime("%Y-%m-%d %H:%M"), "engine": "", "lines": 0, "done": 0,
             "patched": False, "exe": ""}
        items.append(e)
    elif opened:
        e["opened"] = time.strftime("%Y-%m-%d %H:%M")
    e.update(info)
    return e


def remember(items, root, opened=False, **info):
    """touch(), then save games.json only when something changed. Returns (entry, changed)."""
    e = find(items, root)
    before = dict(e) if e is not None else None
    e = touch(items, root, opened=opened, **info)
    changed = e != before
    if changed:
        try:
            save(items)
        except OSError:
            traceback.print_exc()
    return e, changed


def remove(items, root):
    e = find(items, root)
    if e is not None:
        items.remove(e)


def ordered(items):
    """Most recently opened first."""
    return sorted(items, key=lambda e: e.get("opened") or "", reverse=True)


def progress_text(e):
    n = int(e.get("lines") or 0)
    if not n:
        return "-"
    d = int(e.get("done") or 0)
    return "%d / %d (%d%%)" % (d, n, d * 100 // n)


def find_exe(root):
    """The .exe files in the game folder that may be the game, best guess first."""
    try:
        names = [n for n in os.listdir(root)
                 if n.lower().endswith(".exe") and os.path.isfile(os.path.join(root, n))]
    except OSError:
        return []
    names = sorted((n for n in names if not _NOT_GAME.search(n)), key=str.lower)
    names.sort(key=lambda n: _PREFERRED.index(n.lower()) if n.lower() in _PREFERRED else len(_PREFERRED))
    return names


def best_exe(root):
    """find_exe()'s guess when it is safe to start without asking, else None."""
    c = find_exe(root)
    if len(c) == 1 or (c and c[0].lower() in _PREFERRED):
        return c[0]
    return None


def exe_value(root, path):
    """How a chosen .exe is stored: relative to the game folder when inside it, else absolute."""
    f = os.path.normpath(path)
    inside = os.path.normcase(f).startswith(os.path.normcase(root) + os.sep)
    return os.path.relpath(f, root) if inside else f


def find_icon(root):
    """The game's own icon file (RPG Maker MZ, then MV layout), else None."""
    for rel in (("icon", "icon.png"), ("www", "icon", "icon.png")):
        p = os.path.join(root, *rel)
        if os.path.isfile(p):
            return p
    return None


def launch(e):
    """Start the game's exe in its own folder, detached so it outlives this app."""
    exe = os.path.join(e["root"], e["exe"])  # an absolute exe path stays as it is
    if not os.path.isfile(exe):
        raise FileNotFoundError(exe)
    return subprocess.Popen([exe], cwd=e["root"], creationflags=_DETACHED, close_fds=True)
