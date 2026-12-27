# -*- coding: utf-8 -*-
"""Which Unity game was started with Play: a small file the live server (its own process) reads
to know whose word list to use. Stdlib only."""
import json
import os

from rpgt import core, paths
from rpgt.unity import install_game


def _path():
    return os.path.join(paths.DATA_DIR, "live_game.json")


def game_root(path):
    """The folder with the game's files (it may be one level below the library's folder)."""
    try:
        return os.path.normpath(install_game.find_game_root(path)[0])
    except (ValueError, OSError):
        return os.path.normpath(path)


def read():
    """The game's folder, or "" when none is known."""
    try:
        with open(_path(), encoding="utf-8") as f:
            root = json.load(f).get("root")
        return root if isinstance(root, str) else ""
    except (OSError, ValueError, AttributeError):
        return ""


def set_active(root):
    try:
        os.makedirs(paths.DATA_DIR, exist_ok=True)
        core.atomic_write_json(_path(), {"root": game_root(root)})
    except OSError:
        pass        # the game still starts, with the shared glossary only


def clear(root=None):
    """Forget the game; with `root`, only when it is that one."""
    if root is not None and os.path.normcase(read()) != os.path.normcase(game_root(root)):
        return
    try:
        os.remove(_path())
    except OSError:
        pass
