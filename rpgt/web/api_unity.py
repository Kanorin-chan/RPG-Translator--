# -*- coding: utf-8 -*-
"""Api mixin: Unity games. Install / reinstall / reconfigure / uninstall run as jobs; "Lines seen"
is XUnity's own cache file in the game (it never asks our server for a line it already has), so
an edit rewrites that file AND the live server's cache. Edits hold their own lock, never the
Api-wide one: a 10k-line file and a slow server must not freeze get_state."""
import json
import os
import re
import threading
import urllib.request

from rpgt import core, project, runner, terms, ui_logic, unity
from rpgt.unity import configure_game, install_game, xunity_cache
from rpgt.web.api_base import ApiBase, ApiError

DEFAULT_LANG = "zh-Hant"
MAX_LIMIT = 500
NET_TIMEOUT = 2.0
SEEN_FILE = "lines_seen.json"   # <game>/_rpgt/: {"edited": [source, ...]}
_FALLBACK_RE = re.compile(r"^\s*FallbackFontTextMeshPro\s*=\s*(\S.*)$", re.M)


class UnityApi(ApiBase):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._un_undo = {}   # normcase(root) -> (changes [(source, old translation)], old edited)
        self._un_lock = threading.Lock()   # Lines seen edits, one at a time

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _un_root(root):
        d = install_game.detect_game(root)
        return os.path.normpath(d["root"]) if d["ok"] and d["root"] else UnityApi._folder(root)

    @staticmethod
    def _un_lang(root):
        m = install_game.load_manifest(root) or {}
        return m.get("lang") or ""

    def _un_file(self, root):
        return xunity_cache.path_for(root, self._un_lang(root) or DEFAULT_LANG)

    @staticmethod
    def _un_seen_path(root):
        return os.path.join(root, "_rpgt", SEEN_FILE)

    def _un_edited(self, root):
        try:
            with open(self._un_seen_path(root), encoding="utf-8") as f:
                return [s for s in json.load(f).get("edited", []) if isinstance(s, str)]
        except (OSError, ValueError, AttributeError):
            return []

    def _un_set_edited(self, root, edited):
        try:
            os.makedirs(os.path.dirname(self._un_seen_path(root)), exist_ok=True)
            core.atomic_write_json(self._un_seen_path(root), {"edited": list(edited)}, indent=2)
        except OSError as e:
            raise ApiError("Could not save lines_seen.json: %s" % e) from None

    def _un_server(self):
        live = self._live
        if live is not None:
            return live.host, int(live.port)
        cfg = core.load_config()
        return cfg.get("xunity_host", "127.0.0.1"), int(cfg.get("xunity_port", 4404))

    @staticmethod
    def _un_terms(root, lang):
        try:
            return terms.for_lang(root, lang)
        except terms.TermsUnreadable:
            return []

    def _un_failures(self):
        """The server's recent failed lines, or None when it is not reachable."""
        host, port = self._un_server()
        try:
            with urllib.request.urlopen("http://%s:%d/failures" % (host, port),
                                        timeout=NET_TIMEOUT) as r:
                data = json.loads(r.read().decode("utf-8"))
            return [d for d in data if isinstance(d, dict) and d.get("source")]
        except (OSError, ValueError):
            return None

    def _un_post(self, lang, changes, root):
        """Put [(source, translation)] into the live server's cache: one POST per body under
        its size cap. True when the server took them all."""
        host, port = self._un_server()
        for body in _cache_bodies(lang, changes, unity.CACHE_POST_MAX, root):
            req = urllib.request.Request(
                "http://%s:%d/cache" % (host, port), data=body, method="POST",
                headers={"Content-Type": "application/json; charset=utf-8"})
            try:
                with urllib.request.urlopen(req, timeout=NET_TIMEOUT):
                    pass
            except OSError:
                return False     # off or refused: the rest would fail the same way
        return True

    @staticmethod
    def _un_why(f):
        return runner.why(project.Line(id="", file="", scene="", order=0, kind="dialogue",
                                       source=f["source"], status="kept",
                                       note=f.get("reason") or "", rejected=f.get("rejected") or ""))

    # ---------------------------------------------------------------- info
    def unity_info(self, root: str) -> dict:
        det = install_game.detect_game(root)
        game = os.path.normpath(det["root"]) if det["ok"] and det["root"] else os.path.normpath(root)
        installed = bool(det["ok"] and install_game.is_applied(game))
        lang = self._un_lang(game) if installed else ""
        f = self._un_file(game)
        cfg = configure_game.find_config(game) if installed else None
        fallback = False
        if cfg:
            try:
                with open(cfg, encoding="utf-8-sig") as fh:
                    m = _FALLBACK_RE.search(fh.read())
                fallback = bool(m and m.group(1).strip())
            except OSError:
                pass
        here = os.path.isfile(f)
        return {"detected": det, "installed": installed, "lang": lang,
                "font_fallback": fallback, "lines_file": f if here else None,
                "seen": len(xunity_cache.read(f)) if here else 0}   # this game's lines

    # ---------------------------------------------------------------- install jobs
    def _un_job(self, kind, root, fn):
        self._require_idle()
        game = self._un_root(root)
        return self._jobs.start(kind, lambda job: fn(job, game), label="%s %s" % (kind, game))

    @staticmethod
    def _un_check(code, what):
        if code:
            raise RuntimeError("%s failed (exit code %s)" % (what, code))

    def unity_install(self, root: str, lang: str = DEFAULT_LANG) -> str:
        def work(job, game):
            self._un_check(install_game.install(game, lang, on_log=job.log), "Install")
            return {"root": game, "lang": lang}
        return self._un_job("unity_install", root, work)

    def unity_reinstall(self, root: str, lang: str = DEFAULT_LANG) -> str:
        def work(job, game):
            if install_game.load_manifest(game) is not None:
                self._un_check(install_game.uninstall(game, on_log=job.log), "Uninstall")
            self._un_check(install_game.install(game, lang, on_log=job.log), "Install")
            return {"root": game, "lang": lang}
        return self._un_job("unity_reinstall", root, work)

    def unity_reconfigure(self, root: str, lang: str = DEFAULT_LANG) -> str:
        def work(job, game):
            try:
                res = install_game.reconfigure(game, lang)
            except ValueError as e:
                raise RuntimeError(str(e)) from None
            for c in res.get("changes") or []:
                job.log(str(c))
            return {"root": game, "lang": lang, "url": res.get("url")}
        return self._un_job("unity_reconfigure", root, work)

    def unity_uninstall(self, root: str) -> str:
        def work(job, game):
            self._un_check(install_game.uninstall(game, on_log=job.log), "Uninstall")
            return {"root": game}
        return self._un_job("unity_uninstall", root, work)

    # ---------------------------------------------------------------- Lines seen
    def lines_seen(self, root: str, filter: str = "all", text: str = "",
                   offset: int = 0, limit: int = 200) -> dict:
        """One page of the filter's rows, plus counts {all, kept, edited, offlist} of every row."""
        game = self._un_root(root)
        pairs = xunity_cache.read(self._un_file(game))
        edited = set(self._un_edited(game))
        fails = self._un_failures()
        lang = self._un_lang(game) or DEFAULT_LANG
        kept = {}
        for f in fails or []:   # "to" is the request's target code = the game's installed language
            if f.get("to", lang) == lang:
                kept.setdefault(f["source"], f)
        have = dict(pairs)
        rows = [{"source": s, "translation": have.get(s, ""), "edited": s in edited,
                 "kept": True, "reason": self._un_why(f)} for s, f in kept.items()]
        rows += [{"source": s, "translation": t, "edited": s in edited,
                  "kept": s in kept, "reason": self._un_why(kept[s]) if s in kept else ""}
                 for s, t in pairs]
        seen, uniq = set(), []
        for r in rows:           # kept rows come first, each source once
            if r["source"] not in seen:
                seen.add(r["source"])
                uniq.append(r)
        entries = [] if not have else self._un_terms(game, lang)
        for r in uniq:
            r["off"] = terms.off_list(entries, r["source"], r["translation"], r["source"]) \
                if entries and r["translation"] else []
        counts = {"all": len(uniq), "kept": sum(1 for r in uniq if r["kept"]),
                  "edited": sum(1 for r in uniq if r["edited"]),
                  "offlist": sum(1 for r in uniq if r["off"])}
        if filter == "offlist":
            uniq = [r for r in uniq if r["off"]]
        elif filter in ("kept", "edited"):
            uniq = [r for r in uniq if r[filter]]
        key = ui_logic.search_key(text)
        if key:
            uniq = [r for r in uniq if ui_logic.text_found(key, r["source"], r["translation"])]
        offset = max(0, int(offset))
        limit = max(0, min(int(limit), MAX_LIMIT))
        out = {"total": len(uniq), "counts": counts, "rows": uniq[offset:offset + limit]}
        if fails is None:
            out["server"] = "offline"
        return out

    def _un_apply(self, game, changes, edited):
        """Write [(source, translation)] to the game file (one write), the server cache (one
        batched update) and the edited list. Returns True when the server took them."""
        lang = self._un_lang(game) or DEFAULT_LANG
        path = self._un_file(game)
        try:
            xunity_cache.set_entries(path, changes)
        except OSError as e:
            raise ApiError("Could not write %s: %s" % (path, e)) from None
        self._un_set_edited(game, edited)
        return self._un_post(lang, changes, game)

    def save_seen(self, root: str, source: str, translation: str) -> dict:
        self._require_idle()
        game = self._un_root(root)
        if not isinstance(source, str) or not source or not isinstance(translation, str):
            raise ApiError("Nothing to save")
        with self._un_lock:
            edited = self._un_edited(game)
            if source not in edited:
                edited.append(source)
            posted = self._un_apply(game, [(source, translation)], edited)
            self._un_undo.pop(os.path.normcase(game), None)
        return {"source": source, "translation": translation, "edited": True,
                "kept": False, "reason": "", "posted": posted,
                "off": terms.off_list(self._un_terms(game, self._un_lang(game) or DEFAULT_LANG),
                                      source, translation, source)}

    def _un_plan(self, game, find, repl):
        if not isinstance(find, str) or not find:
            raise ApiError("Nothing to find")
        plan, places = [], 0
        for s, t in xunity_cache.read(self._un_file(game)):
            new, n = ui_logic.replace_text(t, find, repl)
            if n:
                plan.append((s, t, new))
                places += n
        return plan, places

    def seen_replace_preview(self, root: str, find: str, repl: str) -> dict:
        plan, places = self._un_plan(self._un_root(root), find, repl)
        return {"lines": len(plan), "places": places}

    def seen_replace_all(self, root: str, find: str, repl: str) -> dict:
        self._require_idle()
        game = self._un_root(root)
        posted = True
        with self._un_lock:
            plan, places = self._un_plan(game, find, repl)
            if plan:
                before = self._un_edited(game)
                had = set(before)
                edited = before + [s for s, _o, _n in plan if s not in had]
                posted = self._un_apply(game, [(s, n) for s, _o, n in plan], edited)
                self._un_undo[os.path.normcase(game)] = ([(s, o) for s, o, _n in plan], before)
        return {"lines": len(plan), "places": places, "posted": posted}

    def seen_undo(self, root: str) -> int:
        self._require_idle()
        game = self._un_root(root)
        with self._un_lock:
            prev = self._un_undo.pop(os.path.normcase(game), None)
            if prev is None:
                return 0
            changes, edited = prev
            self._un_apply(game, changes, edited)
            return len(changes)


def _cache_bodies(lang, changes, cap, root):
    """POST /cache bodies (JSON lists of {to, source, translation, root}), each under `cap` bytes."""
    parts, size = [], 2
    for s, t in changes:
        b = json.dumps({"to": lang, "source": s, "translation": t, "root": root},
                       ensure_ascii=False).encode("utf-8")
        if parts and size + len(b) + 1 > cap:
            yield b"[" + b",".join(parts) + b"]"
            parts, size = [], 2
        parts.append(b)
        size += len(b) + 1
    if parts:
        yield b"[" + b",".join(parts) + b"]"
