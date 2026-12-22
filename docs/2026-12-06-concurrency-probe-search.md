# Concurrency test: search instead of a fixed ladder — design (2026-12-06)

Status: **IMPLEMENTED 2026-12-06** (`rpgt/probe.py:search`, `_measure`). Mero live run 2026-12-06: N=1 1.86 lines/s, N=2 1.02×, N=4 killed → best 1 (one slot).

## Why

The current test climbs 1, 2, 4, 8, 16 in lockstep rounds and reports two numbers
(fastest / safe). It can't land on 3, 5, 6…, it measures with idle gaps (each round
waits for its slowest reply), and "fastest" can pick a level that had errors.
Kano wants a test that knows when to go up, when to come down, and by how much —
and lands on one number. Driving case: mero (llama-server, Gemma 4, LAN), where
overload never errors, it just queues.

## Approaches considered

- **Runtime controller, latency-based** (Vegas / Gradient style): adjusts the live
  run's concurrency from reply times. Not chosen — Kano preferred a better test.
- **Runtime controller, speed hill-climb.** Slow (one decision per window) and
  fooled by other load on mero. Not chosen.
- **Search test (Kano's flow) — CHOSEN.** Baseline at 1, jump to 4, then narrow in
  from whichever side 4 lands on. The run itself stays a fixed pool (`runner.py:270`).

## The search (Kano's flow)

```
1 → baseline
4 → good? ─ yes → 6 → good? ─ yes → 8 → … (+2 until bad, cap 16)
          │                 └ no  → try 5: beats 4 by ≥5%? → 5, else 4
          └ no (killed)     → 2 → good? ─ yes → try 3: beats 2 by ≥5%? → 3, else 2
                                         └ no  → 1
```

General rule: climb until a level is bad, then test the one number between the
last good and the first bad. If 16 is good, the answer is 16. If 1 fails, the
answer is 0 and Apply stays disabled (today's behaviour).

## What "good" and "bad" mean (agreed: total speed + safety line)

- **Speed = lines/sec over the whole level** (successful replies × sample lines ÷ wall time).
- **Step up is good** if speed beats the last good level by **≥10%**.
- **In-between test wins** only if it beats the lower neighbour by **≥5%** (ties go low).
- **Bad, regardless of speed:** any error, empty reply or 429, or any single reply
  taking **>3× the baseline** reply time.
- *My call:* **the 1 → 4 jump must be ≥2× baseline speed**, else 4 counts as bad and the
  search goes to 2. Without this, a server that fills up at 2 slots passes 4 (small gain,
  queueing) and the test never looks below 4.

## How a level is measured

- *My call:* **closed loop** — N workers, each sends its next request the moment the last
  returns (2 requests per worker → 2N per level). Baseline = 3 sequential requests;
  baseline reply time = their median.
- **Kill early:** on the first error/429/empty reply, or the first reply past 3× baseline
  (a watchdog sees in-flight ones too), stop sending. In-flight replies drain (bounded by
  the timeout) so they don't pollute the next level's numbers.
- Same sample batch and prompt as today (`SAMPLE_SOURCES`, `core.build_batch_user_msg`).
- `stop_flag` (UI Stop) still works between and within levels.

## Output and UI

- `run_probe` returns `{"levels": [...in test order], "best": N, "stopped_because": "..."}`.
  Each level: `n, ok, errors, rate_limited, lines_per_sec, median, verdict`
  (`good` / `bad` / `killed`), plus why it was bad.
- Providers page: table rows in test order (1, 4, 6, 5…) with a Result column; median
  replaces p95; footer reads e.g. `Recommended: N=5 (6 got slower; 5 beat 4)`;
  the button becomes **Apply N** and saves `best`. Cloud warning states the real max
  request count.

## Non-goals

- No live adjustment during a translation run.
- No change to `runner.py`, the live XUnity server, or how concurrency is stored.

## Touches

- `rpgt/probe.py` — rewrite `run_probe` / `_run_level`; `test_connection` untouched.
- `rpgt/gui/pages_providers.py` — `_build_probe`, `_run_probe` warning, `_on_level`,
  `_on_probe_done`, `_apply_safe` (`safe` → `best`).
- `tests/test_providers.py` `TestProbe` and `tests/test_ui_smoke.py` probe cases — rewrite
  against the fake server's `slots` / `cap429` / `latency` knobs.
- Docs: `README.md:71-74`, `docs/2026-10-21-rpg-translator-expansion.md:103`
  (fastest/safe → one answer; point here).

## Left to the builder

Thread mechanics for the watchdog and drain; exact verdict strings; table column widths.
