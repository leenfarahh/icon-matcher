"""Step 5. Add the tagged icons to the library: icons/<id>.svg and a record each in icons/icons.json.

    python -I -X utf8 scripts/pack_import/merge.py <work> <DD/MM/YYYY>            # report only
    python -I -X utf8 scripts/pack_import/merge.py <work> <DD/MM/YYYY> --write    # write, if nothing is wrong

Reads every <work>/tags/group_<n>.json (taggers' part files are ignored) and needs a record for every icon in
<work>/keep.json. Excluded icons are left out entirely (the library test checks every record against the block list,
whatever its status). The rest go in as their status (approved or sample), style outline, family detailed, no house
picks, license empty, source "Flaticon pack <pack>.zip, added <date>".

Ids come from each record's `name`: a name new to the library and used once stays as it is; otherwise it gets the
next -NN suffix after the library's own (bill-08 -> bill-09; accounting -> accounting-02). Files are saved as
<id>.svg, since original file names clash across packs and with the library. A `pt` size on the root <svg> is
stripped (it breaks resvg and so the PNG fallback). An SVG that app.library_edit.check_svg finds unsafe or flags
(more than one color, live text, gradients, no viewBox) is left out and listed, not imported half-usable; the whole
file passes app.library_edit.validate_records (the test's rules) before anything is written; icons.json is written with
dump_records, so the diff holds additions only. Writes <work>/merge_report.json: what was added, as what, and why
anything was left out. Run pytest afterwards."""
import collections
import glob
import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from app import library_edit  # noqa: E402

PT_SIZE = re.compile(rb'(<svg\b[^>]*?\s(?:width|height)="[0-9.]+)pt"')


def main(work: Path, day: str, write: bool):
    icons = REPO / 'icons'
    records = json.loads((icons / 'icons.json').read_text(encoding='utf-8'))
    files = {p.name.lower() for p in icons.iterdir()}
    keep = json.load(open(work / 'keep.json'))
    tagged = {}
    for f in sorted(glob.glob(str(work / 'tags' / 'group_*.json'))):
        if re.fullmatch(r'group_\d+\.json', os.path.basename(f)):
            for r in json.load(open(f, encoding='utf-8')):
                tagged[r['key']] = r
    missing = [k for k in keep if k not in tagged]
    if missing:
        print(f'{len(missing)} icons have no record yet, e.g. {missing[:5]}')

    taken = {r['id'] for r in records}

    def last_number(base):
        return max((int(m.group(1)) for i in taken if (m := re.fullmatch(re.escape(base) + r'-(\d+)', i))), default=0)

    names = collections.Counter(tagged[k]['name'] for k in keep if k in tagged and tagged[k]['status'] != 'exclude')
    new, left_out = [], []
    for k in keep:
        r = tagged.get(k)
        if r is None:
            continue
        if r['status'] == 'exclude':
            left_out.append((k, r.get('reason', '')))
            continue
        base = r['name']
        if base not in taken and not last_number(base) and names[base] == 1 and f'{base}.svg' not in files:
            icon_id = base
        else:
            n = max(last_number(base), 1 if base in taken else 0) + 1
            while f'{base}-{n:02d}' in taken or f'{base}-{n:02d}.svg' in files:
                n += 1
            icon_id = f'{base}-{n:02d}'
        taken.add(icon_id)
        pack, file = k.split('/', 1)
        svg = PT_SIZE.sub(rb'\1"', PT_SIZE.sub(rb'\1"', (work / 'extract' / pack / file).read_bytes()))
        errors, warnings = library_edit.check_svg(svg)
        if errors or warnings:
            left_out.append((k, 'SVG check: ' + '; '.join(errors + warnings)))
            continue
        new.append(({
            'id': icon_id, 'file': f'{icon_id}.svg', 'status': r['status'], 'style': 'outline', 'family': 'detailed',
            'category': r['category'], 'description': r['description'].strip(),
            'description_ar': r['description_ar'].strip(),
            'tags': list(dict.fromkeys(t.strip().lower() for t in r['tags'])),
            'tags_ar': list(dict.fromkeys(t.strip() for t in r['tags_ar'])),
            'preferred_for': [], 'avoid_for': [], 'contexts': [c.strip().lower() for c in r['contexts']],
            'metaphor_strength': r['metaphor_strength'], 'pairs_with': [], 'rtl_flip': bool(r['rtl_flip']),
            'source': f'Flaticon pack {pack}.zip, added {day}', 'license': '',
        }, svg, k))

    after = records + [rec for rec, _, _ in new]
    problems = library_edit.validate_records(after, icons, new_files={rec['file'] for rec, _, _ in new})
    print(f'{len(new)} to add ({sum(rec["status"] == "sample" for rec, _, _ in new)} as sample), '
          f'{len(left_out)} left out, {len(problems)} rule problems')
    print('\n'.join(problems[:30]))
    json.dump({'added': [{'id': rec['id'], 'key': k, 'status': rec['status']} for rec, _, k in new],
               'left_out': [{'key': k, 'reason': why} for k, why in left_out]},
              open(work / 'merge_report.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if not write:
        return
    if problems or missing:
        print('nothing written: fix the problems above')
        sys.exit(1)
    for rec, svg, _ in new:
        (icons / rec['file']).write_bytes(svg)
    library_edit._write_index(icons / 'icons.json', after)
    print(f'written: {len(new)} icons; the library now has {len(after)} records. Run pytest.')


if __name__ == '__main__':
    main(Path(sys.argv[1]), sys.argv[2], '--write' in sys.argv)
