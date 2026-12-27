#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Project translator: runs core's translation primitives over a project.Project.

Unit of work is a SCENE, so context lives inside a scene and scenes can run on a
thread pool without sharing prompts. Standard library only (PYTHONUTF8=1).
"""

import collections
import concurrent.futures
import threading
import time

from rpgt import core
from rpgt import project as project_mod
from rpgt import providers


# --------------------------------------------------------------------------- #
# fallback chain
# --------------------------------------------------------------------------- #
def _fallback_ex(fn, cfgs):
    """Run fn(cfg) over cfgs in order; RuntimeError moves on. Returns (result, cfg)."""
    last = None
    for cfg in cfgs:
        try:
            return fn(cfg), cfg
        except RuntimeError as e:
            last = e
    raise last


def _call_with_fallback(fn, cfgs):
    """fn(cfg) with cfgs[0], then each fallback on RuntimeError; raises the last error."""
    return _fallback_ex(fn, cfgs)[0]


# --------------------------------------------------------------------------- #
# per-line work (no shared state touched here)
# --------------------------------------------------------------------------- #
def _finish(cfg, glossary, mode, src, tr, ctx):
    """Validate one translation. Returns (status, text, note, by, rejected answer)."""
    by = core.brain_of(cfg)
    if not tr.strip():
        return "kept", src, "empty_output", by, ""
    fixed, ok, reason, rejected = core.recover(cfg, glossary, src, tr, mode, ctx)
    if fixed != tr:  # the retry's answer (or its rejection), and a retry goes alone
        by = core.brain_of(core.solo_cfg(cfg))
    return "ok" if ok else "kept", fixed, reason, by, rejected


def _solo(cfgs, glossary, mode, src, ctx, temp):
    try:
        tr, used = _fallback_ex(
            lambda c: core.translate_solo(c, glossary, src, temp, mode, ctx), cfgs)
    except Exception as e:
        core.log_failure(src, "<solo error: %r>" % e, "solo_exception")
        return "failed", src, "llm_error: %r" % (e,), "", ""
    return _finish(core.solo_cfg(used), glossary, mode, src, tr, ctx)


def _translate_batch(cfgs, glossary, mode, lines, ctx, temp, mtpe):
    """One batch -> [(status, text, note, by, rejected)] aligned with lines. Never raises."""
    sources = [l.source for l in lines]
    trs, used = None, None
    try:
        msg = core.build_batch_user_msg(sources, glossary, mode, ctx)
        raw, used = _fallback_ex(
            lambda c: core.call_llm(c, msg, temp, mtpe * len(sources), mode), cfgs)
        trs = core.parse_markers(raw, len(sources))
    except Exception:
        trs = None  # marker miss or LLM error -> per-line solo; never zip mismatched lists
    out = []
    for i, src in enumerate(sources):
        if trs is not None and trs[i].strip():
            out.append(_finish(used, glossary, mode, src, trs[i], ctx))
        else:
            out.append(_solo(cfgs, glossary, mode, src, ctx, temp))
    return out


def _apply(line, res):
    status, text, note, by, rejected = res
    if status == "ok":
        line.translation, line.status, line.flagged, line.note = text, "ok", False, ""
        line.by, line.rejected = by, ""
    elif status == "kept":
        line.translation, line.status, line.flagged, line.note = text, "kept", True, note
        line.by, line.rejected = by, rejected
    else:  # failed: leave status alone so a resume retries it
        line.note = note


def _tally(by_counts, res):
    if res[0] in ("ok", "kept") and res[3]:
        key = "%s %s" % (res[3], res[0])
        by_counts[key] = by_counts.get(key, 0) + 1


def why(line):
    """Plain words for a line that is not translated: what was wrong with the rejected answer."""
    note, bad = line.note or "", line.rejected or ""
    if line.status == "skipped":
        return note or "nothing to translate"
    if line.status == "new" and "token limit" in note:
        return "ran out of tokens before answering"
    if line.status == "new":
        return "model did not answer, next run retries" if note else ""
    if line.status != "kept":
        return ""
    if note.startswith("language_drift"):
        chars = core.foreign_chars(line.source, bad)
        kind = "wrong characters" if chars and not core.KANA_RE.search(bad) else "Japanese left"
        return kind + (": " + "".join(dict.fromkeys(chars))[:12] if chars else "")
    if note.startswith("structure_mismatch"):
        if not bad:
            return "codes changed"
        (h1, b1, c1), (h2, b2, c2) = core.structure_sig(line.source), core.structure_sig(bad)
        a = collections.Counter(c1) + collections.Counter({"♡": h1, "♥": b1})
        b = collections.Counter(c2) + collections.Counter({"♡": h2, "♥": b2})
        parts = ["%s %s" % (w, " ".join(sorted(d.elements())))
                 for w, d in (("lost", a - b), ("added", b - a)) if d]
        return "codes changed: " + ", ".join(parts)
    if note.startswith("refusal"):
        return "looks like a refusal"
    return {"empty_output": "empty answer",
            "retry_exception": "no answer on the retry"}.get(note, note or "reason not recorded")


def _ctx_arg(pairs):
    return pairs or None


def flag_refusals(project):
    """Accepted lines that are really refusals -> kept + flagged. Returns their ids."""
    hit = []
    for l in project.lines:
        if l.status == "ok" and providers.is_refusal(l.translation, l.source):
            l.rejected = l.translation
            l.translation, l.status, l.flagged, l.note = l.source, "kept", True, "refusal"
            hit.append(l.id)
    return hit


# --------------------------------------------------------------------------- #
# speaker names: translated once per distinct name, stored in project.meta["names"]
# --------------------------------------------------------------------------- #
_NAME_INSTR = ("This is a character name from a Japanese game. Output ONLY its %s "
               "rendering (translate or transliterate), keeping any backslash codes "
               "exactly as they are:\n\n")


def _name_ok(raw, tr):
    return bool(tr) and "\n" not in tr and ">" not in tr and len(tr) <= 60


def _translate_name(cfgs, glossary, mode, raw, temp):
    """Translation of one speaker name, or None when the LLM failed/was rejected."""
    if glossary.get(raw):
        return glossary[raw]
    if not core.CJK_RE.search(core.CODE_RE.sub("", raw)):
        return raw  # only codes / no Japanese text: nothing to translate
    msg = (core.glossary_block(core.relevant_words(glossary, [raw]))
           + _NAME_INSTR % cfgs[0].get("target_language", "Traditional Chinese") + raw)
    for t in (temp, float(cfgs[0].get("retry_temperature", 0.2))):
        try:
            out, used = _fallback_ex(
                lambda c: core.call_llm(c, msg, t, 200, mode), cfgs)
        except Exception as e:
            core.log_failure(raw, "<name error: %r>" % (e,), "name_exception")
            return None
        out = out.strip("\n").strip()
        if _name_ok(raw, out) and core.rejection_reason(used, raw, out) is None:
            return out
        core.log_failure(raw, out, "name_rejected")
    return None


def same_language(project, name):
    """The project's translations are in `name`'s language (no record: taken to be)."""
    return (project.meta.get("target_language") or name) == name


def _prompt_words(project, glossary, words, language):
    """What prompts may use: shared glossary, then translated names, then the game's own words."""
    names = (project.meta.get("names") or {}) if same_language(project, language) else {}
    usable = {k: v for k, v in names.items()
              if len(k) > 1 and v and v != k and not core.CODE_RE.search(k + v)}
    return core.merge_words({**glossary, **usable}, words)


NAMES_SAVE_EVERY = 20  # a big game has hundreds of names; a crash must not lose them


def _ensure_names(project, lines, cfgs, glossary, mode, temp, stopping=lambda: False,
                  on_name=None, save=lambda: None, words=None):
    """Fill project.meta["names"] for the speakers of `lines`, then copy the map onto
    every named line's locator["speaker_tr"] (read by the reader's apply())."""
    names = project.meta.setdefault("names", {})
    speakers = {l.speaker for l in lines}
    names.update({k: v for k, v in (words or {}).items() if k in names or k in speakers})
    glossary = core.merge_words(glossary, words)
    # only names the reader can write back: a tag in the message, or a name box of its own
    named = lambda l: l.speaker and (l.locator.get("tag") or l.locator.get("namebox"))
    lines = [l for l in lines if named(l)]
    todo = sorted({l.speaker for l in lines if l.speaker not in names})
    if todo and on_name is not None:
        on_name(0, len(todo), "", "")
    for n, raw in enumerate(todo, 1):
        if stopping():
            break
        tr = _translate_name(cfgs, glossary, mode, raw, temp)
        if tr is not None:
            names[raw] = tr
        if on_name is not None:
            on_name(n, len(todo), raw, tr or "")
        if n % NAMES_SAVE_EVERY == 0:
            save()
    for l in project.lines:  # every named line, so already-ok lines pick up edited names too
        if named(l) and l.speaker in names:
            l.locator["speaker_tr"] = names[l.speaker]


# --------------------------------------------------------------------------- #
# run_project
# --------------------------------------------------------------------------- #
def run_project(project, cfgs, glossary, *, project_path=None, concurrency=1,
                batch_size=None, context_k=None, only_ids=None, force=False,
                on_progress=None, on_line=None, stop_flag=None, on_name=None, words=None):
    """words: the game's own word list {Japanese: translation}. on_name(done, total, name, translation) reports the speaker-name step, which runs
    before the first batch."""
    if not cfgs:
        raise ValueError("cfgs must hold at least one cfg")
    cfg0 = cfgs[0]
    mode = core.get_mode(cfg0)
    bsize = max(1, int(batch_size or cfg0.get("batch_size", 40)))
    if cfg0.get("provider"):
        bsize = providers.batch_limit(cfg0["provider"], bsize)
    if context_k is None:
        context_k = int(cfg0.get("context_window", 4))
    if not cfg0.get("context_enabled", True):
        context_k = 0
    mtpe = int(cfg0.get("max_tokens_per_entry", 60))
    temp = float(cfg0.get("temperature", 0.3))
    save_every = max(1, int(cfg0.get("save_every_batches", 5)))
    concurrency = max(1, int(concurrency or 1))
    only = set(only_ids) if only_ids is not None else None
    language = cfg0.get("target_language") or ""
    before = project.meta.get("target_language"), project.meta.get("names") or {}
    switched = not same_language(project, language)
    if switched:       # each language keeps its own names
        kept = project.meta.setdefault("names_by_language", {})
        kept[before[0]] = before[1]
        project.meta["names"] = kept.pop(language, {})
    if language:
        project.meta["target_language"] = language
    t0 = time.time()

    counts = {"ok": 0, "kept": 0, "skipped": 0, "failed": 0, "protected": 0}
    by_counts = {}  # "agy · gemini-x ok" -> n
    kept_ids = []
    state = {"batches_done": 0, "scenes_done": 0, "stopped": False}
    lock = threading.Lock()

    # Plan up front (single thread) so progress has a known total.
    plan = []  # (scene_id, scene_lines, [batch, ...])
    total_batches = 0
    scenes_total = 0
    for sid, slines in project.scenes():
        scenes_total += 1
        todo = []
        for l in slines:
            if only is not None and l.id not in only:
                continue
            if l.status == "edited" and not force:
                counts["protected"] += 1
                continue
            if l.status == "ok" and not force:
                counts["protected"] += 1
                continue
            if not core.should_translate(l.source, mode, origin="extracted", kind=l.kind):
                l.status = "skipped"
                counts["skipped"] += 1
                continue
            todo.append(l)
        batches = [todo[i:i + bsize] for i in range(0, len(todo), bsize)]
        total_batches += len(batches)
        plan.append((sid, slines, batches))

    def stopping():
        return stop_flag is not None and stop_flag.is_set()

    def save():
        if project_path:
            project.save(project_path)

    def do_scene(item):
        sid, slines, batches = item
        # Scene-local view: context never crosses a scene or reads another worker's lines.
        local = project_mod.Project(project.root, project.engine, slines)
        for batch in batches:
            if stopping():
                with lock:
                    state["stopped"] = True
                return
            ctx = _ctx_arg(local.context_before(batch[0], context_k)) if context_k > 0 else None
            try:
                results = _translate_batch(cfgs, glossary, mode, batch, ctx, temp, mtpe)
            except Exception as e:  # last-resort guard: a scene must never kill the run
                core.log_failure("<scene %s>" % sid, "<batch error: %r>" % e, "batch_exception")
                results = [("failed", l.source, "batch_error: %r" % (e,), "", "") for l in batch]
            with lock:
                for l, r in zip(batch, results):
                    _apply(l, r)
                    counts[r[0]] += 1
                    _tally(by_counts, r)
                    if r[0] == "kept":
                        kept_ids.append(l.id)
                state["batches_done"] += 1
                if state["batches_done"] % save_every == 0:
                    save()
                if on_progress is not None:
                    on_progress(state["batches_done"], total_batches,
                                dict(counts, scenes_done=state["scenes_done"]))
            if on_line is not None:
                for l in batch:
                    on_line(l)
        with lock:
            state["scenes_done"] += 1

    def guarded(item):
        try:
            do_scene(item)
        except Exception as e:
            core.log_failure("<scene %s>" % item[0], "<crash: %r>" % e, "scene_crash")

    # Names first, single-threaded: one call per distinct name, shared by every scene.
    # Lines already done count too: their message can be ok while the name never was.
    _ensure_names(project, [l for l in project.lines if only is None or l.id in only],
                  cfgs, glossary, mode, temp, stopping, on_name, save, words)
    glossary = _prompt_words(project, glossary, words, language)   # do_scene reads this one

    if concurrency == 1:
        for item in plan:
            guarded(item)
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as ex:
            list(ex.map(guarded, plan))

    if switched and not counts["ok"] + counts["kept"]:      # no answer at all: the project stays in its language
        kept[language] = project.meta["names"]
        project.meta["target_language"], project.meta["names"] = before[0], kept.pop(before[0])
        for l in project.lines:
            if l.speaker in before[1] and "speaker_tr" in l.locator:
                l.locator["speaker_tr"] = before[1][l.speaker]
    save()
    return {
        "ok": counts["ok"], "kept": counts["kept"], "skipped": counts["skipped"],
        "failed": counts["failed"], "protected": counts["protected"],
        "scenes_done": state["scenes_done"], "scenes_total": scenes_total,
        "batches_done": state["batches_done"], "batches_total": total_batches,
        "stopped": state["stopped"], "elapsed": time.time() - t0, "by": by_counts,
        "kept_ids": kept_ids,
    }


# --------------------------------------------------------------------------- #
# retranslate_lines
# --------------------------------------------------------------------------- #
def retranslate_lines(project, line_ids, cfgs, glossary, *, context_k=None,
                      project_path=None, on_line=None, stop_flag=None, words=None, accept=None):
    """Translate each selected line ALONE, with the lines before it in play order as
    reference. Runs in play order, so a selected line's context already holds the
    fresh translation of a selected neighbour -- but no prompt ever holds two targets.
    With accept(line, text) -> bool, a line changes only when its answer passes the checks and
    is accepted; the others stay exactly as they were ("not_fixed" holds their ids)."""
    if not cfgs:
        raise ValueError("cfgs must hold at least one cfg")
    cfg0 = cfgs[0]
    mode = core.get_mode(cfg0)
    if context_k is None:
        context_k = int(cfg0.get("context_window", 4))
    if not cfg0.get("context_enabled", True):
        context_k = 0
    temp = float(cfg0.get("temperature", 0.3))
    t0 = time.time()
    counts = {"ok": 0, "kept": 0, "skipped": 0, "failed": 0, "missing": 0}
    by_counts = {}
    kept_ids, not_fixed = [], []
    stopped = False
    language = cfg0.get("target_language") or ""

    by_id = project.by_id()
    picked = []
    for i in line_ids:
        if i in by_id:
            picked.append(by_id[i])
        else:
            counts["missing"] += 1
    picked.sort(key=lambda l: l.order)

    if same_language(project, language):
        _ensure_names(project, picked, cfgs, glossary, mode, temp, words=words)
    glossary = _prompt_words(project, glossary, words, language)
    for l in picked:
        if stop_flag is not None and stop_flag.is_set():
            stopped = True
            break
        if not core.should_translate(l.source, mode, origin="extracted", kind=l.kind):
            if accept is not None:
                not_fixed.append(l.id)
            else:
                l.status, l.flagged, l.note = "skipped", False, ""
                counts["skipped"] += 1
        else:
            ctx = _ctx_arg(project.context_before(l, context_k)) if context_k > 0 else None
            res = _solo(cfgs, glossary, mode, l.source, ctx, temp)
            if accept is not None and not (res[0] == "ok" and accept(l, res[1])):
                not_fixed.append(l.id)
            else:
                _apply(l, res)
                counts[res[0]] += 1
                _tally(by_counts, res)
                if res[0] == "kept":
                    kept_ids.append(l.id)
        if on_line is not None:
            on_line(l)

    if project_path:
        project.save(project_path)
    counts.update(stopped=stopped, elapsed=time.time() - t0, by=by_counts, kept_ids=kept_ids,
                  not_fixed=not_fixed)
    return counts
