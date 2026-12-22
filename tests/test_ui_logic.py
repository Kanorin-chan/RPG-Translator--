# -*- coding: utf-8 -*-
"""ui_logic: pure UI logic shared by the Tk and web UIs. Run: PYTHONUTF8=1 python test_ui_logic.py"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from rpgt import project as P
from rpgt import ui_logic


def make_project(n):
    lines = []
    for i in range(n):
        st = ("new", "ok", "kept", "edited", "skipped")[i % 5]
        lines.append(P.Line(
            id="f#%d" % i, file="f.json", scene="scene%02d" % (i // 100), order=i,
            kind="dialogue", source="こんにちは %d" % i, speaker="Mio" if i % 2 else "",
            translation="" if st == "new" else "Hello %d" % i, status=st,
            flagged=(i % 7 == 0)))
    return P.Project(root="x", engine="t", lines=lines)


class TestUiLogic(unittest.TestCase):
    def test_filter_lines_matches_review_page(self):
        ls = make_project(1000).lines
        f = ui_logic.filter_lines
        self.assertEqual(len(f(ls, status="kept")), sum(1 for l in ls if l.status == "kept"))
        self.assertEqual(len(f(ls, status="flagged")), sum(1 for l in ls if l.flagged))
        self.assertEqual(len(f(ls, "all", scene="scene03")), 100)
        want = [i for i, l in enumerate(ls) if "hello 42" in l.translation.lower()]
        self.assertTrue(want)
        self.assertEqual(f(ls, text="HELLO 42"), want)
        self.assertEqual(len(f(ls, text="こんにちは 99")), 11)
        self.assertEqual(len(f(ls)), 1000)

    def test_shown_status(self):
        a = P.Line(id="a", file="f", scene="s", order=0, kind="d", source="x", status="kept", flagged=True)
        b = P.Line(id="b", file="f", scene="s", order=1, kind="d", source="x", status="ok", flagged=True)
        self.assertEqual(ui_logic.shown_status(a), "kept")
        self.assertEqual(ui_logic.shown_status(b), "flagged")

    def test_summary_counts(self):
        p = make_project(1000)
        c = ui_logic.summary_counts(p)
        self.assertEqual(c["lines"], 1000)
        self.assertEqual(c["skipped"], 200)
        self.assertEqual(c["translatable"], 800)
        self.assertEqual(c["done"], c["ok"] + c["edited"])
        self.assertEqual(c["done"], 400)
        self.assertEqual(c["flagged"], sum(1 for l in p.lines if l.flagged))
        self.assertEqual((c["new"], c["kept"]), (200, 200))

    def test_replace_text_skips_codes(self):
        t, n = ui_logic.replace_text("a\\C[2]a\\C[2]a", "a", "b")
        self.assertEqual((t, n), ("b\\C[2]b\\C[2]b", 3))

    def test_kept_text(self):
        ls = []
        for i in range(4):
            l = P.Line(id="k%d" % i, file="f", scene="s", order=i, kind="dialogue", source="こ",
                       translation="こ", status="kept", flagged=True)
            l.note, l.rejected = "language_drift_after_retry", "啊っ\n二"
            ls.append(l)
        t = ui_logic.kept_text(ls, top=2)
        self.assertIn("4 line(s) kept", t[0])
        self.assertEqual(len(t), 5)  # header, one reason, two lines, "... more"
        self.assertIn("啊っ 二", t[2])
        self.assertEqual(ui_logic.kept_text([]), [])

    def test_coverage_text(self):
        self.assertIn("not available", ui_logic.coverage_text(None)[0])
        self.assertEqual(ui_logic.coverage_text([]), ["Coverage check: nothing missed."])
        t = ui_logic.coverage_text([("w", 2, "ex\nx", True), ("h", 3, "e", False)])
        self.assertIn("2 Japanese", t[0])
        self.assertIn("3 more in comments", t[-1])


if __name__ == "__main__":
    unittest.main()
