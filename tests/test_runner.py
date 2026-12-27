#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for runner.py with a fake core.call_llm. Run: PYTHONUTF8=1 python test_runner.py"""

import os
import re
import tempfile
import threading
import unittest
from unittest import mock

from rpgt import core
from rpgt import project as pj
from rpgt import runner

BASE = {"name": "primary", "model": "m", "endpoint_url": "x", "batch_size": 2,
        "context_window": 2, "save_every_batches": 1, "temperature": 0.3,
        "max_tokens_per_entry": 60, "mode": "dynamic",
        "target_language": "Traditional Chinese"}


def cfg(**kw):
    return dict(BASE, **kw)


class Fake:
    """Deterministic fake LLM. replies[src] = queue of overrides popped per translation."""

    def __init__(self, replies=None, batch_garbage=False, bad_cfg_names=()):
        self.replies = {k: list(v) for k, v in (replies or {}).items()}
        self.batch_garbage = batch_garbage
        self.bad = set(bad_cfg_names)
        self.calls = []  # (kind, cfg name, sources, ctx_sources, ctx_pairs)
        self.lock = threading.Lock()

    def _out(self, src):
        q = self.replies.get(src)
        return q.pop(0) if q else "T<%s>" % src

    def __call__(self, c, msg, temperature, max_tokens, mode="dynamic"):
        pairs = re.findall(r"^    (.*) => (.*)$", msg, re.M)
        with self.lock:
            if c.get("name") in self.bad:
                self.calls.append(("error", c.get("name"), [], [], []))
                raise RuntimeError("down")
            if "Translate each numbered" in msg:
                body = msg.split("Translate each numbered", 1)[1]
                ch = core.MARK_SPLIT_RE.split(body)
                srcs = [ch[i + 1].strip() for i in range(1, len(ch) - 1, 2)]
                self.calls.append(("batch", c.get("name"), srcs, [p[0] for p in pairs], pairs))
                if self.batch_garbage:
                    return "no markers here"
                return "\n".join("%s%d%s\n%s" % (core.MARK_OPEN, i, core.MARK_CLOSE,
                                                 self._out(s))
                                 for i, s in enumerate(srcs, 1))
            src = msg.rsplit("\n\n", 1)[1]
            self.calls.append(("solo", c.get("name"), [src], [p[0] for p in pairs], pairs))
            return self._out(src)

    def sent(self):
        return [s for k, _, ss, _, _ in self.calls for s in ss]


def make_project():
    lines, order = [], 0
    for sc in ("S1", "S2", "S3"):
        for n in range(5):
            src = "%s-line%d" % (sc, n)
            kind = "dialogue"
            if n == 3:
                src = "…"           # no payload -> filter skips it
            if n == 4:
                src, kind = "\\N[1]", "dialogue"  # pure code -> skipped
            lines.append(pj.Line(id="f#%d" % order, file="f", scene=sc, order=order,
                                 kind=kind, source=src))
            order += 1
    return pj.Project(root="r", engine="t", lines=lines)


def snap(p):
    return [(l.id, l.status, l.translation, l.flagged) for l in p.lines]


class RunnerBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = core.FAILURES_LOG, core.call_llm
        core.FAILURES_LOG = os.path.join(self.tmp.name, "failures.log")
        self.fake = Fake()
        core.call_llm = self.fake

    def tearDown(self):
        core.FAILURES_LOG, core.call_llm = self._old
        self.tmp.cleanup()

    def use(self, fake):
        self.fake = fake
        core.call_llm = fake


class RunnerTests(RunnerBase):
    def test_batches_scene_contiguous_and_counts(self):
        p = make_project()
        s = runner.run_project(p, [cfg()], {})
        self.assertEqual((s["ok"], s["skipped"], s["kept"], s["failed"]), (9, 6, 0, 0))
        self.assertEqual(s["scenes_done"], 3)
        for kind, _, srcs, ctx, pairs in self.fake.calls:
            self.assertEqual(kind, "batch")
            self.assertLessEqual(len(srcs), 2)
            scenes = {x[:2] for x in srcs + ctx}
            self.assertEqual(len(scenes), 1, "context/segments crossed a scene")
            for a, b in pairs:
                self.assertEqual(b, "T<%s>" % a)  # prior translations, not sources
        first_s2 = next(c for c in self.fake.calls if c[2][0].startswith("S2"))
        self.assertEqual(first_s2[3], [])  # nothing earlier in its own scene
        second_s1 = [c for c in self.fake.calls if c[2][0].startswith("S1")][1]
        self.assertEqual(second_s1[3], ["S1-line0", "S1-line1"])
        for l in p.lines:
            if l.status == "ok":
                self.assertEqual(l.translation, "T<%s>" % l.source)

    def test_skipped_never_sent(self):
        p = make_project()
        runner.run_project(p, [cfg()], {})
        sent = self.fake.sent()
        self.assertNotIn("…", sent)
        self.assertNotIn("\\N[1]", sent)
        self.assertEqual({l.status for l in p.lines if l.source in ("…", "\\N[1]")}, {"skipped"})

    def test_solo_fallback_on_bad_markers(self):
        self.use(Fake(batch_garbage=True))
        p = make_project()
        s = runner.run_project(p, [cfg()], {})
        self.assertEqual(s["ok"], 9)
        kinds = [c[0] for c in self.fake.calls]
        self.assertIn("solo", kinds)
        self.assertEqual(kinds.count("solo"), 9)

    def test_structure_failure_retry_then_kept(self):
        p = make_project()
        p.lines[0].source = "Hi \\N[1] there"
        self.use(Fake({"Hi \\N[1] there": ["Hi there", "Hi there"]}))
        s = runner.run_project(p, [cfg()], {})
        l = p.lines[0]
        self.assertEqual((l.status, l.flagged, l.translation), ("kept", True, l.source))
        self.assertTrue(l.note.startswith("structure_mismatch"))
        self.assertEqual(s["kept"], 1)

    def test_structure_failure_recovered_by_retry(self):
        p = make_project()
        p.lines[0].source = "Hi \\N[1] there"
        self.use(Fake({"Hi \\N[1] there": ["Hi there", "Yo \\N[1]"]}))
        runner.run_project(p, [cfg()], {})
        l = p.lines[0]
        self.assertEqual((l.status, l.flagged, l.translation), ("ok", False, "Yo \\N[1]"))

    def test_why_says_what_was_wrong_with_the_rejected_answer(self):
        def why(note, src, rejected, status="kept"):
            return runner.why(pj.Line(id="a", file="f", scene="s", order=0, kind="dialogue", source=src,
                                      translation=src, status=status, note=note, rejected=rejected))
        self.assertEqual(why("language_drift_after_retry", "んあっ💗", "嗯啊っ💗っー"), "Japanese left: っー")
        self.assertEqual(why("language_drift_after_retry", "ああ", "啊ปa"), "wrong characters: ป")
        self.assertEqual(why("structure_mismatch_after_retry", "\\N[1]は💗", "♡他"),
                         "codes changed: lost \\N[1], added ♡")
        self.assertEqual(why("refusal_after_retry", "あ", "無法"), "looks like a refusal")
        self.assertEqual(why("empty_output", "あ", ""), "empty answer")
        self.assertEqual(why("retry_exception", "あ", ""), "no answer on the retry")
        # kept by an older version: the rejected answer was not saved
        self.assertEqual(why("language_drift_after_retry", "あ", ""), "Japanese left")
        self.assertEqual(why("", "あ", ""), "reason not recorded")
        self.assertEqual(why("llm_error: x", "あ", "", "new"), "model did not answer, next run retries")
        self.assertEqual(why("llm_error: hit the token limit before answering", "あ", "", "new"),
                         "ran out of tokens before answering")
        self.assertEqual(why("", "……", "", "skipped"), "nothing to translate")
        self.assertEqual(why("", "あ", "", "ok"), "")
        self.assertEqual(why("refusal", "あ", "x", "edited"), "")

    def test_kept_line_stores_the_final_rejected_answer(self):
        p = make_project()
        p.lines[0].source = "Hi \\N[1] there"
        self.use(Fake({"Hi \\N[1] there": ["Hi there", "ひっ \\N[1]"]}))  # 1st: code lost, retry: kana
        s = runner.run_project(p, [cfg()], {})
        l = p.lines[0]
        self.assertEqual((l.note, l.rejected), ("language_drift_after_retry", "ひっ \\N[1]"))
        self.assertEqual(s["kept_ids"], [l.id])
        self.use(Fake({"Hi \\N[1] there": ["Yo \\N[1]"]}))
        r = runner.retranslate_lines(p, [l.id], [cfg()], {})
        self.assertEqual((l.status, l.note, l.rejected, r["kept_ids"]), ("ok", "", "", []))

    def test_by_says_when_the_thinking_retry_saved_the_line(self):
        prov = {"id": "p", "kind": "local", "style": "openai", "model": "g", "thinking": "retries",
                "thinking_off": "enable_thinking_false"}
        p = make_project()
        p.lines[0].source, p.lines[1].source = "Hi \\N[1] there", "plain"
        self.use(Fake({"Hi \\N[1] there": ["Hi there", "Yo \\N[1]"]}))
        runner.run_project(p, [cfg(provider=prov)], {})
        self.assertEqual((p.lines[0].translation, p.lines[0].by), ("Yo \\N[1]", "local · g +think"))
        self.assertEqual(p.lines[1].by, "local · g")

    def test_language_drift_kept(self):
        p = make_project()
        p.lines[0].source = "你好嗎"
        self.use(Fake({"你好嗎": ["ปลั๊กอิน", "ปลั๊กอิน"]}))
        runner.run_project(p, [cfg()], {})
        l = p.lines[0]
        self.assertEqual((l.status, l.flagged), ("kept", True))
        self.assertTrue(l.note.startswith("language_drift"))

    def test_resume_sends_nothing(self):
        p = make_project()
        runner.run_project(p, [cfg()], {})
        n = len(self.fake.calls)
        s = runner.run_project(p, [cfg()], {})
        self.assertEqual(len(self.fake.calls), n)
        self.assertEqual(s["ok"], 0)

    def test_edited_protected_and_force(self):
        p = make_project()
        p.lines[0].status, p.lines[0].translation = "edited", "mine"
        runner.run_project(p, [cfg()], {})
        self.assertEqual((p.lines[0].status, p.lines[0].translation), ("edited", "mine"))
        self.assertNotIn("S1-line0", self.fake.sent())
        self.fake.calls.clear()
        s = runner.run_project(p, [cfg()], {}, force=True)
        self.assertEqual(s["ok"], 9)
        self.assertEqual(len(self.fake.sent()), 9)
        self.assertEqual(p.lines[0].translation, "T<S1-line0>")

    def test_stop_flag(self):
        p = make_project()
        path = os.path.join(self.tmp.name, "p.json")
        stop = threading.Event()
        s = runner.run_project(p, [cfg()], {}, project_path=path, stop_flag=stop,
                               on_progress=lambda d, t, i: stop.set())
        self.assertTrue(s["stopped"])
        self.assertEqual(s["batches_done"], 1)
        self.assertEqual(sum(1 for l in p.lines if l.status == "ok"), 2)
        self.assertEqual(snap(pj.Project.load(path)), snap(p))

    def test_concurrency_matches_sequential(self):
        a, b = make_project(), make_project()
        runner.run_project(a, [cfg()], {}, concurrency=1)
        self.fake.calls.clear()
        runner.run_project(b, [cfg()], {}, concurrency=4)
        self.assertEqual(snap(a), snap(b))
        for _, _, srcs, ctx, _ in self.fake.calls:
            self.assertEqual(len({x[:2] for x in srcs + ctx}), 1)

    def test_only_ids_and_save_and_callbacks(self):
        p = make_project()
        path = os.path.join(self.tmp.name, "q.json")
        seen, prog = [], []
        runner.run_project(p, [cfg()], {}, project_path=path, only_ids={"f#0", "f#1"},
                           on_line=lambda l: seen.append(l.id),
                           on_progress=lambda d, t, i: prog.append((d, t)))
        self.assertEqual(sorted(seen), ["f#0", "f#1"])
        self.assertEqual(prog, [(1, 1)])
        self.assertEqual(sum(1 for l in p.lines if l.status != "new"), 2)
        self.assertTrue(os.path.exists(path))

    def test_retranslate_multiselect_context_and_isolation(self):
        p = make_project()
        runner.run_project(p, [cfg()], {})
        p.lines[1].status = "edited"
        p.lines[1].flagged = True
        self.fake.calls.clear()
        s = runner.retranslate_lines(p, ["f#1", "f#6", "nope"], [cfg()], {}, context_k=2)
        self.assertEqual((s["ok"], s["missing"]), (2, 1))
        calls = self.fake.calls
        self.assertEqual([c[0] for c in calls], ["solo", "solo"])
        self.assertEqual([c[2] for c in calls], [["S1-line1"], ["S2-line1"]])
        self.assertEqual(calls[0][3], ["S1-line0"])  # only one line precedes it
        # game-order context (previous 2 lines), crossing the scene boundary
        self.assertEqual(calls[1][3], ["\\N[1]", "S2-line0"])
        self.assertNotIn("S1-line1", calls[1][3])  # no other target leaks in
        self.assertEqual((p.lines[1].status, p.lines[1].flagged), ("ok", False))

    def test_retranslate_clears_or_sets_flag(self):
        p = make_project()
        p.lines[0].source = "Hi \\N[1] there"
        p.lines[0].flagged, p.lines[0].status = True, "kept"
        self.use(Fake({"Hi \\N[1] there": ["Hi there", "Hi there"]}))
        runner.retranslate_lines(p, ["f#0"], [cfg()], {})
        self.assertEqual((p.lines[0].status, p.lines[0].flagged), ("kept", True))
        runner.retranslate_lines(p, ["f#0"], [cfg()], {})
        self.assertEqual((p.lines[0].status, p.lines[0].flagged), ("ok", False))

    def test_fallback_cfg_used(self):
        self.use(Fake(bad_cfg_names={"primary"}))
        p = make_project()
        s = runner.run_project(p, [cfg(), cfg(name="backup")], {})
        self.assertEqual(s["ok"], 9)
        names = {c[1] for c in self.fake.calls if c[0] != "error"}
        self.assertEqual(names, {"backup"})
        self.assertTrue(any(c[0] == "error" for c in self.fake.calls))

    def test_by_records_the_brain_that_answered(self):
        self.use(Fake(bad_cfg_names={"primary"}))
        p = make_project()
        agy = {"id": "x", "label": "Local (from config.json)", "kind": "agent",
               "style": "agy", "model": "gemini-flash"}
        s = runner.run_project(p, [cfg(provider=dict(agy, model="dead")),
                                   cfg(name="backup", provider=agy)], {})
        ok = [l for l in p.lines if l.status == "ok"]
        self.assertEqual({l.by for l in ok}, {"agy · gemini-flash"})  # the fallback, not label
        self.assertEqual(s["by"], {"agy · gemini-flash ok": 9})
        self.assertEqual({l.by for l in p.lines if l.status == "skipped"}, {""})

    def test_flag_refusals_on_old_projects(self):
        p = make_project()
        a, b, c = p.lines[0], p.lines[1], p.lines[2]
        a.translation, a.status = "很抱歉，這段文本違反了使用政策，我無法為您翻譯。", "ok"
        b.translation, b.status = "抱歉，我不能去了。", "ok"
        c.translation, c.status = "很抱歉，這段文本違反了使用政策。", "edited"  # hand: untouched
        self.assertEqual(runner.flag_refusals(p), [a.id])
        self.assertEqual((a.status, a.flagged, a.note, a.translation),
                         ("kept", True, "refusal", a.source))
        self.assertIn("使用政策", a.rejected)
        self.assertEqual((b.status, c.status), ("ok", "edited"))

    def test_brain_of(self):
        self.assertEqual(core.brain_of({"model": "gm"}), "local · gm")
        self.assertEqual(core.brain_of({"provider": {"kind": "cloud", "style": "openai",
                                                      "model": "m"}}), "cloud · m")

    def test_all_cfgs_down_leaves_lines_new(self):
        self.use(Fake(bad_cfg_names={"primary", "backup"}))
        p = make_project()
        s = runner.run_project(p, [cfg(), cfg(name="backup")], {})
        self.assertEqual((s["ok"], s["failed"]), (0, 9))
        self.assertEqual({l.status for l in p.lines if l.source not in ("…", "\\N[1]")}, {"new"})

    def _tagged(self):
        lines = []
        for n, (sc, sp, src) in enumerate([("A", "白築 エル", "A0"), ("A", "桐島 \\N[1]", "A1"),
                                           ("B", "白築 エル", "B0"), ("B", "\\N[2]", "B1"),
                                           ("B", "", "B2")]):
            lines.append(pj.Line(id="f#%d" % n, file="f", scene=sc, order=n, kind="dialogue",
                                 source=src, speaker=sp, locator={"tag": "\\N<%s>" % sp} if sp else {}))
        return pj.Project(root="r", engine="t", lines=lines)

    def test_names_translated_once_across_scenes(self):
        # a fresh answer per call would make the two scenes disagree; one call per name can't
        self.use(Fake({"白築 エル": ["白築 艾露", "白築 艾爾"], "桐島 \\N[1]": ["桐島 \\N[1]"]}))
        p = self._tagged()
        s = runner.run_project(p, [cfg()], {"桐島": "X"})
        self.assertEqual(s["ok"], 5)
        name_calls = [c[2][0] for c in self.fake.calls
                      if c[0] == "solo" and c[2][0] in ("白築 エル", "桐島 \\N[1]", "\\N[2]")]
        self.assertEqual(sorted(name_calls), ["桐島 \\N[1]", "白築 エル"])  # \N[2] is code-only: no call
        self.assertEqual(p.meta["names"], {"白築 エル": "白築 艾露", "桐島 \\N[1]": "桐島 \\N[1]",
                                           "\\N[2]": "\\N[2]"})
        self.assertEqual([l.locator.get("speaker_tr") for l in p.lines],
                         ["白築 艾露", "桐島 \\N[1]", "白築 艾露", "\\N[2]", None])
        # batch prompts carry only dialogue text -- never the tag or a name
        self.assertTrue(all("\\N<" not in s for s in self.fake.sent()))

    def test_namebox_names_translated_when_every_line_is_already_ok(self):
        # an MZ project re-extracted after its dialogue was done: no batch left, names still missing
        self.use(Fake({"白築 エル": ["白築 艾露"]}))
        p = self._tagged()
        for l in p.lines:
            l.status, l.translation = "ok", "done"
            l.locator = {"namebox": True} if l.speaker else {}
        s = runner.run_project(p, [cfg()], {"桐島 \\N[1]": "桐島 \\N[1]"})
        self.assertEqual(s["batches_total"], 0)
        self.assertEqual([l.locator.get("speaker_tr") for l in p.lines],
                         ["白築 艾露", "桐島 \\N[1]", "白築 艾露", "\\N[2]", None])
        self.assertEqual([l.translation for l in p.lines], ["done"] * 5)

    def test_names_step_reports_progress_and_saves_on_the_way(self):
        self.use(Fake({"白築 エル": ["白築 艾露"]}))
        p, seen, saved = self._tagged(), [], []
        with mock.patch.object(runner, "NAMES_SAVE_EVERY", 1), \
                mock.patch.object(p, "save", side_effect=lambda path: saved.append(len(p.meta["names"]))):
            runner.run_project(p, [cfg()], {"桐島 \\N[1]": "桐島 \\N[1]"}, project_path="x",
                               on_name=lambda *a: seen.append(a))
        self.assertEqual([s[:2] for s in seen], [(0, 3), (1, 3), (2, 3), (3, 3)])  # 0 = shown at once
        self.assertIn(("白築 エル", "白築 艾露"), [s[2:] for s in seen])
        self.assertEqual(saved[:3], [1, 2, 3])
        seen.clear()
        runner.run_project(p, [cfg()], {}, on_name=lambda *a: seen.append(a))
        self.assertEqual(seen, [])  # every name known: no names step at all

    def test_name_from_glossary_no_call(self):
        p = self._tagged()
        runner.run_project(p, [cfg()], {"白築 エル": "白築艾露"})
        self.assertEqual(p.meta["names"]["白築 エル"], "白築艾露")
        self.assertNotIn("白築 エル", self.fake.sent())

    def test_name_rejected_stays_unmapped_and_run_continues(self):
        self.use(Fake({"白築 エル": ["エル", "エル"]}))  # kana residue twice
        p = self._tagged()
        s = runner.run_project(p, [cfg()], {})
        self.assertEqual(s["ok"], 5)
        self.assertNotIn("白築 エル", p.meta["names"])
        self.assertIsNone(p.lines[0].locator.get("speaker_tr"))

    def test_resume_does_not_retranslate_names(self):
        self.use(Fake({"白築 エル": ["白築 艾露"]}))
        p = self._tagged()
        runner.run_project(p, [cfg()], {})
        self.fake.calls.clear()
        runner.run_project(p, [cfg()], {}, force=True)
        self.assertNotIn("白築 エル", self.fake.sent())

    def test_kept_note_uses_public_reason(self):
        self.assertIs(core.rejection_reason, core._rejection_reason)

    def test_call_with_fallback_raises_last(self):
        def f(c):
            raise RuntimeError(c["n"])
        with self.assertRaises(RuntimeError) as cm:
            runner._call_with_fallback(f, [{"n": "a"}, {"n": "b"}])
        self.assertEqual(str(cm.exception), "b")


class WordListTests(RunnerBase):
    """The game's own words, translated names in prompts, and accept= on retranslate_lines."""

    def talk(self, sources, **meta):
        return pj.Project(root="r", engine="t", meta=meta, lines=[
            pj.Line(id="f#%d" % n, file="f", scene="S", order=n, kind="dialogue", source=s)
            for n, s in enumerate(sources)])

    def spy(self, fake=None):
        self.use(fake or Fake())
        msgs, inner = [], core.call_llm

        def call(c, msg, *a, **k):
            msgs.append(msg)
            return inner(c, msg, *a, **k)
        core.call_llm = call
        return msgs

    def test_words_beat_names_beat_glossary(self):
        msgs = self.spy()
        p = self.talk(["アリス！"], names={"アリス": "N"})
        p.lines[0].speaker, p.lines[0].locator = "アリス", {"namebox": True}
        runner.run_project(p, [cfg()], {"アリス": "G"}, words={"アリス": "W"})
        self.assertIn("  アリス -> W\n", msgs[-1])
        self.assertEqual(msgs[-1].count("アリス ->"), 1)
        self.assertEqual(p.meta["names"], {"アリス": "W"})
        self.assertEqual(p.lines[0].locator["speaker_tr"], "W")

    def test_translated_names_reach_dialogue(self):
        msgs = self.spy()
        runner.run_project(self.talk(["アリス！"], names={"アリス": "愛麗絲"}), [cfg()], {})
        self.assertIn("アリス -> 愛麗絲", msgs[-1])

    def test_short_or_coded_names_not_sent(self):
        msgs = self.spy()
        p = self.talk(["男が\\N[1]を見た"], names={"男": "男人", "\\N[1]": "x"})
        runner.run_project(p, [cfg()], {})
        self.assertNotIn(" -> ", msgs[-1])

    def test_run_records_language_and_resets_names(self):
        self.spy()
        p = self.talk(["アリス！"], names={"アリス": "Alice"}, target_language="English")
        self.assertFalse(runner.same_language(p, "Traditional Chinese"))
        runner.run_project(p, [cfg()], {})
        self.assertEqual(p.meta["target_language"], "Traditional Chinese")
        self.assertNotIn("Alice", str(p.meta["names"]))
        self.assertTrue(runner.same_language(p, "Traditional Chinese"))

    def test_retranslate_other_language_ignores_names(self):
        msgs = self.spy()
        p = self.talk(["アリス！"], names={"アリス": "Alice"}, target_language="English")
        runner.retranslate_lines(p, ["f#0"], [cfg()], {})
        self.assertNotIn("Alice", msgs[-1])
        self.assertEqual(p.meta["target_language"], "English")
        self.assertEqual(p.meta["names"], {"アリス": "Alice"})

    def test_own_word_beats_a_longer_name(self):
        msgs = self.spy()
        p = self.talk(["アリス・リデルが来た"], names={"アリス・リデル": "艾莉絲·里德爾"})
        runner.retranslate_lines(p, ["f#0"], [cfg()], {}, words={"アリス": "愛麗絲"})
        self.assertIn("アリス -> 愛麗絲", msgs[-1])
        self.assertNotIn("艾莉絲", msgs[-1])

    def test_failed_run_in_another_language_keeps_the_names(self):
        def down(*a, **k):
            raise RuntimeError("down")
        self.use(down)
        p = self.talk(["アリス！"], names={"アリス": "愛麗絲"}, target_language="Traditional Chinese")
        runner.run_project(p, [dict(cfg(), target_language="English")], {})
        self.assertEqual((p.meta["names"], p.meta["target_language"]),
                         ({"アリス": "愛麗絲"}, "Traditional Chinese"))

    def test_names_come_back_with_their_language(self):
        self.spy()
        p = self.talk(["アリス！", "やあ"], names={"アリス": "愛麗絲"}, target_language="Traditional Chinese")
        runner.run_project(p, [dict(cfg(), target_language="English")], {}, only_ids=["f#0"])
        self.assertEqual((p.meta["target_language"], p.meta["names"]), ("English", {}))
        runner.run_project(p, [cfg()], {}, only_ids=["f#1"])
        self.assertEqual(p.meta["names"], {"アリス": "愛麗絲"})

    def _old_line(self):
        p = self.talk(["聖剣\\C[1]だ"])
        l = p.lines[0]
        l.translation, l.status, l.by, l.flagged = "舊\\C[1]", "ok", "me", True
        return p, dict(vars(l))

    def test_accept_false_keeps_the_old_line(self):
        self.use(Fake({"聖剣\\C[1]だ": ["新\\C[1]"]}))
        p, before = self._old_line()
        r = runner.retranslate_lines(p, ["f#0"], [cfg()], {}, accept=lambda l, t: False)
        self.assertEqual(vars(p.lines[0]), before)
        self.assertEqual((r["not_fixed"], r["ok"], r["kept"]), (["f#0"], 0, 0))

    def test_accept_failed_answer_keeps_the_old_line(self):
        self.use(Fake({"聖剣\\C[1]だ": ["新", "新"]}))
        p, before = self._old_line()
        r = runner.retranslate_lines(p, ["f#0"], [cfg()], {}, accept=lambda l, t: True)
        self.assertEqual(vars(p.lines[0]), before)
        self.assertEqual(r["not_fixed"], ["f#0"])

    def test_accept_true_takes_the_answer(self):
        self.use(Fake({"聖剣\\C[1]だ": ["新\\C[1]"]}))
        p, _ = self._old_line()
        r = runner.retranslate_lines(p, ["f#0"], [cfg()], {}, accept=lambda l, t: t == "新\\C[1]")
        self.assertEqual((p.lines[0].translation, r["ok"], r["not_fixed"]), ("新\\C[1]", 1, []))

    def test_no_accept_behaves_as_today(self):
        self.use(Fake({"聖剣\\C[1]だ": ["新", "新"]}))
        p, _ = self._old_line()
        runner.retranslate_lines(p, ["f#0"], [cfg()], {})
        self.assertEqual((p.lines[0].status, p.lines[0].translation), ("kept", "聖剣\\C[1]だ"))


if __name__ == "__main__":
    unittest.main()
