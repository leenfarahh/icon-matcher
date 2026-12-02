"""For taggers: check a tagging file against the brief (TAGGING_BRIEF.md) before it is merged.

    python -I -X utf8 scripts/pack_import/validate_tags.py <work> <tags.json> <sheet> [<sheet> ...]

Sheets are names from <work>/sheets/index.json, with or without .png. Prints OK and the status counts, or every
problem (exit code 1). The banned substrings are the app's own regional block list (config.REGIONAL_BLOCKLIST), so
nothing that passes here fails the library test for it."""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.config import REGIONAL_BLOCKLIST  # noqa: E402

CATEGORIES = set("finance operations general data people technology business places documents communication nature "
                 "education energy transport agriculture security marketing media health governance mining retail "
                 "food science fashion furniture".split())
NAME = re.compile(r"[a-z]+(-[a-z]+)*")
ARABIC = re.compile(r"[؀-ۿ]")
MARKS = re.compile(r"[ؐ-ًؚ-ٰٟـ]")   # diacritics and tatweel


def check(recs: list, want: list) -> list[str]:
    errors, seen = [], {}
    for r in recs:
        k = r.get('key')
        if k not in want:
            errors.append(f'{k}: not a key of these sheets')
            continue
        if k in seen:
            errors.append(f'{k}: appears twice')
        seen[k] = r
        status = r.get('status')
        if status not in ('approved', 'sample', 'exclude'):
            errors.append(f'{k}: status must be approved, sample or exclude')
            continue
        if status == 'exclude':
            if not r.get('reason'):
                errors.append(f'{k}: exclude needs a reason')
            continue
        name = r.get('name') or ''
        if not NAME.fullmatch(name):
            errors.append(f'{k}: name must be lowercase words joined by hyphens, no digits ({name!r})')
        if r.get('category') not in CATEGORIES:
            errors.append(f'{k}: category {r.get("category")!r} is not in the list')
        if not (r.get('description') or '').strip():
            errors.append(f'{k}: missing description')
        if not ARABIC.search(r.get('description_ar') or ''):
            errors.append(f'{k}: description_ar must be Arabic')
        tags = r.get('tags') if isinstance(r.get('tags'), list) else []
        if not 4 <= len(tags) <= 6:
            errors.append(f'{k}: tags must be a list of 4 to 6')
        if any(not isinstance(t, str) or not t or t != t.lower().strip() for t in tags):
            errors.append(f'{k}: tags must be lowercase, non-empty')
        tags_ar = r.get('tags_ar')
        if not isinstance(tags_ar, list) or not 3 <= len(tags_ar) <= 5 or not all(ARABIC.search(t) for t in tags_ar):
            errors.append(f'{k}: tags_ar must be a list of 3 to 5 Arabic tags')
        elif any(MARKS.search(t) for t in tags_ar) or MARKS.search(r.get('description_ar') or ''):
            errors.append(f'{k}: remove Arabic diacritics and tatweel')
        if not isinstance(r.get('contexts'), list) or not 1 <= len(r['contexts']) <= 3:
            errors.append(f'{k}: contexts must be a list of 1 to 3')
        if r.get('metaphor_strength') not in ('strong', 'weak'):
            errors.append(f'{k}: metaphor_strength must be strong or weak')
        if not isinstance(r.get('rtl_flip'), bool):
            errors.append(f'{k}: rtl_flip must be true or false')
        hits = sorted({b for b in REGIONAL_BLOCKLIST for v in [name, *tags] if b in str(v).lower()})
        if hits:
            errors.append(f'{k}: name or tags contain banned substrings {hits}: reword')
    return errors + [f'{k}: missing record' for k in want if k not in seen]


if __name__ == '__main__':
    work, out, sheets = sys.argv[1], sys.argv[2], sys.argv[3:]
    index = json.load(open(os.path.join(work, 'sheets', 'index.json')))
    want = []
    for sheet in sheets:
        sheet = sheet if sheet.endswith('.png') else sheet + '.png'
        if sheet not in index:
            sys.exit(f'unknown sheet {sheet}')
        want += index[sheet]
    try:
        recs = json.load(open(out, encoding='utf-8'))
    except (OSError, ValueError) as e:
        sys.exit(f'cannot read {out}: {e}')
    if errors := check(recs, want):
        print(f'{len(errors)} errors')
        print('\n'.join(errors[:80]))
        sys.exit(1)
    print('OK', len(recs), 'records', {s: sum(r['status'] == s for r in recs) for s in ('approved', 'sample', 'exclude')})
