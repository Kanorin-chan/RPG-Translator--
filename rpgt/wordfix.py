# -*- coding: utf-8 -*-
"""Make translated lines follow a game's word list: what to change, swaps that need no model,
and undo. No UI, no network. Stdlib only."""
import re
from dataclasses import dataclass, field

from rpgt import core, terms

_HOLD = 0xE000        # characters from here stand for a finished word while others are replaced
_LATIN = "A-Za-z0-9\u00c0-\u024f"
_FIELDS = ("translation", "status", "flagged", "note", "rejected", "by")


@dataclass
class Plan:
    total: list = field(default_factory=list)    # translated lines with one of the words
    follow: list = field(default_factory=list)   # already right
    edited: list = field(default_factory=list)   # wrong, but by hand: left alone
    swaps: list = field(default_factory=list)    # [(line, new text)]
    retry: list = field(default_factory=list)    # need the model
    names: list = field(default_factory=list)    # lines whose name box shows another name


def _sub(text, word, new):
    """Replace `word` outside codes; Latin words only as whole words (Rin is not in Ring)."""
    pat = re.compile("%s%s%s" % ("(?<![%s])" % _LATIN if re.match("[%s]" % _LATIN, word) else "",
                                 re.escape(word),
                                 "(?![%s])" % _LATIN if re.search("[%s]$" % _LATIN, word) else ""))
    out, at = [], 0
    for m in core.CODE_RE.finditer(text):
        out += [pat.sub(lambda _m: new, text[at:m.start()]), m.group()]
        at = m.end()
    return "".join(out) + pat.sub(lambda _m: new, text[at:])


def _swapped(text, wrong, others=()):
    """`text` with every old wording of the `wrong` entries replaced. The words of `others` in it
    are left alone. A one-character CJK wording is never swapped: 光 is also in 陽光."""
    if re.search("[\ue000-\uf8ff]", text):
        return text
    held = {}
    hold = lambda e: held.setdefault(e["target"], chr(_HOLD + len(held)))
    for e in sorted([*wrong, *others], key=lambda e: len(e["target"]), reverse=True):
        text = _sub(text, e["target"], hold(e))
    for old, e in sorted(((o, e) for e in wrong for o in e["old"]), key=lambda x: len(x[0]), reverse=True):
        if len(old) > 1 or re.match("[%s]" % _LATIN, old):
            text = _sub(text, old, hold(e))
    for target, ch in held.items():
        text = text.replace(ch, target)
    return text


def plan(lines, entries, only=None, include_edited=False, skip=()):
    """Sort `lines` by what the words (`only`, else all) ask of them. skip: line ids to leave."""
    chosen = {e["source"]: e for e in entries if only is None or e["source"] in only}
    everything, skip, p = [e["source"] for e in entries], set(skip), Plan()
    for l in lines:
        if l.status not in ("ok", "edited") or not l.translation:
            continue
        found = core.match_words(everything, l.source)
        if not any(w in chosen for w in found):
            continue
        p.total.append(l)
        wrong = wrong_words(l, l.translation, entries, chosen)
        if not wrong:
            p.follow.append(l)
        elif l.status == "edited" and not include_edited:
            p.edited.append(l)
        elif l.id not in skip:
            new = _swapped(l.translation, [chosen[w] for w in wrong],
                           [e for e in entries if e["source"] in found and e["source"] not in wrong])
            if new != l.translation and follows(l, new, entries, chosen):
                p.swaps.append((l, new))
            else:
                p.retry.append(l)
    return p


def wrong_words(line, text, entries, chosen):
    """The chosen words that `text` would leave unfollowed in this line."""
    return [w for w in terms.off_list(entries, line.source, text, line.id) if w in chosen]


def follows(line, text, entries, chosen):
    """`text` has every chosen word, and breaks no other word the line had right."""
    now = terms.off_list(entries, line.source, text, line.id)
    before = terms.off_list(entries, line.source, line.translation, line.id)
    return all(w not in chosen and w in before for w in now)


def apply_swaps(p):
    for l, new in p.swaps:
        l.translation = new
    return [l for l, _ in p.swaps]


# ------------------------------------------------------------------ names
def _name_lines(project, source):
    return [l for l in project.lines if l.speaker == source
            and (l.locator.get("tag") or l.locator.get("namebox"))]


def wrong_names(project, chosen):
    """Lines whose name box shows something else than the chosen word for that speaker."""
    return [l for w, e in chosen.items() for l in _name_lines(project, w)
            if l.locator.get("speaker_tr") and l.locator["speaker_tr"] != e["target"]]


def set_name(project, source, target):
    """`source` is a speaker: use `target` in the name map and every name box. False if not one."""
    lines = _name_lines(project, source)
    names = project.meta.setdefault("names", {})
    if not lines and source not in names:
        return False
    names[source] = target
    for l in lines:
        l.locator["speaker_tr"] = target
    return True


# ------------------------------------------------------------------ undo
@dataclass
class Snapshot:
    lines: dict            # id -> the fields before
    names: dict
    speakers: dict         # id -> speaker_tr before (None: had none)
    after: dict = field(default_factory=dict)
    names_after: dict = field(default_factory=dict)
    _live: tuple = ()


def snapshot(project, lines):
    return Snapshot({l.id: {f: getattr(l, f) for f in _FIELDS} for l in lines},
                    dict(project.meta.get("names") or {}),
                    {l.id: l.locator.get("speaker_tr") for l in project.lines if l.speaker},
                    _live=(project, list(lines)))


def seal(snap):
    """The fix is over: remember what it wrote, so undo can tell later edits apart."""
    project, lines = snap._live
    snap.after = {l.id: l.translation for l in lines}
    snap.names_after = dict(project.meta.get("names") or {})


def restore(project, snap):
    """Undo. A line changed since the fix keeps that change. Returns how many lines went back
    (text or name box)."""
    done = set()
    by_id = project.by_id()
    for id, before in snap.lines.items():
        l = by_id.get(id)
        if l is None or l.translation != snap.after.get(id):
            continue
        changed = any(getattr(l, f) != v for f, v in before.items())
        for f, v in before.items():
            setattr(l, f, v)
        if changed:
            done.add(id)
    names = project.meta.setdefault("names", {})
    back = [k for k, v in snap.names_after.items()
            if snap.names.get(k) != v and names.get(k) == v]
    for k in back:
        if k in snap.names:
            names[k] = snap.names[k]
        else:
            del names[k]
    for l in project.lines:
        if l.speaker in back and l.id in snap.speakers:
            if l.locator.get("speaker_tr") != snap.speakers[l.id]:
                done.add(l.id)
            if snap.speakers[l.id] is None:
                l.locator.pop("speaker_tr", None)
            else:
                l.locator["speaker_tr"] = snap.speakers[l.id]
    return len(done)
