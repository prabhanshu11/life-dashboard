# Exercise · Future: the shaped page (lane EXERCISE-SHAPE-1218, 2026-12-18)

This repo is public. Everything personal about the page (the vocabulary, the quotes, the per-video tags, his taps)
is data on the desktop and is loaded at run time. Examples below use invented names.

## Sources read
`docs/exercise-future/BRIEF.md`, `API.md`, `REPORT.md`, `docs/site-shell-2026-09-24.md`, `CLAUDE.md`, `IDEAS.md`,
`~/Programs/CLAUDE.md`, the live page (headless, 390 and 1440 px), and the private profile the vocabulary was derived
from (not in any repo).

## His words that bind this work (2026-12-18)
"... try to reshpae the ui based on that instead of a single flat list" · earlier: "then we'll tag them later."

## The shape
The page is his own list, cut three ways, plus the old flat list:
- **Lenses** come from the vocabulary file: every facet with `"lens": true` is one view (a word on the rule under
  the heading), then **All** (the first version of the page: cards, newest first, category chips, Skipped fold).
- A lens is a list of **sections**, one per item of that facet. A section opens with the item's `quote` (his own
  words, as typed, with its date) when the data has one, else its label; then compact **rows** (thumbnail, title,
  length, number of steps, the labels of its tags in the other stateful lenses, quiet "○" notes). A row taps open into
  a sheet: player, the steps, the summary, every tag (the lens ones are buttons that jump to that section).
- **State** (`"stateful": true` facets): two buttons per item. Underlined = what the vocabulary's `status` says
  (`active` -> on; anything else -> "Not known"); filled = what he tapped; the same button again goes back.
  Sections sort into three groups: on, not known, off. Only "on" sections show rows without a tap; a "not known"
  item is never presented as current. Rows whose other tags are "on" come first, then newest.
- **Narrow** (`"narrow": true` facets): a folded row of chips that filters every view.
- `"note": true` facets only ever add a quiet "○ <facet label> <item label>" to a row. Nothing is hidden by a tag.
- `"derived": true` on a lens says its item labels are not his words; the page says so.
- Wide screens (>= 1000 px) get an index column beside the sections; a phone gets the sections alone.
- A video with several tags appears in each of its sections. Kept videos not tagged yet sit in "Not tagged yet".
- No vocabulary file: no lenses, the page is the flat list exactly as before.

## Data (desktop only, never in git)
| What | Where |
|---|---|
| Vocabulary (facets, labels, quotes, statuses, tagger hints) | `~/.local/share/life-dashboard/exercise-vocab.json` (mode 600; `EXERCISE_VOCAB`) |
| Per-video tags | `pi/exercise.db`, `videos.tags` / `tags_version` / `tagged_at` (gitignored `*.db`) |
| His taps | `pi/exercise.db`, table `shape_state`, append-only (latest row per item wins; NULL = back to default) |

Vocabulary file:
```json
{"version": "v1", "context": "text for the tagger only",
 "facets": [{"key": "for", "label": "For what", "lens": true, "stateful": true, "max": 3,
             "none_label": "General", "states": {"on": "Current", "off": "Not now"}, "hint": "for the tagger",
             "items": [{"slug": "topic-a", "label": "Topic A", "hint": "for the tagger", "quote": "...",
                        "quote_date": "2026-01-31", "status": "active", "status_note": "active", "last_said": "2026-02-01"}]},
            {"key": "where", "label": "Where", "narrow": true, "max": 2, "items": [{"slug": "place-a", "label": "place a"}]},
            {"key": "check", "label": "check", "note": true, "items": [{"slug": "thing-a", "label": "thing a"}]}]}
```
`context` and every `hint` go to the tagger only; `GET /api/exercise/shape` strips them. Editing labels, quotes or
statuses needs no re-tag. After adding or renaming slugs, bump `version` and run
`.venv/bin/python pi/exercise_pipeline.py --retag` on the desktop (one Sonnet call per kept video, in the ledger).

## Tagging
One more Sonnet call per KEPT video (`pi/exercise_tag_prompt.md` + the vocabulary), right after it is kept; each tick
also catches up to 10 older untagged kept rows; `--tag-all` does them now. Same runner, ledger (`exercise-future`)
and caps as the judge call. Measured on the first 22 calls: about USD 0.016 per call. A failed tag backs off and
never changes the video's status. Tags are organisation made by a model, not advice; the page says so.

## Checks
- `uv run --no-project --with fastapi --with httpx --with pytest pytest tests/test_exercise_shape.py`
- `uv run scripts/exercise_touch_check.py [BASE] [--state]`: finger-only pass at 390 px (prints counts only).
- `uv run scripts/exercise_screenshots.py [BASE] [--view KEY] [--open]`: PNGs with provenance, written OUTSIDE the repo
  (`~/Programs/screenshots/exercise-future/`); the script refuses a path inside the repo.

## Not built
Correcting a wrong tag from the page; a per-video "done" mark; editing the vocabulary from the page.
