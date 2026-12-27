# -*- coding: utf-8 -*-
"""helper.run_turn: the loop between the model and the app's actions. tool_chat.ask is faked."""
import unittest
from unittest import mock

from rpgt import helper, providers, tool_chat

INFO = {"game": "G", "engine": "MV", "language": "Traditional Chinese", "page": "Review",
        "line": {"key": "L1", "source": "聖剣だ", "translation": "神劍"}, "counts": {"lines": 9},
        "words": [("アリス", "愛麗絲")], "words_total": 1, "notes": []}
CFGS = [{"provider": {"id": "a"}}, {"provider": {"id": "b"}}]


def call(name, **args):
    call.n = getattr(call, "n", 0) + 1
    return {"id": "c%d" % call.n, "name": name, "args": args}


def say(text="", *calls):
    return {"text": text, "calls": list(calls)}


class TurnTest(unittest.TestCase):
    def turn(self, *replies, execute=None, cancelled=lambda: False, history=()):
        self.done = []

        def run(name, args):
            self.done.append((name, args))
            return ("ok", {"type": "words"}) if name in helper.PROPOSE else ("14 lines", None)
        with mock.patch.object(tool_chat, "ask", side_effect=list(replies)) as self.ask:
            return helper.run_turn(list(history), "聖剣 should be 聖劍", INFO, CFGS, execute or run, cancelled)

    def answered(self, history):
        """Every call id has its tool message right after."""
        want = []
        for m in history:
            if m["role"] == "tool":
                self.assertEqual(m["id"], want.pop(0))
            else:
                self.assertEqual(want, [])
                want = [c["id"] for c in m.get("calls") or []]
        self.assertEqual(want, [])

    def test_reads_then_card_stops(self):
        w = {"source": "聖剣", "target": "聖劍", "kind": "item", "was": []}
        r = self.turn(say("", call("find_lines", text="聖剣")), say("這樣？", call("propose_words", words=[w])))
        self.assertEqual((self.ask.call_count, len(r["cards"]), r["text"]), (2, 1, "這樣？"))
        self.answered(r["history"])

    def test_plain_answer(self):
        r = self.turn(say("你好"))
        self.assertEqual((r["text"], r["cards"]), ("你好", []))
        self.assertEqual([m["role"] for m in r["history"]], ["user", "assistant"])

    def test_call_limit(self):
        r = self.turn(*[say("", call("list_words")) for _ in range(9)])
        self.assertEqual(self.ask.call_count, helper.MAX_CALLS)
        self.assertTrue(r["text"])
        self.answered(r["history"])

    def test_bad_name_or_args_goes_back_to_the_model_once(self):
        r = self.turn(say("", call("delete_game")), say("", call("find_lines", text="a")), say("好"))
        self.assertEqual(self.done, [("find_lines", {"text": "a"})])
        self.assertIn("delete_game", r["history"][2]["text"])
        self.assertEqual(r["text"], "好")
        r = self.turn(say("", call("find_lines")), say("", call("find_lines", text=5)), say("never"))
        self.assertEqual((self.ask.call_count, self.done), (2, []))
        self.assertTrue(r["text"])
        self.answered(r["history"])

    def test_badcall_from_the_app(self):
        def run(name, args):
            raise helper.BadCall("No such line: L77")
        r = self.turn(say("", call("read_line", key="L77")), say("找不到"), execute=run)
        self.assertIn("No such line", r["history"][2]["text"])
        self.assertEqual(r["text"], "找不到")

    def test_cancelled_returns_nothing(self):
        self.assertIsNone(self.turn(say("你好"), cancelled=lambda: True))

    def test_next_provider_used_when_the_first_is_down(self):
        r = self.turn(providers.ProviderError("down"), say("你好"))
        self.assertEqual((r["text"], self.ask.call_args[0][0]["id"]), ("你好", "b"))
        with self.assertRaises(RuntimeError):
            self.turn(providers.ProviderError("down"), providers.ProviderError("down"))

    def test_history_is_cut_at_a_user_message(self):
        old = []
        for i in range(30):
            old += [{"role": "user", "text": str(i)}, {"role": "assistant", "text": "", "calls": [call("list_words")]}]
            old.append({"role": "tool", "id": old[-1]["calls"][0]["id"], "name": "list_words", "text": "x"})
        r = self.turn(say("好"), history=old)
        self.assertEqual(sum(m["role"] == "user" for m in r["history"]), helper.KEEP_TURNS)
        self.assertEqual(r["history"][0]["role"], "user")
        self.answered(r["history"])

    def test_system_text(self):
        t = helper.system_text(INFO)
        for part in ("聖剣だ", "アリス = 愛麗絲", "Traditional Chinese", "L1"):
            self.assertIn(part, t)

    def test_every_action_is_read_or_propose(self):
        self.assertEqual({t["name"] for t in helper.TOOLS}, helper.READ | helper.PROPOSE)


if __name__ == "__main__":
    unittest.main()
