"""Step 2. Find duplicates of the new icons, among themselves and against the library, by rendering them.

    python -I scripts/pack_import/find_duplicates.py <work> <repo>/icons

Every new and library icon is rendered, cropped to its drawing and scaled to 64x64. Two scores per pair:
- sharp: correlation of the bitmaps; above 0.995 the drawings are pixel-identical (the pack is already in);
- blur: correlation after a heavy blur, also against the mirror image, which catches the same drawing at another
  stroke weight (a pixel diff misses it).
Writes <work>/drop.json with the pixel-identical copies, and side-by-side sheets of every other close pair to check
by eye: <work>/pairs/strict_NN.png (sharp > 0.80 or blur > 0.95) and loose_NN.png (blur 0.90-0.95). Most close pairs
are deliberate variants (same base drawing, another badge or number; a left and a right turn): keep those. Add the
real duplicates to drop.json by hand ({"<pack>/<file>.svg": "why"}) before step 3."""
import collections
import io
import json
import os
import re
import sys

import numpy as np
import resvg_py
from PIL import Image, ImageDraw, ImageFilter, ImageFont

N = 64
UNIT = re.compile(r'(<svg[^>]*?\s(?:width|height)="[0-9.]+)(pt|px|mm|cm|in)"')


def svg_text(path):
    s = open(path, encoding='utf-8', errors='ignore').read()
    return UNIT.sub(r'\1"', UNIT.sub(r'\1"', s))


def normalized(path):
    png = bytes(resvg_py.svg_to_bytes(svg_string=svg_text(path), width=256, height=256))
    a = np.array(Image.open(io.BytesIO(png)).convert('RGBA'))[:, :, 3]
    ys, xs = np.nonzero(a > 20)
    if len(xs) == 0:
        return np.zeros((N, N), np.uint8)
    crop = Image.fromarray(a[ys.min():ys.max() + 1, xs.min():xs.max() + 1])
    w, h = crop.size
    sq = Image.new('L', (max(w, h),) * 2, 0)
    sq.paste(crop, ((max(w, h) - w) // 2, (max(w, h) - h) // 2))
    return np.array(sq.resize((N, N), Image.LANCZOS))


def unit(m):
    m = m.reshape(len(m), -1)
    m = m - m.mean(1, keepdims=True)
    return m / (np.linalg.norm(m, axis=1, keepdims=True) + 1e-9)


def blur(a):
    return np.array(Image.fromarray((a * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(3)), np.float32) / 255


def pair_sheets(pairs, paths, out_prefix, per=40):
    try:
        font = ImageFont.truetype('arial.ttf', 11)
    except OSError:
        font = ImageFont.load_default()
    cell, label, cols = 90, 26, 4
    pw = cell * 2 + 20

    def img(name):
        png = bytes(resvg_py.svg_to_bytes(svg_string=svg_text(paths[name]), width=cell - 10, height=cell - 10))
        im = Image.open(io.BytesIO(png)).convert('RGBA')
        return Image.alpha_composite(Image.new('RGBA', im.size, 'white'), im).convert('RGB')

    def short(name):
        if '/' in name:
            pack, f = name.split('/', 1)
            return pack.split('-', 1)[-1][:14] + '/' + f[:-4][:16]
        return 'LIB:' + name[:22]

    for k in range(0, len(pairs), per):
        chunk = pairs[k:k + per]
        sheet = Image.new('RGB', (cols * pw, -(-len(chunk) // cols) * (cell + label + 14)), 'white')
        d = ImageDraw.Draw(sheet)
        for i, p in enumerate(chunk):
            x, y = (i % cols) * pw, (i // cols) * (cell + label + 14)
            d.text((x + 4, y + 1), f"#{k + i + 1}  s={p['sharp']:.2f} b={p['blur']:.2f} m={p['blur_mirror']:.2f}",
                   fill='red', font=font)
            sheet.paste(img(p['a']), (x + 5, y + 14))
            sheet.paste(img(p['b']), (x + cell + 5, y + 14))
            d.text((x + 4, y + cell + 6), short(p['a']), fill='black', font=font)
            d.text((x + 4, y + cell + 18), short(p['b']), fill='blue', font=font)
        sheet.save(f'{out_prefix}_{k // per + 1:02d}.png')


def main(work, icons):
    paths, kinds = {}, {}
    extract = os.path.join(work, 'extract')
    for pack in sorted(os.listdir(extract)):
        for f in sorted(os.listdir(os.path.join(extract, pack))):
            paths[f'{pack}/{f}'], kinds[f'{pack}/{f}'] = os.path.join(extract, pack, f), 'new'
    records = json.load(open(os.path.join(icons, 'icons.json'), encoding='utf-8'))
    for r in records:
        paths[r['id']], kinds[r['id']] = os.path.join(icons, r['file']), 'lib'
    names = list(paths)
    imgs = np.stack([normalized(paths[n]) for n in names]).astype(np.float32) / 255
    sharp = unit(imgs)
    soft = unit(np.stack([blur(a) for a in imgs]))
    soft_m = unit(np.stack([blur(a[:, ::-1]) for a in imgs]))
    S, B, BM = sharp @ sharp.T, soft @ soft.T, soft @ soft_m.T

    strict, loose = [], []
    for i, a in enumerate(names):
        if kinds[a] != 'new':
            continue
        for j, b in enumerate(names):
            if j == i or (kinds[b] == 'new' and j < i):
                continue
            p = {'a': a, 'b': b, 'sharp': round(float(S[i, j]), 3), 'blur': round(float(B[i, j]), 3),
                 'blur_mirror': round(float(BM[i, j]), 3)}
            if p['sharp'] > 0.80 or p['blur'] > 0.95 or p['blur_mirror'] > 0.95:
                strict.append(p)
            elif max(p['blur'], p['blur_mirror']) > 0.90:
                loose.append(p)

    source = {r['id']: r.get('source') or '(first library load)' for r in records}
    identical = [p for p in strict if p['sharp'] > 0.995]
    drop = {}
    for p in identical:   # a copy of a library icon, or the later of two identical new ones
        if kinds[p['b']] == 'lib':
            drop[p['a']] = f"same as library icon {p['b']}"
        else:
            drop[max(p['a'], p['b'])] = f"same as {min(p['a'], p['b'])}"
    json.dump(drop, open(os.path.join(work, 'drop.json'), 'w'), indent=1)
    by_pack = collections.Counter((p['a'].split('/')[0], source.get(p['b'], 'new')) for p in identical)
    print(f'{len(paths)} rendered; {len(drop)} pixel-identical copies written to drop.json')
    for (pack, src), n in sorted(by_pack.items()):
        print(f'  {n:3d}  {pack}  ==  {src}')

    strict = [p for p in strict if p['sharp'] <= 0.995]
    loose = [p for p in loose if p['a'] not in drop and p['b'] not in drop]
    strict.sort(key=lambda p: -max(p['sharp'], p['blur'] - 0.1, p['blur_mirror'] - 0.1))
    loose.sort(key=lambda p: -max(p['blur'], p['blur_mirror']))
    os.makedirs(os.path.join(work, 'pairs'), exist_ok=True)
    pair_sheets(strict, paths, os.path.join(work, 'pairs', 'strict'))
    pair_sheets(loose, paths, os.path.join(work, 'pairs', 'loose'), per=48)
    json.dump({'strict': strict, 'loose': loose}, open(os.path.join(work, 'pairs', 'pairs.json'), 'w'), indent=0)
    print(f'to check by eye: {len(strict)} close pairs (pairs/strict_*.png), {len(loose)} looser (pairs/loose_*.png)')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
