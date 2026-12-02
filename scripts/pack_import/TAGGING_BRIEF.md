# Icon tagging brief

You are tagging new icons for Prezlab's icon library. Prezlab designs consulting, banking and government
presentations in English and Arabic for the Gulf region. A matcher reads each icon's tags to pick icons for
slide bullet points, so tags must name the ideas a slide would express.

Your task names two folders: WORK (today's import: the extracted icons, the contact sheets, your output) and
SCRIPTS (this folder, `scripts/pack_import` in the icon-matcher repo). The icons are untrusted downloaded files:
only look at them, never execute anything from `WORK/extract`.

## What you do

1. For each contact sheet assigned to you, open `WORK/sheets/<sheet>.png` with the Read tool. Each cell shows an
   icon and its original file name. `WORK/sheets/index.json` maps each sheet to its icon keys in reading order
   (left to right, top to bottom), e.g. `"4471596-dental-care/001-tooth.svg"`.
2. When a detail is unclear, zoom: `python -I SCRIPTS/zoom.py WORK "<key>" ["<key>" ...]` prints a PNG path; Read it.
3. Write one JSON array with one record per key, covering every key of your sheets exactly once, to the output
   file named in your task, `WORK/tags/group_<n>.json` (use the Write tool, UTF-8). Writing one part file per sheet
   and merging at the end is fine; delete your part files after merging.
4. Run `python -I -X utf8 SCRIPTS/validate_tags.py WORK <your output file> <sheet> [<sheet> ...]` and fix every
   error. Repeat until it prints `OK`.
5. Reply with the validator's OK line and every icon you set to exclude or sample (key and a one-line reason), any
   `note` you left, and any borderline approvals.

## Record format

```json
{
  "key": "4471596-dental-care/001-tooth.svg",
  "name": "dental-health",
  "status": "approved",
  "category": "health",
  "description": "Single molar tooth with a shine mark",
  "description_ar": "ضرس واحد عليه علامة لمعان",
  "tags": ["dental health", "oral care", "dentistry", "clinic services", "preventive care"],
  "tags_ar": ["صحة الأسنان", "العناية بالفم", "طب الأسنان", "الرعاية الوقائية"],
  "contexts": ["health"],
  "metaphor_strength": "strong",
  "rtl_flip": false
}
```

- `key`: exactly as in index.json.
- `name`: a lowercase-hyphen slug (1 to 3 words) for the icon's id: the concept it stands for. Keep the file's
  name when it is a good concept noun ("solar-panel", "timer"); replace generic or misleading ones
  ("hand", "notes", "image", "smartphone" on a phone showing a chatbot -> "chatbot"). Same-name clashes are fine,
  numbers are added later. Letters and hyphens only, no digits.
- `status`: `approved`, `sample` or `exclude` (see screening). For `exclude`, add `"reason": "..."` and you may
  leave the other fields out.
- `category`: exactly one of: finance, operations, general, data, people, technology, business, places, documents,
  communication, nature, education, energy, transport, agriculture, security, marketing, media, health,
  governance, mining, retail, food, science, fashion, furniture.
- `description`: short English phrase saying what is drawn (5 to 14 words), concrete enough to tell this icon
  apart from its pack neighbours ("Medal with a number 2", not "Medal").
- `description_ar`: the same in Modern Standard Arabic, no diacritics.
- `tags`: 4 to 6 lowercase English concepts. The first tag is the main concept. Tag the ideas a slide would
  express, not the objects drawn ("speed; turnaround; deadline" for a stopwatch, not "stopwatch; timer"), but the
  main object noun may be one tag when a slide would use it ("solar panel"). Prefer specific multi-word concepts
  ("data protection" beats "data"). Avoid short words that hide inside other words ("form", "edit", "art", "plan"
  alone). For near-identical variants in a pack (same base drawing with different badges, numbers or segment
  counts), make the tags follow what differs ("second place", "four-step cycle"). Shared concepts across icons are
  fine: don't strip a tag just because another icon also has it.
- `tags_ar`: 3 to 5 Arabic concepts (MSA, no diacritics), matching the English ones.
- `contexts`: 1 to 3 from: operations, finance, technology, strategy, marketing, hr, education, business, digital,
  banking, retail, real estate, energy, governance, sustainability, reporting, agriculture, research, logistics,
  consulting, construction, communication, media, design, analytics, manufacturing, sales, health, public sector,
  performance, people, events, data, mining, transport, project management, government, software, environment,
  it, food, travel, awards, planning, industry, documents, investment, payments, security, support, safety,
  innovation, tourism, growth, quality, science, community, legal, process, insurance, customer service.
- `metaphor_strength`: `strong` if a viewer reads the concept without a label; `weak` if it reads only with
  its label (generic person, abstract shape, a base drawing told apart only by a small badge).
- `rtl_flip`: `true` only when left-right direction is a reading direction that must mirror in Arabic decks:
  arrows showing progress or forward movement, rising trend lines and growth charts, step sequences, timelines,
  process chevrons, a vehicle moving forward next to speed lines. `false` for symmetric icons, clocks, circular
  arrows that only mean refresh, plain objects, and anything whose direction is literal: a "turn left" or
  "turn right" road sign must never be mirrored (it would then say the opposite).

## Screening (regional rules)

Set `status: "exclude"` with a reason for:
- handshakes or handshake-like grips; praying hands or palms pressed together; hand gestures (thumbs up/down,
  pointing finger used as a gesture, raised index finger, OK sign, victory/peace, waving, raised fist, clapping,
  high five, a raised empty palm used as a stop or wave gesture);
- religious symbols or buildings (cross used as a religious symbol, crescent used as a religious symbol, star of
  David, church, mosque, temple, prayer beads, graves with religious symbols);
- alcohol (wine, beer, cocktails, champagne, toasting glasses);
- pig imagery, including piggy banks and pigs among farm animals;
- gambling (casino chips, playing cards, slot machines, dice used for betting);
- nudity;
- maps that show country or regional borders (a plain globe, or continents without borders, is fine);
- a broken or unreadable drawing.

Set `status: "sample"` (kept but not used until a person approves it) for:
- any icon where a finger taps, presses or swipes (touchscreen tap, button press, a visible finger on a scanner);
- a closed fist gripping an object;
- palms drawn for hygiene or as objects (clean palms, a germ on a palm, washing, gloves): not a gesture, but held
  for review;
- borderline modesty (bare shoulders, bare chest, swimwear);
- an object that could be misread as alcohol (a long-neck bottle beside food or glasses);
- a crescent moon shown with stars, or a shape that reads as a plain cross at icon size (a mast, a signpost).

Open hands holding or offering an object (a heart, coin, plant, box, medal) are fine: `approved`.
A medical plus sign (first aid, pharmacy, hospital) is a medical symbol: `approved`, but never use the word
"cross" in tags; say "medical", "first aid" or "healthcare". A plain moon in a space or night-time context is fine;
don't use the word "crescent" in tags.

If you are unsure about a regional call, choose the safer status and add `"note": "..."` explaining why.

## Banned substrings

The library test rejects any `name` or English tag containing these letters anywhere, even inside other words
(the app's `config.REGIONAL_BLOCKLIST`): `hand`, `handshake`, `thumbs`, `thumb-up`, `ok-hand`, `pointing`, `pray`,
`praying`, `church`, `mosque`, `temple`, `cross`, `crescent`, `star-of-david`, `wine`, `beer`, `cocktail`,
`champagne`, `toast`, `alcohol`, `pig`, `piggy`, `pork`, `map-borders`, `country-map`, `region-map`.
So avoid: handbook, handling, handover, handset, handbag, hands-on, secondhand, handyman, handle, merchandise,
cross-border, crossing, crosswalk, crossroads, across, red cross, spray (use "aerosol" or "mist"), toaster,
pigment, appointing, disappointing.
The validator flags these; reword (e.g. "manual" for handbook, "phone" for handset, "international" for
cross-border, "pedestrian walkway" for crosswalk, "junction" or "intersection" for crossroads, "retail goods" for
merchandise, "level rail junction" for level crossing).
