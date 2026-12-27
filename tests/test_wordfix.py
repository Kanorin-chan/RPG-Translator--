# -*- coding: utf-8 -*-
"""wordfix: which lines a word touches, swaps without the model, undo."""
import unittest

from rpgt import project as pj
from rpgt import wordfix

ENTRY = {"source": "聖剣", "target": "聖劍", "kind": "weapon", "lang": "zh-Hant",
         "old": ["神聖之劍"], "fine": []}


def line(id, tr, status="ok", source="聖剣だ", **kw):
    return pj.Line(id=id, file="f", scene="S", order=ord(id[0]), kind="dialogue", source=source,
                   translation=tr, status=status, **kw)


def ids(lines):
    return [l.id for l in lines]


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.lines = [line("a", "是神劍"), line("b", "是聖劍"), line("c", "是聖刀", "edited"),
                      line("d", "聖剣だ", "kept"), line("e", "", "new"),
                      line("f", "獲得了神聖之劍！"), line("g", "你好", source="やあ")]

    def test_plan_sorts_the_lines(self):
        p = wordfix.plan(self.lines, [ENTRY])
        self.assertEqual((ids(p.total), ids(p.follow), ids(p.edited), ids(p.retry)),
                         (["a", "b", "c", "f"], ["b"], ["c"], ["a"]))
        self.assertEqual([(l.id, t) for l, t in p.swaps], [("f", "獲得了聖劍！")])
        self.assertIn("c", ids(wordfix.plan(self.lines, [ENTRY], include_edited=True).retry))
        self.assertEqual(ids(wordfix.plan(self.lines, [ENTRY], skip=["a"]).retry), [])

    def test_only_checks_the_chosen_words(self):
        other = dict(ENTRY, source="だ", target="呀", old=[])
        p = wordfix.plan(self.lines, [ENTRY, other], only=["聖剣"])
        self.assertEqual(ids(p.follow), ["b"])

    def swap(self, text, target="聖劍", old=("神聖之劍",)):
        p = wordfix.plan([line("a", text)], [dict(ENTRY, target=target, old=list(old))])
        return [t for _l, t in p.swaps]

    def test_swap_once(self):
        self.assertEqual(self.swap("聖劍來了", "聖劍士", ["聖劍"]), ["聖劍士來了"])
        self.assertEqual(self.swap("神劍和神聖之劍", "聖劍", ["神劍", "神聖之劍"]), ["聖劍和聖劍"])

    def test_swap_leaves_codes_alone(self):
        self.assertEqual(self.swap("\\C[2]神聖之劍\\C[0]"), ["\\C[2]聖劍\\C[0]"])

    def test_swap_keeps_status(self):
        l = line("a", "神聖之劍", by="gemma")
        done = wordfix.apply_swaps(wordfix.plan([l], [ENTRY]))
        self.assertEqual((ids(done), l.translation, l.status, l.by), (["a"], "聖劍", "ok", "gemma"))


class CarefulSwapTest(unittest.TestCase):
    def entry(self, source, target, *old):
        return dict(ENTRY, source=source, target=target, old=list(old))

    def test_swap_whole_latin_words_only(self):
        p = wordfix.plan([line("a", "Rin looked at the Ring of Rinse, 是Rin", source="リンだ")],
                         [self.entry("リン", "Lynn", "Rin")])
        self.assertEqual([t for _l, t in p.swaps], ["Lynn looked at the Ring of Rinse, 是Lynn"])

    def test_one_cjk_character_goes_to_the_model(self):
        p = wordfix.plan([line("a", "陽光和光", source="ライトだ")], [self.entry("ライト", "萊特", "光")])
        self.assertEqual((p.swaps, ids(p.retry)), ([], ["a"]))

    def test_swap_does_not_break_another_word(self):
        words = [self.entry("聖剣", "聖劍"), self.entry("短剣", "短刀", "短劍", "劍和短")]
        l = line("a", "聖劍和短劍", source="聖剣と短剣")
        self.assertEqual([t for _l, t in wordfix.plan([l], words, only=["短剣"]).swaps], ["聖劍和短刀"])

    def test_a_result_that_breaks_another_word_is_refused(self):
        words = [self.entry("聖剣", "聖劍"), self.entry("剣", "刀", "劍")]
        l, chosen = line("a", "聖劍和劍", source="聖剣と剣"), {"剣": words[1]}
        self.assertFalse(wordfix.follows(l, "神劍和刀", words, chosen))
        self.assertTrue(wordfix.follows(l, "聖劍和刀", words, chosen))
        l.translation = "神劍和劍"                      # wrong before too: not this fix's business
        self.assertTrue(wordfix.follows(l, "神劍和刀", words, chosen))


class UndoTest(unittest.TestCase):
    def setUp(self):
        self.p = pj.Project(root="r", engine="t", meta={"names": {"アリス": "艾莉絲"}}, lines=[
            line("a", "甲"), line("b", "乙"),
            line("c", "丙", speaker="アリス", locator={"namebox": True, "speaker_tr": "艾莉絲"})])

    def test_restore_skips_a_line_edited_since(self):
        snap = wordfix.snapshot(self.p, self.p.lines)
        for l in self.p.lines[:2]:
            l.translation, l.by = l.translation + "新", "x"
        wordfix.seal(snap)
        self.p.lines[1].translation = "手改"
        self.assertEqual(wordfix.restore(self.p, snap), 1)
        self.assertEqual([(l.translation, l.by) for l in self.p.lines[:2]], [("甲", ""), ("手改", "x")])

    def test_restore_puts_names_back(self):
        snap = wordfix.snapshot(self.p, [])
        self.assertTrue(wordfix.set_name(self.p, "アリス", "愛麗絲"))
        self.assertFalse(wordfix.set_name(self.p, "ボブ", "鮑伯"))
        self.assertEqual(self.p.lines[2].locator["speaker_tr"], "愛麗絲")
        wordfix.seal(snap)
        wordfix.restore(self.p, snap)
        self.assertEqual(self.p.meta["names"], {"アリス": "艾莉絲"})
        self.assertEqual(self.p.lines[2].locator["speaker_tr"], "艾莉絲")


if __name__ == "__main__":
    unittest.main()
