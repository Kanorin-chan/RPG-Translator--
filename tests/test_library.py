#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The remembered games list and starting a game's .exe. No display, no real game needed."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

from rpgt import library


def touch(root, *rels):
    for rel in rels:
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").close()


class TestLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = mock.patch.dict(os.environ, {"APPDATA": self.tmp})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def game(self, name, *files):
        root = os.path.join(self.tmp, name)
        os.makedirs(root, exist_ok=True)
        touch(root, *files)
        return root

    def test_touch_adds_once_updates_and_survives_a_restart(self):
        items = library.load()
        self.assertEqual(items, [])
        a = self.game("カノジョ体験_ver1.00")
        e = library.touch(items, a)
        self.assertEqual((e["name"], e["root"]), ("カノジョ体験_ver1.00", os.path.normpath(a)))
        self.assertTrue(e["added"] and e["opened"])
        library.touch(items, a + os.sep, engine="rpgmmv", lines=100, done=40, patched=True)
        self.assertEqual(len(items), 1)  # same folder, written differently
        library.save(items)
        again = library.load()
        self.assertEqual((again[0]["engine"], again[0]["done"], again[0]["patched"]), ("rpgmmv", 40, True))
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "RPG-Translator", "games.json")))

    def test_newest_opened_first_and_remove(self):
        items = []
        a, b = self.game("a"), self.game("b")
        with mock.patch.object(library.time, "strftime", side_effect=["1", "1", "2", "2", "3"]):
            library.touch(items, a)
            library.touch(items, b)
            library.touch(items, a, opened=True)
        self.assertEqual([e["name"] for e in library.ordered(items)], ["a", "b"])
        library.remove(items, b)
        self.assertEqual([e["name"] for e in items], ["a"])

    def test_progress_text(self):
        self.assertEqual(library.progress_text({"lines": 0}), "-")
        self.assertEqual(library.progress_text({"lines": 200, "done": 150}), "150 / 200 (75%)")

    def test_find_exe_guesses_the_game_not_its_helpers(self):
        mv = self.game("mv", "Game.exe", "notification_helper.exe", "www/x.js")
        self.assertEqual(library.find_exe(mv), ["Game.exe"])
        unity = self.game("u", "Kokage ASMR.exe", "UnityCrashHandler64.exe", "unins000.exe")
        self.assertEqual(library.find_exe(unity), ["Kokage ASMR.exe"])
        wolf = self.game("w", "Config.exe", "GamePro.exe", "Game.exe")
        self.assertEqual(library.find_exe(wolf)[0], "Game.exe")
        two = self.game("two", "alpha.exe", "beta.exe")
        self.assertEqual(library.find_exe(two), ["alpha.exe", "beta.exe"])
        self.assertEqual(library.find_exe(self.game("none", "start.bat")), [])
        self.assertEqual(library.find_exe(os.path.join(self.tmp, "missing")), [])

    def test_launch_starts_in_the_game_folder_and_detaches(self):
        g = self.game("g", "Game.exe")
        with mock.patch.object(library.subprocess, "Popen") as po:
            library.launch({"root": g, "exe": "Game.exe"})
        argv, kw = po.call_args
        self.assertEqual(argv[0], [os.path.join(g, "Game.exe")])
        self.assertEqual(kw["cwd"], g)
        with self.assertRaises(FileNotFoundError):
            library.launch({"root": g, "exe": "Gone.exe"})


if __name__ == "__main__":
    unittest.main()
