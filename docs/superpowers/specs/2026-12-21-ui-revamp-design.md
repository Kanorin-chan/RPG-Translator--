# RPG-Translator UI revamp — design

Date: 2026-12-21. Status: approved by Kano on the mockup; this document awaits his approval.
Visual source of truth: `docs/mockups/2026-12-21-ui-revamp-v4.html` (open it in a browser and click
through). Earlier mockups v1–v3 are history only.

## Intent

Kano finds the current Tkinter UI dated ("feels like 10 years ago") and awkward in places (the
concurrency test looks shared by every provider). He wants an app that is **good to use** and feels
like **LM Studio** (dark, calm panels, one labelled sidebar, a picker in the top bar). He uses it
himself; other people's setup cost does not matter ("if they need it they will look into it").

Success: every job the current UI does is done in the new one, faster to reach and clearer to read,
and the new things below work.

## Goals

1. Replace the Tk UI with a web UI in its own desktop window (pywebview), same Python backend.
2. Layout from the mockup:
   - **Sidebar** (one column, labelled): Library · current game's pages · Tools (Providers, Live
     server, MTool export) · Settings at the bottom.
   - **Top bar** on game pages: page title left; **game picker** (switch game, add a game) and the
     **provider in use** centred; page actions right (Play, Stop, Undo replace…).
3. **Library**: "continue" card for the last opened game; search; sort (Recent, Name, Progress);
   three views — **Grid**, **Compact**, **List** (scrollable rows). Missing folders shown dimmed with
   Find folder / Remove. Add a game folder (button, tile, or drop anywhere).
4. **RPG game (MV/MZ, VX/VXAce/XP, Wolf) pages**:
   - **Overview**: patched-game warning (roll back before extract); progress (percent, legend:
     translated, edited by you, kept, new, nothing to translate) with Translate / Review buttons;
     **Extract card** (line counts, Extract again, the coverage report "not extracted, will stay
     Japanese"); **Patch card** (status, Patch game, Roll back, what every patch does, backups list).
   - **Translate**: progress (names first, then lines) with ETA; live feed of the latest lines
     (source, result, ok / kept reason / thought); "This run" counters; provider + Thinking switch;
     **Log** with three levels (below).
   - **Review**: exactly as mockup v1 (Kano asked to keep it): status chips, search, Replace bar,
     line list with why-chips, right drawer (Japanese, rejected answer + "Use this answer", your
     translation, lines before), Save / Translate again / Flag, Undo replace.
5. **Unity game pages** (a Unity game in the library is translated live, not extracted):
   - **Overview**: live status (lines seen, share from cache, time per new line); "In the game"
     card (XUnity/BepInEx installed, CJK font fallback installed, Translate into, Reinstall,
     Uninstall; Install when not installed); "On screen now" feed.
   - **Lines seen**: the live server's translations in a Review-style list + drawer, with Replace
     all; an edit is used the next time the line appears in the game.
6. **Providers page**: provider list on the left (status dot, kind); detail on the right with tabs
   Setup (Name, Runs on = today's Server dropdown, Address, Model, API key, Thinking as three
   choice cards), **Speed test** (per provider, bar chart of lines/s per concurrency, picked value,
   Run again, Apply) and Fallbacks (ordered list). Add / duplicate / delete provider. Test
   connection, Save.
7. **Live server page**: running state, port, provider, cache size, cache-hit share, recent lines;
   **Start with the app** switch; Stop / Start.
8. **MTool export page**: drop or choose an export; Translate; Stop; progress; log; Open output
   folder; last run summary.
9. **Settings**: Translate into, lines per batch, context lines, default provider, **Log detail**
   default, **Live server: start with the app**, folders (projects, backups), appearance (dark only
   is fine for now).
10. **Log detail** (Translate, MTool export, Live server): **Full** = also every translated line
    `#n source > translation` and every kept line with its reason; **Normal** = today's log (batches,
    retries, warnings, summaries); **Less** = progress milestones, errors and the final summary
    only. Switchable on the log itself; default in Settings. The run log is also written to
    `<game>/_rpgt/run.log` (always at Full, so nothing is lost by choosing Less on screen).
11. **Live server starts automatically** with the app (default on); stopped when the app closes.
    Play on a Unity game makes sure it is running.

## Non-goals

- No change to translation behaviour: `core`, `runner`, `providers`, `probe`, readers, `patcher`,
  `library`, `unity/install_game`, `mtool/translate` keep their logic. Only the thin additions
  listed under "Backend changes" below.
- No light theme, no packaging into an .exe, no installer, no auto-update.
- No new translation features beyond what the mockup shows.

## Anti-goals (failure even if it "works")

- Losing any function the Tk UI has today (rollback picker, coverage report, retranslate selected,
  flags, revert line, kept reasons, Replace all + Undo, Play/Set .exe, games list, provider
  fallbacks, model list fetch, concurrency test + Apply, XUnity install/redo/reconfigure/uninstall,
  MTool translate + open output folder, drag-and-drop of folders and files).
- Breaking saved data: `project.json`, `providers.json`, `games.json`, `ui.json`, `config.json`,
  `server_cache.json`, backups and manifests must be read as they are today.
- A UI that freezes during a run, or a run that dies when the window is busy.
- Sending game text or paths anywhere except the configured provider (the UI loads no remote
  resources: fonts are bundled).

## Constraints

- Windows 11, Python 3.12, Edge WebView2 runtime (present: 159.x). New dependency: `pywebview`
  (pip). `tkinterdnd2` is no longer needed by the new UI.
- Backend stays stdlib-only apart from pywebview.
- CJK everywhere: Japanese and Traditional Chinese rendered with system fonts (Yu Gothic UI,
  Microsoft JhengHei UI); UI font Figtree, **bundled** under the UI folder (OFL; add to
  THIRD_PARTY.md). `PYTHONUTF8=1` still applies.
- Long jobs (translate, patch, extract, probe, install) already run in threads with callbacks;
  the new UI must keep them off the UI thread and stream progress.
- Kano's working rules (CLAUDE.md): search before writing a function, no hardcoded constants to
  glue modules, docs fixed when code disagrees, commit only when asked, identity Kanorin.

## Approaches (decided)

| | Approach | Trade-off |
|---|---|---|
| A | Restyle Tkinter in place | Cheapest; cannot reach the LM Studio look (tables, combos, scrollbars stay Tk). |
| B | CustomTkinter or Qt (PySide6) | Nicer widgets; still fights a toolkit's styling; big rewrite anyway. |
| **C** | **pywebview window + HTML/CSS/JS UI, Python API bridge** | **Chosen.** The mockup *is* the UI; modern look for free; native window, file dialogs and file drop with real paths; one new pip dependency. |

Kano handed the "how" to Claude ("I don't care, just make it good"); C was Claude's call.

## Architecture

```
rpgt/web/
  __main__.py     python -m rpgt.web  (and python -m rpgt switches to it)
  app.py          creates the pywebview window, owns the Api object, starts/stops the live server
  api.py          class Api: the ONLY surface JS calls (window.pywebview.api.*); thin wrappers over
                  library, project, readers, runner, patcher, providers, probe, unity, mtool
  jobs.py         background job runner: one thread per job, cancel flag, events out
  events.py       Python -> JS push: a thread-safe queue drained by window.evaluate_js in batches
  livesrv.py      the live server process (today's pages_xunity start/stop/reader/health logic,
                  moved out of Tk)
  ui/             index.html, app.css, app.js (vanilla JS, no build step), fonts/, icons inline SVG
```

- **Bridge**: JS calls `api.method(args)` and gets JSON back (pywebview runs these off the UI
  thread). Calls that take time start a job and return a job id at once; progress arrives as
  events `{type, job, ...}` that `app.js` dispatches to the visible page.
- **State lives in Python** (current project, games list, providers, settings). JS keeps only view
  state (selected page, filters, selection) and re-asks Python after events.
- **Projects**: same `project.json`, same `Project.save/load`; the Review drawer edits go through
  `api` methods that reuse today's logic (`review_page.replace_text`, `runner.why`, …). Pure logic
  now living in Tk modules (`replace_text`, `kept_text`, `coverage_text`, Review filter rules) moves
  to a non-GUI module (`rpgt/ui_logic.py` or the module it belongs to) so both UIs and tests share
  it — move, never copy.
- **Old Tk UI** stays runnable (`python -m rpgt.gui`) until the new UI reaches parity on Kano's real
  games; then it is deleted in a separate change. `python -m rpgt` / `run-ui.bat` open the new UI.
- **Game icons**: RPG Maker `icon/icon.png` (or `www/icon/icon.png`); otherwise a letter tile like
  the mockup. (Reading the .exe icon is out of scope.)

## Backend changes (small, listed so nothing else creeps in)

1. **Lines seen reads and writes each game's own XUnity file** (Claude's call). XUnity caches every
   answer in `<game>\BepInEx\Translation\<lang>\Text\_AutoGeneratedTranslations.txt` and never asks
   our server again for a line it has, so editing our server cache alone would not reach the game.
   So: the list is that file (per game, which the shared `server_cache.json` cannot be); an edit
   rewrites the entry there **and** in `server_cache.json`; `install_game` sets
   `ReloadTranslationsOnFileChange=True` (new installs and Reconfigure) so the game picks the edit
   up without a restart. The file has no timestamps: drop the "Today" filter; "Edited" = entries
   the app wrote (kept in `<game>\_rpgt\lines_seen.json`). Kept lines: the server keeps a small
   ring of recent failures (failures are not cached, by design) shown at the top of the list.
   Overview stats split: lines seen = that game's file; cache share and time per new line = the
   server's, labelled as such.
2. Live server auto-start: setting `live_server_autostart` (default true) in `ui.json` settings.
3. Log levels: a `log_level` setting; runner already reports every line through `on_line`, so Full
   needs no runner change; the Normal text is today's `pages_projects` log text; Less is a filter.
4. `games.json` gains an optional `icon` path and `project` path (for a project file kept
   outside `<game>\_rpgt\`).
5. Load project / Save as (Claude's call): the game picker menu gets "Open a project file…" (also
   by dropping a `project.json`), the Overview a "Save a copy…" action; both reuse today's code.

## Runs and running games (Kano's rules)

- **A translate run locks the app.** While Translate (or Re-translate, MTool translate) runs, no
  other job starts and the game picker cannot switch; Stop stays available. Same lock as today's
  busy flag, applied app-wide.
- **One running game.** The app tracks the one game started with Play (its process); it is shown
  in the top bar and library. Play on another game is disabled until it exits.
- **A running Unity game blocks translate runs**: it is using the model through the live server.
  A running RPG Maker / Wolf game does not: translating it (or another game) is allowed.
- Unity is recognised with `install_game.detect_game` and stored as the game's engine in
  `games.json`.

## Python and launch (Claude's call)

`run-ui.bat` uses `py -3`, which is 3.14 on this machine; pywebview on Windows needs pythonnet.
First plan step: install pywebview on 3.14 and open a window. If that fails, pin the launcher to
3.12. `check_env.py` checks pywebview instead of tkinterdnd2 for the new UI.

## Testing

- Every `api.py` method has a unit test that runs without a window (the Api object is plain
  Python), on synthetic games like today's reader tests; long jobs tested with the existing fakes.
- The moved pure logic keeps its existing tests (import path updated).
- UI smoke: the `ui/` page loaded in Playwright against a stub Api (no LLM, no games) — each page
  renders, the game picker switches, Replace all + Undo round-trips, log level switches.
- Before the Tk UI is deleted: Kano runs one real game end to end (open, extract, translate a
  batch, review, patch, roll back) and one Unity game (install, play, line appears, Lines seen
  edit shows in game).

## Left to the builder

- Exact JS structure inside `app.js` (one file or a few ES modules), CSS organisation, icon set
  (inline SVG like the mockup).
- Event batching interval and queue size.
- Whether the live server stays a subprocess (as today) or runs in-process; subprocess is the
  default because it already works and survives UI crashes.
- Wording of minor labels not shown in the mockup.
