# -*- coding: utf-8 -*-
"""UI-independent logic shared by the Tk UI (rpgt/gui) and the web UI (rpgt/web).
No tkinter, no network. Stdlib only."""
import collections

from rpgt import core, runner

LANG_CHOICES = [
    ("Traditional Chinese", "Traditional Chinese", "zh-Hant"),
    ("Simplified Chinese", "Simplified Chinese", "zh-Hans"),
    ("English", "English", "en"),
]
LANG_BY_LABEL = {c[0]: c for c in LANG_CHOICES}


def replace_text(text, find, repl):
    """(new text, count): every exact `find` outside RPG Maker codes becomes `repl`."""
    out, n, pos = [], 0, 0
    for m in core.CODE_RE.finditer(text):
        seg = text[pos:m.start()]
        out += [seg.replace(find, repl), m.group(0)]
        n += seg.count(find)
        pos = m.end()
    seg = text[pos:]
    out.append(seg.replace(find, repl))
    return "".join(out), n + seg.count(find)


def plan_replace(lines, project, find, repl):
    """What Replace all would change in `lines` (the ones the filter shows, in any order):
    (hits [(line, new text)], places, name_hits {Japanese name: new translation}).
    Only ok/edited lines with a translation (kept/new ones still hold the Japanese);
    speaker names are updated whatever the filter shows."""
    hits, places = [], 0
    for l in lines:
        if l.status in ("ok", "edited") and l.translation:
            new, n = replace_text(l.translation, find, repl)
            if n:
                hits.append((l, new))
                places += n
    names = (project.meta.get("names") or {}) if project is not None else {}
    name_hits = {k: replace_text(v, find, repl)[0] for k, v in names.items() if find in v}
    return hits, places, name_hits


def apply_replace(project, hits, name_hits):
    """Do a plan_replace result. Returns the snapshot undo_replace needs."""
    names = project.meta.setdefault("names", {}) if name_hits else {}
    speakers = [l for l in project.lines
                if l.locator.get("speaker_tr") and l.speaker in name_hits]
    undo = ([(l, l.translation, l.status, l.by) for l, _ in hits],
            [(l, l.locator["speaker_tr"]) for l in speakers],
            dict(project.meta.get("names") or {}))
    for l, new in hits:
        l.translation, l.status, l.by = new, "edited", "hand"
    names.update(name_hits)
    for l in speakers:
        l.locator["speaker_tr"] = names[l.speaker]
    return undo


def undo_replace(project, undo):
    """Put back what apply_replace changed; returns the touched lines."""
    lines, speakers, names = undo
    for l, tr, st, by in lines:
        l.translation, l.status, l.by = tr, st, by
    for l, st in speakers:
        l.locator["speaker_tr"] = st
    if project is not None and names:
        project.meta["names"] = names
    return [l for l, *_ in lines]


def kept_text(lines, top=20):
    """Log lines that say which lines were kept in Japanese and why."""
    if not lines:
        return []
    why = [runner.why(l) for l in lines]
    out = ["%d line(s) kept in Japanese: the answer failed a check twice." % len(lines)]
    out += ["  %d x %s" % (n, w) for w, n in
            collections.Counter(w.split(":")[0] for w in why).most_common()]
    cut = lambda s: s.replace("\n", " ")[:40]
    out += ["  #%d  %s  |  %s  ->  %s" % (l.order + 1, w, cut(l.source), cut(l.rejected) or "-")
            for l, w in list(zip(lines, why))[:top]]
    if len(lines) > top:
        out.append("  … %d more: Review page, Status = kept" % (len(lines) - top))
    return out


def coverage_text(report, top=12):
    """Log lines for Reader.coverage(): Japanese that Extract did not pick up."""
    if report is None:
        return ["Coverage check: not available for this engine."]
    maybe = [r for r in report if r[3]]
    hidden = sum(r[1] for r in report if not r[3])
    out = []
    if maybe:
        out.append("Coverage check: %d Japanese text(s) NOT extracted, will stay Japanese:"
                   % sum(r[1] for r in maybe))
        out += ["  %d x %s, e.g. %s" % (n, w, ex.replace("\n", " ")[:40]) for w, n, ex, _ in maybe[:top]]
        if len(maybe) > top:
            out.append("  … and %d more place(s)" % (len(maybe) - top))
    else:
        out.append("Coverage check: nothing missed.")
    if hidden:
        out.append("  (%d more in comments, editor labels and identifiers: not shown to players)" % hidden)
    return out


def shown_status(l):
    # a kept line is always flagged too; "kept" is the part that says what happened
    return "flagged" if l.flagged and l.status != "kept" else l.status


def search_key(text):
    """A search box's text as text_found() compares it."""
    return (text or "").strip().lower()


def text_found(key, source, translation):
    """The Review search: search_key(text) in source + translation, any case."""
    return key in (source + "\n" + translation).lower()


def filter_lines(lines, status="all", scene="", text=""):
    """Indices into `lines` matching the review filter: status "all" | "flagged" | <status>;
    scene / text are case-insensitive substrings (text looks in source + translation)."""
    sc = search_key(scene)
    tx = search_key(text)
    vis = []
    for i, l in enumerate(lines):
        if status != "all":
            if status == "flagged":
                if not l.flagged:
                    continue
            elif l.status != status:
                continue
        if sc and sc not in l.scene.lower():
            continue
        if tx and not text_found(tx, l.source, l.translation):
            continue
        vis.append(i)
    return vis


def summary_counts(project):
    c = collections.Counter(l.status for l in project.lines)
    n = len(project.lines)
    return dict(lines=n, ok=c["ok"], edited=c["edited"], kept=c["kept"],
                skipped=c["skipped"], new=c["new"],
                flagged=sum(1 for l in project.lines if l.flagged),
                translatable=n - c["skipped"], done=c["ok"] + c["edited"])


def fmt_eta(seconds):
    seconds = int(seconds)
    if seconds < 60:
        return "%ds" % seconds
    m, s = divmod(seconds, 60)
    if m < 60:
        return "%dm%02ds" % (m, s)
    h, m = divmod(m, 60)
    return "%dh%02dm" % (h, m)


def done_text(kind, res):
    """The one-line result of a finished job: kind is translate, retranslate, patch or rollback;
    res is run_project's / retranslate_lines' summary, the patch manifest, or the file count."""
    if kind == "translate":
        return ("%s · ok %d · kept %d · failed %d · skipped %d · protected %d · %s"
                % ("STOPPED" if res.get("stopped") else "done", res["ok"], res["kept"],
                   res["failed"], res["skipped"], res["protected"],
                   fmt_eta(res.get("elapsed", 0))))
    if kind == "retranslate":
        return ("re-translate %s · ok %d · kept %d · failed %d · skipped %d"
                % ("STOPPED" if res.get("stopped") else "done", res["ok"], res["kept"],
                   res["failed"], res["skipped"]))
    if kind == "mtool":
        if res.get("stopped"):
            return ("STOPPED after %d/%d batches · %d failures — progress saved"
                    % (res["batches_done"], res["total_batches"], res["failures"]))
        return ("done · %d batches · %d failures · %.1fs"
                % (res["total_batches"], res["failures"], res["elapsed"]))
    if kind == "patch":
        return "patch: %s, %d file(s)" % (res.get("status", "?"), len(res.get("files", [])))
    return "rolled back %d file(s)" % res
