# -*- coding: utf-8 -*-
"""Web Api project jobs: overview, extract, translate, patch, rollback. No window, no network,
no LLM: the runner fake from test_runner, a synthetic MV game, a private APPDATA.
Run: cd tests && PYTHONUTF8=1 PYTHONPATH=.. python -m unittest test_web_api_project"""
import json
import os
import time
import unittest
from unittest import mock

from rpgt import core, patcher, project_ops, providers, runlog
from rpgt.web.api import ApiError
from rpgt.web.api_project import ProjectApi  # noqa: F401  (the mixin exists)
from test_runner import Fake
from test_web_api_library import ApiCase, fake_proc, unity_game

PROVIDER = providers.new_provider(id="t1", label="Test", base_url="http://127.0.0.1:1/v1",
                                  model="m")


class FakeCN(Fake):
    """Every answer is Chinese, so nothing drifts; `replies` forces failures."""

    def _out(self, src):
        q = self.replies.get(src)
        return q.pop(0) if q else "譯文%d" % len(src)


class ProjectCase(ApiCase):
    def setUp(self):
        super().setUp()
        self._old_llm = core.call_llm
        self._old_log = core.FAILURES_LOG
        core.FAILURES_LOG = os.path.join(self.tmp, "failures.log")
        self.fake = FakeCN()
        core.call_llm = self.fake
        p = mock.patch.object(providers, "load_providers", return_value=[PROVIDER])
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self._restore)

    def _restore(self):
        core.call_llm, core.FAILURES_LOG = self._old_llm, self._old_log

    def finish(self, job_id, timeout=20.0):
        """All events up to this job's job.done / job.error; returns (events, last)."""
        end, seen = time.time() + timeout, []
        while time.time() < end:
            seen += self.bus.drain()
            for e in seen:
                if e.get("job") == job_id and e["type"] in ("job.done", "job.error"):
                    return [x for x in seen if x.get("job") == job_id], e
            time.sleep(0.01)
        self.fail("job %s never finished: %r" % (job_id, [e["type"] for e in seen][-10:]))

    def opened(self, extract=True):
        g = self.mv_game()
        self.api.open_game(g)
        if extract:
            _, last = self.finish(self.api.extract())
            self.assertEqual(last["type"], "job.done", last)
        return g


class TestOverview(ProjectCase):
    def test_overview_counts_and_backups(self):
        g = self.opened()
        ov = self.api.overview()
        n = ov["counts"]["lines"]
        self.assertGreater(n, 0)
        self.assertEqual(ov["counts"]["new"] + ov["counts"]["skipped"], n)
        self.assertFalse(ov["patched"])
        self.assertFalse(ov["warn_patched"])
        self.assertEqual(ov["extract"]["lines"], n)
        self.assertEqual(ov["extract"]["new_since_last"], n)
        self.assertTrue(ov["extract"]["extracted_at"])
        self.assertEqual(ov["backups"], [])
        for row in ov["coverage"]:
            self.assertEqual(sorted(row), ["drawn", "example", "n", "where"])
        json.dumps(ov)

        self.finish(self.api.translate())
        _, last = self.finish(self.api.patch())
        self.assertEqual(last["type"], "job.done", last)
        ov = self.api.overview()
        self.assertTrue(ov["patched"])
        (b,) = ov["backups"]
        self.assertEqual((b["status"], b["in_game"]), ("applied", True))
        self.assertGreater(b["files"], 0)
        self.assertTrue(os.path.isdir(b["path"]))
        self.assertTrue(b["created"])

        # a second extract keeps translations and reports what is new
        self.finish(self.api.rollback(b["path"]))
        self.assertFalse(self.api.overview()["patched"])
        self.finish(self.api.extract())
        ov = self.api.overview()
        self.assertEqual(ov["extract"]["new_since_last"], 0)
        self.assertEqual(ov["counts"]["ok"], self.api.overview()["counts"]["ok"])
        self.assertGreater(ov["counts"]["ok"], 0)
        self.assertTrue(g)

    def test_extract_refused_when_patched(self):
        self.opened()
        self.finish(self.api.translate())
        self.finish(self.api.patch())
        self.assertTrue(self.api.overview()["warn_patched"])
        with self.assertRaises(ApiError) as cm:
            self.api.extract()
        self.assertIn("patched", str(cm.exception))
        self.assertIsNone(self.api._jobs.busy())            # nothing started

    def test_needs_an_open_game_and_idle(self):
        for call in (self.api.overview, self.api.extract, self.api.translate, self.api.patch):
            with self.assertRaises(ApiError):
                call()
        self.opened(extract=False)
        with self.assertRaises(ApiError):
            self.api.translate()                              # not extracted yet


class TestUnreadableProject(ProjectCase):
    def test_open_warns_and_extract_keeps_a_copy(self):
        g = self.mv_game()
        path = project_ops.project_path(g)
        os.makedirs(os.path.dirname(path))
        with open(path, "wb") as f:
            f.write(b"not json")
        cur = self.api.open_game(g)
        self.assertFalse(cur["has_project"])
        self.assertIn("could not be read", cur["warning"])
        self.assertIn("copy", cur["warning"])
        self.assertTrue(any("unreadable" in s for s in cur["log"]))
        evs, last = self.finish(self.api.extract())
        self.assertEqual(last["type"], "job.done", last)
        kept = [n for n in os.listdir(os.path.dirname(path)) if ".unreadable-" in n]
        self.assertEqual(len(kept), 1)
        self.assertTrue(any(kept[0] in e.get("text", "") for e in evs if e["type"] == "job.log"))
        self.assertEqual(self.api.get_state()["current"]["warning"], "")   # sorted out


class TestTranslate(ProjectCase):
    def test_translate_streams_lines_and_levels(self):
        g = self.opened()
        self.api.set_settings({"batch_size": 2})
        job = self.api.translate()
        events, last = self.finish(job)
        self.assertEqual(last["type"], "job.done", last)
        types = [e["type"] for e in events]
        self.assertEqual(types[0], "job.started")
        lines = [e for e in events if e["type"] == "translate.line"]
        done = [e for e in lines if e["status"] == "ok"]
        self.assertGreater(len(done), 3)
        self.assertEqual(sorted(lines[0]), sorted(
            ["type", "job", "id", "n", "kind", "speaker", "source", "translation", "status",
             "why", "thought"]))
        logs = [e for e in events if e["type"] == "job.log"]
        full = [e for e in logs if e["level"] == "full"]
        self.assertEqual(len(full), len(lines))               # a full line per translated line
        self.assertTrue(any(e["text"].startswith("#") and " > " in e["text"] for e in full))
        less = [e for e in logs if e["level"] == "less"]
        self.assertTrue(less[-1]["text"].startswith("done · ok "))   # the final summary
        self.assertTrue(logs[0]["text"].startswith("Translate: 'Test' = "))
        self.assertEqual(logs[0]["level"], "normal")
        self.assertTrue(any(e["level"] == "normal" and e["text"].startswith("batch ")
                            for e in logs))
        prog = [e for e in events if e["type"] == "translate.progress"]
        self.assertTrue(prog)
        self.assertEqual(sorted(prog[-1]), ["counts", "done", "eta_s", "job", "total", "type"])
        self.assertEqual(prog[-1]["done"], prog[-1]["total"])
        self.assertEqual(prog[-1]["eta_s"], 0)
        # milestones: at most one `less` per 10%, each says "<done> of <total> done"
        self.assertTrue(all(" of " in e["text"] for e in less[:-1]))
        self.assertLessEqual(len(less) - 1, 10)

        with open(os.path.join(g, "_rpgt", "run.log"), encoding="utf-8") as f:
            text = f.read()
        for e in logs:                                        # run.log holds every level
            self.assertIn(e["text"], text)
        proj = self.api._project
        self.assertEqual(sum(1 for l in proj.lines if l.status == "ok"), len(done))
        saved = core.load_json(os.path.join(g, "_rpgt", "project.json"))   # saved at the end
        self.assertTrue(any(l["translation"] for l in saved["lines"]))
        row = self.api.list_games()[0]
        self.assertEqual(row["done"], len(done))

    def test_thought_marks_lines_saved_by_a_thinking_retry(self):
        prov = dict(PROVIDER, thinking="retries", thinking_off="enable_thinking_false")
        self.opened()
        a, b = [l for l in self.api._project.lines if l.status == "new"][:2]
        a.source, b.source = "Hi \\N[1] there", "plain"
        self.fake.replies = {a.source: ["Hi there", "Yo \\N[1]"]}   # first try loses the code
        for call in ("translate", "retranslate"):
            with mock.patch.object(providers, "load_providers", return_value=[prov]):
                job = self.api.translate() if call == "translate" else self.api.retranslate(
                    [a.id, b.id])
            events, last = self.finish(job)
            self.assertEqual(last["type"], "job.done", last)
            got = {e["id"]: e for e in events if e["type"] == "translate.line"}
            self.assertIs(got[a.id]["thought"], True, call)
            # a re-translate sends every line alone, and "retries" thinks on a lone line
            self.assertIs(got[b.id]["thought"], call == "retranslate", call)
            self.fake.replies = {a.source: ["Hi there", "Yo \\N[1]"]}

    def test_kept_lines_explained(self):
        self.opened()
        self.fake.replies = {"さよなら": ["さよなら"] * 4}      # Japanese left twice -> kept
        events, last = self.finish(self.api.translate())
        kept = [e for e in events if e["type"] == "translate.line" and e["status"] == "kept"]
        self.assertTrue(kept)
        self.assertTrue(kept[0]["why"])
        logs = [e["text"] for e in events if e["type"] == "job.log"]
        self.assertTrue(any("kept in Japanese" in t for t in logs))
        self.assertTrue(any(t.startswith("  by ") for t in logs))

    def test_translate_blocked_by_running_unity_game(self):
        self.opened()
        with mock.patch.object(self.api._running, "current",
                               return_value={"root": "x", "name": "G", "kind": "unity", "pid": 1}):
            with self.assertRaises(ApiError) as cm:
                self.api.translate()
        self.assertEqual(str(cm.exception),
                         "A Unity game is running and is using the model. Close it first.")
        self.assertIsNone(self.api._jobs.busy())

    def test_translate_needs_a_usable_provider(self):
        self.opened()
        with mock.patch.object(providers, "load_providers",
                               return_value=[dict(PROVIDER, base_url="")]):
            with self.assertRaises(ApiError) as cm:
                self.api.translate()
        self.assertIn("needs a base URL and a model", str(cm.exception))
        with mock.patch.object(providers, "load_providers", return_value=[]):
            with self.assertRaises(ApiError):
                self.api.translate()

    def test_stop_ends_job_and_saves(self):
        g = self.opened()
        self.api.set_settings({"batch_size": 1})
        orig = self.fake.__call__

        def slow(*a, **k):
            time.sleep(0.05)
            return orig(*a, **k)
        core.call_llm = slow
        job = self.api.translate()
        time.sleep(0.2)
        self.api.stop()
        events, last = self.finish(job)
        self.assertEqual(last["type"], "job.done")
        self.assertTrue(last["result"]["stopped"])
        self.assertTrue(any(e["type"] == "job.log" and e["level"] == "less"
                            and e["text"].startswith("STOPPED") for e in events))
        self.assertTrue(os.path.isfile(os.path.join(g, "_rpgt", "project.json")))

    def test_retranslate_ids(self):
        self.opened()
        self.finish(self.api.translate())
        ids = [l.id for l in self.api._project.lines if l.status == "ok"][:2]
        for l in self.api._project.lines:
            if l.id in ids:
                l.translation = "舊"
        self.fake.calls.clear()
        events, last = self.finish(self.api.retranslate(ids))
        self.assertEqual(last["type"], "job.done", last)
        self.assertEqual(sorted(e["id"] for e in events if e["type"] == "translate.line"),
                         sorted(ids))
        self.assertTrue(all(c[0] == "solo" for c in self.fake.calls))
        self.assertTrue(all(l.translation != "舊" for l in self.api._project.lines
                            if l.id in ids))
        logs = [e["text"] for e in events if e["type"] == "job.log"]
        self.assertTrue(logs[0].startswith("Re-translate 2 line(s): 'Test'"))
        self.assertTrue(any(t.startswith("re-translate done") for t in logs))
        with self.assertRaises(ApiError):
            self.api.retranslate([])


class TestPatchRollback(ProjectCase):
    def test_patch_then_rollback_jobs(self):
        g = self.opened()
        with self.assertRaises(ApiError):                      # nothing translated yet
            self.api.patch()
        self.finish(self.api.translate())
        events, last = self.finish(self.api.patch())
        self.assertEqual(last["type"], "job.done", last)
        self.assertEqual(last["result"]["status"], "applied")
        self.assertTrue(last["result"]["files"])
        self.assertTrue(self.api.list_games()[0]["patched"])
        self.assertTrue(any(e["type"] == "job.log" and e["text"].startswith("patch: applied")
                            for e in events))
        (b,) = self.api.overview()["backups"]

        events, last = self.finish(self.api.rollback(b["path"]))
        self.assertEqual(last["type"], "job.done", last)
        self.assertEqual(last["result"]["files"], b["files"])
        self.assertFalse(self.api.list_games()[0]["patched"])
        self.assertFalse(patcher.is_patched(g, self.api._backup_dir(g)))
        self.assertTrue(any(e["text"].startswith("rolled back ") for e in events
                            if e["type"] == "job.log"))
        with self.assertRaises(ApiError):
            self.api.rollback(os.path.join(self.tmp, "no-such-backup"))

    def test_rollback_changed_file_reports_code(self):
        g = self.opened()
        self.finish(self.api.translate())
        self.finish(self.api.patch())
        (b,) = self.api.overview()["backups"]
        man = patcher.list_backups(g, self.api._backup_dir(g))[0]
        victim = os.path.join(g, man["files"][0]["path"])
        with open(victim, "ab") as f:
            f.write(b" ")                                        # changed since the patch
        _, last = self.finish(self.api.rollback(b["path"]))
        self.assertEqual(last["type"], "job.error")
        self.assertEqual(last["code"], "changed")
        self.assertIn("changed since patch", last["message"])
        self.assertTrue(self.api.overview()["patched"] is not None)
        _, last = self.finish(self.api.rollback(b["path"], force=True))
        self.assertEqual(last["type"], "job.done", last)
        self.assertFalse(patcher.is_patched(g, self.api._backup_dir(g)))

    def test_patch_failure_leaves_game_and_reports(self):
        g = self.opened()
        self.finish(self.api.translate())
        with mock.patch.object(patcher, "patch_game", side_effect=patcher.PatchAborted("boom")):
            _, last = self.finish(self.api.patch())
        self.assertEqual(last["type"], "job.error")
        self.assertIn("game left as it was", last["message"])
        self.assertFalse(patcher.is_patched(g, self.api._backup_dir(g)))


class TestMisc(ProjectCase):
    def test_busy_guards(self):
        self.opened()
        gate = __import__("threading").Event()
        self.api._jobs.start("x", lambda job: gate.wait(5))
        try:
            for call in (self.api.extract, self.api.translate, self.api.patch):
                with self.assertRaises(ApiError) as cm:
                    call()
                self.assertEqual(str(cm.exception), "busy")
        finally:
            gate.set()

    def test_unity_game_has_no_overview_project(self):
        g = os.path.join(self.tmp, "u")
        unity_game(g)
        self.api.open_game(g)
        with self.assertRaises(ApiError):
            self.api.extract()
        self.assertIsNone(self.api.overview()["counts"])


if __name__ == "__main__":
    unittest.main()
