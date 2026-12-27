# -*- coding: utf-8 -*-
"""A game's word list: <game>/_rpgt/terms.json, one fixed translation per word and language.
No UI, no network. Stdlib only."""
import collections
import os
import re
import threading
import time

from rpgt import core
from rpgt.ui_logic import LANG_CHOICES

KINDS = ("person", "item", "weapon", "place", "skill", "other")
MAX_CANDIDATES = 60
_KATA_RUN = re.compile("[ァ-ヺ][ァ-ヺー]{2,}")
_KANJI_RUN = re.compile("[㐀-䶿一-鿿々]{2,6}")
_LONGEST_NAME = 20      # a database name longer than this is a sentence
_lock = threading.RLock()


class TermsUnreadable(Exception):
    pass


class TermsLocked(TermsUnreadable):
    """The file is there and may be fine; it just cannot be opened now."""


def path_for(root):
    return os.path.join(root, "_rpgt", "terms.json")


def lang_code(name):
    """'Traditional Chinese' -> 'zh-Hant'."""
    return next((c for _label, n, c in LANG_CHOICES if n == name), name)


# ------------------------------------------------------------------ storage
def load(root):
    """Every entry, all languages. [] without a file; TermsUnreadable for a broken one."""
    try:
        data = core.load_json(path_for(root))
        items = data["terms"]
        return [_entry(e["source"], e["target"], e.get("kind"), e["lang"], e.get("old"), e.get("fine"))
                for e in items]
    except FileNotFoundError:
        return []
    except OSError as e:
        raise TermsLocked("The word list could not be opened: %s (%s)" % (path_for(root), e)) from None
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise TermsUnreadable("The word list could not be read: %s (%s)" % (path_for(root), e)) from None


def _entry(source, target, kind, lang, old=None, fine=None):
    return {"source": source, "target": target, "kind": kind if kind in KINDS else "other",
            "lang": lang, "old": list(old or []), "fine": list(fine or [])}


def _load_to_change(root):
    """load(), but a broken file is set aside (never overwritten) and the list starts empty."""
    try:
        return load(root)
    except TermsLocked:
        raise
    except TermsUnreadable:
        p = path_for(root)
        os.replace(p, "%s.unreadable-%s" % (p, time.strftime("%Y%m%d-%H%M%S")))
        return []


def _save(root, entries):
    os.makedirs(os.path.dirname(path_for(root)), exist_ok=True)
    core.atomic_write_json(path_for(root), {"version": 1, "terms": entries}, indent=1)


def for_lang(root, lang):
    return [e for e in load(root) if e["lang"] == lang]


def words(root, lang):
    """{Japanese: translation} for prompts; {} when the file cannot be read."""
    try:
        return {e["source"]: e["target"] for e in for_lang(root, lang)}
    except TermsUnreadable:
        return {}


def clean(text, what):
    """`text` trimmed; ValueError when empty or more than one line."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("The %s is empty" % what)
    if "\n" in text.strip():
        raise ValueError("The %s must be one line" % what)
    return text.strip()


def put(root, lang, source, target, kind="other", was=()):
    """Add or change one word. The earlier target and `was` go to `old`. Returns the entry."""
    source, target = clean(source, "word"), clean(target, "translation")
    with _lock:
        entries = _load_to_change(root)
        prev = next((e for e in entries if e["source"] == source and e["lang"] == lang), None)
        old, fine = [], []
        if prev is not None:
            old = prev["old"] + [prev["target"]]
            fine = prev["fine"] if prev["target"] == target else []
        old += [w.strip() for w in was if isinstance(w, str) and w.strip()]
        old = [w for w in dict.fromkeys(old) if w not in (target, source)]
        new = _entry(source, target, kind, lang, old, fine)
        if prev is not None:
            entries[entries.index(prev)] = new
        else:
            entries.append(new)
        _save(root, entries)
        return dict(new)


def remove(root, lang, source):
    with _lock:
        entries = load(root)
        left = [e for e in entries if not (e["source"] == source and e["lang"] == lang)]
        if len(left) == len(entries):
            return False
        _save(root, left)
        return True


def set_fine(root, lang, source, keys, fine):
    """Mark lines (by key) as right without the word, or take the mark back."""
    with _lock:
        entries = load(root)
        for e in entries:
            if e["source"] == source and e["lang"] == lang:
                have = [k for k in e["fine"] if k not in keys]
                e["fine"] = have + list(keys) if fine else have
        _save(root, entries)


# ------------------------------------------------------------------ checks
def off_list(entries, source, translation, key=""):
    """The words in `source` whose fixed translation is missing in `translation`."""
    by = {e["source"]: e for e in entries}
    found = core.match_words(by, source)
    if not found:
        return []
    text = core.CODE_RE.sub("", translation).casefold()
    return [w for w in found if by[w]["target"].casefold() not in text
            and not (key and key in by[w]["fine"])]


def candidates(items, known):
    """Words worth fixing, counted by code: speakers, database names, frequent katakana / kanji
    runs. items: [{"source", "speaker", "kind"}]."""
    count, where, example = collections.Counter(), {}, {}

    def seen(word, src, origin):
        count[word] += 1
        where.setdefault(word, origin)
        example.setdefault(word, src)

    for it in items:
        src = core.CODE_RE.sub("", it["source"]).strip()
        speaker = core.CODE_RE.sub("", it.get("speaker") or "").strip()
        if speaker and core.CJK_RE.search(speaker):
            seen(speaker, src, "speaker")
        if it.get("kind") in ("name", "term") and "\n" not in src and len(src) <= _LONGEST_NAME \
                and core.CJK_RE.search(src):
            seen(src, src, it["kind"])
            continue
        for w in _KATA_RUN.findall(src):
            seen(w, src, "katakana")
        for w in _KANJI_RUN.findall(src):
            seen(w, src, "kanji")
    least = {"katakana": 3, "kanji": 5}
    out = [{"word": w, "count": n, "example": example[w], "from": where[w]}
           for w, n in count.most_common() if w not in known and n >= least.get(where[w], 1)]
    return out[:MAX_CANDIDATES]
