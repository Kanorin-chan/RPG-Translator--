> **2026-10-21 layout change:** the flat files moved into the `rpgt/` package (`ui.py` is now `rpgt/gui/app.py`, `server.py`/`install_game.py`/`variants.py` are in `rpgt/unity/`, `translate.py` in `rpgt/mtool/`, tests in `tests/`). Paths below that name a flat file need that prefix.

# eroge-translator — STATUS

> **2026-12-21 new UI (pywebview).** `run-ui.bat` now starts `py -3.14 -m rpgt.web` (needs
> `py -3.14 -m pip install pywebview`; Edge WebView2). The Tk UI still exists:
> `run-ui-classic.bat` = `python -m rpgt.gui`. Spec: `docs/superpowers/specs/2026-12-21-ui-revamp-design.md`.
> State stays in Python; the page only draws it. `rpgt/web/`:
> `app.py` window + JS bridge · `api.py` bridge class (mixes the `api_*` files) · `api_base.py` shared helpers ·
> `api_library.py` games list/open/add · `api_project.py` overview, extract, patch, roll back ·
> `api_review.py` paged Review, Replace all + Undo · `api_providers.py` providers, models, speed test ·
> `api_mtool.py` MTool translate · `api_unity.py` XUnity install, Lines seen · `api_live.py` live server card ·
> `livesrv.py` start/stop the XUnity server in-process · `jobs.py` background jobs · `events.py` Python→page events ·
> `running.py` run lock · `ui/` HTML, CSS, bundled Figtree, `js/` (`shell.js`, `router.js`, `pages/*.js`).
> `winsize.py` window keeps the UI's 1280:800 shape (snap after a resize, size in ui.json `web_window`);
> `ui/js/stage.js` scales the page like a picture (CSS transform on `#stage`, letterbox). Drag feel not tried by a person.
> Supporting modules outside `web/`: `library.py` (games.json), `project_ops.py`, `ui_logic.py`, `ui_state.py` (ui.json), `runlog.py`.
> **Verified:** unit tests (`tests/test_web_*.py`, `test_livesrv.py`, etc.); browser checks of the pages against the dev stub;
> real-machine API checks: Review paging on a real project, a kokage game's Lines seen read, live server start/stop.
> **NOT verified:** no real-game run (extract, translate, patch, roll back, XUnity play) in the new window yet;
> drag-and-drop of folders/files not tried live; XUnity reload-on-change (a Lines seen edit showing in a running game) not tried.
> The Tk UI is not deleted: that waits for Kano's yes (Task 16 steps 2-3).

> **2026-12-22 word list per game + helper chat.** Spec: `docs/superpowers/specs/2026-12-22-word-list-and-helper-design.md`.
> `terms.py` the list, `<game>/_rpgt/terms.json`: `for_lang(root, lang)`, `words(root, lang)`, `put(...)`, `remove`, `set_fine`,
> `off_list(entries, source, translation, key)`, `candidates(items, known)` · `core.match_words(words, text)` longest match first;
> prompts carry only the words that occur in the batch · `wordfix.py` `plan(lines, entries, only, include_edited, skip)`,
> `apply_swaps`, `snapshot`/`seal`/`restore` (undo) · `runner.run_project(..., words=)`, `retranslate_lines(..., words=, accept=)` ·
> `tool_chat.ask(provider, system, messages, tools)` native tool calling (OpenAI style, Anthropic) or JSON-in-text ·
> `helper.py` menu + loop `run_turn(...)` · `web/api_words.py`, `web/api_helper.py` · `ui/js/helper.js`, `helper_words.js`, `openline.js`.
> Unity: `unity/active_game.py` (`data/live_game.json`, written on Play) tells the live server whose list to use; its cache key
> includes the words. A game started outside the app gets no list.
> **Verified:** unit tests (all with a fake model); browser check on the dev stub; one real run on a made-up 10-line project with a
> llama.cpp Gemma: `find_lines` then `propose_words` by native tools, 5 lines swapped, undo exact, re-translation follows the
> word (about 11 s a line when the provider thinks on retries), "Find names and items" proposes; the real window starts.
> Known small gaps: end of `docs/superpowers/plans/2026-12-22-word-list-and-helper.md`.
> **NOT verified:** a real game's project,
> the bubble used by hand in the real window, words inside a running Unity game, agents and Anthropic as the helper's model.

### Parity checklist (anti-goals of the UI-revamp spec; found in `rpgt/web/ui/js`, 2026-12-21)

| Function | Where in the new UI |
|---|---|
| Rollback picker | Game Overview > Patch panel > Roll back (asks "Roll back which patch?" when several; `overview.js`) |
| Coverage report | Game Overview > Extract panel: "Not extracted, will stay Japanese" list + hidden-text note (`overview.js`) |
| Retranslate selected | Review > select rows > Translate again (`review.js`, also per line in the editor) |
| Flags | Review: Flag / Unflag (list bar and line editor), Flagged filter tab |
| Revert line | Review > line editor > Revert (shown for lines edited this session) |
| Kept reasons | Review: chip on kept/new rows shows `why`; Kept filter tab; Overview "Review N kept" |
| Replace all + Undo | Review > Replace all and Undo replace (`review.js`); same pair in Unity > Lines seen (`unity.js`) |
| Play / Set .exe | Library card Play and "Set the .exe Play starts…"; Overview and Unity Play button + same menu item |
| Games list | Sidebar games list (`shell.js refreshGames`) and Library page (Open, Find folder, Remove, sort) |
| Provider fallbacks | Providers > Fallbacks tab (add, Up, Down, Remove) |
| Model list fetch | Providers > Setup > Model field (datalist) + Refresh link |
| Concurrency test + Apply | Providers > Speed test tab: Run speed test / Stop / "Use N at once" |
| XUnity install / redo / reconfigure / uninstall | Unity game > Overview: Install, Reinstall, Reconfigure, Uninstall (`unity.js`) |
| MTool translate + open output folder | MTool page: Choose file, Translate, Translate again, Open output folder (`mtool.js`) |
| Drag-and-drop of folders and files | Window-wide drop (`shell.js` drop veil, `drop.done`/`drop.error`); Library and MTool pages say "drop anywhere" |

MISSING: none found. Drag-and-drop is present in code but not tried live (see above).

> **2026-10-21 expansion (read this first).** Project is becoming **RPG-Translator**.
> Spec: `docs/2026-10-21-rpg-translator-expansion.md`. Added since the notes below:
> `providers.py` + `probe.py` (API styles, fallback, concurrency test) ·
> `project.py` (scene-ordered lines) · `readers/` (`rpgmmv`, `rpgmruby`, `wolf`,
> `wolfarchive`) · `runner.py` (scene-based translate, retranslate selected) ·
> `patcher.py` (stage/verify/backup/rollback) · `review_page.py`, `pages_*.py`, new `ui.py`.
> `should_translate` gained `origin="extracted"` + `kind`. Line numbers below are stale.
> **Real-game verified:** RPG Maker MV extract+patch+rollback; Wolf 3.14 extract from
> archives; a 16-line live LLM run. **Synthetic only:** RPG Maker XP/VX/VXAce.
> **Never run in-game:** any patched game. 173 unit tests, stdlib `unittest`.

> **2026-11-21 providers: agents + model lists.** Kind `agent` runs a coding-agent CLI
> headless as the brain; `style` picks it: `claude-code` / `opencode` / `agy`.
> Same entry point (`providers.chat` → `_agent_once`), so runner, probe, fallback all work.
> `providers.list_models(p)` fills the Model dropdown (`GET /models`, `opencode models`,
> `agy models`; Claude Code = static aliases, it has no list command).
> Agents: empty cwd (`%TEMP%\rpgt-agent`); tools off for claude-code ONLY (opencode/agy
> keep their own agent prompt + tools). temperature/max_tokens ignored.
> ⚠ The profile `rpm` field is saved but **nothing reads it** (all kinds, pre-existing).
> **Which brain did it:** profile labels can lie (the synthesized "Local (from config.json)"
> can be edited into agy). So `Line.by` = `core.brain_of(cfg)` of the cfg that actually
> answered (fallbacks included), `"hand"` for Review edits; run log, Projects dropdown,
> run summary (`summary["by"]`) and `failures.log` (now timestamped) all show it.
> **Refusals (2026-11-21):** `providers.is_refusal(text, source)` is now check #1 in
> `core._rejection_reason` → `"refusal"` → one retry → `kept` + flagged. Before this, a
> refusal on a code-free line passed every check and was saved `ok` (18 in one real agy
> run, some patched into the game). `runner.flag_refusals(project)` runs on project load
> and demotes old ones. ⚠ A `kept` line is NOT written by `apply` (translation == source),
> so a refusal already patched in stays in the game until Roll back → Patch.
> ⚠ Refusals still do NOT trigger the fallback chain in `runner` (only `chat_with_fallback`,
> which nothing calls). UI text claims otherwise.
> **VERIFIED live 2026-11-21:** 3-line `⟦N⟧` batch parsed via all three (2.4s/1.6s/5.5s),
> codes + ♡ intact; LM Studio model list. **Not yet run on a full project.**

> **2026-12-19 MV/MZ plugin args.** `rpgmmv._PluginInfo.is_text()` separates display text from
> identifiers: `@type select/combo/file/dir`, undeclared command args, and values equal to the
> same-named field in the plugin's config (achievement keys) are never extracted, and `apply`
> ignores them in older projects. `patcher._bad_plugin_lines` verifies plugin lines by play order,
> not id (ids shift when a message is re-split). Verified by patch + rollback on a copy of a real MZ
> game's data; not launched. ⚠ `test_probe_kills_slow_level` is flaky (timing).
> **Same day, MZ gaps closed:** speaker name boxes (101 param 4, `locator["namebox"]`) go through
> `runner._ensure_names` like `\N<>` tags, now also for lines already `ok`. Struct parameters in
> plugins.js (`_PluginInfo.nested_text`, ids like `js/plugins.js#3/parameters/list/0/title`) yield
> fields declared string/multiline_string whose name is in `_SHOWN_FIELDS` (⚠ a naming convention,
> not proof: ids and titles have the same `@type`). `Reader.coverage()` scans the raw files and logs
> what Extract missed (MV/MZ only; other engines return None). Extract refuses a patched game
> (`patcher.is_patched`): it would save our own translation as the source.
> ⚠ Still not extracted, only reported: string variables (122), script text (355/655), achievement
> categories (looked up by name from notes).

> **2026-12-19 kept lines say why.** `runner.why(line)` turns `Line.note` + the new `Line.rejected`
> (the answer that failed) into plain words: Review column `why`, the detail panel, and the run log
> (`pages_projects.kept_text`). `core.recover()` is `validate_or_recover` plus reason and rejected answer.
> ⚠ Known false alarms: `is_refusal` misses アダルト/エロ on the source side; one stray ー counts as drift.

> **2026-12-20 thinking is a provider setting.** Profile field `thinking` = off (default) / retries (only
> lines sent alone: failed check, Re-translate) / all. Up to 2048 thinking tokens on top of `max_tokens`
> (`providers._set_thinking`). Measured on mero gemma: previously failed lines retried alone, 1/10 accepted
> without thinking, 8/10 with. In 40-line batches ~1 in 3 came back broken (it keeps drafting in the
> answer), so "all" caps batches at 5 lines there (`batch_limit`).
> llama.cpp gets a hard cap (`thinking_budget_tokens`, verified on mero 2026-12-20); other servers only get
> an effort level, so +8192 room (LM Studio and Anthropic paths: unit-tested only, not run live). Agents:
> not applicable. Live server: forced off. Shown in `Line.by` as `+think`.
> UI (2026-12-21): one **Server** dropdown (`providers.SERVERS`: llama.cpp / vLLM, LM Studio, OpenAI-compatible,
> Anthropic) sets `style` + `thinking_off` together; **Thinking** shows `THINKING_LABELS`. Stored fields unchanged.
> An empty answer cut by the limit is now an error ("hit the token limit"), not `kept: empty answer`.

> **2026-12-21 Review: Replace all.** `review_page.replace_text` + `ReviewPage.replace_all`: exact text, in
> ok/edited translations of the lines the filter shows, never inside `core.CODE_RE` codes; also speaker
> names (`meta["names"]` + `locator["speaker_tr"]`, all scenes). Changed lines become `edited`/`hand`.
> One level of Undo (cleared on project load). Confirm dialog shows the counts.

> **2026-12-21 Games page (first in the sidebar, so Ctrl+1 = Games now).** `rpgt/library.py` keeps every
> game folder opened in `%APPDATA%\RPG-Translator\games.json` (engine, translated/total, patched, last
> opened, exe). `App.games_touch` is the one writer; Projects calls it on open, detect, summary, patch,
> rollback. Play starts the exe (`library.find_exe`/`best_exe`: Game.exe/GamePro.exe first, helpers
> skipped; asks when unsure) detached, in the game folder. Not tried on a real game launch.

> **Verified against code: 2026-07-12.** If the code and this doc disagree,
> **the code is right** — fix this file, then continue.

**State:** v1 built + **first live field test 2026-07-25** (kokageASMR, Unity 6,
Mono/x64). **XUnity now translates JP→zh-Hant on-screen in a live game** — a genuine
first. The test found + FIXED one real bug the self-validation missed: the wizard wrote
the game config to a path the BepInEx plugin silently ignores, so no install ever
reached our server. It also proved the TextMeshPro font problem is **still open on
modern TMP**: most glyphs render via the game's OWN Japanese font, but Traditional-only
ones (你, 醬) tofu — see open item #4. Prior "self-validated" state meant only that it
agreed with itself.

Legend: `[x] WIRED` (exists AND something calls it) · `[~] BUILT` (exists,
nothing calls it — the dangerous state) · `[ ] NOT BUILT`

---

## The brain (external — not our code)

Local LLM, OpenAI-compatible: `http://127.0.0.1:8123/v1/chat/completions`
Model `gemma4-12b-qat-uncensored-hauhaucs-balanced`, **thinking disabled** —
non-negotiable; reasoning-on burns 400–2000 tok/line and truncates.

> **2026-07-22:** LM Studio was found running with thinking **ON** — every call
> spent its whole `max_tokens` on `reasoning_content` and returned **empty**
> `content` (40-line batch: 2397 reasoning tok / 0 content / parse fail / 60.9s).
> Thinking-off is now **also enforced client-side** on every request:
> `core.py:call_llm` sends `reasoning_effort:"none"` (config `reasoning_effort`,
> default `"none"`). It is the ONLY toggle LM Studio's current build honors —
> `enable_thinking` / `chat_template_kwargs` / `thinking:{...}` / `/no_think` are
> all ignored. With it off: 328 content tok / 40-40 parsed / 8.4s (~7x). Do not
> rely on the server flag alone.
>
> **2026-12-06:** llama.cpp (mero, a LAN server) is the reverse: ignores
> `reasoning_effort`, honors `chat_template_kwargs.enable_thinking=false`.
> Provider strategy `enable_thinking_false` sends it.

**VERIFIED:** preserves `♡ ♥` and RPG-Maker codes (`\N[1] \C[6] \V[3] \. \|`)
untouched; 0 refusals on explicit content; JA/EN/ZH.
**⚠ It is frequently DOWN.** Every caller must survive that.

---

## `core.py` — the shared translation core   `[x] WIRED`

Everything else imports this. 573 lines.

### The skip filter — the most important function in the project

`core.py:194 :: should_translate(s, mode="dynamic", origin="offline", require_cjk=True) -> bool`

- `origin` splits the two worlds and **is load-bearing** — see the policy note below.
- Engine-data rejection (script / shader / notetag) applies to **both** origins and
  **both** modes. Notetags embed Japanese (`<SC自動解除のタイミング:117>`), so they
  are matched **structurally, before any CJK test**.
- **VERIFIED:** against the real `nekonokonomachi` export — all 3,875 non-CJK keys
  were engine data, zero were dialogue.

☠️ `core.py:260 :: is_translatable(s, mode="strict_ja") -> bool` — **DEAD. ZERO
CALLERS. DO NOT USE.** It wraps `should_translate` but defaults to `strict_ja`
(project default is `dynamic`) and **drops `origin` entirely**. The name reads
better than the real one, which is precisely the trap. Delete on sight.

### The rest of the core surface

| Handle | What it does |
|---|---|
| `core.py:541 translate_text(cfg, glossary, source, mode=None, temperature=None, context=None)` | **One-shot single string.** The server's entry point. Returns `(result, status)`. |
| `core.py:520 validate_or_recover(cfg, glossary, source, translation, mode, context)` | Structure check (heart + code counts must match) **AND language check** → solo retry → **keep original**. Logs `structure_mismatch_after_retry` / `language_drift_after_retry`. |
| `core.py:267 structure_sig(s)` | The signature both sides of the validator compare. |
| `core.py:330 language_ok(source, translation, cfg)` | **Language-drift guard.** True iff the output is in the target script and no other. The model code-switches mid-line into Thai/Korean and leaves kana in; the structure check never looked. Allows Han + ASCII/fullwidth + symbols + codes + **any char also in the source** (escape hatch: `β版発動時`→`β版發動時`). **Kana is always rejected** — it is residue, not translation. Han-target only (a Japanese target is all kana). Pure function; unit-tested. |
| `core.py:438 call_llm(cfg, user_msg, temperature, max_tokens, mode)` | The LLM call, with retry. |
| `core.py:402 build_batch_user_msg(sources, glossary, mode, context)` | `⟦N⟧`-marker batch prompt. |
| `core.py:477 parse_markers(text, n)` | Parses the `⟦N⟧` batch response back into `n` items. |
| `core.py:328 context_block(context, header)` | Prior-dialogue block. **Reference-only, never a `⟦N⟧` segment** — so batch count-validation is untouched. |
| `core.py:162/166 load_config() / load_glossary()` | `config.json`, `glossary.json`. |
| `core.py:569 atomic_write_json(path, obj, indent=0)` | Crash-safe write. Use this, don't roll your own. |

---

## The two front doors

### `translate.py` — offline MTool-export translator   `[x] WIRED`

`translate.py:234 :: run_translation(in_path, out_path, cfg, glossary, mode, on_progress, on_line, stop_flag) -> dict`
(returns a summary incl. `batches_done`, `stopped` — this is the UI's entry point)

CLI: `PYTHONUTF8=1 python3 translate.py <input.json> [output.json] [--limit N] [--mode dynamic|strict_ja] [--concurrency N] [--no-context]`

- Eats an MTool **"Export Game Text"** JSON `{ja: value}`; fills the values.
- Writes `<input>.translated.json`. **Never overwrites the input.**
- **Resume = "value != key" means done.** ⚠ This is why `repair_output.py` exists:
  an entry wrongly translated *before* a filter fix will never be revisited.
- **VERIFIED:** real-file `--limit 20` run, 0 crash / 0 structure-fail, context on
  and off.

### `server.py` — live XUnity CustomTranslate server   `[x] WIRED`

`GET /translate?from=&to=&text=` → **plain-text** translation. `/health` → `ok`.
Port from `config.json` (`xunity_port`, default **4404**).

- `server.py:128 translate_one(from_code, to_code, text)` → calls `core.translate_text` with `origin="live"`.
- **Never 500s** — on any failure it returns the original text.
- Cache: in-memory + atomic on-disk (`server_cache.json`), keyed **`to|text`**.
  Survives restart. **Context is deliberately excluded from the key** → hit-rate
  preserved; a cache hit returns verbatim and ignores context.
- Rolling context window (thread-safe, last N translated pairs) injected as
  reference-only "PREVIOUS DIALOGUE (do not translate)".
- **VERIFIED:** rolling window confirmed (`ctx=0→1→2`); repeat line = ~1.5 ms cache hit.

---

## The XUnity install wizard

> **CHANGED 2026-07-25 — config-path fix (first field-test finding).** The game
> config is now written to `BepInEx\config\AutoTranslatorConfig.ini`
> (`variants.py:27 DEFAULT_CONFIG_REL`) — the path the BepInEx plugin actually
> loads. It previously went to `BepInEx\AutoTranslator\Config.ini` (the
> ReiPatcher/standalone convention), which the plugin **silently ignores**; XUnity
> then generated its own English GoogleTranslate default at the config\ path, so
> every wizard install's Endpoint/Url/Language did nothing. `configure_game.py`'s
> `find_config` now prefers the config\ path too. Regression guard:
> `test_config_path.py`. The template *files* were never wrong — only the output
> path in `variants`, so the "byte-identical" Mono/x64 claim below still holds.

> **CHANGED 2026-07-25 — install now sets fonts (PARTIAL — TMP still open).**
> `install_game._write_config` sets `OverrideFont` (legacy UGUI, works) and
> `OverrideFontTextMeshPro` from `variants.fonts_for(lang)` (zh-Hant→Microsoft
> JhengHei, zh-Hans→YaHei, en→none). ⚠ The TMP override is **best-effort only**: on
> Unity 6 XUnity can't build a TMP font from an OS-font NAME, so it does NOT fix TMP
> tofu there (log: `Could not find the TextMeshPro font asset`). See open #4 — a font
> asset bundle is the real fix. `build_template._staged_config_bytes` uses the same
> map. Guarded by `test_config_path.py`.

| Handle | State | Notes |
|---|---|---|
| `install_game.py:432 detect_game(path)` · `:459 is_applied(root)` · `:471 install(root, lang, on_log)` · `:479 reconfigure(root, lang)` · `:512 uninstall(root, on_log)` | `[x] WIRED` | The UI-facing API. CLI: `install_game.py [game] [--lang zh-Hant] [--uninstall] [--detect]`. Detects engine (Mono/IL2CPP) + arch (x64/x86 from the `UnityPlayer.dll` PE header), routes via `variants.py`, writes a manifest, probes `/health`. |
| `variants.py:80 variant_for(engine, arch)` · `:94 check_complete(variant)` | `[x] WIRED` | **Single source of truth** for the 3 template variants + routing. Imported by both build and install so they cannot disagree. |
| `configure_game.py:198 do_configure(cfg_path, lang)` | `[x] WIRED` | Section-aware INI patcher. Preserves BOM / CRLF / ordering / comments. Backs up to `.bak`. |
| `build_template.py:329 build(args)` | `[x] WIRED` | Assembles all 3 offline drop-in kits. Re-runnable; caches base/overlay zips under `downloads\`. |
| `repair_output.py:34 main()` | `[x] WIRED` | `repair_output.py <out.json> [--dry-run]`. Resets entries the *current* filter says should never have been sent. **Mirrors the offline policy exactly — if it diverges it resets good translations.** |
| `ui.py:82 App` | `[x] WIRED` | Tkinter control UI, 2 tabs. Thin layer, **no translation logic of its own.** **Redesigned 2026-07-22** (dark + light-blue, card layout, tall drop zones w/ drag highlight) — presentation only, all logic unchanged. |
| `theme.py:42 apply_theme` · `:134 enable_dark_titlebar` | `[x] WIRED` | Dark ttk theme (base `clam`) + palette/fonts, imported by `ui.py`. Presentation only. Dark title bar is best-effort: succeeds (S_OK) but the OS keeps the accent colour when `DWM\ColorPrevalence=1`. |
| `test_ui_smoke.py` | `[x] WIRED` | Headless build-and-destroy smoke test for `theme`+`ui` (skips w/o a display). `PYTHONUTF8=1 python test_ui_smoke.py`. |
| `test_config_path.py` | `[x] WIRED` | Regression guard for the 2026-07-25 config-path fix — asserts every variant's `config_rel` is `BepInEx\config\AutoTranslatorConfig.ini` and `find_config` prefers it. `PYTHONUTF8=1 python test_config_path.py` (4 tests, no LLM). |

### Template variants

| Variant | Template dir | State |
|---|---|---|
| Mono / x64 | `xunity-template-mono-x64\` | **PROVEN** (byte-identical to the v1 kit) |
| Mono / x86 | `xunity-template-mono-x86\` | Built from the official BepInEx-5 x86 base |
| IL2CPP / x64 | `xunity-template-il2cpp-x64\` | ⚠ **EXPERIMENTAL / UNVALIDATED** — no IL2CPP game was available to launch-test |

IL2CPP/x86 and arm64 are **refused** (exit 2), not half-installed.
**VERIFIED (structural only):** install → 6 required files + correct config →
uninstall → byte-for-byte clean. Against `騙され呑みニケーション_Ver1_0_1`. **Never
launched in-game.**

---

## Decisions locked — do not re-litigate

- **The two paths have DIFFERENT skip policies, because they see different text.**
  **Offline** reads an MTool export's *keys* = the raw string table (dialogue AND
  JS, GLSL, notetags, asset filenames, damage formulas). Prior translations live in
  the *values*, never the keys — **so an English key is engine data, not a prior
  translation.** Policy: reject engine data, and **require CJK**
  (`offline_require_cjk`, default true). **Live** only ever receives drawn text.
  Collapsing these corrupts one side.
- **Identifiers are never sent** (`EV107`, `SW01`). The model translates them
  non-deterministically — in one real run, 980 of 1,062 `EV###` came back untouched
  and 82 became `事件 018`.
- **`concurrency: 4`** — the LLM server's parallel slot count. Measured sweet spot;
  8 gives no gain. **`>1` auto-disables cross-batch context** (racy when batches
  overlap). `--concurrency 1` restores the sequential + context path.
- **Default direction JP → Traditional Chinese.** Glossary is Traditional
  (お兄ちゃん→歐尼醬, deliberately NOT flattened to 哥哥).
- **Dynamic mode is the default** — normalizes JA/EN/mixed → target, leaves good
  Chinese alone, fixes bad partial MTL. Target games are often already half-MTL'd.
- **XUnity = serve our own endpoint**, not hijack MTool's. MTool's Sugoi entry here
  is its *cloud* tier, not a local `:14366` server, so the hijack shortcut does not
  apply.

---

## Open / next

1. **⏳ THE §6 EXPERIMENT — gates everything else. 5 minutes.**
   *Is translating engine data corruption (our claim) or harmless waste (the MTool
   author's claim)?* Import one deliberately-wrong code-string translation → launch
   → poke the system that uses it → break or shrug. **Owed by Kano** (needs a game
   open). The answer sets the whole filter's aggressiveness.
   Full spec: `docs/2026-07-12-skip-filter-redesign.md` §6.
2. **Skip-filter redesign — SPEC WRITTEN, NOT IMPLEMENTED.**
   `docs/2026-07-12-skip-filter-redesign.md`: J1 tiered classifier / J2 循環替換
   guard / J3 invented-`\N[1]` strip. Kano's "LLM reads a batch first to filter"
   idea was **pushed back and rejected** for filtering (kept only for the UNCERTAIN
   residue). Implement **after** the §6 answer; order is in the spec's §9.
3. **🟡 FIELD TEST — first live launch done 2026-07-25 (kokageASMR, Mono/x64); it
   found + fixed the config-path bug above. Still owed: confirm text renders
   translated on-screen (watch for the TextMeshPro tofu gap, #4).**
4. **🔴 TextMeshPro CJK font — NOT solved on modern TMP.** `variants.fonts_for(lang)`
   sets `OverrideFont` (legacy UGUI, OS font — works) and `OverrideFontTextMeshPro`
   (OS-font NAME, best-effort). XUnity 5.4.5 can build a dynamic TMP font from an OS
   font on OLDER Unity, but on **Unity 6 (6000.3.11f1) it CANNOT** — log:
   `Could not find the TextMeshPro font asset: Microsoft JhengHei`. FIELD FINDING
   2026-07-25 (kokageASMR): the Traditional Chinese seen rendering was the GAME'S OWN
   Japanese TMP font (broad CJK coverage), NOT our override — which is why the few
   Traditional-only glyphs the JP font lacks (你 U+4F60, 醬 U+91AC) tofu **permanently**.
   Real fix on modern TMP: a prebuilt TMP SDF **FontAsset AssetBundle** with CJK
   coverage, referenced by `FallbackFontTextMeshPro` (fills gaps, keeps the game font)
   — **needs Unity 6 to build; NOT DONE.** Overflow is separate: `AutofitText` /
   `EnableUIResizing` are on.
   **2026-12-06 — runtime fix WORKS on Nekomimi (Unity 6000.0.60f1, IL2CPP):**
   `plugins/TmpCjkFallback` (BepInEx 6 IL2CPP) calls `TMP_FontAsset.CreateFontAsset(
   "Microsoft JhengHei", "Regular", 90)` and appends it to every font's fallback table
   + `TMP_Settings`. No Unity editor, no AssetBundle (stripped in that game anyway).
   Boxes gone; fallback glyphs look different from the game font (accepted).
   ⚠ Hand-copied into the game — the installer does not ship or uninstall it yet;
   no Mono (BepInEx 5) build yet.
5. **Context v2:** scene-boundary detection to RESET the window; per-session windows
   so concurrent scenes don't interleave the single global one.
6. **Scene *grouping*** (reorder the flat MTool dict into scene order) — the 90k
   vision. Rolling-window context is built; true grouping is not.
