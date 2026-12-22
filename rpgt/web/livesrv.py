# -*- coding: utf-8 -*-
"""Live XUnity server manager: owns the `python -m rpgt.unity.server` child.

Moved out of the Tk XUnityPage (one copy, shared by the Tk page and the web UI).
Parses the server's stdout log into `live.line` events; polls /stats every 3 s."""
import collections
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import urllib.request

from rpgt import paths
from rpgt.unity import install_game

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STATS_EVERY = 3.0
TAIL_LINES = 20     # raw output lines kept to show why the server stopped
# "[HH:MM:SS] <ms>ms|cache  <from> <to>  ctx=<n>  <src> <tag> <result>"  (server._log)
_LINE_RE = re.compile(r"^\[(\d\d:\d\d:\d\d)\] (\d+ms|cache)  \S+ \S+  ctx=\d+  "
                      r"(.*?) (->|!!|==) (.*)$")
_TAGS = {"->": "ok", "!!": "fail", "==": "skip"}


def parse_line(text):
    """Server log line -> dict(time, source, translation, ms, cached, status) or None."""
    m = _LINE_RE.match(text)
    if not m:
        return None
    hit = m.group(2) == "cache"   # server logs cache hits as "cache" in the ms slot
    return {"time": m.group(1), "source": m.group(3), "translation": m.group(5),
            "ms": 0 if hit else int(m.group(2)[:-2]), "cached": hit,
            "status": _TAGS[m.group(4)]}


def _port_bound(host, port, timeout=0.5):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class LiveServer:
    def __init__(self, bus, provider_id, host, port, argv=None, on_log=None, on_exit=None):
        self.bus = bus
        self.provider_id = provider_id
        self.host = host
        self.port = int(port)
        self._argv = argv           # test seam; default = the real server module
        self.on_log = on_log
        self.on_exit = on_exit
        self._proc = None
        self._provider = None       # the provider our child answers with
        self._ending = None         # the child stop() is killing (its exit is no crash)
        self._external = False
        self._error = None
        self._tail = []             # its last output lines when it died
        self._stats = None
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._thread = None

    # ------------------------------------------------------------------ argv
    def _wanted(self):
        return self.provider_id() if self.provider_id else None

    def server_argv(self, provider=None):
        if self._argv is not None:
            return list(self._argv)
        argv = [sys.executable, "-m", "rpgt.unity.server"]
        pid = provider or self._wanted()
        return argv + ["--provider", pid] if pid else argv

    # ------------------------------------------------------------------ state
    def _ours_alive(self):
        return self._proc is not None and self._proc.poll() is None

    def health(self, timeout=1.0):
        return install_game.probe_health(self.host, self.port, timeout)[0]

    def status(self):
        with self._lock:
            ours = self._ours_alive()
            st = {"running": ours or self._external, "external": self._external and not ours,
                  "port": self.port,
                  # ours: the one it started with; external: unknown (stats name it); off: next
                  "provider": self._provider if ours else None if self._external else self._wanted(),
                  "stats": self._stats}
            if self._error:
                st["error"] = self._error
                if self._tail:
                    st["tail"] = list(self._tail)
            return st

    def _emit_status(self):
        self.bus.emit("live.status", **self.status())

    # ------------------------------------------------------------------ start
    def start(self):
        with self._lock:
            if self._ours_alive():
                return self.status()
            self._error, self._tail = None, []
            self._external = False
            if _port_bound(self.host, self.port):
                if self.health():
                    self._external = True
                    self._begin_polling()
                else:
                    self._error = "port %d is in use by another program" % self.port
                self._emit_status()
                return self.status()
            env = dict(os.environ)
            env["PYTHONUTF8"] = "1"
            pid = self._wanted()
            try:
                proc = subprocess.Popen(
                    self.server_argv(pid), cwd=paths.ROOT, env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                    encoding="utf-8", errors="replace", bufsize=1,
                    creationflags=_CREATE_NO_WINDOW,
                    start_new_session=(os.name != "nt"))   # POSIX: own group, so stop() can killpg
            except Exception as e:
                self._error = "failed to start server: %r" % e
                self._emit_status()
                return self.status()
            self._proc, self._provider = proc, pid
            self._stats = None
            threading.Thread(target=self._reader, args=(proc,), daemon=True).start()
            self._begin_polling()
            self._emit_status()
            return self.status()

    def _reader(self, proc):
        tail = collections.deque(maxlen=TAIL_LINES)
        try:
            for raw in proc.stdout:
                text = raw.rstrip("\n")
                tail.append(text)
                if self.on_log:
                    try:
                        self.on_log(text)
                    except Exception:
                        pass
                ev = parse_line(text)
                if ev:
                    self.bus.emit("live.line", **ev)
        except Exception as e:
            if self.on_log:
                self.on_log("[reader error: %r]" % e)
        code = proc.wait()
        with self._lock:
            if self._proc is proc:
                self._proc = None
                self._stats = None
                if self._ending is not proc:     # nobody stopped it: it died
                    self._error = "The live server stopped by itself (exit code %s)." % code
                    self._tail = list(tail)
        if self.on_exit:
            try:
                self.on_exit(code)
            except Exception:
                pass
        self._emit_status()

    # ------------------------------------------------------------------ stats
    def _begin_polling(self):
        self._wake.clear()
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._poll, daemon=True)
            self._thread.start()

    def _fetch_stats(self):
        url = "http://%s:%d/stats" % (self.host, self.port)
        try:
            with urllib.request.urlopen(url, timeout=1.5) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            return None

    def _poll(self):
        while True:
            with self._lock:
                active = self._ours_alive() or self._external
                check_ext = self._external and not self._ours_alive()
            if not active:
                return
            stats = self._fetch_stats()
            ext_up = self.health() if check_ext else True   # outside the lock
            with self._lock:
                if check_ext and not ext_up:
                    self._external = False
                    stats = None
                if stats is not None:
                    self._stats = stats
            self._emit_status()
            if self._wake.wait(STATS_EVERY):
                return

    # ------------------------------------------------------------------ stop
    @staticmethod
    def _killpg(proc, sig):
        """Signal the child's whole process group (POSIX; the child leads its own session)."""
        try:
            os.killpg(proc.pid, sig)   # session leader: pgid == pid, valid even once it is a zombie
        except Exception:
            try:
                proc.send_signal(sig)
            except Exception:
                pass

    def stop(self):
        """Kill our child and its whole tree. Safe twice / when never started."""
        with self._lock:
            proc = self._proc
            self._ending = proc
            self._external = False
        self._wake.set()
        if proc is None or proc.poll() is not None:
            self._emit_status()
            return
        if os.name == "nt":
            try:   # tree-kill FIRST (terminate would orphan grandchildren)
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True, creationflags=_CREATE_NO_WINDOW,
                               timeout=10)
            except Exception:
                pass
        else:
            self._killpg(proc, signal.SIGTERM)
        try:
            proc.wait(timeout=4)
        except Exception:
            pass
        if os.name != "nt":
            self._killpg(proc, signal.SIGKILL)   # also reaps grandchildren that outlived the leader
        elif proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        with self._lock:
            if self._proc is proc:
                self._proc = None
                self._stats = None
        self._emit_status()
