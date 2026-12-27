# -*- coding: utf-8 -*-
"""Api mixin: the open game's word list (rpgt.terms) and the job that makes its translated lines
follow it. RPG lines live in the project; Unity lines in XUnity's own file (see api_unity)."""
import os
from collections import namedtuple

from rpgt import core, project, project_ops, runner, terms, wordfix
from rpgt.unity import xunity_cache
from rpgt.web.api_base import ApiBase, ApiError
from rpgt.web.api_unity import DEFAULT_LANG

MAX_ROWS = 200       # lines a plan lists
WRITE_EVERY = 20     # Unity lines per write of the game's file

Env = namedtuple("Env", "unity root lang proj")


class WordsApi(ApiBase):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._wd_undo = None      # (owner: the Project or the Unity folder, snapshot)

    # ---------------------------------------------------------------- the open game
    def _words_env(self):
        with self._lock:
            game, proj = self._game, self._project
            language = self._settings["target_language"]
        if game is None:
            raise ApiError("No game is open")
        if game.get("kind") == "unity":
            root = self._un_root(game["root"])
            return Env(True, root, self._un_lang(root) or DEFAULT_LANG, None)
        return Env(False, game["root"], terms.lang_code(language), proj)

    def _words_blocked(self, env):
        """Why lines cannot be checked or fixed, or ""."""
        if env.unity:
            return ""
        if env.proj is None:
            return "Extract the game first. Words you add now are used when it is translated."
        want = self._settings["target_language"]
        if not runner.same_language(env.proj, want):
            return ("This project is in %s, Settings say %s. Old lines are not checked until you "
                    "translate in the new language." % (env.proj.meta["target_language"], want))
        return ""

    def _words_entries(self, env):
        try:
            return terms.for_lang(env.root, env.lang)
        except terms.TermsUnreadable as e:
            raise ApiError(str(e)) from None

    def _words_lines(self, env):
        """The game's translated lines, as project.Line (Unity: the source text is the id)."""
        if not env.unity:
            return sorted(env.proj.lines, key=lambda l: l.order) if env.proj is not None else []
        edited = set(self._un_edited(env.root))
        return [project.Line(id=s, file="", scene="", order=i, kind="dialogue", source=s, translation=t,
                             status="edited" if s in edited else "ok")
                for i, (s, t) in enumerate(xunity_cache.read(self._un_file(env.root)))]

    def _words_checker(self):
        """fn(source, translation, key) -> words not followed; None when nothing can be checked."""
        try:
            env = self._words_env()
            entries = [] if self._words_blocked(env) else self._words_entries(env)
        except ApiError:
            return None
        return (lambda s, t, key: terms.off_list(entries, s, t, key)) if entries else None

    def _words_off(self, line, check):
        """Words a project line does not follow (only translated lines are judged)."""
        if check is None or line.status not in ("ok", "edited") or not line.translation:
            return []
        return check(line.source, line.translation, line.id)

    def _words_off_total(self):
        check = self._words_checker()
        env = self._words_env()
        return sum(1 for l in self._words_lines(env) if self._words_off(l, check)) if check else 0

    def _unity_is_running(self):
        cur = self._running.current()
        return bool(cur and cur.get("kind") == "unity")

    # ---------------------------------------------------------------- the list
    def words_list(self) -> dict:
        """The list with, per word, how many translated lines have it and how many ignore it."""
        env = self._words_env()
        out = {"lang": env.lang, "words": [], "off_total": 0, "blocked": self._words_blocked(env)}
        try:
            entries = self._words_entries(env)
        except ApiError as e:
            return dict(out, blocked=str(e))
        have, off, boxes = {}, {}, {}
        if entries and not out["blocked"]:
            names = [e["source"] for e in entries]
            with self._lock:
                for l in self._words_lines(env):
                    if l.status not in ("ok", "edited") or not l.translation:
                        continue
                    for w in core.match_words(names, l.source):
                        have[w] = have.get(w, 0) + 1
                    wrong = terms.off_list(entries, l.source, l.translation, l.id)
                    for w in wrong:
                        off[w] = off.get(w, 0) + 1
                    out["off_total"] += bool(wrong)
                if env.proj is not None:
                    boxes = {e["source"]: len(wordfix.wrong_names(env.proj, {e["source"]: e}))
                             for e in entries}
        out["words"] = [dict(e, lines=have.get(e["source"], 0), off=off.get(e["source"], 0),
                             names=boxes.get(e["source"], 0))
                        for e in entries]
        return out

    def words_put(self, source: str, target: str, kind: str = "other",
                  was: "list | None" = None) -> dict:
        """Add or change a word. Old lines change only with words_fix."""
        env = self._words_env()
        try:
            entry = terms.put(env.root, env.lang, source, target, kind, was or ())
        except (ValueError, OSError, terms.TermsUnreadable) as e:
            raise ApiError(str(e)) from None
        return {"entry": entry, "plan": self.words_plan([entry["source"]])}

    def words_remove(self, source: str) -> bool:
        env = self._words_env()
        try:
            return terms.remove(env.root, env.lang, source)
        except (terms.TermsUnreadable, OSError) as e:
            raise ApiError(str(e)) from None

    def words_fine(self, source: str, keys: list, fine: bool = True) -> None:
        """These lines are right without the word."""
        env = self._words_env()
        try:
            terms.set_fine(env.root, env.lang, source, list(keys or []), bool(fine))
        except (terms.TermsUnreadable, OSError) as e:
            raise ApiError(str(e)) from None

    # ---------------------------------------------------------------- plan
    def _words_plan(self, env, sources, include_edited=False, skip=(), entries=None):
        """entries: a list not saved yet (a card), else the game's own."""
        if self._words_blocked(env):
            return wordfix.Plan()
        entries = self._words_entries(env) if entries is None else entries
        with self._lock:
            p = wordfix.plan(self._words_lines(env), entries, set(sources), include_edited, skip)
            if env.proj is not None:
                p.names = wordfix.wrong_names(env.proj, {e["source"]: e for e in entries
                                                         if e["source"] in sources})
            return p

    def _words_plan_info(self, p):
        lines = sorted([l for l, _ in p.swaps] + p.retry, key=lambda l: l.order)
        return {"total": len(p.total), "follow": len(p.follow), "edited": len(p.edited),
                "swap": len(p.swaps), "retry": len(p.retry), "names": len(p.names), "waiting": self._unity_is_running(),
                "lines": [{"key": l.id, "n": l.order + 1, "source": l.source,
                           "translation": l.translation} for l in lines[:MAX_ROWS]]}

    def words_plan(self, sources: list, include_edited: bool = False) -> dict:
        """What words_fix would do for these words."""
        return self._words_plan_info(
            self._words_plan(self._words_env(), sources or [], include_edited))

    # ---------------------------------------------------------------- fix job
    def words_fix(self, sources: list, include_edited: bool = False,
                  skip: "list | None" = None) -> str:
        return self._words_fix(sources, include_edited, skip or ())

    def _words_fix(self, sources, include_edited=False, skip=(), on_done=None):
        """Start the job: swap known wordings, then re-translate the rest. on_done(result, error)."""
        env, sources = self._words_env(), list(sources or [])
        blocked = self._words_blocked(env)
        if blocked:
            raise ApiError(blocked)
        entries = [e for e in self._words_entries(env)]
        chosen = {e["source"]: e for e in entries if e["source"] in sources}

        def accept(l, text):
            return wordfix.follows(l, text, entries, chosen)
        return self._words_job("wordfix", "Fix words", env, accept, on_done,
                               lambda: self._words_plan(env, sources, include_edited, skip), chosen)

    def _words_retry(self, keys, include_edited=False, on_done=None):
        """Re-translate these lines; one that fails keeps its old translation."""
        env, keys = self._words_env(), set(keys or [])

        def plan():
            with self._lock:
                lines = [l for l in self._words_lines(env) if l.id in keys]
            p = wordfix.Plan(total=lines)
            for l in lines:
                (p.edited if l.status == "edited" and not include_edited else p.retry).append(l)
            return p
        return self._words_job("retranslate", "Re-translate %d line(s)" % len(keys), env,
                               lambda l, text: True, on_done, plan, {})

    def _words_job(self, kind, label, env, accept, on_done, plan, chosen):
        self._require_idle()
        p, waiting = plan(), self._unity_is_running()
        cfgs, no_model = [], ""
        if p.retry and not waiting:
            try:
                cfgs = self._run_setup()[1]
            except ApiError as e:
                if not p.swaps and not p.names:
                    raise
                no_model = str(e)

        def work(job):
            res, error = None, ""
            try:
                p = plan()
                if no_model:
                    job.log(no_model)
                todo = p.retry if cfgs else []
                if cfgs and todo:
                    job.log(project_ops.run_line("%s: %d line(s)" % (label, len(todo)), cfgs))
                run = self._wd_unity if env.unity else self._wd_project
                ok, bad, stopped = run(job, env, p.swaps, todo, cfgs, accept, chosen)
                if no_model:
                    bad = p.retry
                res = {"fixed": len(p.swaps) + ok, "edited": len(p.edited), "names": len(p.names),
                       "not_fixed": [{"key": l.id, "n": l.order + 1} for l in bad],
                       "waiting": len(p.retry) if waiting else 0, "stopped": stopped,
                       "patched": not env.unity and bool(project_ops.patched_state(
                           env.root, self._backup_dir(env.root)))}
                job.log("%s: %d fixed, %d kept as they were%s" % (
                    label, res["fixed"], len(bad),
                    ", %d wait until the Unity game closes" % res["waiting"] if waiting else ""), "less")
                return res
            except Exception as e:
                error = str(e) or type(e).__name__
                raise
            finally:
                if on_done is not None:
                    on_done(res, error)
        return self._start(kind, work, label)

    def _wd_progress(self, job, total):
        seen = [0]

        def tick():
            seen[0] += 1
            job.emit("translate.progress", done=seen[0], total=total, counts={}, eta_s=None)
        return tick

    def _wd_project(self, job, env, swaps, todo, cfgs, accept, chosen):
        proj = env.proj
        with self._lock:
            snap = wordfix.snapshot(proj, [l for l, _ in swaps] + todo)
            for w, e in chosen.items():
                wordfix.set_name(proj, w, e["target"])
            wordfix.apply_swaps(wordfix.Plan(swaps=swaps))
        try:
            if not todo:
                return 0, [], False
            tick = self._wd_progress(job, len(todo))

            def on_line(l):
                self._line(job, l)
                tick()
            res = runner.retranslate_lines(
                proj, [l.id for l in todo], cfgs, core.load_glossary(),
                context_k=self._settings["context_window"], project_path=self._project_path,
                on_line=on_line, stop_flag=job.stop_flag, words=terms.words(env.root, env.lang),
                accept=accept)
            bad = set(res["not_fixed"])
            return res["ok"], [l for l in todo if l.id in bad], res["stopped"]
        finally:
            wordfix.seal(snap)
            self._wd_undo = (proj, snap)
            self._finish()

    # ---------------------------------------------------------------- Unity lines
    def _wd_write(self, env, changes, done):
        """Write [(source, text before, new text)] unless the line changed meanwhile."""
        with self._un_lock:
            now = dict(xunity_cache.read(self._un_file(env.root)))
            good = [(s, new) for s, old, new in changes if now.get(s) == old]
            if good:
                self._un_apply(env.root, good, self._un_edited(env.root))
                self._un_undo.pop(os.path.normcase(env.root), None)
                done.update({s: (now[s], new) for s, new in good})
        return {s for s, _ in good}

    def _wd_unity(self, job, env, swaps, todo, cfgs, accept, chosen):
        done, bad, ok, stopped = {}, [], 0, False
        words = core.merge_words(core.load_glossary(), terms.words(env.root, env.lang))
        name = next((n for _l, n, c in terms.LANG_CHOICES if c == env.lang), None)
        tick, batch = self._wd_progress(job, len(todo)), []

        def flush():
            wrote = self._wd_write(env, [(l.source, l.translation, t) for l, t in batch], done)
            bad.extend(l for l, _t in batch if l.source not in wrote)
            batch.clear()
            return len(wrote)
        try:
            self._wd_write(env, [(l.source, l.translation, t) for l, t in swaps], done)
            for l in todo:
                if job.stop_flag.is_set():
                    stopped = True
                    break
                text = self._wd_ask(l, words, name, cfgs)
                if text is not None and accept(l, text):
                    batch.append((l, text))
                    job.log("%s > %s" % (l.source[:60], text[:60]), "full")
                else:
                    bad.append(l)
                if len(batch) >= WRITE_EVERY:
                    ok += flush()
                tick()
            return ok + flush(), bad, stopped
        finally:
            self._wd_undo = (os.path.normcase(env.root), done)

    @staticmethod
    def _wd_ask(line, words, language, cfgs):
        """One line through the live path, first provider that passes the checks; None if none."""
        for cfg in cfgs:
            cfg = dict(cfg, target_language=language) if language else cfg
            text, status, _why, _bad = core.translate_text_ex(cfg, words, line.source, mode="dynamic")
            if status == "ok":
                return text
        return None

    # ---------------------------------------------------------------- undo
    def _words_can_undo(self):
        """The last fix belongs to what is open now (a project opened again is a new object)."""
        if self._wd_undo is None or self._game is None:
            return False
        owner = self._wd_undo[0]
        if self._game.get("kind") == "unity":
            return owner == os.path.normcase(self._un_root(self._game["root"]))
        return owner is self._project

    def words_undo(self) -> int:
        """Put back the lines (and names) the last fix changed; the word stays on the list."""
        self._require_idle()
        env = self._words_env()
        undo, self._wd_undo = self._wd_undo, None
        if undo is None:
            return 0
        owner, snap = undo
        if env.unity:
            if owner != os.path.normcase(env.root):
                return 0
            return len(self._wd_write(env, [(s, new, old) for s, (old, new) in snap.items()], {}))
        if owner is not env.proj:
            return 0
        with self._lock:
            n = wordfix.restore(env.proj, snap)
        self._save_project()
        return n
