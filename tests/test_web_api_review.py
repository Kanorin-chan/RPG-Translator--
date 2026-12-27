# -*- coding: utf-8 -*-
"""Web Api review: filter/page, edit, flag, revert, Replace all + undo. No window, no network.
Run: cd tests && PYTHONUTF8=1 PYTHONPATH=.. python -m unittest test_web_api_review"""
import os
import time
import unittest
from unittest import mock

from rpgt import project as P
from rpgt.web.api import ApiError
from test_web_api_library import ApiCase

L = P.Line


def names_project():
    lines = [L(id="a", file="f", scene="s1", order=0, kind="dialogue", source="リコ", speaker="リコ",
               translation="莉子說：\\C[1]莉子1", status="ok",
               locator={"namebox": True, "speaker_tr": "莉子"}),
             L(id="b", file="f", scene="s2", order=1, kind="dialogue", source="x",
               translation="和莉子莉子", status="edited", by="hand"),
             L(id="c", file="f", scene="s2", order=2, kind="dialogue", source="莉子",
               translation="莉子", status="kept", flagged=True, rejected="拒絕了", note="language_drift"),
             L(id="d", file="f", scene="s2", order=3, kind="dialogue", source="y",
               translation="無關", status="ok", by="local · g")]
    return P.Project(root="x", engine="t", lines=lines,
                     meta={"names": {"リコ": "莉子", "タクヤ": "拓也"}})


class ReviewCase(ApiCase):
    def open_with(self, proj):
        g = self.mv_game()
        self.api._set_current({"root": g, "name": "g"}, proj,
                              os.path.join(g, "_rpgt", "project.json"), None)
        return proj


class TestReview(ReviewCase):
    def test_no_project(self):
        with self.assertRaises(ApiError):
            self.api.review_lines()

    def test_review_lines_pages_a_big_project(self):
        st = ("new", "ok", "kept", "edited", "skipped")
        lines = [L(id="f#%d" % i, file="f", scene="s%d" % (i // 100), order=i, kind="dialogue",
                   source="こ %d" % i, translation="t%d" % i, status=st[i % 5], flagged=i % 7 == 0)
                 for i in range(13000)]
        self.open_with(P.Project(root="x", engine="t", lines=lines))
        r = self.api.review_lines()
        self.assertEqual((r["total"], len(r["rows"])), (13000, 200))
        self.assertEqual(r["counts"], {"all": 13000, "kept": 2600, "edited": 2600, "new": 2600,
                                       "flagged": len([i for i in range(13000) if i % 7 == 0]), "offlist": 0})
        self.assertEqual(list(r["rows"][0]), ["id", "n", "scene", "speaker", "source",
                                              "translation", "status", "why", "flagged", "off"])
        self.assertEqual(r["rows"][0]["n"], 1)
        r = self.api.review_lines(offset=12900)
        self.assertEqual(len(r["rows"]), 100)
        self.assertEqual(len(self.api.review_lines(limit=9999)["rows"]), 500)
        t = time.time()
        r = self.api.review_lines(status="kept")
        self.assertLess(time.time() - t, 0.5)
        self.assertEqual(r["total"], 2600)
        self.assertEqual(r["counts"]["all"], 13000)   # counts ignore the filter

    def test_line_detail_has_rejected_and_context(self):
        self.open_with(names_project())
        self.api.set_settings({"context_window": 2})
        d = self.api.line_detail("c")
        self.assertEqual((d["rejected"], d["by"], d["file"], d["status"]), ("拒絕了", "", "f", "kept"))
        self.assertIn("Japanese", d["why"])
        self.assertEqual(d["context"], [["リコ", "莉子說：\\C[1]莉子1"], ["x", "和莉子莉子"]])
        self.assertEqual(self.api.line_detail("a")["context"], [])
        with self.assertRaises(ApiError):
            self.api.line_detail("zz")

    def test_use_rejected_answer(self):
        proj = self.open_with(names_project())
        row = self.api.use_rejected("c")
        c = proj.lines[2]
        self.assertEqual((c.translation, c.status, c.by), ("拒絕了", "edited", "hand"))
        self.assertEqual(row["status"], "flagged")   # still flagged, no longer kept
        self.assertEqual(self.api.revert_line("c")["status"], "kept")
        with self.assertRaises(ApiError):
            self.api.use_rejected("a")

    def test_save_revert_flag(self):
        proj = self.open_with(names_project())
        row = self.api.save_line("d", "新")
        self.assertEqual((row["translation"], row["status"]), ("新", "edited"))
        self.assertEqual(proj.lines[3].by, "hand")
        self.assertTrue(os.path.exists(self.api._project_path))   # saved
        self.api.revert_line("d")
        self.assertEqual((proj.lines[3].translation, proj.lines[3].status, proj.lines[3].by),
                         ("無關", "ok", "local · g"))
        with self.assertRaises(ApiError) as cm:
            self.api.revert_line("d")
        self.assertEqual(str(cm.exception), "Nothing to revert for this line")
        rows = self.api.toggle_flag(["a", "b"])
        self.assertTrue(all(r["status"] == "flagged" for r in rows))
        rows = self.api.toggle_flag(["a", "b"])
        self.assertFalse(proj.lines[0].flagged or proj.lines[1].flagged)

    def test_kept_line_says_it_is_flagged(self):
        proj = self.open_with(names_project())
        d = self.api.line_detail("c")
        self.assertEqual((d["status"], d["flagged"]), ("kept", True))   # the drawer offers Unflag
        self.assertIs(self.api.line_detail("a")["flagged"], False)
        self.assertIs(self.api.toggle_flag(["c"])[0]["flagged"], False)
        self.assertFalse(proj.lines[2].flagged)
        self.assertTrue(self.api.review_lines("kept")["rows"][0]["flagged"] is False)

    def test_toggle_flag_looks_lines_up_once(self):
        proj = self.open_with(names_project())
        real = P.Project.by_id
        with mock.patch.object(P.Project, "by_id", autospec=True, side_effect=real) as by_id:
            self.api.toggle_flag(["a", "b", "d"])
        self.assertEqual(by_id.call_count, 1)
        self.assertTrue(all(proj.by_id()[i].flagged for i in "abd"))
        with self.assertRaises(ApiError):
            self.api.toggle_flag(["a", "nope"])

    def test_edits_refused_while_busy(self):
        self.open_with(names_project())
        self.api._jobs.busy = lambda: {"job": "x"}
        for call in (lambda: self.api.save_line("a", "z"), lambda: self.api.toggle_flag(["a"]),
                     lambda: self.api.replace_all("莉子", "莉可"), self.api.undo_replace):
            with self.assertRaises(ApiError) as cm:
                call()
            self.assertEqual(str(cm.exception), "busy")


class TestReplace(ReviewCase):
    def test_replace_all_exact_text_only_in_real_translations(self):
        proj = self.open_with(names_project())
        self.assertEqual(self.api.replace_preview("莉子", "莉可"),
                         {"lines": 2, "places": 4, "names": 1})
        self.assertEqual(proj.lines[0].translation, "莉子說：\\C[1]莉子1")   # preview changes nothing
        self.assertEqual(self.api.replace_all("莉子", "莉可"),
                         {"lines": 2, "places": 4, "names": 1})
        a, b, c, d = proj.lines
        self.assertEqual(a.translation, "莉可說：\\C[1]莉可1")
        self.assertEqual(b.translation, "和莉可莉可")
        self.assertEqual((c.translation, c.status), ("莉子", "kept"))
        self.assertEqual((d.translation, d.status, d.by), ("無關", "ok", "local · g"))
        self.assertEqual((a.status, a.by), ("edited", "hand"))
        self.assertEqual(proj.meta["names"], {"リコ": "莉可", "タクヤ": "拓也"})
        self.assertEqual(a.locator["speaker_tr"], "莉可")

    def test_replace_never_touches_codes(self):
        proj = self.open_with(names_project())
        self.api.replace_all("1", "2")
        self.assertEqual(proj.lines[0].translation, "莉子說：\\C[1]莉子2")

    def test_replace_respects_the_filter(self):
        proj = self.open_with(names_project())
        self.api.replace_all("莉子", "莉可", scene="s2")
        self.assertEqual(proj.lines[0].translation, "莉子說：\\C[1]莉子1")   # s1: not shown
        self.assertEqual(proj.lines[1].translation, "和莉可莉可")

    def test_replace_undo_restores_everything(self):
        proj = self.open_with(names_project())
        before = [(l.translation, l.status, l.by, dict(l.locator)) for l in proj.lines]
        self.api.replace_all("莉子", "莉可")
        self.assertEqual(self.api.undo_replace(), 2)
        self.assertEqual([(l.translation, l.status, l.by, dict(l.locator)) for l in proj.lines],
                         before)
        self.assertEqual(proj.meta["names"]["リコ"], "莉子")
        self.assertEqual(self.api.undo_replace(), 0)   # one level

    def test_replace_nothing_found_or_empty(self):
        proj = self.open_with(names_project())
        self.assertEqual(self.api.replace_all("不存在", "x"), {"lines": 0, "places": 0, "names": 0})
        self.assertEqual(self.api.undo_replace(), 0)
        for find, repl in (("", "x"), ("a", "a")):
            with self.assertRaises(ApiError):
                self.api.replace_all(find, repl)
        self.assertFalse(os.path.exists(self.api._project_path))   # nothing saved


if __name__ == "__main__":
    unittest.main()
