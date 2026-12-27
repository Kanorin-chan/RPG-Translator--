# -*- coding: utf-8 -*-
"""Which Unity game is playing, and the live server using that game's words. No LLM."""
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from rpgt import core, paths, terms
from rpgt.unity import active_game, server
from rpgt.web.events import EventBus
from rpgt.web.running import RunningGame

ZH = "zh-Hant"


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(paths, "DATA_DIR", self.tmp)
        p.start()
        self.addCleanup(p.stop)
        self.a, self.b = os.path.join(self.tmp, "A"), os.path.join(self.tmp, "B")


class ActiveGameTest(Case):
    def test_set_read_clear(self):
        self.assertEqual(active_game.read(), "")
        active_game.set_active(self.a)
        self.assertEqual(active_game.read(), self.a)
        active_game.clear(self.b)                       # another game ended: not this one
        self.assertEqual(active_game.read(), self.a)
        active_game.clear(self.a)
        self.assertEqual(active_game.read(), "")
        active_game.clear()

    def test_game_one_folder_down(self):
        from test_web_api_library import unity_game
        inner = unity_game(os.path.join(self.a, "inner"))
        active_game.set_active(self.a)
        self.assertEqual(active_game.read(), os.path.normpath(inner))
        active_game.clear(self.a)
        self.assertEqual(active_game.read(), "")

    def test_play_sets_and_exit_clears_active_game(self):
        proc, seen = mock.MagicMock(pid=1), []
        proc.poll.return_value = None

        def launch(e):
            seen.append(active_game.read())             # already set when the game starts
            return proc
        rg = RunningGame(EventBus(), launch=launch, poll_s=0.01)
        rg.start({"root": self.a, "name": "A"}, "unity")
        self.assertEqual(seen, [self.a])
        proc.poll.return_value = 0
        end = time.time() + 3
        while rg.current() and time.time() < end:
            time.sleep(0.01)
        self.assertEqual(active_game.read(), "")
        proc.poll.return_value = None
        rg.start({"root": self.b, "name": "B"}, "rpg")
        self.assertEqual(active_game.read(), "")
        proc.poll.return_value = 0

    def test_failed_launch_clears_active_game(self):
        rg = RunningGame(EventBus(), launch=mock.Mock(side_effect=OSError("no")), poll_s=0.01)
        with self.assertRaises(OSError):
            rg.start({"root": self.a, "name": "A"}, "unity")
        self.assertEqual(active_game.read(), "")


class ServerWordsTest(Case):
    def setUp(self):
        super().setUp()
        self.asked = []

        def model(cfg, glossary, text, mode=None, context=None, **k):
            self.asked.append((dict(glossary), list(context or [])))
            return "答%d" % len(self.asked), "ok", "", ""
        for p in (mock.patch.object(server, "_cache", {}), mock.patch.object(server, "_save_cache"),
                  mock.patch.object(server, "_log"), mock.patch.object(server, "GLOSSARY", {"兄": "哥"}),
                  mock.patch.object(core, "translate_text_ex", side_effect=model)):
            p.start()
            self.addCleanup(p.stop)
        server._ctx_window.clear()

    def ask(self, text="聖剣だ"):
        return server.translate_one("ja", ZH, text)

    def test_key_unchanged_without_words(self):
        self.assertEqual(server._cache_key(ZH, "やあ", {"聖剣": "聖劍"}), "zh-Hant|やあ")
        self.assertRegex(server._cache_key(ZH, "聖剣だ", {"聖剣": "聖劍"}), r"^zh-Hant#[0-9a-f]{10}\|聖剣だ$")

    def test_two_games_do_not_share_an_answer(self):
        terms.put(self.a, ZH, "聖剣", "聖劍")
        terms.put(self.b, ZH, "聖剣", "神劍")
        active_game.set_active(self.a)
        self.assertEqual((self.ask(), self.ask()), ("答1", "答1"))
        active_game.set_active(self.b)
        self.assertEqual(self.ask(), "答2")
        active_game.set_active(self.a)
        self.assertEqual(self.ask(), "答1")

    def test_changed_word_misses_the_cache(self):
        active_game.set_active(self.a)
        self.assertEqual(self.ask(), "答1")            # no list yet
        terms.put(self.a, ZH, "聖剣", "聖劍")
        self.assertEqual(self.ask(), "答2")
        terms.put(self.a, ZH, "聖剣", "大聖劍")
        self.assertEqual(self.ask(), "答3")

    def test_words_reach_the_prompt_and_glossary_stays(self):
        terms.put(self.a, ZH, "聖剣", "聖劍")
        active_game.set_active(self.a)
        self.ask()
        self.assertEqual(self.asked[0][0], {"兄": "哥", "聖剣": "聖劍"})

    def test_no_active_game_uses_shared_glossary_only(self):
        terms.put(self.a, ZH, "聖剣", "聖劍")
        self.ask()
        self.assertEqual(self.asked[0][0], {"兄": "哥"})

    def test_context_emptied_on_game_change(self):
        active_game.set_active(self.a)
        self.ask("一")
        self.ask("二")
        self.assertEqual(len(self.asked[1][1]), 1)
        active_game.set_active(self.b)
        self.ask("三")
        self.assertEqual(self.asked[2][1], [])

    def test_unreadable_terms_file_still_answers(self):
        os.makedirs(os.path.dirname(terms.path_for(self.a)))
        with open(terms.path_for(self.a), "w") as f:
            f.write("{")
        active_game.set_active(self.a)
        self.assertEqual(self.ask(), "答1")


if __name__ == "__main__":
    unittest.main()
