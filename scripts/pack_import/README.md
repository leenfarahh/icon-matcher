# Importing downloaded icon packs

How a day's Flaticon packs (zips in Downloads) become library icons: extract, dedupe, tag, screen, merge. Steps 1-3
and 5 are scripts; step 4 is tagging by Claude (or a person) against `TAGGING_BRIEF.md`.

Use a work folder **outside the repo** (for example `%TEMP%\pack-import`, or Claude's scratchpad): the zips are
untrusted, and nothing in it belongs in git. Run every script with `python -I`, so nothing in the work folder can be
imported. Examples below use `W` for the work folder.

| Step | Command | What to check |
| --- | --- | --- |
| 1. Extract | `python -I scripts/pack_import/extract_svgs.py "%USERPROFILE%\Downloads" W 2026-12-02` | Only that day's zips are read; second downloads are skipped. The profile should show one color, no strokes, `px` units per pack |
| 2. Duplicates | `python -I scripts/pack_import/find_duplicates.py W icons` | Pixel-identical copies go straight into `W/drop.json`. Look through `W/pairs/strict_*.png` and `loose_*.png`, and add real duplicates to `drop.json` |
| 3. Sheets | `python -I scripts/pack_import/contact_sheets.py W` | Writes `W/keep.json` and `W/sheets/` (50 icons per sheet) |
| 4. Tag | Taggers follow `TAGGING_BRIEF.md`, one `W/tags/group_<n>.json` per tagger, checked with `validate_tags.py` | Read each tagger's exclude and sample list; zoom (`zoom.py`) on borderline calls |
| 5. Merge | `python -I -X utf8 scripts/pack_import/merge.py W 02/12/2026`, then the same with `--write`, then `pytest -q` | Nothing is written while any icon lacks a record or any rule fails |

**Duplicates.** Most close pairs are deliberate variants: the same base drawing with another badge, number or
segment count, or a left and a right turn. Keep those. Drop the same drawing at another stroke weight (the blur
score catches it) and pixel-identical copies.

**Tagging with Claude.** Split the sheets across a few subagents by theme (about 150 icons each). Give each one the
brief's path, the WORK and SCRIPTS folders, its sheets and its `group_<n>.json`. Each one's reply lists what it set to
exclude or sample; check the borderline ones by eye before merging, and edit the group file where you disagree
(a `sample` needs a full record, not just a reason).

**What goes in.** Excluded icons stay out of `icons.json` entirely: the library test checks every record against
the block list, whatever its status. `sample` icons are in the file but never picked until someone sets them to
`approved` (Library > Edit in the test UI). Everything else is `approved`, outline, family `detailed`, with an empty
`license` and a `source` naming the pack and the date.
