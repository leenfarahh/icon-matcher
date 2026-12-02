"""Step 3. Contact sheets of the icons to tag: every extracted icon not in <work>/drop.json.

    python -I scripts/pack_import/contact_sheets.py <work>

Writes <work>/keep.json (the icons to tag), <work>/sheets/<pack>__<n>.png (50 icons each, labeled with their file
names) and <work>/sheets/index.json (sheet -> icon keys, in reading order), which the taggers and validate_tags.py
use."""
import collections
import io
import json
import os
import sys

import resvg_py
from PIL import Image, ImageDraw, ImageFont

COLS, CW, IC, LH = 10, 134, 104, 34

work = sys.argv[1]
extract, outdir = os.path.join(work, 'extract'), os.path.join(work, 'sheets')
drop = json.load(open(os.path.join(work, 'drop.json'))) if os.path.exists(os.path.join(work, 'drop.json')) else {}
keep = [f'{pack}/{f}' for pack in sorted(os.listdir(extract)) for f in sorted(os.listdir(os.path.join(extract, pack)))
        if f'{pack}/{f}' not in drop]
json.dump(keep, open(os.path.join(work, 'keep.json'), 'w'), indent=0)
os.makedirs(outdir, exist_ok=True)
try:
    font = ImageFont.truetype('arial.ttf', 12)
except OSError:
    font = ImageFont.load_default()
by_pack = collections.OrderedDict()
for k in keep:
    by_pack.setdefault(k.split('/')[0], []).append(k.split('/', 1)[1])
index = {}
for pack, files in by_pack.items():
    for part in range(0, len(files), 50):
        chunk = files[part:part + 50]
        sheet = Image.new('RGB', (COLS * CW, -(-len(chunk) // COLS) * (IC + LH + 10) + 24), 'white')
        d = ImageDraw.Draw(sheet)
        d.text((6, 4), pack, fill='red', font=font)
        for i, f in enumerate(chunk):
            x, y = (i % COLS) * CW, 24 + (i // COLS) * (IC + LH + 10)
            s = open(os.path.join(extract, pack, f), encoding='utf-8', errors='ignore').read()
            im = Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_string=s, width=IC, height=IC)))).convert('RGBA')
            sheet.paste(Image.alpha_composite(Image.new('RGBA', im.size, 'white'), im).convert('RGB'),
                        (x + (CW - IC) // 2, y))
            label = f[:-4]
            d.text((x + 4, y + IC + 2), label[:20], fill='black', font=font)
            if len(label) > 20:
                d.text((x + 4, y + IC + 16), label[20:40], fill='black', font=font)
            d.rectangle([x, y - 2, x + CW - 1, y + IC + LH + 6], outline='#ddd')
        name = f'{pack}__{part // 50 + 1}.png'
        sheet.save(os.path.join(outdir, name))
        index[name] = [f'{pack}/{f}' for f in chunk]
json.dump(index, open(os.path.join(outdir, 'index.json'), 'w'), indent=1)
print(f'{len(keep)} icons to tag ({len(drop)} dropped) on {len(index)} sheets:')
for k, v in index.items():
    print(f'  {k[:-4]} ({len(v)})')
