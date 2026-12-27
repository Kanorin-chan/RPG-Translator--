# -*- coding: utf-8 -*-
"""Web Api helper chat: messages, cards, what a click does, life of the chat. tool_chat.ask faked."""
import os
import threading
import time
import unittest
from unittest import mock

from rpgt import project as P, providers, terms, tool_chat
from rpgt.web.api import ApiError
from test_web_api_words import L, WordsCase

WORD = {"source": "聖剣", "target": "聖劍", "kind": "weapon", "was": ["神聖之劍", "劍", "沒有"]}


def call(name, **args):
    call.n = getattr(call, "n", 0) + 1
    return {"id": "c%d" % call.n, "name": name, "args": args}


class HelperCase(WordsCase):
    def setUp(self):
        super().setUp()
        self.replies, self.asked, self.gate = [], [], None

        def ask(prov, system, messages, tools, **k):
            self.asked.append((system, list(messages)))
            if self.gate:
                self.gate.wait(5)
            r = self.replies.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        p = mock.patch.object(tool_chat, "ask", side_effect=ask)
        p.start()
        self.addCleanup(p.stop)
        self.fake.replies = {"聖剣だ": ["這是聖劍"]}

    def say(self, text, *calls):
        self.replies.append({"text": text, "calls": list(calls)})

    def idle(self, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            s = self.api.helper_state()
            if not s["thinking"] and not any(i.get("status") == "running" for i in s["items"]):
                return s["items"]
            time.sleep(0.01)
        self.fail("helper still busy: %r" % (s,))

    def send(self, text="聖剣 should be 聖劍", **k):
        self.api.helper_send(text, **k)
        return self.idle()

    def card(self, *calls):
        self.say("這樣？", *(calls or [call("propose_words", words=[WORD])]))
        return self.send()[-1]

    def click(self, card, action, options=None):
        self.api.helper_card(card["id"], action, options)
        items = {i["id"]: i for i in self.idle()}
        end = time.time() + 5          # the job slot frees a moment after the card is done
        while self.api._jobs.busy() and time.time() < end:
            time.sleep(0.01)
        return items[card["id"]]


class TestChat(HelperCase):
    def test_send_adds_both_messages_and_emits(self):
        self.say("你好")
        items = self.send("hi", page="Review", open_key="a")
        self.assertEqual([(i["who"], i["text"]) for i in items], [("me", "hi"), ("ai", "你好")])
        self.assertIn("helper.changed", [e["type"] for e in self.bus.drain()])
        system = self.asked[0][0]
        self.assertIn("聖剣だ", system)        # the open line
        self.assertIn("Review", system)
        self.say("再見")
        self.send("bye")
        self.assertEqual(len(self.asked[1][1]), 3)

    def test_reading_actions(self):
        self.put()
        self.say("", call("find_lines", text="聖剣", limit=2), call("read_line", key="b"),
                 call("list_words"), call("check_words"), call("common_words"))
        self.say("", call("read_line", key="nope"))
        self.say("好")
        self.send()
        out = [m["text"] for m in self.asked[-1][1] if m["role"] == "tool"]
        self.assertIn("6 lines", out[0])
        self.assertEqual(out[0].count("[key "), 2)
        self.assertIn("是聖劍", out[1])
        self.assertIn("聖剣 = 聖劍", out[2])
        self.assertIn("聖剣: 3", out[3])
        self.assertIn("No such line", out[5])

    def test_bad_messages(self):
        for bad in ("", "  ", "x" * 5000, None):
            with self.assertRaises(ApiError):
                self.api.helper_send(bad)

    def test_send_refused_while_a_job_runs(self):
        with mock.patch.object(self.api._jobs, "busy", return_value={"id": "1"}):
            with self.assertRaises(ApiError) as e:
                self.api.helper_send("hi")
        self.assertEqual(str(e.exception), "busy")

    def test_send_allowed_while_a_unity_game_runs(self):
        self.unity_running()
        self.say("好")
        self.assertEqual(self.send()[-1]["text"], "好")

    def test_provider_offline_shows_error_item_and_unlocks(self):
        self.replies.append(providers.ProviderError("network: refused"))
        items = self.send()
        self.assertEqual(items[-1]["who"], "error")
        self.say("好")
        self.assertEqual(self.send()[-1]["text"], "好")
        with mock.patch.object(providers, "load_providers", return_value=[]):
            self.assertEqual(self.send()[-1]["who"], "error")

    def test_one_message_at_a_time(self):
        self.gate = threading.Event()
        self.say("好")
        self.api.helper_send("a")
        self.assertTrue(self.api.helper_state()["thinking"])
        with self.assertRaises(ApiError):
            self.api.helper_send("b")
        self.gate.set()
        self.idle()


class TestLife(HelperCase):
    def other_game(self):
        self.api._set_current({"root": os.path.join(self.tmp, "other"), "name": "o", "kind": "rpg"},
                              None, None, None)

    def test_switching_game_clears_and_drops_the_late_answer(self):
        self.gate = threading.Event()
        self.say("late", call("propose_words", words=[WORD]))
        self.api.helper_send("a")
        self.other_game()
        self.assertEqual(self.api.helper_state(), {"items": [], "thinking": False})
        self.gate.set()
        time.sleep(0.1)
        self.assertEqual(self.api.helper_state()["items"], [])

    def test_reopening_the_same_game_or_extract_keeps_the_chat(self):
        self.say("好")
        self.send()
        self.open(self.proj, self.path, root=self.g.upper() if os.name == "nt" else self.g)
        self.assertEqual(len(self.api.helper_state()["items"]), 2)

    def test_clear_while_thinking_drops_the_answer(self):
        self.gate = threading.Event()
        self.say("late")
        self.api.helper_send("a")
        self.api.helper_clear()
        self.gate.set()
        time.sleep(0.1)
        self.assertEqual(self.api.helper_state(), {"items": [], "thinking": False})


class TestCards(HelperCase):
    def test_card_numbers_come_from_the_app(self):
        self.say("99 lines!", call("propose_words", words=[WORD]))
        c = self.send()[-1]
        self.assertEqual((c["type"], c["status"]), ("words", "open"))
        p = c["data"]["plan"]
        self.assertEqual((p["total"], p["swap"], p["retry"], p["edited"]), (4, 1, 1, 1))
        self.assertEqual(c["data"]["words"][0]["was"], ["神聖之劍"])   # only real, whole wordings

    def test_nothing_changes_before_the_click(self):
        before = self.texts()
        self.card()
        self.assertFalse(os.path.exists(terms.path_for(self.g)))
        self.assertEqual(self.texts(), before)

    def test_apply_fix_runs_job_and_reports(self):
        c = self.click(self.card(), "apply_fix")
        self.assertEqual((c["status"], c["can_undo"]), ("done", True))
        self.assertIn("Fixed 2 lines", c["result"])
        self.assertEqual(self.texts()["e"], "獲得了聖劍")
        c = self.click(c, "undo")
        self.assertEqual((c["can_undo"], self.texts()["e"]), (False, "獲得了神聖之劍"))
        self.assertEqual(terms.words(self.g, "zh-Hant"), {"聖剣": "聖劍"})
        self.say("好")
        self.send()
        self.assertIn("聖剣", self.asked[-1][0].split("earlier cards")[1])    # the model hears about it

    def test_apply_only_adds_the_ticked_words(self):
        c = self.card(call("propose_words", words=[WORD, {"source": "アリス", "target": "愛麗絲"}]))
        c = self.click(c, "apply", {"words": ["アリス"]})
        self.assertEqual(terms.words(self.g, "zh-Hant"), {"アリス": "愛麗絲"})
        self.assertFalse(c["can_undo"])

    def test_card_rechecked_on_click(self):
        c = self.card()
        self.proj.lines[0].translation = "已是聖劍"
        c = self.click(c, "apply_fix")
        self.assertIn("Fixed 1 line.", c["result"])

    def test_fix_problem_is_told_and_the_word_stays(self):
        self.proj.lines[4].translation = "獲得了神劍"      # nothing to swap: needs the model
        c = self.card()
        with mock.patch.object(providers, "load_providers", return_value=[]):
            c = self.click(c, "apply_fix")
        self.assertEqual(c["status"], "done")
        self.assertIn("provider", c["result"])
        self.assertEqual(terms.words(self.g, "zh-Hant"), {"聖剣": "聖劍"})

    def test_line_card_marks_edited(self):
        c = self.card(call("propose_line", key="a", text="這把聖劍"))
        self.assertEqual((c["type"], c["data"]["old"]), ("line", "是神劍"))
        self.click(c, "apply")
        l = self.proj.lines[0]
        self.assertEqual((l.translation, l.status, l.by), ("這把聖劍", "edited", "hand"))

    def test_line_card_must_keep_codes(self):
        self.proj.lines[0].source = "\\C[2]聖剣だ"
        self.say("", call("propose_line", key="a", text="聖劍"))
        self.say("抱歉")
        items = self.send()
        self.assertEqual([i["who"] for i in items], ["me", "ai"])
        self.assertIn("codes", self.asked[-1][1][-1]["text"])

    def test_retranslate_card_keeps_old_on_failure_and_skips_edited(self):
        self.fake.replies = {"聖剣だ": ["聖剣だ", "聖剣だ"], "聖剣よ": ["新的"]}
        c = self.card(call("propose_retranslate", keys=["a", "b", "c"]))
        c = self.click(c, "apply")
        t = self.texts()
        self.assertEqual((t["a"], t["b"], t["c"]), ("是神劍", "新的", "是聖刀"))
        self.assertIn("1", c["result"])

    def test_name_box_only_word_is_fixed_and_told(self):
        l = self.proj.lines[5]
        l.speaker, l.locator = "アリス", {"namebox": True, "speaker_tr": "艾莉絲"}
        self.proj.meta["names"] = {"アリス": "艾莉絲"}
        c = self.card(call("propose_words", words=[{"source": "アリス", "target": "愛麗絲"}]))
        c = self.click(c, "apply_fix")
        self.assertIn("name box", c["result"])
        self.assertTrue(c["can_undo"])
        self.assertEqual(l.locator["speaker_tr"], "愛麗絲")

    def test_no_undo_after_the_game_was_opened_again(self):
        c = self.click(self.card(), "apply_fix")
        self.open(P.Project.load(self.path), self.path)
        self.assertFalse(self.api.helper_state()["items"][-1]["can_undo"])
        with self.assertRaises(ApiError):
            self.api.helper_card(c["id"], "undo")

    def test_undo_that_puts_nothing_back_says_so(self):
        c = self.click(self.card(), "apply_fix")
        for l in self.proj.lines:
            l.translation += "。"
        self.assertIn("Nothing", self.click(c, "undo")["result"])

    def test_line_card_does_not_overwrite_a_newer_edit(self):
        c = self.card(call("propose_line", key="a", text="這把聖劍"))
        self.api.save_line("a", "我自己寫的")
        with self.assertRaises(ApiError):
            self.api.helper_card(c["id"], "apply")
        self.assertEqual(self.proj.lines[0].translation, "我自己寫的")

    def test_remove_card(self):
        self.put()
        c = self.card(call("propose_remove_words", sources=["聖剣"]))
        self.click(c, "apply")
        self.assertEqual(terms.words(self.g, "zh-Hant"), {})

    def test_cancel_and_second_click(self):
        c = self.click(self.card(), "cancel")
        self.assertEqual(c["status"], "cancelled")
        self.click(c, "apply")
        self.assertFalse(os.path.exists(terms.path_for(self.g)))
        with self.assertRaises(ApiError):
            self.api.helper_card("nope", "apply")

    def test_busy_click_leaves_the_card_open(self):
        c = self.card()
        with mock.patch.object(self.api._jobs, "busy", return_value={"id": "1"}):
            with self.assertRaises(ApiError):
                self.api.helper_card(c["id"], "apply_fix")
        self.assertEqual(self.api.helper_state()["items"][-1]["status"], "open")
        self.assertFalse(os.path.exists(terms.path_for(self.g)))


if __name__ == "__main__":
    unittest.main()
