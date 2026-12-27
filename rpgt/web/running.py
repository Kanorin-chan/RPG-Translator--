# -*- coding: utf-8 -*-
"""The one game started with Play: its process; game.started / game.exited events."""
import os
import threading
import time

from rpgt import library
from rpgt.unity import active_game
from rpgt.web.events import EventBus

POLL_S = 2.0


class AlreadyRunning(Exception):
    """Play refused: the game started earlier is still running."""


def _refused(info):
    return AlreadyRunning("%s is still running. Close it first." % info["name"])


class RunningGame:
    def __init__(self, bus: EventBus, launch=None, poll_s: float = POLL_S):
        self._bus = bus
        self._launch = launch or library.launch  # entry -> process with .pid and .poll()
        self._poll_s = poll_s
        self._lock = threading.Lock()
        self._cur = None  # (info dict, process)

    def start(self, entry: dict, kind: str) -> dict:
        """Launch entry's exe. Raises AlreadyRunning, or OSError from the launcher."""
        with self._lock:
            if self._cur is not None:
                raise _refused(self._cur[0])
            if kind == "unity":   # before the game asks for its first line
                active_game.set_active(entry["root"])
            try:
                proc = self._launch(entry)
            except BaseException:
                active_game.clear(entry["root"])
                raise
            info = {"root": entry["root"], "name": entry.get("name") or os.path.basename(entry["root"]),
                    "kind": kind, "pid": proc.pid}
            self._cur = (info, proc)
        self._bus.emit("game.started", **info)
        threading.Thread(target=self._watch, args=(info, proc), daemon=True,
                         name="rpgt-running-game").start()
        return dict(info)

    def check(self) -> None:
        """Raises AlreadyRunning while a game started earlier still runs."""
        cur = self.current()
        if cur is not None:
            raise _refused(cur)

    def current(self) -> "dict | None":
        with self._lock:
            return dict(self._cur[0]) if self._cur is not None else None

    def _watch(self, info, proc):
        while proc.poll() is None:
            time.sleep(self._poll_s)
        active_game.clear(info["root"])
        with self._lock:
            if self._cur is not None and self._cur[1] is proc:
                self._cur = None
        self._bus.emit("game.exited", root=info["root"])
