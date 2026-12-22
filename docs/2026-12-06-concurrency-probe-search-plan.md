# Concurrency test search — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the fixed 1/2/4/8/16 probe ladder with Kano's search (1 → 4 → climb +2 or drop to 2 → one in-between test) that returns one recommended concurrency.

**Architecture:** `rpgt/probe.py` gets a pure decision driver `search(measure, …)` (no I/O, unit-tested with scripted numbers) and a closed-loop measurer `_measure(…)` (threads + kill-early watchdog, tested against the fake HTTP server). `run_probe` glues them. The Providers page shows levels in test order and applies the single `best`.

**Tech Stack:** Python 3 stdlib (`threading`, `time`, `statistics`), tkinter/ttk, stdlib `unittest`.

**Spec:** `docs/2026-12-06-concurrency-probe-search.md` (approved 2026-12-06). Read it first.

## Global Constraints

- Stdlib only. Run everything with `PYTHONUTF8=1`.
- Probe calls `providers.chat(..., rate_limit_retries=0)` — the probe must SEE 429s.
- Speed = successful replies × sample lines ÷ level wall time.
- Step up good ⇔ speed ≥ **1.10×** last good level. In-between wins ⇔ ≥ **1.05×** lower neighbour.
- 1 → 4 jump good ⇔ speed ≥ **2.0×** baseline.
- Bad regardless of speed: any error, empty reply, 429, or any single reply > **3×** baseline median.
- Baseline = **3** sequential requests at N=1; median reply time. Other levels: **2** requests per worker, closed loop.
- Climb step **+2** after 4, cap **16**. If 1 fails → best 0, Apply disabled.
- No change to `runner.py`, the live server, or how concurrency is stored. `test_connection` untouched.
- No commits — Kano commits on request (project CLAUDE.md).

## Review Focus

- Baseline replies come back empty (thinking left on, today's mero bug) → best 0, why names "empty". Test: Task 2.
- Stop pressed during a level → that level marked `stopped`, best = last good level, why says stopped. Test: Task 1.
- Cloud 429s below 4 (`cap429=2`) → 4 killed, 2 good, 3 killed → best 2. Test: Task 2.
- Server dies after baseline (every later level errors) → best 1, not 0. Test: Task 1.

---

### Task 1: Pure search driver

**Files:**
- Modify: `rpgt/probe.py` (add constants + `search`, `_judge`; leave `_run_level`/`run_probe` for Task 2)
- Test: `tests/test_providers.py` — new class `TestProbeSearch(unittest.TestCase)`

**Interfaces:**
- Produces:
  - Constants: `CAP=16, FIRST_JUMP=4, STEP=2, STEP_GAIN=1.10, MID_GAIN=1.05, JUMP_GAIN=2.0, SLOW_X=3.0, PER_WORKER=2, BASE_REQUESTS=3`
  - `search(measure, cap=CAP, stop_flag=None, on_level=None) -> dict` → `{"levels": [lv…in test order], "best": int, "stopped_because": str}`
  - `measure(n: int, kill_after: float|None) -> dict` contract (raw level): `n, ok, errors, rate_limited, lines_per_sec, median, slowest, killed: bool, why: str` (`why` = kill reason or `""`). `search` adds `verdict` ∈ `good|bad|killed|stopped` and fills `why` for bad levels.
  - `max_requests(cap=CAP) -> int`: worst-case request count (baseline + 2N per climb level to cap + the in-between at cap−1).

- [ ] **Step 1: Write the failing tests.** Helper builds a scripted `measure` from `{n: lps}` (plus optional `{n: overrides}`), records the `n` sequence, returns `ok=2n, errors=0, rate_limited=0, median=0.1, slowest=0.1, killed=False, why=""`.

```python
def test_climb_then_inbetween_wins(self):      # Kano's example
    r, seen = run({1: 1.0, 4: 3.0, 6: 3.1, 5: 3.3})
    self.assertEqual(seen, [1, 4, 6, 5]); self.assertEqual(r["best"], 5)
def test_climb_then_inbetween_loses(self):
    r, seen = run({1: 1.0, 4: 3.0, 6: 3.1, 5: 3.05})
    self.assertEqual(r["best"], 4)
def test_jump_too_small_goes_down(self):        # 4 < 2x baseline
    r, seen = run({1: 1.0, 4: 1.5, 2: 1.8, 3: 1.95})
    self.assertEqual(seen, [1, 4, 2, 3]); self.assertEqual(r["best"], 3)
def test_down_inbetween_loses(self):
    r, _ = run({1: 1.0, 4: 1.5, 2: 1.8, 3: 1.85}); self.assertEqual(r["best"], 2)
def test_two_no_gain_gives_one(self):
    r, seen = run({1: 1.0, 4: 1.2, 2: 1.05})
    self.assertEqual(seen, [1, 4, 2]); self.assertEqual(r["best"], 1)
def test_linear_reaches_cap(self):
    r, seen = run({n: float(n) for n in range(1, 17)})
    self.assertEqual(seen, [1, 4, 6, 8, 10, 12, 14, 16]); self.assertEqual(r["best"], 16)
def test_killed_or_errors_are_bad_even_if_fast(self):
    r, seen = run({1: 1.0, 4: 9.0, 2: 1.9, 3: 2.5}, over={4: {"killed": True, "why": "429"}})
    self.assertEqual(r["levels"][1]["verdict"], "killed"); self.assertEqual(r["best"], 3)
    r, _ = run({1: 1.0, 4: 3.0, 6: 9.0, 5: 3.0}, over={6: {"errors": 1}})
    self.assertEqual(r["best"], 4)
def test_dead_after_baseline_gives_one(self):    # Review Focus
    r, _ = run({1: 1.0, 4: 0.0, 2: 0.0}, over={4: {"errors": 8, "ok": 0}, 2: {"errors": 4, "ok": 0}})
    self.assertEqual(r["best"], 1)
def test_baseline_fails_gives_zero(self):
    r, seen = run({1: 0.0}, over={1: {"errors": 3, "ok": 0}})
    self.assertEqual((seen, r["best"]), ([1], 0)); self.assertIn("level 1", r["stopped_because"])
def test_stop_before_start(self):
    ev = threading.Event(); ev.set()
    r, seen = run({1: 1.0}, stop=ev); self.assertEqual((seen, r["levels"], r["best"]), ([], [], 0))
def test_stop_during_level_keeps_last_good(self):  # Review Focus
    # measure sets the flag while n=4 runs
    r, seen = run({1: 1.0, 4: 3.0}, stop_at=4)
    self.assertEqual(seen, [1, 4]); self.assertEqual(r["levels"][-1]["verdict"], "stopped")
    self.assertEqual(r["best"], 1); self.assertIn("stopped", r["stopped_because"])
def test_kill_after_is_3x_baseline_median(self):
    # measure records kill_after per call: None for n=1, 0.3 for the rest (median 0.1)
def test_on_level_called_per_level_in_order(self): ...
def test_max_requests(self):
    self.assertEqual(probe.max_requests(16), 3 + sum(2 * n for n in range(4, 17, 2)) + 2 * 15)
```

- [ ] **Step 2: Run** `PYTHONUTF8=1 python -m unittest tests.test_providers.TestProbeSearch -v` — Expected: FAIL (`AttributeError: ... 'search'`).

- [ ] **Step 3: Implement `search` and `_judge(lv, ref, gain, kill_after) -> (verdict, why)` in `rpgt/probe.py`.** The algorithm (spec's tree):

```
if stop set: return empty result, best 0
base = measure(1, None); bad if errors/rate_limited/ok==0  -> best 0, "level 1 failed: …"
kill_after = SLOW_X * base.median ; last_good = base
test(n, ref, gain): lv = measure(n, kill_after); judge vs ref; on_level; stop → verdict "stopped", end with best=last_good.n
lv4 = test(min(FIRST_JUMP, cap), base, JUMP_GAIN)        # cap < 4: treat cap as the jump
if lv4 bad:  lv2 = test(2, base, STEP_GAIN)
             best = 1 if lv2 bad else (3 if test(3, lv2, MID_GAIN) good else 2)
else:        climb n = last_good.n + STEP while n <= cap with STEP_GAIN vs last_good;
             first bad at n → mid = n-1; best = mid if test(mid, last_good, MID_GAIN) good else last_good.n
             passed cap → best = last_good.n ("reached the cap")
```

`_judge`: `killed` → `"killed"`; errors / rate_limited / ok==0 / `slowest > kill_after` → `"bad"` with reason; `lps < ref.lps * gain` → `"bad"`, why like `"only 1.03x over N=4"`; else `"good"`. `stopped_because` is a one-line summary, e.g. `"N=6: only 1.03x over N=4; N=5 beat N=4"`.

- [ ] **Step 4: Run** the same command — Expected: all `TestProbeSearch` tests PASS.

---

### Task 2: Closed-loop measurement + `run_probe`

**Files:**
- Modify: `rpgt/probe.py` — replace `_run_level` with `_measure`; rewrite `run_probe`; drop `_pctl` if unused.
- Modify: `tests/test_providers.py` — `Fake` handler gains action `"empty"` (200 with `content: ""`); rewrite `TestProbe` probe tests (keep `test_connection` as is).

**Interfaces:**
- Consumes: `search`, constants, `measure` contract (Task 1).
- Produces: `run_probe(provider, sample_sources=None, stop_flag=None, on_level=None, timeout=120, cap=CAP) -> dict` (same shape as `search`). Old params `levels/rounds/min_gain/max_p95_ratio` are gone; only caller is `pages_providers.py:463` which passes `stop_flag`, `on_level` only.
- `_measure(provider, n, requests_per_worker, system, user, n_lines, kill_after, stop_flag, timeout) -> raw level dict`.

- [ ] **Step 1: Write the failing tests** (fake server; keep latencies ≥0.1 s):

```python
def test_probe_finds_slot_count(self):            # mero-like: queue past 4 slots
    self.srv.latency = 0.1; self.srv.slots = threading.Semaphore(4)
    r = probe.run_probe(self.prov())
    self.assertEqual([lv["n"] for lv in r["levels"]], [1, 4, 6, 5]); self.assertEqual(r["best"], 4)
def test_probe_429_above_four(self):
    self.srv.latency = 0.1; self.srv.cap429 = 4
    r = probe.run_probe(self.prov())
    self.assertEqual(r["best"], 4)
    self.assertEqual([lv["verdict"] for lv in r["levels"]][-2:], ["killed", "killed"])
def test_probe_429_below_four_goes_down(self):     # Review Focus
    self.srv.latency = 0.1; self.srv.cap429 = 2
    r = probe.run_probe(self.prov())
    self.assertEqual([lv["n"] for lv in r["levels"]], [1, 4, 2, 3]); self.assertEqual(r["best"], 2)
def test_probe_kills_slow_level(self):             # one slot: 4th queued reply > 3x baseline
    self.srv.latency = 0.1; self.srv.slots = threading.Semaphore(1)
    r = probe.run_probe(self.prov())
    self.assertEqual(r["levels"][1]["verdict"], "killed"); self.assertEqual(r["best"], 1)
def test_probe_empty_baseline(self):              # Review Focus
    self.srv.script = ["empty"] * 3
    r = probe.run_probe(self.prov())
    self.assertEqual(r["best"], 0); self.assertIn("empty", r["stopped_because"])
def test_probe_stop_flag(self):                   # existing, update keys: levels [] and best 0
def test_probe_dead_provider(self):               # existing, update: best 0
```

- [ ] **Step 2: Run** `PYTHONUTF8=1 python -m unittest tests.test_providers.TestProbe -v` — Expected: FAIL (`unexpected keyword`/`KeyError: 'best'`).

- [ ] **Step 3: Implement `_measure` and `run_probe`.** `_measure`: `n` threads, each sends `requests_per_worker` requests back to back; a shared `halt` Event stops new sends on the first error/429/empty reply or on `stop_flag`. The main thread polls every 0.05 s and sets `halt` (`killed=True`, why `"reply over X.XXs"`) when any in-flight request has run longer than `kill_after`. It then joins all threads (drain) before returning. `median`/`slowest` use completed successful replies. `run_probe` builds `system = core.system_prompt({})` and `user = core.build_batch_user_msg(sources, {})` as today. It calls `search(lambda n, ka: _measure(provider, n, BASE_REQUESTS if n == 1 else PER_WORKER, …), cap, stop_flag, on_level)`. Baseline: `n=1` with `BASE_REQUESTS` requests, `kill_after=None`.

- [ ] **Step 4: Run** `PYTHONUTF8=1 python -m unittest tests.test_providers -v` — Expected: all PASS (whole file, including `TestProbeSearch`).

---

### Task 3: Providers page + docs

**Files:**
- Modify: `rpgt/gui/pages_providers.py` — `_build_probe` (:178), `_run_probe` warning (:444-448), `_probe_worker` (:466), `_on_level` (:476), `_on_probe_done` (:481), `_apply_safe` (:491) → `_apply_best`.
- Modify: `tests/test_ui_smoke.py:176-182`, `:210-215`.
- Modify: `README.md:71-74`, `docs/2026-10-21-rpg-translator-expansion.md:103` (append "superseded 2026-12-06: one answer, see docs/2026-12-06-concurrency-probe-search.md"), spec status line → `IMPLEMENTED 2026-12-06`.

**Interfaces:**
- Consumes: `probe.run_probe` result `{"levels", "best", "stopped_because"}`; level keys incl. `median`, `verdict`; `probe.max_requests()`.

- [ ] **Step 1: Update the smoke tests (failing).**

```python
# :178
pg._on_probe_done({"levels": [], "best": 4, "stopped_because": "x"})
self.assertEqual(str(pg.apply_btn.cget("state")), "normal")
self.assertEqual(pg.apply_btn.cget("text"), "Apply N=4")
with mock.patch.object(self.app, "run_thread"):
    pg._apply_best()
self.assertEqual(providers.load_providers()[pg.cur]["concurrency"], 4)
# :210
pg._on_level({"n": 2, "ok": 3, "errors": 0, "rate_limited": 1, "lines_per_sec": 4.5,
              "median": 1.0, "slowest": 2.25, "killed": True, "verdict": "killed", "why": "429"})
self.assertEqual([str(v) for v in row], ["2", "3", "0", "1", "4.50", "1.00", "killed"])
```

- [ ] **Step 2: Run** `PYTHONUTF8=1 python -m unittest tests.test_ui_smoke -v` — Expected: FAIL (`_apply_best` missing / row length).

- [ ] **Step 3: Implement the UI.** Table columns: `N, OK, Errors, 429, Lines/s, Median (s), Result`. Idle text: `"Starts at 1, jumps to 4, then narrows in (up to %d requests)." % probe.max_requests()`. The cloud warning uses the same `max_requests()` count instead of "about 45". Footer: `"Recommended: N=%s (%s)" % (best or "-", stopped_because)`. Apply button text is `"Apply N=%d"` when `best` is set, `"Apply"` and disabled otherwise. `_probe_worker`'s except branch returns `{"levels": [], "best": 0, "stopped_because": …}`. `_apply_best` keeps `_apply_safe`'s body but uses `best`.

- [ ] **Step 4: Update the docs** listed under Files (README: one paragraph, one answer, the search in a sentence).

- [ ] **Step 5: Run the full suite** `PYTHONUTF8=1 python -m unittest discover -s tests -t .` — Expected: OK (same failures as before the change, if any; record the baseline count before Task 1).

- [ ] **Step 6: Live check against mero** (if up): run `probe.run_probe` on the `new-provider` profile with `thinking_off="enable_thinking_false"` and print `[(lv["n"], lv["verdict"], round(lv["lines_per_sec"],2)) for lv in r["levels"]], r["best"]`. Report the numbers to Kano. Don't save them.
