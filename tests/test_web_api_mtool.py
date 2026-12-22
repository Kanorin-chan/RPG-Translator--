# -*- coding: utf-8 -*-
"""Web Api MTool job: translate an MTool export offline with a fake LLM and a private APPDATA.
Run: cd tests && PYTHONUTF8=1 PYTHONPATH=.. python -m unittest test_web_api_mtool"""
import json
import os
import unittest
from unittest import mock

from rpgt.web.api import ApiError
from rpgt.web.api_mtool import MToolApi  # noqa: F401  (the mixin exists)
from test_web_api_project import ProjectCase

SRC = {"こんにちは世界": "こんにちは世界", "ありがとう": "ありがとう", "さようなら": "さようなら"}


class TestMTool(ProjectCase):
    def export(self, name="export.json"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(SRC, f, ensure_ascii=False)
        return path

    def test_mtool_job_writes_output_and_summary(self):
        self.assertIsNone(self.api.mtool_last())
        path = self.export()
        events, last = self.finish(self.api.mtool_translate(path))
        self.assertEqual(last["type"], "job.done", last)
        out = path[:-5] + ".translated.json"
        with open(out, encoding="utf-8") as f:
            data = json.load(f)
        self.assertTrue(all(v.startswith("譯文") for v in data.values()), data)
        prog = [e for e in events if e["type"] == "mtool.progress"]
        self.assertTrue(prog)
        self.assertEqual((prog[-1]["done"], prog[-1]["total"]), (1, 1))
        res = last["result"]
        self.assertEqual(res["out_path"], out)
        got = self.api.mtool_last()
        self.assertEqual((got["path"], got["out_path"]), (path, out))
        self.assertEqual(got["summary"]["failures"], 0)
        json.dumps(got)
        # persisted in ui.json settings
        self.assertEqual(self.new_api().mtool_last()["out_path"], out)
        # log levels + run log beside the export
        logs = [(e["level"], e["text"]) for e in events if e["type"] == "job.log"]
        self.assertTrue(any(l == "full" and t.startswith("#1 ") and " > " in t for l, t in logs))
        self.assertTrue(any(l == "less" and t.startswith("done") for l, t in logs))
        self.assertTrue(os.path.isfile(path + ".run.log"))
        with open(path + ".run.log", encoding="utf-8") as f:
            self.assertIn("done", f.read())
        # a second run resumes: nothing left to send
        n = len(self.fake.calls)
        self.finish(self.api.mtool_translate(path))
        self.assertEqual(len(self.fake.calls), n)

    def test_mtool_refused_while_busy(self):
        path = self.export()
        with mock.patch.object(self.api._jobs, "busy", return_value={"id": "x"}):
            with self.assertRaises(ApiError) as cm:
                self.api.mtool_translate(path)
        self.assertEqual(str(cm.exception), "busy")

    def test_refused_while_unity_game_runs(self):
        path = self.export()
        with mock.patch.object(self.api._running, "current", return_value={"kind": "unity"}):
            with self.assertRaises(ApiError) as cm:
                self.api.mtool_translate(path)
        self.assertIn("Unity game is running", str(cm.exception))

    def test_dialog_cancel_and_missing_file(self):
        self.assertIsNone(self.api.mtool_translate())
        with self.assertRaises(ApiError):
            self.api.mtool_translate(os.path.join(self.tmp, "nope.json"))

    def test_open_output_folder(self):
        with self.assertRaises(ApiError):
            self.api.open_output_folder()
        path = self.export()
        self.finish(self.api.mtool_translate(path))
        with mock.patch("rpgt.web.api_mtool.paths.open_path") as sf:
            self.api.open_output_folder()
        sf.assert_called_once_with(os.path.dirname(os.path.abspath(path)))


if __name__ == "__main__":
    unittest.main()
