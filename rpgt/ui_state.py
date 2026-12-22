# -*- coding: utf-8 -*-
"""ui.json for both UIs (Tk and web): where it lives, read/write, the default Settings and
what each setting may hold. No tkinter. Stdlib only."""
import json
import os

from rpgt import core, paths, runlog
from rpgt.ui_logic import LANG_BY_LABEL, LANG_CHOICES

CHOICES = {
    "mode": ("dynamic", "strict_ja"),
    "theme": ("dark", "light"),
    "log_level": runlog.LEVELS,
    "library_view": ("grid", "compact", "list"),
    "library_sort": ("recent", "name", "progress"),
}
INT_RANGES = {"context_window": (0, 50), "batch_size": (1, 200)}
_TEXT = ("projects_dir", "backups_dir", "default_provider")
_BOOL = ("live_server_autostart",)
WEB_WINDOW = "web_window"   # the web window's last size {"width", "height"}; Tk keeps "geometry"
_MAX_PX = 100000


def ui_json_path():
    base = os.environ.get("APPDATA")
    d = os.path.join(base, "RPG-Translator") if base else os.path.join(paths.PACKAGE, "gui")
    return os.path.join(d, "ui.json")


def load_ui_state():
    try:
        with open(ui_json_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_ui_state(state):
    try:
        path = ui_json_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def web_window_size(state):
    """(width, height) the web window saved, or None unless two positive whole numbers."""
    d = state.get(WEB_WINDOW)
    if not isinstance(d, dict):
        return None
    wh = (d.get("width"), d.get("height"))
    return wh if all(type(v) is int and 0 < v < _MAX_PX for v in wh) else None


def default_settings():
    cfg = {}
    try:
        cfg = core.load_config()
    except Exception:
        pass
    lang = cfg.get("target_language", "Traditional Chinese")
    if lang not in LANG_BY_LABEL:
        lang = LANG_CHOICES[0][0]
    return {
        "target_language": lang, "mode": cfg.get("mode", "dynamic"),
        "context_window": int(cfg.get("context_window", 4)),
        "batch_size": int(cfg.get("batch_size", 40)),
        "theme": "dark", "projects_dir": "", "backups_dir": "",
        "default_provider": "",
        "log_level": "normal", "live_server_autostart": True,
        "library_view": "grid", "library_sort": "recent",
    }


def settings_from(state):
    """default_settings() with the known keys saved in a ui.json state applied."""
    s = default_settings()
    saved = state.get("settings")
    if isinstance(saved, dict):
        s.update({k: v for k, v in saved.items() if k in s})
    return s


def clean_setting(key, value):
    """`value` as it is stored for `key`. Raises ValueError for an unknown key or a bad value.
    Numbers are clamped to INT_RANGES, as the Settings page does."""
    if key in CHOICES or key == "target_language":
        allowed = CHOICES.get(key) or tuple(LANG_BY_LABEL)
        if value not in allowed:
            raise ValueError("%s must be one of: %s" % (key, ", ".join(allowed)))
        return value
    if key in INT_RANGES:
        if isinstance(value, bool):
            raise ValueError("%s must be a number" % key)
        try:
            n = int(float(value))
        except (TypeError, ValueError):
            raise ValueError("%s must be a number" % key) from None
        lo, hi = INT_RANGES[key]
        return max(lo, min(hi, n))
    if key in _BOOL:
        if not isinstance(value, bool):
            raise ValueError("%s must be true or false" % key)
        return value
    if key in _TEXT:
        if not isinstance(value, str):
            raise ValueError("%s must be text" % key)
        return value.strip()
    raise ValueError("unknown setting: %s" % key)
