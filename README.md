<div align="center">

# RPG-Translator

**Local-first game translation that cares more about getting it right than getting it fast.**

![python](https://img.shields.io/badge/python-3.12%20%7C%203.14-3776AB?logo=python&logoColor=white)
![deps](https://img.shields.io/badge/dependencies-stdlib%20%2B%20pywebview-2ea44f)
![license](https://img.shields.io/badge/license-MIT-blue)
![status](https://img.shields.io/badge/status-early-orange)

</div>

Reads a game's own files, translates the text with a language model you choose
(a local one by default), checks every line, and patches the game with a backup
you can roll back. Unity games are translated live through XUnity.

![The library: every game you have opened, with progress and Play](docs/screenshots/library.png)

> **Priority: completeness and precision of the translation, not speed.**
> Every line is validated. Lines the model gets wrong are kept as the original
> and flagged for you in a review list, never silently shipped.

## What it does

- **Reads games directly.** No MTool export needed for RPG Maker and Wolf.
- **Scene-aware.** Lines are translated in play order with the previous lines
  as context, so pronouns, speakers and ambiguous words resolve properly.
- **Safeguards on every line.** Formatting codes (`\N[1]`, `\C[6]`, hearts) must
  survive. The output must be in the target script only. A bad line is retried
  once, then kept as the original and flagged.
- **Review list.** Browse every line, flag lines, multi-select and re-translate
  them, each with its own few lines of context. Edit by hand; edits are protected.
- **A word list per game.** Fix how a name, item or place is translated once, and it goes
  into every later request for that game. Lines that do not follow the list can be found
  and fixed, with undo.
- **A small helper chat.** Tell it "先輩 should be 前輩" and it shows how many lines are
  affected. It only proposes; nothing changes until you click.
- **Safe patching.** Staged write, verification, timestamped backup, manifest,
  one-click rollback. The game is untouched if any step fails.
- **Any provider.** OpenAI-compatible or Anthropic-style APIs, local (LM Studio,
  llama.cpp, Ollama) or cloud, or a coding agent you are logged in to (Claude Code,
  opencode, agy). Fallback chain, concurrency test, model list fetched for you.
- **Unity live mode.** A local server for XUnity.AutoTranslator, plus an
  installer that sets up BepInEx, the config and a Chinese font fallback. The server
  starts with the app; *Lines seen* lists what a game has translated and lets you fix
  a line in that game's own XUnity file (the game reloads it).
- **Thinking, when it helps.** Per provider: off, *retries only* (the model thinks only
  on lines that failed a check; in a test it rescued 8 of 10 such lines) or every line.

## The app

A desktop window (pywebview, drawn with Edge WebView2) in the style of LM Studio.
The screenshots use made-up sample games.

| Overview: extract, patch, roll back | Review: why a line was kept, and the rejected answer |
|---|---|
| ![Overview page](docs/screenshots/overview.png) | ![Review page](docs/screenshots/review.png) |

![The helper proposing a word fix](docs/screenshots/helper.png)

- **Library**: every game you have opened, as a grid, compact grid or list, with
  progress, patched state and *Play* (starts the game's own `.exe`).
- **A game**: pick it in the top bar. *Overview* holds Extract (with a report of text
  it could not reach) and Patch (backups, roll back). *Translate* shows lines as they
  finish and a log with three levels: Full (every line), Normal, Less. *Review* is the
  line list with filters, *Replace all* + *Undo* (exact text, never inside codes),
  the rejected answer of a kept line and *Use this answer*. The *Off-list* filter shows
  lines that do not follow the game's word list.
- **Helper** (round button, bottom right): *Chat* looks lines up and proposes fixes as cards
  you accept or cancel; *Words* is the game's word list, which you can edit without a model.
  The chat belongs to the open game and is cleared when you switch.
- **Providers**, **Live server**, **MTool export**, **Settings** in the sidebar.
- Drop a game folder, its `.exe`, a `project.json` or an MTool export anywhere.
- The UI is drawn at 1280×720 and scales with the window (corner drag, 16:9 kept).

The classic Tkinter program is still there (`run-ui-classic.bat`) until the new one
has been checked on real games.

## Engine status

Honest table. "Verified" means run on a real game on the author's machine.

| Engine | Extract | Patch + rollback | Notes |
|---|---|---|---|
| RPG Maker MV / MZ | Verified (real game, 17,560 lines) | Verified (real data copy, byte-identical rollback) | Verified in-game with placeholder text (first scene changed); real translated text not yet checked |
| RPG Maker XP / VX / VX Ace | Synthetic data only | Synthetic data only | No real game tested yet |
| Wolf RPG Editor | Verified (real game, 45,305 lines read from `.wolf` archives) | Verified in-game with placeholder text (opening scene and choices changed); rollback exact | Wolf 3.14 archives only. Patching unpacks and retires the three logic archives (restored by rollback). Real translated text not yet checked in-game, see `rpgt/readers/WOLF_NOTES.md` |
| Unity (XUnity live) | Live translation verified on one Mono/x64 game | n/a | TextMeshPro font gaps remain, see `STATUS.md` |
| MTool export (JSON) | Verified | n/a | Fallback input for any engine MTool supports |

## Quick start

Windows. Python 3.10 or newer for the translation core; the new window is developed on
Python 3.14 and needs one package: `py -3.14 -m pip install pywebview` (Edge WebView2 is
part of Windows 11).

Double-click `run-ui.bat`. It finds Python, checks it, creates `config.json` if it is
missing, and opens the window. `run-ui-classic.bat` starts the old Tkinter UI (stdlib only;
for drag and drop there install `py -m pip install tkinterdnd2`).

1. **Providers**: add your model (LM Studio: `http://127.0.0.1:8123/v1`, *Runs on* LM Studio;
   llama.cpp: *Runs on* llama.cpp / vLLM), *Test connection*, then the *Speed test* tab.
2. Drop the game folder onto the window (or **Library** → *Add game*).
3. **Overview**: *Extract*, then *Translate*.
4. **Review**: the kept lines show why they were kept; fix, use the rejected answer, or
   translate again.
5. **Overview**: *Patch game*. A backup is made first. *Roll back* undoes it. *Play* starts it.

Command line (offline MTool export): `python -m rpgt.mtool.translate export.json --mode dynamic`

## Providers and the concurrency test

Each provider has a URL, key, model, API style, a thinking-off setting and a
concurrency value. The concurrency test measures one request alone, jumps to 4
parallel requests, then climbs (6, 8, …) or drops (2, 3) and tests the one number in
between, giving one recommended value. A level loses if it isn't clearly faster, or on
any error, rate limit or reply over 3× the single-request time.
Local models usually want a low value; cloud APIs usually allow more.

The Model box lists what the provider offers (*Fetch* refreshes it). Kind **agent**
runs a coding-agent CLI instead of an API: pick Claude Code, opencode or agy; it uses
that tool's own login and runs in an empty folder (Claude Code also with tools off).
*Command* is only needed when the CLI is not on PATH.

Cloud providers and agents may refuse or block explicit text. That is your choice and risk.
Keys are stored in `%APPDATA%\RPG-Translator\` and never logged.

## How it works

```
game files -> reader -> project (lines in play order)
                              |
                runner (per scene) -> core: skip filter, prompt, LLM call,
                              |             structure check, language check, retry
                              v
                       review list  ->  patcher (stage, verify, backup, swap, rollback)

Unity:  game -> XUnity -> rpgt/unity/server.py -> core -> your model
```

```
run-ui.bat, run-ui-classic.bat, run-server.bat   launchers (check Python, then start)
config.example.json          copied to config.json on first run
glossary.json                your name / term list
rpgt/
  core.py                    the shared brain: skip filter, prompts, validation
  providers.py, probe.py     API + agent-CLI clients, model lists, concurrency test
  runner.py, project.py      scene-based translation job, project file
  patcher.py                 backup, verify, swap, rollback
  readers/                   one module per engine (rpgmmv, rpgmruby, wolf)
  ui_logic.py, project_ops.py, ui_state.py, library.py, runlog.py
                             logic shared by both UIs (filters, extract, settings, games list)
  terms.py, wordfix.py       word list per game; finding, fixing and undoing off-list lines
  helper.py, tool_chat.py    the helper chat and its tool calls
  web/                       the new UI: app.py (window), api_*.py (what the page calls),
                             jobs/events/livesrv/winsize, ui/ (HTML, CSS, JS, fonts)
  gui/                       the classic Tkinter program
  unity/                     XUnity live server and game installer
  mtool/                     offline MTool-export translator
tests/                       python -m unittest discover -s tests -t .
docs/                        specs and design notes
data/, unity-kits/           runtime caches/logs and Unity kits (not in git)
```

## Tests

```
set PYTHONUTF8=1
python -m unittest discover -s tests -t .
```

No model or game files needed. Passing tests mean the code agrees with its
fixtures. Compatibility with real games is tracked in the table above.

## Known gaps

- Only a few real games have been tested. Please file a *Game compatibility* report.
- Wolf: Wolf 3.31+ and ChaCha-encrypted archives are not supported yet, and a single
  `Data.wolf` is refused. Wolf's ruby (furigana) codes cannot be translated safely, so
  those lines are kept as the original and flagged for review.
- Scenes are read in file order, not the order you play them.
- Only placeholder text has been checked in a running game; real model output has not.
- The new window is tested (unit tests, a browser harness, the API on a real project) but
  has not yet been used end to end on a real game; that check comes before the classic UI
  is removed.
- The word list and helper are new: checked with unit tests and one made-up project on a local
  model, not yet on a real game. A Unity game started outside the app does not get its list.
- Unity TextMeshPro fonts: some Traditional-only glyphs can render as boxes.
- Quality depends on the model. Small local models make more mistakes; the review
  list is there for that.

## Credits and license

MIT, see `LICENSE`. Format knowledge and ported code from other projects is listed
in `THIRD_PARTY.md`. Inspired by Translator++.
