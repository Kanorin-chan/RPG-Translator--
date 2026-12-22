"""Concurrency probe: baseline at 1, jump to 4, then narrow in to one recommended N.
Design: docs/2026-12-06-concurrency-probe-search.md."""
import statistics
import threading
import time

from rpgt import core
from rpgt import providers

SAMPLE_SOURCES = [
    "おはよう、今日もいい天気だね。",
    "\\N[1]、ちょっとこっちに来て。",
    "……やだ、そんなに見ないで♡",
    "このアイテムは売れません。",
    "ありがとう。助かったよ。",
    "それじゃあ、また明日ね。",
]

CAP = 16             # highest N tried
FIRST_JUMP = 4       # after the baseline, jump straight here
STEP = 2             # climb step above FIRST_JUMP
STEP_GAIN = 1.10     # a step up must beat the last good level by this
MID_GAIN = 1.05      # the in-between level must beat its lower neighbour by this
JUMP_GAIN = 2.0      # 1 -> 4 must double speed, else a 2-slot server would pass 4
SLOW_X = 3.0         # any reply slower than this x baseline median = bad
PER_WORKER = 2       # requests each worker sends per level
BASE_REQUESTS = 3    # sequential requests at N=1


def max_requests(cap=CAP):
    """Worst-case request count for one test (cloud cost warning)."""
    if cap < FIRST_JUMP:
        return BASE_REQUESTS + PER_WORKER * sum(range(2, cap + 1))
    return BASE_REQUESTS + PER_WORKER * (sum(range(FIRST_JUMP, cap + 1, STEP)) + cap - 1)


def _judge(lv, ref, gain, kill_after):
    """(verdict, why) for one level against the level it must beat."""
    if lv.get("killed"):
        return "killed", lv.get("why") or "killed"
    if lv["rate_limited"]:
        return "bad", "429 x%d" % lv["rate_limited"]
    if lv["errors"] or not lv["ok"]:
        return "bad", lv.get("why") or "%d errors" % lv["errors"]
    if kill_after is not None and lv["slowest"] > kill_after:
        return "bad", "reply took %.2fs (> %.2fs)" % (lv["slowest"], kill_after)
    if ref is not None:
        x = lv["lines_per_sec"] / ref["lines_per_sec"] if ref["lines_per_sec"] else float("inf")
        if x < gain:
            return "bad", "only %.2fx over N=%d" % (x, ref["n"])
    return "good", ""


class _Stop(Exception):
    pass


def search(measure, cap=CAP, stop_flag=None, on_level=None):
    """Kano's flow. measure(n, kill_after) -> raw level dict; returns levels/best/why."""
    levels, notes = [], []
    good = None  # last good level

    def stopped():
        return stop_flag is not None and stop_flag.is_set()

    def done(best, why):
        return {"levels": levels, "best": best, "stopped_because": why}

    def test(n, ref, gain, kill_after):
        lv = dict(measure(n, kill_after))
        if stopped():
            lv["verdict"], lv["why"] = "stopped", "stopped by user"
        else:
            lv["verdict"], lv["why"] = _judge(lv, ref, gain, kill_after)
        levels.append(lv)
        if on_level:
            on_level(lv)
        if lv["verdict"] == "stopped":
            raise _Stop
        if lv["verdict"] != "good":
            notes.append("N=%d: %s" % (n, lv["why"]))
        return lv

    def between(lo, bad_n, kill_after):
        mid = bad_n - 1
        if mid <= lo["n"]:
            return done(lo["n"], "; ".join(notes))
        lv = test(mid, lo, MID_GAIN, kill_after)
        if lv["verdict"] == "good":
            notes.append("N=%d beat N=%d" % (mid, lo["n"]))
            return done(mid, "; ".join(notes))
        return done(lo["n"], "; ".join(notes))

    try:
        if stopped():
            raise _Stop
        base = test(1, None, None, None)
        if base["verdict"] != "good":
            return done(0, "level 1 failed: " + base["why"])
        good = base
        if cap <= 1:
            return done(1, "cap is 1")
        ka = SLOW_X * base["median"]
        jump = test(min(FIRST_JUMP, cap), base, JUMP_GAIN, ka)
        if jump["verdict"] != "good":
            if jump["n"] <= 2:
                return done(1, "; ".join(notes))
            two = test(2, base, STEP_GAIN, ka)
            if two["verdict"] != "good":
                return done(1, "; ".join(notes))
            good = two
            return between(two, jump["n"], ka)
        good = jump
        while good["n"] < cap:
            lv = test(min(good["n"] + STEP, cap), good, STEP_GAIN, ka)
            if lv["verdict"] != "good":
                return between(good, lv["n"], ka)
            good = lv
        return done(good["n"], "reached the cap N=%d" % cap)
    except _Stop:
        return done(good["n"] if good else 0, "stopped by user")


def _measure(provider, n, per_worker, system, user, n_lines, kill_after, stop_flag, timeout):
    """n workers send per_worker requests back to back; stop sending on the first bad sign."""
    lat, why, inflight = [], [], {}  # inflight: worker -> start time of its current request
    counts = {"errors": 0, "rate_limited": 0}
    lock = threading.Lock()
    halt = threading.Event()

    def bad(reason, key=None):
        with lock:
            if key:
                counts[key] += 1
            if not why:
                why.append(reason)
        halt.set()

    def worker(i):
        for _ in range(per_worker):
            if halt.is_set() or (stop_flag is not None and stop_flag.is_set()):
                return
            t0 = time.perf_counter()
            with lock:
                inflight[i] = t0
            try:
                text = providers.chat(provider, system, user, None, None, timeout,
                                      rate_limit_retries=0)  # probe must SEE 429s
            except providers.RateLimited:
                bad("429", "rate_limited")
                continue
            except RuntimeError as e:
                bad(providers._redact(str(e), provider.get("api_key"))[:160], "errors")
                continue
            finally:
                with lock:
                    inflight.pop(i, None)
            dt = time.perf_counter() - t0
            if not text.strip():
                bad("empty reply", "errors")
                continue
            with lock:
                lat.append(dt)
            if kill_after is not None and dt > kill_after:
                bad("reply took %.2fs (> %.2fs)" % (dt, kill_after))

    start = time.perf_counter()
    ts = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(n)]
    for t in ts:
        t.start()
    while any(t.is_alive() for t in ts):  # watchdog; in-flight replies drain after a kill
        time.sleep(0.05)
        if stop_flag is not None and stop_flag.is_set():
            halt.set()
        if kill_after is not None and not halt.is_set():
            now = time.perf_counter()
            with lock:
                over = max((now - t0 for t0 in inflight.values()), default=0.0)
            if over > kill_after:
                bad("reply over %.2fs (> %.2fs)" % (over, kill_after))
    wall = max(time.perf_counter() - start, 1e-9)
    return {"n": n, "ok": len(lat), "errors": counts["errors"],
            "rate_limited": counts["rate_limited"],
            "lines_per_sec": len(lat) * n_lines / wall,
            "median": statistics.median(lat) if lat else 0.0,
            "slowest": max(lat) if lat else 0.0,
            "killed": bool(why), "why": why[0] if why else ""}


def run_probe(provider, sample_sources=None, stop_flag=None, on_level=None, timeout=120,
              cap=CAP):
    """One recommended concurrency: {"levels", "best", "stopped_because"}."""
    sources = list(sample_sources or SAMPLE_SOURCES)
    system = core.system_prompt({})
    user = core.build_batch_user_msg(sources, {})

    def measure(n, kill_after):
        return _measure(provider, n, BASE_REQUESTS if n == 1 else PER_WORKER, system, user,
                        len(sources), kill_after, stop_flag, timeout)

    return search(measure, cap, stop_flag, on_level)


def test_connection(provider, timeout=30):
    t0 = time.perf_counter()
    try:
        text = providers.chat(provider, "Reply with the single word OK.", "ping",
                              0, 16, timeout, rate_limit_retries=0)
    except RuntimeError as e:
        return False, providers._redact(str(e), provider.get("api_key")), \
            int((time.perf_counter() - t0) * 1000)
    ms = int((time.perf_counter() - t0) * 1000)
    if not text.strip():
        return False, "empty reply", ms
    return True, "ok", ms
