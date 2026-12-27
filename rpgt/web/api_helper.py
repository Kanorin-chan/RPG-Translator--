# -*- coding: utf-8 -*-
"""Api mixin: the helper chat. One chat, in memory, for the open game: another game clears it.
The model reads through _hp_execute and proposes cards; only helper_card changes anything."""
import os
import threading
import uuid

from rpgt import core, helper, terms, ui_logic
from rpgt.web.api_base import ApiBase, ApiError

MAX_TEXT = 4000       # characters in one message
FOUND = 20            # lines per find_lines answer
SHOW = 80             # characters of a line told to the model
MAX_KEYS = 200        # lines in one re-translate card
NOTES = 5             # card results the model still hears about


def _short(text):
    text = (text or "").replace("\n", " / ")
    return text if len(text) <= SHOW else text[:SHOW] + "…"


def _lines(n):
    return "%d line%s" % (n, "" if n == 1 else "s")


class HelperApi(ApiBase):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._hp_lock = threading.RLock()
        self._hp_gen = 0          # goes up on clear: a late answer of an older chat is dropped
        self._hp_reset()

    def _hp_reset(self):
        with self._hp_lock:
            self._hp_gen += 1
            self._hp_items, self._hp_history, self._hp_notes = [], [], []
            self._hp_thinking = False

    def _set_current(self, game, project, project_path, reader):
        before = self._game["root"] if self._game else ""
        super()._set_current(game, project, project_path, reader)
        after = game["root"] if game else ""
        if os.path.normcase(before) != os.path.normcase(after):
            self._hp_reset()
        self._hp_changed()      # the same game opened again: Undo is gone

    def _hp_can_undo(self, card):
        return card.get("_undo") is not None and card["_undo"] is self._wd_undo and self._words_can_undo()

    def _hp_changed(self):
        self._bus.emit("helper.changed")

    def _hp_add(self, who, text="", **card):
        item = dict({"id": uuid.uuid4().hex[:8], "who": who, "text": text}, **card)
        self._hp_items.append(item)
        return item

    # ---------------------------------------------------------------- the chat
    def helper_state(self) -> dict:
        with self._hp_lock:
            items = []
            for i in self._hp_items:
                d = {k: v for k, v in i.items() if not k.startswith("_")}
                if i["who"] == "card":
                    d["can_undo"] = self._hp_can_undo(i)
                items.append(d)
            return {"items": items, "thinking": self._hp_thinking}

    def helper_clear(self) -> None:
        self._hp_reset()
        self._hp_changed()

    def helper_send(self, text: str, page: str = "", open_key: str = "") -> None:
        """Ask the model. Returns at once; helper.changed says when helper_state has news."""
        if not isinstance(text, str) or not text.strip():
            raise ApiError("Type a message")
        text = text.strip()
        if len(text) > MAX_TEXT:
            raise ApiError("The message is too long")
        self._require_idle()
        env = self._words_env()
        with self._hp_lock:
            if self._hp_thinking:
                raise ApiError("Wait for the answer first")
            self._hp_add("me", text)
            try:
                cfgs = self._run_setup(unity_ok=True)[1]
            except ApiError as e:
                self._hp_add("error", str(e))
                self._hp_changed()
                return
            self._hp_thinking = True
            gen, history = self._hp_gen, self._hp_history
        self._hp_changed()
        threading.Thread(target=self._hp_turn, args=(gen, env, history, text, page, open_key, cfgs),
                         daemon=True, name="rpgt-helper").start()

    def _hp_turn(self, gen, env, history, text, page, open_key, cfgs):
        try:
            info = self._hp_info(env, text, page, open_key)
            res = helper.run_turn(history, text, info, cfgs,
                                  lambda name, args: self._hp_execute(env, name, args),
                                  lambda: gen != self._hp_gen)
            error = ""
        except Exception as e:  # noqa: BLE001 - whatever went wrong, the input must unlock
            res, error = None, "No answer from the model: %s" % (str(e) or type(e).__name__)
        with self._hp_lock:
            if gen != self._hp_gen:
                return
            self._hp_thinking = False
            if res is None:
                self._hp_add("error", error)
            else:
                self._hp_history = res["history"]
                if res["text"] or not res["cards"]:
                    self._hp_add("ai", res["text"] or "(The model gave an empty answer.)")
                for card in res["cards"]:
                    self._hp_add("card", type=card["type"], status="open", data=card["data"], result="")
        self._hp_changed()

    def _hp_info(self, env, text, page, open_key):
        with self._lock:
            game, language = self._game or {}, self._settings["target_language"]
            lines = self._words_lines(env)
        line = next((l for l in lines if open_key and l.id == open_key), None)
        if env.unity:
            language = next((n for _l, n, c in terms.LANG_CHOICES if c == env.lang), language)
            counts = {"lines seen": len(lines)}
        else:
            c = ui_logic.summary_counts(env.proj) if env.proj is not None else {}
            counts = {k: c[k] for k in ("lines", "ok", "edited", "kept", "new") if k in c}
        counts["not following the word list"] = self._words_off_total()
        words = [(w, t) for w, t in terms.words(env.root, env.lang).items()]
        total = len(words)
        if total > helper.ALL_WORDS:
            near = set(core.match_words([w for w, _ in words], text + "\n" + (line.source if line else "")))
            words = [w for w in words if w[0] in near]
        with self._hp_lock:
            notes = list(self._hp_notes)
        return {"game": game.get("name", ""), "engine": game.get("label") or game.get("engine") or "",
                "language": language, "page": page, "counts": counts, "words": words,
                "words_total": total, "notes": notes,
                "line": {"key": line.id, "source": line.source, "translation": line.translation}
                if line else None}

    # ---------------------------------------------------------------- what the model may ask for
    def _hp_execute(self, env, name, args):
        """(result text, card or None). Reads only: a card is data for the user to click."""
        try:
            return getattr(self, "_hp_do_" + name)(env, args)
        except (ApiError, terms.TermsUnreadable, ValueError) as e:
            raise helper.BadCall(str(e)) from None

    def _hp_all(self, env):
        with self._lock:
            return self._words_lines(env)

    def _hp_line(self, env, key):
        l = next((l for l in self._hp_all(env) if l.id == key), None)
        if l is None:
            raise helper.BadCall("No such line: %s. Use a key from find_lines." % key)
        return l

    @staticmethod
    def _hp_show(l):
        return "[key %s] %s => %s (%s)" % (l.id, _short(l.source), _short(l.translation) or "-", l.status)

    def _hp_do_find_lines(self, env, args):
        key = ui_logic.search_key(args["text"])
        if not key:
            raise helper.BadCall("text is empty")
        hits = [l for l in self._hp_all(env) if ui_logic.text_found(key, l.source, l.translation)]
        n = max(1, min(args.get("limit", FOUND), FOUND))
        return "\n".join(["%s found, showing %d" % (_lines(len(hits)), min(n, len(hits)))]
                         + [self._hp_show(l) for l in hits[:n]]), None

    def _hp_do_read_line(self, env, args):
        l = self._hp_line(env, args["key"])
        out = ["key: " + l.id, "speaker: " + (l.speaker or "-"), "Japanese: " + l.source,
               "translation: " + (l.translation or "-"), "status: " + l.status]
        if l.rejected:
            out.append("rejected answer: " + l.rejected)
        if env.proj is not None:
            for s, t in env.proj.context_before(l, 4):
                out.append("before: %s => %s" % (_short(s), _short(t)))
        return "\n".join(out), None

    def _hp_do_list_words(self, env, args):
        words = self._words_entries(env)
        return "\n".join("%s = %s (%s)" % (e["source"], e["target"], e["kind"]) for e in words) \
            or "The list is empty.", None

    def _hp_do_check_words(self, env, args):
        r = self.words_list()
        if r["blocked"]:
            return r["blocked"], None
        return "\n".join(["%s do not follow the list" % _lines(r["off_total"])] + [
            "%s: %d of %d" % (w["source"], w["off"], w["lines"]) for w in r["words"] if w["off"]]), None

    def _hp_do_common_words(self, env, args):
        items = [{"source": l.source, "speaker": l.speaker, "kind": l.kind} for l in self._hp_all(env)]
        got = terms.candidates(items, set(terms.words(env.root, env.lang)))
        return "\n".join("%s: %d (%s), e.g. %s" % (c["word"], c["count"], c["from"], _short(c["example"]))
                         for c in got) or "Nothing stands out.", None

    def _hp_do_propose_words(self, env, args):
        words = self._hp_words(env, args["words"])
        if not words:
            raise helper.BadCall("words is empty")
        plan = self._words_plan_info(self._hp_plan(env, words))
        for w in words:
            p = self._hp_plan(env, [w])
            w.update(lines=len(p.total), fix=len(p.swaps) + len(p.retry), short=len(w["source"]) == 1)
        card = {"type": "words", "data": {"words": words, "plan": plan,
                                          "blocked": self._words_blocked(env)}}
        return "Card shown, not applied yet. " + "; ".join(
            "%s = %s: %s, %d to fix" % (w["source"], w["target"], _lines(w["lines"]), w["fix"])
            for w in words), card

    def _hp_words(self, env, asked):
        """The model's words, cleaned; `was` keeps only wordings really seen next to the word."""
        by, lines = {}, self._hp_all(env)
        for a in asked:
            source, target = terms.clean(a["source"], "word"), terms.clean(a["target"], "translation")
            seen = [l.translation for l in lines if l.translation and l.status in ("ok", "edited")
                    and core.match_words([source], l.source)]
            was = [w.strip() for w in a.get("was") or []]
            was = [w for w in dict.fromkeys(was) if len(w) > 1 and w not in target
                   and any(w in t for t in seen)]
            by[source] = {"source": source, "target": target, "was": was,
                          "kind": a.get("kind") if a.get("kind") in terms.KINDS else "other"}
        return list(by.values())

    def _hp_plan(self, env, words):
        """The plan as if `words` were on the list already."""
        have = {e["source"]: e for e in self._words_entries(env)}
        for w in words:
            prev = have.get(w["source"])
            old = (prev["old"] + [prev["target"]] if prev else []) + w["was"]
            same = prev is not None and prev["target"] == w["target"]
            have[w["source"]] = {"source": w["source"], "target": w["target"],
                                 "old": [o for o in old if o != w["target"]],
                                 "fine": prev["fine"] if same else []}
        return self._words_plan(env, [w["source"] for w in words], entries=list(have.values()))

    def _hp_do_propose_remove_words(self, env, args):
        have = {e["source"]: e["target"] for e in self._words_entries(env)}
        gone = [s for s in dict.fromkeys(args["sources"]) if s in have]
        if not gone:
            raise helper.BadCall("None of these words is on the list")
        return "Card shown, not applied yet.", {"type": "remove", "data": {
            "words": [{"source": s, "target": have[s]} for s in gone]}}

    def _hp_do_propose_line(self, env, args):
        l, text = self._hp_line(env, args["key"]), args["text"].strip()
        if not text:
            raise helper.BadCall("text is empty")
        if core.structure_sig(text) != core.structure_sig(l.source):
            raise helper.BadCall("The codes and hearts of the Japanese line must all stay, unchanged")
        return "Card shown, not applied yet.", {"type": "line", "data": {
            "key": l.id, "n": l.order + 1, "source": l.source, "old": l.translation, "text": text}}

    def _hp_do_propose_retranslate(self, env, args):
        lines = [self._hp_line(env, k) for k in dict.fromkeys(args["keys"][:MAX_KEYS])]
        if not lines:
            raise helper.BadCall("keys is empty")
        return "Card shown, not applied yet.", {"type": "retranslate", "data": {
            "edited": sum(1 for l in lines if l.status == "edited"),
            "lines": [{"key": l.id, "n": l.order + 1, "source": l.source,
                       "translation": l.translation} for l in lines]}}

    # ---------------------------------------------------------------- clicks
    def helper_card(self, id: str, action: str, options: "dict | None" = None) -> None:
        """A card's button: apply, apply_fix, cancel or undo.
        options: {"words": [ticked], "include_edited": bool, "skip": [line keys]}."""
        options = options or {}
        with self._hp_lock:
            card = next((i for i in self._hp_items if i["id"] == id and i["who"] == "card"), None)
            if card is None:
                raise ApiError("This card is gone")
            if action == "undo":
                if not self._hp_can_undo(card):
                    raise ApiError("This can no longer be undone")
            elif card["status"] != "open":
                return
            elif action == "cancel":
                card["status"] = "cancelled"
                self._hp_changed()
                return
            self._require_idle()
            if action != "undo":
                card["status"] = "running"
        if action == "undo":
            n = self.words_undo()
            self._hp_done(card, ("Undone: %s back as before. The word list is unchanged." % _lines(n)) if n
                          else "Nothing was put back: the lines were changed again since.")
            return
        try:
            getattr(self, "_hp_apply_" + card["type"])(card, action, options)
        except ApiError as e:
            card.update(status="open", result=str(e))
            self._hp_changed()
            raise

    def _hp_done(self, card, result):
        card.update(status="done", result=result, _undo=None)
        with self._hp_lock:
            what = ", ".join("%s = %s" % (w["source"], w["target"])
                             for w in card["data"].get("words", [])) or card["type"]
            self._hp_notes = (self._hp_notes + ["%s: %s" % (what, result)])[-NOTES:]
        self._hp_changed()

    def _hp_job_done(self, card, before):
        """on_done for a job a card started."""
        def done(res, error):
            if res is None:
                text = before + "Stopped by an error: " + error
            else:
                text = before + self._hp_report(res)
            self._hp_done(card, text)
            if res is not None and (res["fixed"] or res["names"]):
                card["_undo"] = self._wd_undo
                self._hp_changed()
        return done

    @staticmethod
    def _hp_report(res):
        out = ["Fixed %s." % _lines(res["fixed"])]
        if res["names"]:
            out.append("Changed the name in the name box of %s." % _lines(res["names"]))
        bad = res["not_fixed"]
        if bad:
            where = "" if len(bad) > 5 else " (%s)" % ", ".join("#%d" % b["n"] for b in bad)
            out.append("%s kept the old translation%s: no better answer passed the checks."
                       % (_lines(len(bad)), where))
        if res["waiting"]:
            out.append("%s need the model: fix them after you close the Unity game." % _lines(res["waiting"]))
        if res["stopped"]:
            out.append("Stopped before the end.")
        if res["patched"] and (res["fixed"] or res["names"]):
            out.append("Patch the game again to see it in the game.")
        return " ".join(out)

    def _hp_apply_words(self, card, action, options):
        ticked = options.get("words")
        words = [w for w in card["data"]["words"] if ticked is None or w["source"] in ticked]
        if not words:
            raise ApiError("Tick at least one word")
        for w in words:
            self.words_put(w["source"], w["target"], w["kind"], w["was"])
        sources = [w["source"] for w in words]
        added = "Added %s. " % (sources[0] if len(sources) == 1 else "%d words" % len(sources))
        env = self._words_env()
        include, skip = bool(options.get("include_edited")), options.get("skip") or ()
        if action != "apply_fix" or self._words_blocked(env):
            self._hp_done(card, added + "Old lines are unchanged.")
            return
        p = self._words_plan(env, sources, include, skip)
        if not p.swaps and not p.retry and not p.names:
            self._hp_done(card, added + "No line needs fixing.")
            return
        try:
            card["job"] = self._words_fix(sources, include, skip, self._hp_job_done(card, added))
            self._hp_changed()
        except ApiError as e:
            self._hp_done(card, added + "The old lines were not fixed: %s" % e)

    def _hp_apply_remove(self, card, action, options):
        for w in card["data"]["words"]:
            self.words_remove(w["source"])
        self._hp_done(card, "Removed from the list. Lines are unchanged.")

    def _hp_apply_line(self, card, action, options):
        d, env = card["data"], self._words_env()
        now = next((l.translation for l in self._hp_all(env) if l.id == d["key"]), None)
        if now != d["old"]:
            raise ApiError("This line was changed after the card was made. Ask again.")
        if env.unity:
            self.save_seen(env.root, d["key"], d["text"])
        else:
            self.save_line(d["key"], d["text"])
        self._hp_done(card, "Saved. The line counts as edited by you.")

    def _hp_apply_retranslate(self, card, action, options):
        card["job"] = self._words_retry([l["key"] for l in card["data"]["lines"]],
                                        bool(options.get("include_edited")), self._hp_job_done(card, ""))
        self._hp_changed()
