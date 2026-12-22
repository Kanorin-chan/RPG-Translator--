import threading
import time
import unittest

from rpgt.web.events import EventBus
from rpgt.web.jobs import Busy, JobRunner
from rpgt.runlog import RunLog


def wait_idle(runner, t=1.0):
    end = time.time() + t
    while runner.busy() and time.time() < end:
        time.sleep(0.005)
    if runner._thread is not None:
        runner._thread.join(t)  # events are emitted just after the slot frees


class JobTests(unittest.TestCase):
    def test_one_job_at_a_time(self):
        bus = EventBus()
        r = JobRunner(bus)
        gate = threading.Event()
        r.start("a", lambda job: gate.wait(1) and None)
        with self.assertRaises(Busy):
            r.start("b", lambda job: None)
        self.assertEqual(r.busy()["kind"], "a")
        gate.set()
        wait_idle(r)

    def test_done_and_error_events(self):
        bus = EventBus()
        r = JobRunner(bus)
        jid = r.start("a", lambda job: {"ok": 1}, label="L")
        wait_idle(r)
        ev = bus.drain()
        self.assertEqual(ev[0]["type"], "job.started")
        self.assertEqual(ev[0]["label"], "L")
        done = [e for e in ev if e["type"] == "job.done"][0]
        self.assertEqual(done["result"], {"ok": 1})
        self.assertEqual(done["job"], jid)

        def boom(job):
            raise ValueError("bad")
        r.start("b", boom)
        wait_idle(r)
        err = [e for e in bus.drain() if e["type"] == "job.error"][0]
        self.assertIn("bad", err["message"])
        self.assertIsNone(r.busy())
        r.start("c", lambda job: None)
        wait_idle(r)

    def test_stop_flag_reaches_job(self):
        bus = EventBus()
        r = JobRunner(bus)
        seen = []

        def fn(job):
            job.stop_flag.wait(1)
            seen.append(job.stop_flag.is_set())
        r.start("a", fn)
        r.stop()
        wait_idle(r)
        self.assertEqual(seen, [True])

    def test_shutdown_stops_job_and_saves(self):
        bus = EventBus()
        r = JobRunner(bus)
        saved = []

        def fn(job):
            while not job.stop_flag.is_set():
                time.sleep(0.005)
            saved.append(1)
        r.start("a", fn)
        t0 = time.time()
        r.shutdown(timeout=2)
        self.assertLess(time.time() - t0, 1.5)
        self.assertEqual(saved, [1])

    def test_error_goes_to_the_log_and_run_log(self):
        import os, shutil, tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "run.log")
        bus = EventBus()
        r = JobRunner(bus)

        def boom(job):
            raise ValueError("bad")
        r.start("b", boom, runlog=RunLog(p))
        wait_idle(r)
        ev = bus.drain()
        types = [e["type"] for e in ev]
        lg = [e for e in ev if e["type"] == "job.log"]
        self.assertEqual((lg[-1]["text"], lg[-1]["level"]), ("ERROR: bad", "less"))
        self.assertLess(types.index("job.log"), types.index("job.error"))
        with open(p, encoding="utf-8") as f:
            self.assertIn("ERROR: bad", f.read())

    def test_base_exception_frees_the_slot(self):
        bus = EventBus()
        r = JobRunner(bus)

        def die(job):
            raise KeyboardInterrupt
        r.start("a", die)
        wait_idle(r)
        self.assertIsNone(r.busy())
        err = [e for e in bus.drain() if e["type"] == "job.error"]
        self.assertEqual(err[0]["message"], "KeyboardInterrupt")
        r.start("b", lambda job: None)               # the slot is free again
        wait_idle(r)

    def test_shutdown_says_whether_the_job_ended(self):
        bus = EventBus()
        r = JobRunner(bus)
        self.assertTrue(r.shutdown(timeout=0.1))     # nothing ran
        gate = threading.Event()
        r.start("a", lambda job: gate.wait(5) and None)   # ignores the stop flag
        try:
            self.assertFalse(r.shutdown(timeout=0.1))
        finally:
            gate.set()
        wait_idle(r)
        self.assertTrue(r.shutdown(timeout=0.1))

    def test_bus_drops_oldest_when_full(self):
        bus = EventBus()
        for i in range(5003):
            bus.emit("x", i=i)
        out = bus.drain(10000)
        self.assertEqual(out[0], {"type": "events.dropped", "n": 3})
        self.assertEqual(out[1]["i"], 3)
        self.assertEqual(len(out), 5001)

    def test_log_goes_to_bus_and_runlog(self):
        import os, tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "sub", "run.log")
        bus = EventBus()
        r = JobRunner(bus)
        r.start("a", lambda job: job.log("こんにちは", "full"), runlog=RunLog(p))
        wait_idle(r)
        lg = [e for e in bus.drain() if e["type"] == "job.log"][0]
        self.assertEqual((lg["text"], lg["level"]), ("こんにちは", "full"))
        with open(p, encoding="utf-8") as f:
            self.assertIn("こんにちは", f.read())


if __name__ == "__main__":
    unittest.main()
