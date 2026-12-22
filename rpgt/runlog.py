"""Run log file + level tagging. RunLog(None) is a no-op writer."""
import os
import threading
import time

LEVELS = ("less", "normal", "full")


def visible(line_level: str, setting: str) -> bool:
    """True if a line tagged line_level is shown at the given verbosity setting."""
    try:
        return LEVELS.index(line_level) <= LEVELS.index(setting)
    except ValueError:
        return True


class RunLog:
    def __init__(self, path: str | None = None):
        self.path = path
        self._lock = threading.Lock()
        if path:
            parent = os.path.dirname(os.path.abspath(path))
            os.makedirs(parent, exist_ok=True)

    def write(self, text: str, level: str = "normal") -> None:
        if not self.path:
            return
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(f"[{stamp}] {text}\n")
