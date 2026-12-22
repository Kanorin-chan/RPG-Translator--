# -*- coding: utf-8 -*-
"""Web Api: provider profiles (providers.json), connection test, model list, speed test.
Mirrors the Tk Providers page. Keys leave this module masked and are never logged."""
import copy
import time

from rpgt import probe, project_ops, providers
from rpgt.web.api_base import ApiBase, ApiError
from rpgt.web.jobs import Busy

TEXT_KEYS = ("label", "kind", "style", "base_url", "command", "model", "thinking", "thinking_off")
LEVEL_KEYS = ("n", "ok", "errors", "rate_limited", "lines_per_sec", "median", "verdict")


def _int(value, lo, default):
    try:
        return max(lo, int(float(value)))
    except (TypeError, ValueError):
        return default


class ProvidersApi(ApiBase):
    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _load():
        return providers.load_providers()

    @staticmethod
    def _store(items):
        try:
            providers.save_providers(items)
        except OSError as e:
            raise ApiError("Could not write providers.json: %s" % e) from None

    @staticmethod
    def _find(items, pid):
        p = next((q for q in items if q["id"] == pid), None)
        if p is None:
            raise ApiError("No such provider: %s" % pid)
        return p

    @staticmethod
    def _prov_row(p):
        row = copy.deepcopy(p)
        row["api_key"] = providers.mask_key(p.get("api_key", ""))
        row["describe"] = providers.describe(p)
        row["server"] = (p.get("style", "") if p.get("kind") == "agent"
                         else providers.server_name(p))
        row["status"] = "unknown"   # a list makes no network calls; test_connection tells
        return row

    def _default_id(self, items):
        p = project_ops.default_provider(self._settings, items)   # the one a run uses
        return p["id"] if p else ""

    # ---------------------------------------------------------------- list / edit
    def list_providers(self):
        with self._lock:
            items = self._load()
            return {"items": [self._prov_row(p) for p in items],
                    "default": self._default_id(items),
                    "servers": [{"name": n, "style": st, "thinking_off": lv}
                                for n, st, lv in providers.SERVERS],
                    "thinking": dict(providers.THINKING_LABELS),
                    "kinds": list(providers.KINDS),
                    "agent_styles": list(providers.AGENT_STYLES),
                    "http_styles": list(providers.HTTP_STYLES),
                    "max_requests": probe.max_requests()}   # a speed test's worst case

    def save_provider(self, profile):
        if not isinstance(profile, dict) or not profile.get("id"):
            raise ApiError("No provider given")
        with self._lock:
            items = self._load()
            p = self._find(items, profile["id"])
            for k in TEXT_KEYS:
                if k in profile:
                    p[k] = str(profile[k] if profile[k] is not None else "").strip()
            if p["kind"] not in providers.KINDS:
                raise ApiError("Unknown kind: %s" % p["kind"])
            if "api_key" in profile:
                key = str(profile["api_key"] or "").strip()
                if key != providers.mask_key(p.get("api_key", "")) or not key:
                    p["api_key"] = key     # masked echo keeps the stored key; "" clears it
            if "concurrency" in profile:
                p["concurrency"] = _int(profile["concurrency"], 1, 1)
            if "rpm" in profile:
                p["rpm"] = _int(profile["rpm"], 0, 0)
            if "enabled" in profile:
                p["enabled"] = bool(profile["enabled"])
            if "fallback" in profile:
                ids = {q["id"] for q in items if q["id"] != p["id"]}
                p["fallback"] = [x for x in dict.fromkeys(profile["fallback"] or []) if x in ids]
            self._store(items)
            row = self._prov_row(p)
        self._bus.emit("providers.changed")
        return row

    def add_provider(self):
        with self._lock:
            items = self._load()
            label = "New provider"
            p = providers.new_provider(
                id=providers.unique_id(label, items), label=label, kind="cloud", style="openai",
                base_url="https://api.openai.com/v1", thinking_off="none")
            items.append(p)
            self._store(items)
            row = self._prov_row(p)
        self._bus.emit("providers.changed")
        return row

    def duplicate_provider(self, id):
        with self._lock:
            items = self._load()
            q = copy.deepcopy(self._find(items, id))
            q["label"] = (q.get("label") or q["id"]) + " copy"
            q["id"] = providers.unique_id(q["label"], items)
            q["speed_test"] = None
            items.append(q)
            self._store(items)
            row = self._prov_row(q)
        self._bus.emit("providers.changed")
        return row

    def delete_provider(self, id):
        with self._lock:
            items = self._load()
            p = self._find(items, id)
            items.remove(p)
            for q in items:
                q["fallback"] = [x for x in (q.get("fallback") or []) if x != id]
            self._store(items)
        self._bus.emit("providers.changed")

    def set_default_provider(self, id):
        with self._lock:
            self._find(self._load(), id)
            self._settings["default_provider"] = id
            self._save_settings()
        self._bus.emit("providers.changed")

    # ---------------------------------------------------------------- network
    def _profile(self, id):
        with self._lock:
            return copy.deepcopy(self._find(self._load(), id))

    def list_models(self, id):
        p = self._profile(id)
        try:
            return providers.list_models(p)
        except Exception as e:  # noqa: BLE001
            raise ApiError(providers._redact(str(e) or type(e).__name__, p.get("api_key"))) from None

    def test_connection(self, id):
        p = self._profile(id)
        try:
            ok, msg, ms = probe.test_connection(p)
        except Exception as e:  # noqa: BLE001
            ok, msg, ms = False, providers._redact(repr(e), p.get("api_key")), 0
        return {"ok": bool(ok), "message": msg, "ms": ms}

    # ---------------------------------------------------------------- speed test
    def speed_test(self, id):
        self._require_idle()
        self._require_no_unity()
        p = self._profile(id)

        def work(job):
            def on_level(lv):
                job.emit("speed.level", **{k: lv[k] for k in LEVEL_KEYS})
            try:
                res = probe.run_probe(p, stop_flag=job.stop_flag, on_level=on_level)
            except Exception as e:  # noqa: BLE001
                raise ApiError(providers._redact(repr(e), p.get("api_key"))) from None
            if job.stop_flag.is_set():   # a partial test is no result: keep the last full one
                return {"id": id, "best": 0, "stopped": True,
                        "stopped_because": res.get("stopped_because", ""), "speed_test": None}
            stored = {"date": time.strftime("%Y-%m-%d %H:%M"),
                      "levels": res["levels"], "best": int(res.get("best") or 0)}
            with self._lock:
                items = self._load()
                cur = next((q for q in items if q["id"] == id), None)
                if cur is not None and res["levels"]:
                    cur["speed_test"] = stored
                    self._store(items)
            self._bus.emit("providers.changed")
            return {"id": id, "best": stored["best"],
                    "stopped_because": res.get("stopped_because", ""), "speed_test": stored}

        try:
            return self._jobs.start("speed_test", work, label="Speed test: %s" % (
                p.get("label") or id))
        except Busy:
            raise ApiError("busy") from None

    def apply_speed(self, id):
        with self._lock:
            items = self._load()
            p = self._find(items, id)
            best = (p.get("speed_test") or {}).get("best")
            if not best:
                raise ApiError("No speed test result to apply")
            p["concurrency"] = int(best)
            p["concurrency_tested"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self._store(items)
        self._bus.emit("providers.changed")
        return int(best)
