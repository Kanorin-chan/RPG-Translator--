import os
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rpgt.web import livesrv
from rpgt.web.events import EventBus

FAKE = textwrap.dedent('''
    import sys, json, time, subprocess, threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    port = int(sys.argv[1])
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    open(sys.argv[2], "w").write(str(child.pid))
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            body = b"ok" if self.path in ("/", "/health") else json.dumps(
                {"cached": 2, "hits": 1, "misses": 1, "avg_ms_new": 5, "provider": "fake"}).encode()
            self.send_response(200); self.end_headers(); self.wfile.write(body)
    print("[10:00:00] 123ms  ja en  ctx=2  \\u3053\\u3093\\u306b\\u3061\\u306f -> hello", flush=True)
    print("[10:00:01] server up", flush=True)
    HTTPServer(("127.0.0.1", port), H).serve_forever()
''')


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def pid_alive(pid):
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid],
                             capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def wait_for(fn, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.1)
    return None


class LiveServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.script = os.path.join(self.tmp.name, "fake.py")
        with open(self.script, "w", encoding="utf-8") as f:
            f.write(FAKE)
        self.pidfile = os.path.join(self.tmp.name, "child.pid")
        self.port = free_port()
        self.bus = EventBus()
        self.logs = []
        self.live = livesrv.LiveServer(
            self.bus, lambda: None, "127.0.0.1", self.port,
            argv=[sys.executable, self.script, str(self.port), self.pidfile],
            on_log=self.logs.append)

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def test_start_status_stop(self):
        self.assertFalse(self.live.status()["running"])
        st = self.live.start()
        self.assertTrue(st["running"])
        self.assertFalse(st["external"])
        self.assertTrue(wait_for(lambda: self.live.health()))
        self.assertTrue(wait_for(lambda: self.live.status()["stats"]))
        self.assertEqual(self.live.status()["stats"]["cached"], 2)
        self.assertEqual(self.live.status()["port"], self.port)
        self.assertEqual(self.live.start()["running"], True)  # no-op second start
        self.live.stop()
        self.assertFalse(self.live.status()["running"])
        self.live.stop()  # twice is safe

    def test_stop_kills_child(self):
        self.live.start()
        self.assertTrue(wait_for(lambda: os.path.exists(self.pidfile)
                                 and open(self.pidfile).read().strip()))
        gpid = int(open(self.pidfile).read())
        proc = self.live._proc
        self.assertTrue(pid_alive(gpid))
        self.live.stop()
        self.assertIsNotNone(proc.poll())
        self.assertTrue(wait_for(lambda: not pid_alive(gpid), 5))
        self.assertFalse(wait_for(lambda: self.live.health(0.3), 1))

    def test_stop_never_started(self):
        self.live.stop()
        self.live.stop()

    def test_port_in_use_reports_and_does_not_spawn(self):
        s = socket.socket()
        s.bind(("127.0.0.1", self.port))
        s.listen(50)
        try:
            st = self.live.start()
            self.assertFalse(st["running"])
            self.assertEqual(st["error"], "port %d is in use by another program" % self.port)
            self.assertIsNone(self.live._proc)
        finally:
            s.close()

    def test_external_server_detected(self):
        other = livesrv.LiveServer(
            EventBus(), lambda: None, "127.0.0.1", self.port,
            argv=[sys.executable, self.script, str(self.port), self.pidfile])
        try:
            other.start()
            self.assertTrue(wait_for(lambda: self.live.health()))
            st = self.live.start()
            self.assertTrue(st["running"])
            self.assertTrue(st["external"])
            self.assertIsNone(self.live._proc)
        finally:
            other.stop()

    def test_provider_is_the_one_it_started_with(self):
        pid = ["gemma"]
        live = livesrv.LiveServer(
            EventBus(), lambda: pid[0], "127.0.0.1", self.port,
            argv=[sys.executable, self.script, str(self.port), self.pidfile])
        try:
            self.assertEqual(live.status()["provider"], "gemma")       # what Start would use
            live.start()
            pid[0] = "glm"                                             # the default changed
            self.assertEqual(live.status()["provider"], "gemma")       # still answering with it
            live.stop()
            self.assertEqual(live.status()["provider"], "glm")
        finally:
            live.stop()

    def test_unexpected_exit_reports_the_last_output(self):
        crash = os.path.join(self.tmp.name, "crash.py")
        with open(crash, "w", encoding="utf-8") as f:
            f.write("for i in range(30):\n    print('line %d' % i, flush=True)\n"
                    "raise SystemExit(3)\n")
        bus = EventBus()
        live = livesrv.LiveServer(bus, lambda: None, "127.0.0.1", self.port,
                                  argv=[sys.executable, crash])
        try:
            live.start()
            st = wait_for(lambda: (lambda s: s if not s["running"] else None)(live.status()))
            self.assertIn("exit code 3", st["error"])
            self.assertEqual(st["tail"][-1], "line 29")
            self.assertEqual(len(st["tail"]), livesrv.TAIL_LINES)
            self.assertTrue(any(e["type"] == "live.status" and "exit code 3" in (e.get("error") or "")
                                for e in bus.drain()))
        finally:
            live.stop()

    def test_stop_is_not_a_crash(self):
        self.live.start()
        self.assertTrue(wait_for(lambda: self.live.health()))
        self.live.stop()
        time.sleep(0.3)                     # the reader thread sees the exit too
        st = self.live.status()
        self.assertNotIn("error", st)
        self.assertNotIn("tail", st)

    def test_parses_feed_lines(self):
        self.assertEqual(
            livesrv.parse_line("[10:00:00] 123ms  ja en  ctx=2  \u3053\u3093 -> hello"),
            {"time": "10:00:00", "source": "\u3053\u3093", "translation": "hello",
             "ms": 123, "cached": False, "status": "ok"})
        self.assertEqual(livesrv.parse_line("[10:00:00] 5ms  ja en  ctx=0  a !! a")["status"], "fail")
        self.assertEqual(livesrv.parse_line("[10:00:00] 5ms  ja en  ctx=0  a == a")["status"], "skip")
        self.assertEqual(
            livesrv.parse_line("[10:00:00] cache  ja en  ctx=0  a -> b"),
            {"time": "10:00:00", "source": "a", "translation": "b",
             "ms": 0, "cached": True, "status": "ok"})
        self.assertIsNone(livesrv.parse_line("[10:00:01] server up on http://x"))
        self.live.start()
        ev = wait_for(lambda: [e for e in self.bus.drain() if e["type"] == "live.line"])
        self.assertTrue(ev)
        self.assertEqual(ev[0]["translation"], "hello")
        self.assertEqual(ev[0]["ms"], 123)
        self.assertTrue(wait_for(lambda: any("server up" in l for l in self.logs)))


if __name__ == "__main__":
    unittest.main()
