# -*- coding: utf-8 -*-
"""Tests for review_page.ReviewPage. Skips when there is no display.
Run: PYTHONUTF8=1 python test_review_page.py
"""
import os
import sys
import time
import unittest
try:
    import tkinter as tk
except ImportError as _e:   # e.g. a Linux box without python3-tk
    raise unittest.SkipTest("tkinter not installed: %r" % _e)
from tkinter import ttk
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from rpgt import project as P
from rpgt.gui import review_page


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


class ReviewPageTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest("no display: %r" % e)
        self.root.withdraw()
        self.calls = {"rt": [], "save": 0, "status": []}
        self.proj = make_project(1000)
        a = {"retranslate": lambda ids: self.calls["rt"].append(list(ids)),
             "save": lambda: self.calls.__setitem__("save", self.calls["save"] + 1),
             "status": lambda s: self.calls["status"].append(s)}
        self.page = review_page.ReviewPage(self.root, lambda: self.proj, a)
        self.page.pack(fill="both", expand=True)

    def tearDown(self):
        self.root.destroy()

    def settle(self, page=None):
        page = page or self.page
        end = time.time() + 30
        while page.loading and time.time() < end:
            self.root.update()
        self.root.update()
        self.assertFalse(page.loading)

    def load(self):
        self.page.load(self.proj)
        self.settle()

    def test_populate_5k_fast(self):
        self.proj = make_project(5000)
        t0 = time.time()
        self.load()
        self.assertLess(time.time() - t0, 5)
        self.assertEqual(len(self.page.tree.get_children()), 5000)
        self.assertEqual(self.page.v_count.get(), "5000 of 5000 lines")

    def test_works_under_plain_ttk(self):
        ttk.Style(self.root).theme_use("default")
        self.load()
        self.assertEqual(len(self.page.tree.get_children()), 1000)

    def test_filters(self):
        self.load()
        p = self.page
        p.set_filter(status="kept")
        self.settle()
        want = [l for l in self.proj.lines if l.status == "kept"]
        self.assertEqual(len(p.tree.get_children()), len(want))
        p.set_filter(status="flagged")
        self.settle()
        self.assertEqual(len(p.tree.get_children()),
                         sum(1 for l in self.proj.lines if l.flagged))
        p.set_filter(status="all", scene="scene03")
        self.settle()
        self.assertEqual(len(p.tree.get_children()), 100)
        p.set_filter(scene="", text="HELLO 42")
        self.settle()
        want = [l for l in self.proj.lines if "hello 42" in l.translation.lower()]
        self.assertTrue(want)
        self.assertEqual(len(p.tree.get_children()), len(want))
        p.set_filter(text="こんにちは 99")
        self.settle()
        self.assertEqual(p.v_count.get(), "11 of 1000 lines")  # 99, 990-999 via source

    def test_multiselect_ids(self):
        self.load()
        kids = self.page.tree.get_children()
        self.page.tree.selection_set(kids[3], kids[1], kids[10])
        self.assertEqual(self.page.selected_ids(), ["f#1", "f#3", "f#10"])
        self.page.select_all()
        self.assertEqual(len(self.page.selected_ids()), 1000)

    def test_edit_save_marks_edited_and_revert(self):
        self.load()
        p = self.page
        p.tree.selection_set("r1")
        self.root.update()
        p._show_detail()
        p.t_tr.delete("1.0", "end")
        p.t_tr.insert("1.0", "Edited text\nsecond line")
        p.save_edit()
        l = self.proj.lines[1]
        self.assertEqual((l.translation, l.status), ("Edited text\nsecond line", "edited"))
        self.assertEqual(l.by, "hand")
        self.assertEqual(p.tree.set("r1", "status"), "edited")
        self.assertTrue(p.tree.set("r1", "translation").endswith("…"))
        self.assertEqual(self.calls["save"], 1)
        p.revert_line()
        self.assertEqual((l.translation, l.status), ("Hello 1", "ok"))
        self.assertEqual(p.tree.set("r1", "status"), "ok")

    def test_kept_line_shows_why_and_the_rejected_answer(self):
        l = self.proj.lines[2]
        l.source, l.translation, l.flagged = "んあっ", "んあっ", True
        l.note, l.rejected = "language_drift_after_retry", "嗯啊っ"
        self.load()
        p = self.page
        self.assertEqual(p.tree.set("r2", "status"), "kept")  # not hidden behind "flagged"
        self.assertEqual(p.tree.set("r2", "why"), "Japanese left: っ")
        self.assertEqual(p.tree.set("r1", "why"), "")
        p.tree.selection_set("r2")
        p._show_detail()
        self.assertIn("Japanese left: っ", p.v_head.get())
        self.assertIn("嗯啊っ", p.t_ctx.get("1.0", "end"))

    # ---- replace all ----
    def _names_project(self):
        L = P.Line
        lines = [L(id="a", file="f", scene="s1", order=0, kind="dialogue", source="リコ", speaker="リコ",
                   translation="莉子說：\\C[1]莉子1", status="ok", locator={"namebox": True, "speaker_tr": "莉子"}),
                 L(id="b", file="f", scene="s2", order=1, kind="dialogue", source="x", translation="和莉子莉子",
                   status="edited", by="hand"),
                 L(id="c", file="f", scene="s2", order=2, kind="dialogue", source="莉子", translation="莉子",
                   status="kept", flagged=True),
                 L(id="d", file="f", scene="s2", order=3, kind="dialogue", source="y", translation="無關",
                   status="ok", by="local · g")]
        self.proj = P.Project(root="x", engine="t", lines=lines, meta={"names": {"リコ": "莉子", "タクヤ": "拓也"}})
        self.load()

    def _replace(self, find, repl, ok=True):
        p = self.page
        p.v_find.set(find)
        p.v_repl.set(repl)
        with mock.patch.object(review_page.messagebox, "askokcancel", return_value=ok) as ask:
            p.replace_all()
        return ask

    def test_replace_all_exact_text_only_in_real_translations(self):
        self._names_project()
        ask = self._replace("莉子", "莉可")
        msg = ask.call_args[0][1]
        self.assertIn("2 line(s)", msg)          # a and b; c is untranslated Japanese, d has no match
        self.assertIn("4 place(s)", msg)
        self.assertIn("1 speaker name(s)", msg)
        a, b, c, d = self.proj.lines
        self.assertEqual(a.translation, "莉可說：\\C[1]莉可1")
        self.assertEqual(b.translation, "和莉可莉可")
        self.assertEqual((c.translation, c.status), ("莉子", "kept"))
        self.assertEqual((d.translation, d.status, d.by), ("無關", "ok", "local · g"))
        self.assertEqual((a.status, a.by), ("edited", "hand"))
        self.assertEqual(self.proj.meta["names"], {"リコ": "莉可", "タクヤ": "拓也"})
        self.assertEqual(a.locator["speaker_tr"], "莉可")
        self.assertEqual(self.page.tree.set("r0", "translation"), "莉可說：\\C[1]莉可1")
        self.assertEqual(self.calls["save"], 1)

    def test_replace_never_touches_codes(self):
        self._names_project()
        self._replace("1", "2")
        self.assertEqual(self.proj.lines[0].translation, "莉子說：\\C[1]莉子2")

    def test_replace_respects_the_filter_and_cancel(self):
        self._names_project()
        self._replace("莉子", "莉可", ok=False)
        self.assertEqual(self.proj.lines[0].translation, "莉子說：\\C[1]莉子1")
        self.page.set_filter(scene="s2")
        self.settle()
        self._replace("莉子", "莉可")
        self.assertEqual(self.proj.lines[0].translation, "莉子說：\\C[1]莉子1")  # s1: not shown
        self.assertEqual(self.proj.lines[1].translation, "和莉可莉可")

    def test_undo_replace_restores_everything(self):
        self._names_project()
        before = [(l.translation, l.status, l.by, dict(l.locator)) for l in self.proj.lines]
        self._replace("莉子", "莉可")
        self.assertEqual(str(self.page.btn_undo.cget("state")), "normal")
        self.page.undo_replace()
        self.assertEqual([(l.translation, l.status, l.by, dict(l.locator)) for l in self.proj.lines], before)
        self.assertEqual(self.proj.meta["names"]["リコ"], "莉子")
        self.assertEqual(self.page.tree.set("r0", "status"), "ok")
        self.assertEqual(str(self.page.btn_undo.cget("state")), "disabled")

    def test_replace_nothing_found_or_empty(self):
        self._names_project()
        ask = self._replace("不存在", "x")
        ask.assert_not_called()
        ask = self._replace("", "x")
        ask.assert_not_called()
        self.assertEqual(self.calls["save"], 0)

    def test_flag_toggle(self):
        self.load()
        p = self.page
        p.tree.selection_set("r1", "r2")
        p.toggle_flag()
        self.assertTrue(self.proj.lines[1].flagged and self.proj.lines[2].flagged)
        self.assertEqual(p.tree.set("r1", "status"), "flagged")
        p.toggle_flag()
        self.assertFalse(self.proj.lines[1].flagged or self.proj.lines[2].flagged)
        self.assertEqual(p.tree.set("r1", "status"), "ok")

    def test_retranslate_gets_ids(self):
        self.load()
        self.page.tree.selection_set("r5", "r2")
        self.page.retranslate_selected()
        self.assertEqual(self.calls["rt"], [["f#2", "f#5"]])
        self.page.tree.selection_set()
        self.page.retranslate_selected()
        self.assertEqual(len(self.calls["rt"]), 1)   # empty selection: no call

    def test_refresh_touches_only_given_rows(self):
        self.load()
        p = self.page
        before = {k: p.tree.item(k) for k in p.tree.get_children()}
        self.proj.lines[4].translation = "changed"
        self.proj.lines[4].status = "ok"
        self.proj.lines[9].flagged = True
        p.refresh_lines(["f#4", "f#9", "nope"])
        changed = [k for k in p.tree.get_children() if p.tree.item(k) != before[k]]
        self.assertEqual(sorted(changed), ["r4", "r9"])
        self.assertEqual(p.tree.set("r4", "translation"), "changed")

    def test_context_shown(self):
        self.load()
        self.page.tree.selection_set("r10")
        self.page._show_detail()
        ctx = self.page.t_ctx.get("1.0", "end")
        self.assertIn("こんにちは 9", ctx)
        self.assertIn("こんにちは 6", ctx)
        self.assertNotIn("こんにちは 5\n", ctx)   # K=4


if __name__ == "__main__":
    unittest.main(verbosity=2)
