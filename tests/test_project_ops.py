# -*- coding: utf-8 -*-
"""project_ops: extract / build_cfgs without any Tk. Run: PYTHONUTF8=1 python test_project_ops.py"""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from rpgt import patcher, project_ops
from rpgt.project import Project
from rpgt.readers import rpgmmv
from test_rpgmmv import build

R = rpgmmv.Reader()


class TestExtract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = build(os.path.join(self.tmp, "g"))
        self.lines = R.extract(self.root)
        self.out = os.path.join(self.tmp, "proj", "project.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_extract_refuses_a_patched_game(self):
        for l in self.lines:
            if l.source == "さよなら":
                l.translation = "Bye"
        m = patcher.patch_game(self.root, R, self.lines, on_log=lambda s: None)
        with self.assertRaises(project_ops.GamePatched):
            project_ops.extract_project(rpgmmv.Reader, self.root, self.out, None, None)
        self.assertFalse(os.path.exists(self.out))
        patcher.rollback(self.root, m)
        proj, log = project_ops.extract_project(rpgmmv.Reader, self.root, self.out, None, None)
        self.assertTrue(os.path.isfile(self.out))
        self.assertIn("Coverage check", " ".join(log))
        self.assertEqual(len(proj.lines), len(self.lines))

    def test_extract_carries_the_kept_reason_over(self):
        l = next(l for l in self.lines if l.source == "さよなら")
        l.translation, l.status, l.flagged = l.source, "kept", True
        l.note, l.rejected, l.by = "refusal_after_retry", "抱歉", "local · m"
        project_ops.extract_project(rpgmmv.Reader, self.root, self.out,
                                    Project(self.root, "rpgmmv", self.lines), None)
        n = next(x for x in Project.load(self.out).lines if x.source == "さよなら")
        self.assertEqual((n.status, n.note, n.rejected, n.by),
                         ("kept", "refusal_after_retry", "抱歉", "local · m"))


    def test_unreadable_project_is_kept_before_a_new_one_is_written(self):
        os.makedirs(os.path.dirname(self.out))
        with open(self.out, "wb") as f:
            f.write(b'{"lines": [broken')
        proj, log = project_ops.extract_project(rpgmmv.Reader, self.root, self.out, None, None)
        kept = [n for n in os.listdir(os.path.dirname(self.out)) if ".unreadable-" in n]
        self.assertEqual(len(kept), 1)
        with open(os.path.join(os.path.dirname(self.out), kept[0]), "rb") as f:
            self.assertEqual(f.read(), b'{"lines": [broken')
        self.assertIn(kept[0], " ".join(log))
        self.assertEqual(len(Project.load(self.out).lines), len(proj.lines))

    def test_a_readable_project_not_passed_in_still_carries_over(self):
        l = next(l for l in self.lines if l.source == "さよなら")
        l.translation, l.status = "Bye", "ok"
        os.makedirs(os.path.dirname(self.out))
        Project(self.root, "rpgmmv", self.lines).save(self.out)
        project_ops.extract_project(rpgmmv.Reader, self.root, self.out, None, None)
        n = next(x for x in Project.load(self.out).lines if x.source == "さよなら")
        self.assertEqual(n.translation, "Bye")
        self.assertFalse([n for n in os.listdir(os.path.dirname(self.out)) if ".unreadable-" in n])


class TestBuildCfgs(unittest.TestCase):
    def test_fallback_order_and_disabled(self):
        items = [{"id": "a", "fallback": ["b", "c"]}, {"id": "b", "enabled": False},
                 {"id": "c", "fallback": ["a"]}]
        s = dict(target_language="English", mode="dynamic", context_window=2, batch_size=4)
        with mock.patch.object(project_ops.core, "load_config", return_value={}), \
                mock.patch.object(project_ops.providers, "make_cfg",
                                  side_effect=lambda base, p: p["id"]):
            self.assertEqual(project_ops.build_cfgs(s, items, items[0]), ["a", "c"])



class TestProviderProblem(unittest.TestCase):
    def test_agent_profile_without_url_is_no_problem(self):
        from rpgt import providers
        p = providers.new_provider(id="c", kind="agent", style="claude-code")
        self.assertIsNone(project_ops.provider_problem(p))
        self.assertIsNotNone(project_ops.provider_problem(providers.new_provider(id="l")))
        providers.make_cfg({}, p)


if __name__ == "__main__":
    unittest.main()
