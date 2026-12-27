# -*- coding: utf-8 -*-
"""Web Api word list: list, put, plan, fix job, undo, for RPG projects and Unity games.
No window, no LLM: core.call_llm is faked."""
import json
import os
import unittest
from unittest import mock

from rpgt import core, project as P, providers, runner, terms
from rpgt.unity import xunity_cache as X
from rpgt.web.api import ApiError
from test_web_api_project import PROVIDER, ProjectCase
from test_web_api_unity import UnityCase

ZH = "zh-Hant"


def L(id, source, tr, status="ok", **kw):
    return P.Line(id=id, file="f", scene="S", order=ord(id[0]) - 97, kind="dialogue", source=source,
                  translation=tr, status=status, **kw)


class WordsCase(ProjectCase):
    def setUp(self):
        super().setUp()
        self.g = self.mv_game()
        self.path = os.path.join(self.g, "_rpgt", "project.json")
        self.proj = P.Project(root=self.g, engine="rpgmmv", lines=[
            L("a", "聖剣だ", "是神劍", by="x"), L("b", "聖剣よ", "是聖劍"),
            L("c", "聖剣か", "是聖刀", "edited", by="hand"), L("d", "聖剣が", "聖剣が", "kept"),
            L("e", "聖剣を得た", "獲得了神聖之劍"), L("f", "やあ", "你好"),
            L("g", "聖剣と", "", "new")])
        self.open(self.proj, self.path)

    def open(self, proj, path, root=None):
        root = root or self.g
        self.api._set_current({"root": root, "name": "g", "kind": "rpg"}, proj, path, None)

    def put(self):
        return self.api.words_put("聖剣", "聖劍", "weapon", ["神聖之劍"])

    def fix(self, *a, **k):
        _, last = self.finish(self.api.words_fix(["聖剣"], *a, **k))
        self.assertEqual(last["type"], "job.done", last)
        return last["result"]

    def texts(self):
        return {l.id: l.translation for l in self.proj.lines}

    def unity_running(self):
        p = mock.patch.object(self.api._running, "current",
                              return_value={"root": "u", "name": "U", "kind": "unity", "pid": 1})
        p.start()
        self.addCleanup(p.stop)


class TestWords(WordsCase):
    def test_put_list_remove_roundtrip(self):
        self.assertEqual(self.put()["entry"]["old"], ["神聖之劍"])
        r = self.api.words_list()
        self.assertEqual((r["lang"], r["blocked"], r["off_total"]), (ZH, "", 3))
        w = r["words"][0]
        self.assertEqual((w["source"], w["target"], w["kind"], w["lines"], w["off"]),
                         ("聖剣", "聖劍", "weapon", 4, 3))
        self.assertTrue(self.api.words_remove("聖剣"))
        self.assertEqual(self.api.words_list()["words"], [])
        with self.assertRaises(ApiError):
            self.api.words_put("", "x")

    def test_plan_counts(self):
        p = self.put()["plan"]
        self.assertEqual([p[k] for k in ("total", "follow", "edited", "swap", "retry", "waiting")],
                         [4, 1, 1, 1, 1, False])
        self.assertEqual({x["key"] for x in p["lines"]}, {"a", "e"})
        self.assertEqual(self.api.words_plan(["聖剣"], True)["retry"], 2)

    def test_fix_job_swaps_then_retranslates(self):
        self.put()
        self.fake.replies = {"聖剣だ": ["這是聖劍"]}
        r = self.fix()
        self.assertEqual((r["fixed"], r["not_fixed"], r["waiting"], r["stopped"], r["patched"]),
                         (2, [], 0, False, False))
        t = self.texts()
        self.assertEqual((t["a"], t["e"], t["c"], t["d"]), ("這是聖劍", "獲得了聖劍", "是聖刀", "聖剣が"))
        self.assertEqual({l.id: l.translation for l in P.Project.load(self.path).lines}, t)

    def test_fix_leaves_edited_and_skipped_lines(self):
        self.put()
        self.fake.replies = {"聖剣か": ["是聖劍嗎"]}
        r = self.fix(True, ["a"])
        t = self.texts()
        self.assertEqual((r["fixed"], t["a"], t["c"]), (2, "是神劍", "是聖劍嗎"))

    def test_fix_offline_still_swaps(self):
        self.put()
        core.call_llm = mock.Mock(side_effect=RuntimeError("down"))
        r = self.fix()
        self.assertEqual((r["fixed"], r["not_fixed"]), (1, [{"key": "a", "n": 1}]))
        self.assertEqual((self.texts()["a"], self.proj.lines[0].by), ("是神劍", "x"))

    def test_fix_without_a_provider_still_swaps(self):
        self.put()
        with mock.patch.object(providers, "load_providers", return_value=[]):
            self.assertEqual(self.fix()["fixed"], 1)
            with self.assertRaises(ApiError):       # nothing left that works without a model
                self.api.words_fix(["聖剣"])

    def test_fix_with_unity_game_running(self):
        self.put()
        self.unity_running()
        core.call_llm = mock.Mock(side_effect=AssertionError)
        self.assertTrue(self.api.words_plan(["聖剣"])["waiting"])
        r = self.fix()
        self.assertEqual((r["fixed"], r["waiting"], r["not_fixed"]), (1, 1, []))
        core.call_llm.assert_not_called()

    def test_fix_updates_the_speaker_name(self):
        l = self.proj.lines[5]
        l.speaker, l.locator = "アリス", {"namebox": True, "speaker_tr": "艾莉絲"}
        self.proj.meta["names"] = {"アリス": "艾莉絲"}
        self.api.words_put("アリス", "愛麗絲", "person")
        self.finish(self.api.words_fix(["アリス"]))
        self.assertEqual((self.proj.meta["names"]["アリス"], l.locator["speaker_tr"]), ("愛麗絲",) * 2)
        self.api.words_undo()
        self.assertEqual(l.locator["speaker_tr"], "艾莉絲")

    def test_name_only_in_name_boxes_is_fixed(self):
        l = self.proj.lines[5]
        l.speaker, l.locator = "アリス", {"namebox": True, "speaker_tr": "艾莉絲"}
        self.proj.meta["names"] = {"アリス": "艾莉絲"}
        self.assertEqual(self.api.words_put("アリス", "愛麗絲", "person")["plan"]["names"], 1)
        self.assertEqual(self.api.words_list()["words"][0]["names"], 1)
        _, last = self.finish(self.api.words_fix(["アリス"]))
        self.assertEqual((last["result"]["fixed"], last["result"]["names"]), (0, 1))
        self.assertEqual(l.locator["speaker_tr"], "愛麗絲")
        self.assertEqual(self.api.words_plan(["アリス"])["names"], 0)
        self.assertEqual(self.api.words_undo(), 1)
        self.assertEqual(l.locator["speaker_tr"], "艾莉絲")

    def test_undo_restores_and_second_undo_is_0(self):
        self.put()
        before = self.texts()
        self.fake.replies = {"聖剣だ": ["這是聖劍"]}
        self.fix()
        self.assertEqual(self.api.words_undo(), 2)
        self.assertEqual(self.texts(), before)
        self.assertEqual(P.Project.load(self.path).lines[0].translation, "是神劍")
        self.assertEqual(self.api.words_undo(), 0)

    def test_undo_refused_after_another_project_opened(self):
        self.put()
        self.fix()
        other = P.Project(root=self.g, engine="rpgmmv", lines=[L("a", "聖剣だ", "別")])
        self.open(other, os.path.join(self.tmp, "o", "project.json"))
        self.assertEqual(self.api.words_undo(), 0)
        self.assertEqual(other.lines[0].translation, "別")

    def test_fix_refused_while_busy(self):
        self.put()
        with mock.patch.object(self.api._jobs, "busy", return_value={"id": "1"}):
            for call in (lambda: self.api.words_fix(["聖剣"]), self.api.words_undo):
                with self.assertRaises(ApiError) as e:
                    call()
                self.assertEqual(str(e.exception), "busy")

    def test_blocked_when_language_differs(self):
        self.put()
        self.proj.meta["target_language"] = "English"
        r = self.api.words_list()
        self.assertIn("English", r["blocked"])
        self.assertEqual(r["off_total"], 0)
        self.assertEqual(self.api.review_lines()["counts"]["offlist"], 0)
        with self.assertRaises(ApiError):
            self.api.words_fix(["聖剣"])

    def test_unreadable_list_is_reported(self):
        self.put()
        with open(terms.path_for(self.g), "w") as f:
            f.write("{")
        r = self.api.words_list()
        self.assertEqual(r["words"], [])
        self.assertIn("could not be read", r["blocked"])

    def test_fine_lines_leave_the_off_list(self):
        self.put()
        self.api.words_fine("聖剣", ["a"])
        self.assertEqual(self.api.words_list()["off_total"], 2)

    def test_translate_run_sends_the_words(self):
        self.put()
        res = {"ok": 0, "kept": 0, "failed": 0, "skipped": 0, "protected": 0}
        with mock.patch.object(runner, "run_project", return_value=res) as run:
            ev, last = self.finish(self.api.translate())
        self.assertEqual(run.call_args.kwargs["words"], {"聖剣": "聖劍"})
        self.assertIn("3 line(s) do not follow the word list",
                      " ".join(e.get("text", "") for e in ev))
        with mock.patch.object(runner, "retranslate_lines", return_value=res) as run:
            self.finish(self.api.retranslate(["a"]))
        self.assertEqual(run.call_args.kwargs["words"], {"聖剣": "聖劍"})

    def test_review_offlist_filter_and_count(self):
        self.put()
        r = self.api.review_lines(status="offlist")
        self.assertEqual([(x["id"], x["off"]) for x in r["rows"]],
                         [("a", ["聖剣"]), ("c", ["聖剣"]), ("e", ["聖剣"])])
        self.assertEqual((r["total"], r["counts"]["offlist"]), (3, 3))
        self.assertEqual(self.api.review_lines(status="offlist", text="刀")["total"], 1)
        self.assertEqual(self.api.save_line("a", "仍是神劍")["off"], ["聖剣"])   # the tag stays

    def test_no_game(self):
        self.api._set_current(None, None, None, None)
        with self.assertRaises(ApiError):
            self.api.words_list()


class TestUnityWords(UnityCase):
    finish = ProjectCase.finish

    def setUp(self):
        super().setUp()
        X.write(self.path, [("聖剣だ", "是神劍"), ("聖剣よ", "是聖劍"), ("聖剣か", "是聖刀"),
                            ("聖剣を得た", "獲得了神聖之劍"), ("やあ", "你好")])
        for p in (self.lang(self.LANG),
                  mock.patch.object(providers, "load_providers", return_value=[PROVIDER]),
                  mock.patch.object(core, "log_failure")):
            p.start()
            self.addCleanup(p.stop)
        self.api._un_set_edited(self.root, ["聖剣か"])
        self.api._set_current({"root": self.root, "name": "u", "kind": "unity"}, None, None, None)
        self.api.words_put("聖剣", "聖劍", "weapon", ["神聖之劍"])
        self.answer = "這是聖劍"
        p = mock.patch.object(core, "call_llm", side_effect=lambda *a, **k: self.answer)
        self.llm = p.start()
        self.addCleanup(p.stop)

    def fix(self):
        _, last = self.finish(self.api.words_fix(["聖剣"]))
        self.assertEqual(last["type"], "job.done", last)
        return last["result"]

    def test_unity_plan_from_the_games_file(self):
        p = self.api.words_plan(["聖剣"])
        self.assertEqual([p[k] for k in ("total", "follow", "edited", "swap", "retry")],
                         [4, 1, 1, 1, 1])
        self.assertEqual({x["key"] for x in p["lines"]}, {"聖剣だ", "聖剣を得た"})
        self.assertEqual(self.api.words_list()["lang"], ZH)

    def test_unity_fix_writes_file_and_server_cache(self):
        self.assertEqual(self.fix()["fixed"], 2)
        have = dict(X.read(self.path))
        self.assertEqual((have["聖剣だ"], have["聖剣を得た"], have["聖剣か"]),
                         ("這是聖劍", "獲得了聖劍", "是聖刀"))
        from test_web_api_unity import Fake
        self.assertEqual({(p["source"], p["root"]) for p in Fake.posts},
                         {("聖剣だ", self.root), ("聖剣を得た", self.root)})
        self.assertEqual(self.api._un_edited(self.root), ["聖剣か"])
        self.assertIn("聖剣 -> 聖劍", self.llm.call_args[0][1])

    def test_unity_fix_while_running_swaps_only(self):
        with mock.patch.object(self.api._running, "current",
                               return_value={"root": self.root, "name": "u", "kind": "unity"}):
            r = self.fix()
        self.assertEqual((r["fixed"], r["waiting"]), (1, 1))
        self.llm.assert_not_called()

    def test_unity_fix_keeps_old_text_on_bad_answer(self):
        self.answer = "聖剣だ"        # Japanese left
        r = self.fix()
        self.assertEqual([x["key"] for x in r["not_fixed"]], ["聖剣だ"])
        self.assertEqual(dict(X.read(self.path))["聖剣だ"], "是神劍")

    def test_unity_undo(self):
        self.fix()
        self.api.save_seen(self.root, "聖剣だ", "手改")
        self.assertEqual(self.api.words_undo(), 1)
        have = dict(X.read(self.path))
        self.assertEqual((have["聖剣だ"], have["聖剣を得た"]), ("手改", "獲得了神聖之劍"))
        self.assertEqual(self.api.words_undo(), 0)

    def test_unity_save_tells_whether_the_line_is_still_off_the_list(self):
        self.assertEqual(self.api.save_seen(self.root, "聖剣だ", "是神刀")["off"], ["聖剣"])
        self.assertEqual(self.api.save_seen(self.root, "聖剣だ", "是聖劍")["off"], [])

    def test_unity_lines_seen_offlist_filter(self):
        r = self.api.lines_seen(self.root, filter="offlist")
        self.assertEqual([x["source"] for x in r["rows"]], ["聖剣だ", "聖剣か", "聖剣を得た"])
        self.assertEqual((r["counts"]["offlist"], r["rows"][0]["off"]), (3, ["聖剣"]))


if __name__ == "__main__":
    unittest.main()
