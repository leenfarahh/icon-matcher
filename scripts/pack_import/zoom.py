"""For taggers: render some icons large, side by side, to see a detail the contact sheet hides.

    python -I scripts/pack_import/zoom.py <work> "<pack>/<file>.svg" [...]

Prints the path of the PNG it wrote (in <work>/zoom/)."""
import hashlib
import io
import os
import sys

import resvg_py
from PIL import Image

work, keys, size = sys.argv[1], sys.argv[2:], 300
sheet = Image.new('RGB', (len(keys) * (size + 20), size + 20), 'white')
for i, k in enumerate(keys):
    s = open(os.path.join(work, 'extract', *k.split('/')), encoding='utf-8', errors='ignore').read()
    im = Image.open(io.BytesIO(bytes(resvg_py.svg_to_bytes(svg_string=s, width=size, height=size)))).convert('RGBA')
    sheet.paste(Image.alpha_composite(Image.new('RGBA', im.size, 'white'), im).convert('RGB'), (i * (size + 20) + 10, 10))
os.makedirs(os.path.join(work, 'zoom'), exist_ok=True)
out = os.path.join(work, 'zoom', hashlib.md5('|'.join(keys).encode()).hexdigest()[:10] + '.png')
sheet.save(out)
print(out)
