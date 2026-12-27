#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Live CustomTranslate server for XUnity.AutoTranslator.

XUnity (Custom endpoint) calls:
    GET {Url}?from={from}&to={to}&text={urlencoded}
and expects the translated string back as the PLAIN-TEXT response body
(HTTP 200, Content-Type: text/plain; charset=utf-8). No JSON, no quotes.

We run every line through the shared core in DYNAMIC mode: the source may be
Japanese, English, Chinese or a mix, and already-good target text is returned
unchanged. `to` picks the target language; `from` is accepted but mostly
ignored (dynamic mode self-detects).

Robustness: a translation problem NEVER 500s — we return the original text so
the game shows source rather than an error. All issues are logged to server.log.

Standard library only. Run with PYTHONUTF8=1 on Windows:
    PYTHONUTF8=1 python3 server.py

Endpoints:
    GET /translate?from=ja&to=zh-Hant&text=...   -> translated plain text
    GET /  or  /health                            -> "ok"
    GET /stats                                    -> JSON counters
    GET /failures                                 -> JSON, last 50 failed lines
    POST /cache {"to","source","translation"}     -> edit a cache entry (or a JSON list of them);
        optional "root": the game it is for (its word list is part of the key)
        only application/json, no Origin header (no browser page), body <= CACHE_POST_MAX
"""

import argparse
import collections
import datetime
import hashlib
import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from rpgt import core
from rpgt import providers
from rpgt import terms
from rpgt import unity
from rpgt.unity import active_game

from rpgt import paths
os.makedirs(paths.DATA_DIR, exist_ok=True)
CACHE_PATH = os.path.join(paths.DATA_DIR, "server_cache.json")
LOG_PATH = os.path.join(paths.DATA_DIR, "server.log")

# loaded once at startup
CFG = core.load_config()
GLOSSARY = core.load_glossary()
QUIET = bool(CFG.get("quiet", False))
CACHE_SAVE_EVERY = int(CFG.get("cache_save_every", 10))
CONTEXT_ENABLED = bool(CFG.get("context_enabled", True))
CONTEXT_WINDOW = int(CFG.get("context_window", 4))

# --- in-memory cache (keyed by "to|text"), mirrored to disk ------------------
_cache = {}
_cache_lock = threading.Lock()
_dirty_since_save = 0

# --- rolling dialogue-context window -----------------------------------------
# Lines arrive in real play order. We keep the last CONTEXT_WINDOW translated
# (source, result) pairs and feed them to the model as reference-only context so
# the CURRENT line is disambiguated by what came before it (e.g. in a sex scene
# "Hard" -> rougher, not difficulty). Context is prompt-only: NO extra LLM call.
# A single global window is shared by all requests; concurrent requests from
# different scenes could interleave into one window — acceptable for v1
# (see v2 flag: per-session windows + scene-boundary reset). Guarded by a lock
# because this is a ThreadingHTTPServer.
_ctx_window = collections.deque(maxlen=CONTEXT_WINDOW)
_ctx_lock = threading.Lock()

# --- live counters + recent-failure ring (own lock; read by /stats, /failures) --
_stats_lock = threading.Lock()
_hits = 0
_misses = 0
_new_ms = collections.deque(maxlen=200)   # dt_ms of the last 200 non-cached lines
_failures = collections.deque(maxlen=50)  # {"time","source","reason","rejected","to"}


def _reset_stats():
    global _hits, _misses
    with _stats_lock:
        _hits = _misses = 0
        _new_ms.clear()
        _failures.clear()


def _cache_key(to_code, text, words=None):
    """ "to|text" (see translate_one). A line holding words of the game's list also carries a hash
    of those pairs: other games never get it, and a changed word makes the old answer miss."""
    found = core.match_words(words, text) if words else []
    if not found:
        return "%s|%s" % (to_code or "", text)
    pairs = json.dumps([[w, words[w]] for w in sorted(found)], ensure_ascii=False)
    return "%s#%s|%s" % (to_code or "", hashlib.sha1(pairs.encode("utf-8")).hexdigest()[:10], text)


# --- the playing game's word list ----------------------------------------------
_words = {}          # (root, to) -> (file stamp, {Japanese: translation})
_words_lock = threading.Lock()
_last_game = ""


def _words_for(root, to_code):
    """That game's list for one language; read again when the file changed."""
    if not root:
        return {}
    try:
        st = os.stat(terms.path_for(root))
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    with _words_lock:
        have = _words.get((root, to_code))
        if have is None or have[0] != stamp:
            have = _words[(root, to_code)] = (stamp, terms.words(root, to_code))
        return have[1]


def _active_words(to_code):
    """The playing game's list. A different game also starts with no earlier dialogue."""
    global _last_game
    root = active_game.read()
    with _ctx_lock:
        if root != _last_game:
            _last_game = root
            _ctx_window.clear()
    return _words_for(root, to_code)


def _stats_snapshot():
    with _cache_lock:
        cached = len(_cache)
    with _stats_lock:
        ms = list(_new_ms)
        hits, misses = _hits, _misses
    return {"cached": cached, "hits": hits, "misses": misses,
            "avg_ms_new": int(sum(ms) / len(ms)) if ms else 0,
            "provider": core.brain_of(CFG)}


def _log(line):
    stamp = datetime.datetime.now().strftime("%H:%M:%S")
    msg = "[%s] %s" % (stamp, line)
    if not QUIET:
        print(msg, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except OSError:
        pass


def _load_cache():
    global _cache
    if os.path.exists(CACHE_PATH):
        try:
            _cache = core.load_json(CACHE_PATH)
            if not isinstance(_cache, dict):
                _cache = {}
        except (OSError, json.JSONDecodeError):
            _cache = {}


def _save_cache(force=False):
    """Atomically flush the cache to disk (throttled unless force)."""
    global _dirty_since_save
    with _cache_lock:
        if not force and _dirty_since_save < CACHE_SAVE_EVERY:
            return
        snapshot = dict(_cache)
        _dirty_since_save = 0
    try:
        core.atomic_write_json(CACHE_PATH, snapshot)
    except OSError as e:
        _log("cache save failed: %r" % e)


# --- language mapping: XUnity `to` code -> target-language name --------------
def map_target(to):
    t = (to or "").strip().lower().replace("_", "-")
    if t in ("zh-hant", "zh-tw", "zh-hk", "zh-mo", "cht", "zh-hant-tw", "zht"):
        return "Traditional Chinese"
    if t in ("zh-hans", "zh-cn", "zh-sg", "chs", "zhs"):
        return "Simplified Chinese"
    if t == "zh" or t.startswith("zh-hant") or t.startswith("zh-tw"):
        return "Traditional Chinese"
    if t.startswith("zh-hans") or t.startswith("zh-cn"):
        return "Simplified Chinese"
    if t.startswith("en"):
        return "English"
    if t.startswith("ja"):
        return "Japanese"
    return CFG.get("target_language", "Traditional Chinese")


def _short(s, n=48):
    s = s.replace("\n", "\\n")
    return s if len(s) <= n else s[: n - 1] + "…"


def translate_one(from_code, to_code, text):
    """Return the translated/normalized text for a single line. Never raises."""
    global _dirty_since_save
    if text == "" or text.strip() == "":
        return text

    target = map_target(to_code)
    # Cache is keyed by "to|text" ONLY — context is deliberately NOT part of the
    # key, so the hit rate stays high. Tradeoff: a cache HIT returns the stored
    # translation verbatim and ignores the current rolling context; context only
    # improves the FIRST translation of each unique line, repeats stay instant.
    words = _active_words(to_code)
    key = _cache_key(to_code, text, words)

    # cache hit?
    with _cache_lock:
        cached = _cache.get(key)
        hit = key in _cache
    if hit:
        global _hits
        with _stats_lock:
            _hits += 1
        # Still advance the window so context tracks true play order for the
        # NEXT (uncached) line, even though this hit itself skipped the model.
        if CONTEXT_ENABLED:
            with _ctx_lock:
                _ctx_window.append((text, cached))
        _log("cache  %s %s  ctx=0  %s -> %s"
             % ((from_code or "?"), (to_code or "?"), _short(text), _short(cached)))
        return cached

    # Snapshot the current window as reference-only context for THIS translation.
    context = None
    if CONTEXT_ENABLED:
        with _ctx_lock:
            context = list(_ctx_window)

    # per-request cfg with the requested target language
    req_cfg = dict(CFG)
    req_cfg["target_language"] = target

    t0 = time.time()
    try:
        result, status, reason, rejected = core.translate_text_ex(
            req_cfg, core.merge_words(GLOSSARY, words), text, mode="dynamic", context=context
        )
    except Exception as e:  # absolute belt-and-suspenders — never 500
        core.log_failure(text, "<server error: %r>" % e, "server_exception")
        result, status, reason, rejected = text, "fail", "server_exception", ""
    dt_ms = int((time.time() - t0) * 1000)
    global _misses
    with _stats_lock:
        _misses += 1
        _new_ms.append(dt_ms)
        if status == "fail":
            _failures.append({"time": datetime.datetime.now().strftime("%H:%M:%S"),
                              "source": text, "reason": reason or "failed",
                              "rejected": rejected or "", "to": to_code or ""})

    if status != "fail":  # a failure must stay retryable once the brain is back
        with _cache_lock:
            _cache[key] = result
            _dirty_since_save += 1
        _save_cache()

    # Push AFTER translating (drop oldest via maxlen).
    if CONTEXT_ENABLED:
        with _ctx_lock:
            _ctx_window.append((text, result))

    nctx = len(context) if context else 0
    tag = {"ok": "->", "fail": "!!", "skip": "=="}.get(status, "->")
    _log("%dms  %s %s  ctx=%d  %s %s %s"
         % (dt_ms, (from_code or "?"), (to_code or "?"), nctx,
            _short(text), tag, _short(result)))
    return result


class Handler(BaseHTTPRequestHandler):
    # silence the default noisy stderr access log; we do our own logging
    def log_message(self, fmt, *args):
        pass

    def _send_text(self, body, code=200):
        payload = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(self, obj, code=200):
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        if path != "/cache":
            self._send_text("not found", 404)
            return
        self.close_connection = True   # a refused body is never read
        if self.headers.get("Origin") is not None:
            self._send_text("forbidden: not for web pages", 403)
            return
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            self._send_text("need Content-Type: application/json", 415)
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > unity.CACHE_POST_MAX:
            self._send_text("body over %d bytes" % unity.CACHE_POST_MAX, 413)
            return
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            items = body if isinstance(body, list) else [body]
            if not items:
                raise ValueError("empty list")
            edits = []
            for it in items:
                to, src, tr, root = it["to"], it["source"], it["translation"], it.get("root", "")
                if not all(isinstance(v, str) for v in (to, src, tr, root)) or not src:
                    raise ValueError("fields must be strings, source non-empty")
                edits.append((_cache_key(to, src, _words_for(root, to)), tr))
        except (ValueError, KeyError, TypeError, UnicodeDecodeError) as e:
            self._send_text("bad request: need JSON {to, source, translation} or a list of "
                            "them (%s)" % e, 400)
            return
        global _dirty_since_save
        with _cache_lock:
            for key, tr in edits:
                _cache[key] = tr
            _dirty_since_save += len(edits)
        _save_cache(force=True)
        self._send_json({"ok": True, "n": len(edits)})

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"

        if path in ("/", "/health"):
            self._send_text("ok")
            return

        if path == "/stats":
            self._send_json(_stats_snapshot())
            return

        if path == "/failures":
            with _stats_lock:
                snap = list(_failures)
            self._send_json(snap)
            return

        if path == "/translate":
            qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
            text = (qs.get("text", [""])[0])
            from_code = qs.get("from", [""])[0]
            to_code = qs.get("to", [""])[0]
            # parse_qs already url-decodes; guard against total failure.
            try:
                result = translate_one(from_code, to_code, text)
            except Exception as e:
                core.log_failure(text, "<handler error: %r>" % e, "handler_exception")
                result = text  # return source, never error out
            self._send_text(result)
            return

        # unknown path — be lenient, echo nothing meaningful
        self._send_text("ok")


def provider_cfg(pid, base):
    """config.json settings + the provider profile's endpoint, model and thinking-off."""
    by_id = {p["id"]: p for p in providers.load_providers()}
    if pid not in by_id:
        raise ValueError("no provider %r in %s" % (pid, providers.providers_path()))
    # thinking adds seconds per line; text on screen cannot wait for it
    return providers.make_cfg(base, dict(by_id[pid], thinking="off"))


def configure(argv):
    """--provider ID switches the brain from config.json to that profile."""
    global CFG
    ap = argparse.ArgumentParser(prog="python -m rpgt.unity.server")
    ap.add_argument("--provider", help="provider profile id (default: config.json)")
    args = ap.parse_args(argv)
    if args.provider:
        CFG = provider_cfg(args.provider, CFG)
    return CFG


def main(argv=None):
    try:
        configure(argv)
    except ValueError as e:
        print("error: %s" % e, flush=True)
        raise SystemExit(2)
    _load_cache()
    host = CFG.get("xunity_host", "127.0.0.1")
    port = int(CFG.get("xunity_port", 4404))
    url = "http://%s:%d/translate" % (host, port)

    httpd = ThreadingHTTPServer((host, port), Handler)

    banner = [
        "=" * 64,
        " eroge-translator  ·  XUnity CustomTranslate server",
        "=" * 64,
        " Brain      : %s" % ("%s (%s)" % (CFG["provider"]["id"], providers.describe(CFG["provider"]))
                              if CFG.get("provider") else "config.json · %s" % CFG.get("model", "?")),
        " Mode       : dynamic (JA / EN / mixed -> %s)"
        % CFG.get("target_language", "Traditional Chinese"),
        " Cache      : %s (%d entries loaded)" % (
            os.path.basename(CACHE_PATH), len(_cache)),
        " Context    : %s (rolling window N=%d)" % (
            "on" if CONTEXT_ENABLED else "off", CONTEXT_WINDOW),
        " Health     : http://%s:%d/health" % (host, port),
        "",
        " Paste this into XUnity Config.ini  [Custom] Url =",
        "     %s" % url,
        " (or run:  python3 configure_game.py \"<game folder>\")",
        "=" * 64,
        " Listening. Ctrl+C to stop.",
    ]
    print("\n".join(banner), flush=True)
    _log("server up on %s" % url)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down, flushing cache...", flush=True)
    finally:
        _save_cache(force=True)
        httpd.server_close()
        _log("server down (cache: %d entries)" % len(_cache))


if __name__ == "__main__":
    main()
