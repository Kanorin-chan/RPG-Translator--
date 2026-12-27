# Word list per game + helper chat: design

Date: 2026-12-22. Status: **approved by Kano 2026-12-22, built 2026-12-22 (what is verified: STATUS.md).** Branch: `ui-revamp`.
Look: `docs/mockups/2026-12-22-helper-bubble.html`.

## Intent

The same name or item comes out translated in different ways within one game. Kano wants to spot a
word, tell a small helper what it should be, and have that hold everywhere in that game: in lines
already translated (the main use) and in lines still to come.

Kano's words: "it just works on the post-translation part. we dont want a full ai agent system";
"not just names. item, people, tools, weapons or anything counts"; "small pre-translation and mostly
post-translation"; every game has its own list, RPG Maker and Unity alike; "a small bubble on bottom
right. a small chat only"; the model is "injected with things they need"; switching game clears the
chat, "so it lives once only".

## Goals

1. A word list per game: `Japanese = translation`, any kind of word.
2. The list goes into every translation request for that game (RPG Maker, Wolf and Unity live).
3. Lines that do not follow the list can be found and fixed.
4. A chat bubble whose model can look things up, and can propose changes that Kano clicks to apply.

## Non-goals

- No autonomous agent: nothing runs unless Kano sends a message, nothing changes without a click.
- The helper cannot extract, patch, roll back, start a full Translate run, delete anything, change
  settings or providers, or touch files. Those actions are not on its menu.
- No saved chat history. No word lists for MTool exports (they belong to no game; they keep using
  the shared `glossary.json`). No change to the old Tk UI, which is due for removal.
- No change to the skip filter (`docs/2026-07-12-skip-filter-redesign.md` stays separate).

## Anti-goals (failure even if it "works")

- A fix that turns a good translation back into Japanese, or overwrites a line edited by hand.
- One game's words appearing in another game.
- A chat that says "done" when nothing was changed.
- The list being unusable when the model is offline.

## Approaches

| | Approach | Trade-off |
|---|---|---|
| A | Fixed menu of actions, the model answers in structured text | Works on every provider; limited to the menu |
| B | Native tool calling in a loop | Flexible; differs per provider, less reliable on small local models |
| C | No chat, only a table | Most predictable; nothing to talk to |

**Kano picked A + B, shown as a small chat bubble.** So there is one fixed menu of actions; it is
called natively where the provider supports it and through structured text where it does not. From C
only a small "Words" tab inside the bubble remains (Claude's call: the list must be visible and
editable when the model is down).

## 1. The word list (`rpgt/terms.py`, new, no UI code)

- File: `<game>/_rpgt/terms.json`, for every engine:
  `{"version": 1, "terms": [{"source", "target", "kind", "lang", "old", "fine"}]}`. Written with
  `core.atomic_write_json`. `kind` is a free label (person, item, weapon, place, skill, other) for
  display and as a hint to the model. `lang` is the target code (`zh-Hant`), because a word fixed
  for Chinese is wrong for English. One entry per `(source, lang)`; setting it again replaces it
  and moves the earlier target to `old` (needed by a later fix). `fine` holds the lines Kano marked
  as correct without the word (RPG: line id; Unity: source text).
- An unreadable file is never overwritten: report it, and keep a copy before starting a new one (as
  `project_ops.extract_project` does for projects).
- **What a run uses**, later wins: shared `glossary.json`, then speaker names already translated
  (`project.meta["names"]`, only names of 2+ characters, without codes, whose translation differs),
  then the game's list. Including the names fixes today's gap: they are translated once but never shown to the
  dialogue requests.
- **Only relevant words are sent**: those whose source occurs in the lines being translated. This is
  done once, in `core.build_batch_user_msg` / `build_solo_user_msg`, plus the speaker-name request in
  `runner._translate_name`, so all paths get it. It keeps
  prompts small when a list grows. (It also applies to `glossary.json`; results should not change,
  since a word that is not in the text had no effect.)
- **Matching**: a word made of katakana, or of Latin letters/digits, matches only as a whole run
  (`アイ` does not match in `アイテム`; add the longer word as its own entry; a drawn-out
  `アリスー` still matches `アリス`). Words with kanji or
  hiragana match anywhere, so `聖` also hits `神聖`: the card warns about one-character words. The
  same rule is used for sending words and for checking lines.
- **Language**: a run records its target language in `project.meta["target_language"]` (the field
  is documented in `project.py` but never written today). An older project without it is taken to be
  in the current setting's language. When the setting differs from the project's, the automatic
  names are not sent and the off-list check and fixes are off, with a message saying why. The first
  Translate run in the new language records it and starts a new name map.
- **Following the list**: a line is *off-list* when its source contains a word and its translation
  lacks that word's target. Longer words are matched first and masked, so `聖剣` does not also
  trigger `聖`. Only the game's own list is checked, not the shared one or the automatic names. Lines
  that are new, kept or skipped are not counted. This is computed when needed, never stored, so
  changing the list needs no migration.
- Off-list lines are **not rejected** during a run: a slightly wrong name beats a line left in
  Japanese. The run summary reports how many there are.

## 2. Fixing lines

Applying a word with "fix" does this, as one normal job (app-wide lock, Stop works):

1. Collect the off-list lines. The card can list them, each with a tick box and "this is fine".
   Lines marked edited (typed, or changed by Replace all: the data cannot tell them apart) are
   counted separately and left out, unless Kano ticks "include lines I edited".
2. If the word has earlier targets (`old`), and a line's translation contains it, replace that text
   directly. No model needed. Codes (`core.CODE_RE`) are never touched
   (`ui_logic.replace_text` already guarantees it).
3. Re-translate the remaining lines one by one with the list in the prompt.
4. Accept a new answer only when it passes today's checks **and** follows the list. Otherwise the
   old translation stays, and the line is reported as not fixed.
5. When the word is also a speaker name, update `meta["names"]` and the name boxes.

One level of Undo, offered in the chat after the job, restores lines and names. It does not remove
the word from the list. Step 4 needs `runner.retranslate_lines` to take an accept test; today a
failed retry replaces the old translation with the source. Extend that function, do not copy it.
Review's own "Translate again" button keeps today's behaviour; fixes and the helper's
`propose_retranslate` keep the old translation on failure.

A patched game keeps its old text until patched again; the result message says so.

## 3. Unity games

- The live server must know which game is asking. On Play the app writes the active game's folder to
  a small file in `paths.DATA_DIR`, clears it when the game exits, and clears a stale one at app
  start. The server checks that file and the game's `terms.json` for changes (modified time) on
  every request, before the cache lookup, so there is no start-up race and no restart after an edit.
- A game started outside the app gets only the shared glossary.
- **Server cache**: when none of the game's words occur in a line, the key stays `to|text` and
  existing entries keep working. When some do, the key also carries a short hash of those word pairs.
  So another game never receives them, and changing a word makes old answers miss by themselves.
  Edits posted from Lines seen must land on the key that game would look up.
- The rolling context window is emptied when the active game changes.
- Fixes apply to the game's own XUnity file through the existing Lines seen code (file, server cache,
  edited list, undo). Lines fixed by the helper are not marked as edited by hand.
- Unity lines have no scenes, so `retranslate_lines` does not fit. Old lines are re-translated by a
  small job of its own through `core.translate_text_ex` (the live path: one line, no surrounding
  dialogue), with the run's provider and its fallbacks and the same accept test.
- **While the Unity game runs**: chat works, new lines use the new word at once, and step 2 (text
  replacement) works. Re-translating old lines waits until the game closes, following Kano's rule
  that a running Unity game blocks translate runs. The chat says how many are waiting; it does not
  start them by itself later.

## 4. The helper (`rpgt/helper.py`, `rpgt/web/api_helper.py`)

**Provider**: the one translate runs use, then its fallbacks. Thinking off. Agent CLIs (Claude Code,
opencode, agy) must work too; today `project_ops.provider_problem` refuses them for having no
address, which is a known bug to fix here.

**Calling**: a new multi-message call in `providers.py` that takes messages and the action menu and
returns text plus requested actions.
- OpenAI-style and Anthropic: native tool calling.
- Agent CLIs, and any server that rejects the tools field: the menu is written into the prompt and
  the model answers with one JSON object. The choice is remembered per provider until the app closes.
- A malformed request gets one corrective retry, then a plain message to Kano. At most 6 model calls
  per message he sends.

**Menu**. The first group runs immediately; the second only creates a card with buttons.

| Action | Does |
|---|---|
| `find_lines` | Lines whose source or translation contains a text, with a total count |
| `read_line` | One line with speaker, status, reason, rejected answer, lines before it |
| `list_words` | The game's list |
| `check_words` | Off-list lines, counted per word |
| `common_words` | Candidates for a starter list: speakers, database names and terms, frequent katakana/kanji runs, with counts. Counted by code, not by the model |
| `propose_words` | Add or change one or more words. May name the wrong wordings it saw (`was`), shown on the card and kept in `old`, so they can be swapped without the model |
| `propose_remove_words` | Remove words |
| `propose_line` | New text for one line; once accepted it counts as edited by hand |
| `propose_retranslate` | Re-translate specific lines; the same tick box guards edited lines |

Results are capped (20 lines per call, long lines shortened) so a small context window survives.

**Told on every message**: game, engine, target language, open page, the line open in Review or
Lines seen, project counts, and the word list (when it is long: the words found in his message or the
open line, plus the total). Game text is marked as data, not instructions.

**Truthfulness**: cards and counts are written by the app from real data, never by the model. The
model is told that a proposal is not applied until clicked. When a card is clicked the app checks it
again against the current project, runs it, and posts the real result in the chat.

**Life of the chat**: in memory only, one chat. Opening a different game clears it, along with any
open cards and any answer still on its way. Closing and reopening the bubble keeps it. A "Clear"
button empties it. The word list is saved; the chat is not.

**While a job runs**: sending is off and the input says why. Chatting does not lock the app.

## 5. The bubble (`rpgt/web/ui/js/helper.js`)

```
                                  ┌ Helper ─ Chat | Words 12 ──── ✕ ┐
                                  │ You: 聖剣 should be 聖劍          │
                                  │ ┌ 聖剣 = 聖劍 · item ───────────┐ │
                                  │ │ 14 lines · 9 to fix           │ │
                                  │ │ 1 edited by you, left alone   │ │
                                  │ │ [Add + fix 9] [Add only] [✕]  │ │
                                  │ └───────────────────────────────┘ │
                                  │ Line #212 is open                 │
                                  │ [ Type a message…            ] ➤  │
                                  └───────────────────────────────────┘
   closed: only (💬) in the same corner
```

- Round button at the bottom right on every page while a recognised game is open; hidden otherwise.
  The bubble **turns into** the panel, in the same corner; there is no separate button while it is
  open. ✕, Esc or a click outside turns it back into the bubble. Closing only hides it: the chat,
  open cards and a running answer or fix carry on while the same game is open. It must not cover the Review drawer's buttons or the toasts, and
  uses `stage.js layer()` so it scales with the UI.
- **Words tab**: search, add, edit and delete by hand, plus "Find names and items", which sends a
  ready-made message that uses `common_words`. Suggestions come back as one card with tick boxes.
- Enter sends, Shift+Enter makes a new line, and Enter during Japanese/Chinese input (IME
  composition) must not send.
- Review gets one more filter chip, **Off-list**, with its count. Lines seen gets the same.
- Look: the mockup. The closed bubble is light grey (`#d3d2da`); the rest uses existing `app.css` colours.

## Testing

- `terms.py`: storage, language split, longest match first, codes, off-list rules, unreadable file.
- Prompts: with no relevant word the message is identical to today's with an empty glossary.
- Matching: whole katakana runs, longer words first, "this is fine" lines skipped, language switch.
- Fix job: old translation survives a failed retry; hand-edited lines untouched; undo restores lines
  and names; Stop midway keeps what was finished.
- Server: active game switch, key with and without words, no leak between two games, hand edits hit.
- Helper: native OpenAI, native Anthropic and text mode against fake replies; malformed replies; the
  call limit; an answer arriving after a game switch is dropped; proposals change nothing by
  themselves.
- Bubble: Playwright against the dev stub.
- **Live checks before calling it done**: one real chat with the local Gemma (does native tool
  calling work there, or is text mode used?), one real fix on a copy of an RPG project. The Unity
  part in a running game is Kano's check; until then it is written down as not verified.
- `STATUS.md` is updated in the same change.

## Left to the builder

Wording of the helper's prompt; size of the bubble panel; the threshold for a "long" word list; how
`common_words` ranks candidates; file names inside `paths.DATA_DIR`; number of chat turns kept.

## Order of work

1. Word list, prompts, off-list check, fix job (usable from the Words tab).
2. Unity live server and Lines seen.
3. Helper chat on top.
