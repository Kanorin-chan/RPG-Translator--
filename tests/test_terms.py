# -*- coding: utf-8 -*-
"""terms.json: storage, off-list check, starter candidates. Temp folders only."""
import glob
import os
import shutil
import tempfile
import unittest
from unittest import mock

from rpgt import terms

ZH = "zh-Hant"


class TermsTest(unittest.TestCase):
    def setUp(self):
        self.r = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.r, True)

    def test_change_keeps_the_old_target(self):
        terms.put(self.r, ZH, "聖剣", "神聖之劍", "weapon")
        e = terms.put(self.r, ZH, "聖剣", "聖劍", "weapon", was=["聖之劍", "聖劍"])
        self.assertEqual(e["target"], "聖劍")
        self.assertEqual(e["old"], ["神聖之劍", "聖之劍"])
        self.assertEqual(len(terms.load(self.r)), 1)
        e = terms.put(self.r, ZH, "聖剣", "神聖之劍", "weapon")   # back again: not in its own old
        self.assertEqual(e["old"], ["聖之劍", "聖劍"])

    def test_languages_are_separate(self):
        terms.put(self.r, ZH, "聖剣", "聖劍")
        terms.put(self.r, "en", "聖剣", "Holy Sword")
        self.assertEqual(terms.words(self.r, "en"), {"聖剣": "Holy Sword"})
        self.assertTrue(terms.remove(self.r, "en", "聖剣"))
        self.assertFalse(terms.remove(self.r, "en", "聖剣"))
        self.assertEqual(terms.words(self.r, ZH), {"聖剣": "聖劍"})
        self.assertEqual(terms.lang_code("English"), "en")

    def test_bad_input(self):
        for s, t in (("", "x"), ("聖剣", " "), ("a\nb", "x"), ("聖剣", "a\nb"), (None, "x")):
            with self.assertRaises(ValueError, msg=(s, t)):
                terms.put(self.r, ZH, s, t)
        self.assertEqual(terms.put(self.r, ZH, " 聖剣 ", "聖劍", "nonsense")["kind"], "other")

    def test_unreadable_is_kept_not_overwritten(self):
        p = terms.path_for(self.r)
        os.makedirs(os.path.dirname(p))
        with open(p, "w", encoding="utf-8") as f:
            f.write("{broken")
        with self.assertRaises(terms.TermsUnreadable):
            terms.load(self.r)
        self.assertEqual(terms.words(self.r, ZH), {})
        terms.put(self.r, ZH, "聖剣", "聖劍")
        kept = glob.glob(p + ".unreadable-*")
        self.assertEqual(len(kept), 1)
        with open(kept[0], encoding="utf-8") as f:
            self.assertEqual(f.read(), "{broken")

    def test_fine(self):
        terms.put(self.r, ZH, "聖剣", "聖劍")
        terms.set_fine(self.r, ZH, "聖剣", ["L1", "L2"], True)
        terms.set_fine(self.r, ZH, "聖剣", ["L1"], False)
        self.assertEqual(terms.for_lang(self.r, ZH)[0]["fine"], ["L2"])
        terms.put(self.r, ZH, "聖剣", "神劍")          # a new target: judged again
        self.assertEqual(terms.for_lang(self.r, ZH)[0]["fine"], [])

    def test_a_locked_file_is_not_set_aside(self):
        terms.put(self.r, ZH, "聖剣", "聖劍")
        with mock.patch.object(terms.core, "load_json", side_effect=PermissionError("locked")):
            with self.assertRaises(terms.TermsUnreadable):
                terms.put(self.r, ZH, "炎", "火焰")
        self.assertEqual(terms.words(self.r, ZH), {"聖剣": "聖劍"})

    def test_off_list(self):
        e = [{"source": "聖剣", "target": "聖劍", "fine": ["L9"]},
             {"source": "聖", "target": "神聖", "fine": []}]
        self.assertEqual(terms.off_list(e, "聖剣だ", "是神劍"), ["聖剣"])
        self.assertEqual(terms.off_list(e, "聖剣だ", "是聖劍"), [])
        self.assertEqual(terms.off_list(e, "聖剣だ", "是神劍", key="L9"), [])
        en = [{"source": "聖剣", "target": "holy sword", "fine": []}]
        self.assertEqual(terms.off_list(en, "聖剣だ", "Holy sword!"), [])

    def test_candidates(self):
        items = [{"source": "ポーションを使う", "speaker": "アリス", "kind": "dialogue"}] * 3 + \
                [{"source": "炎の杖", "speaker": "", "kind": "name"}]
        got = {c["word"]: c["count"] for c in terms.candidates(items, known={"アリス"})}
        self.assertEqual(got["ポーション"], 3)
        self.assertIn("炎の杖", got)
        self.assertNotIn("アリス", got)


if __name__ == "__main__":
    unittest.main()
