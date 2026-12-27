# -*- coding: utf-8 -*-
"""core.match_words and the prompt filter built on it. No LLM."""
import unittest

from rpgt import core


class MatchTest(unittest.TestCase):
    def test_longest_first_masks_the_short_one(self):
        self.assertEqual(core.match_words(["聖", "聖剣"], "聖剣だ"), ["聖剣"])
        self.assertEqual(core.match_words(["聖", "聖剣"], "聖剣と聖なる光、聖剣"), ["聖剣", "聖"])

    def test_katakana_and_latin_match_whole_runs(self):
        self.assertEqual(core.match_words(["アイ"], "アイテム"), [])
        self.assertEqual(core.match_words(["アイ"], "アイが来た"), ["アイ"])
        self.assertEqual(core.match_words(["アリス"], "アリスーー！"), ["アリス"])
        self.assertEqual(core.match_words(["アリス"], "アリス・リデル"), ["アリス"])
        self.assertEqual(core.match_words(["HP"], "MAXHP"), [])
        self.assertEqual(core.match_words(["HP"], "HPが10"), ["HP"])

    def test_literal_and_codes(self):
        self.assertEqual(core.match_words(["HP+"], "HP+を得た"), ["HP+"])
        self.assertEqual(core.match_words(["聖剣", "C"], "\\C[2]聖剣\\C[0]"), ["聖剣"])
        self.assertEqual(core.match_words([], "聖剣"), [])
        self.assertEqual(core.match_words([""], "聖剣"), [])


class PromptTest(unittest.TestCase):
    def test_prompt_holds_only_relevant_words(self):
        g = {"聖剣": "聖劍", "勇者": "勇者大人"}
        msg = core.build_batch_user_msg(["聖剣だ"], g)
        self.assertIn("聖剣 -> 聖劍", msg)
        self.assertNotIn("勇者大人", msg)
        self.assertEqual(core.build_solo_user_msg("やあ", g), core.build_solo_user_msg("やあ", {}))
        self.assertEqual(core.build_batch_user_msg(["やあ"], g), core.build_batch_user_msg(["やあ"], {}))
        self.assertIn("聖剣 -> 聖劍", core.build_solo_user_msg("聖剣だ", g))


if __name__ == "__main__":
    unittest.main()
