"""Step 1. Extract the svg/ folder of each icon-pack zip downloaded on one day.

    python -I scripts/pack_import/extract_svgs.py <downloads> <work> <YYYY-MM-DD>

Only zips whose modified date is that day are read; a byte-identical zip (a second download, "name (1).zip") is
extracted once. Each pack lands in <work>/extract/<pack>/. Then a profile per pack: count, multicolor files, strokes,
gradients and root size units (a `pt` size breaks resvg; see merge.py). The zips are untrusted: only the svg/ folder
is written, file names are checked, nothing is run."""
import collections
import datetime
import hashlib
import os
import re
import sys
import zipfile

COLOR = re.compile(r'(?:fill|stroke|stop-color)\s*[:=]\s*["\']?(#[0-9a-fA-F]{3,6}|rgb\([^)]*\)|[a-z]+)', re.I)


def extract(downloads: str, work: str, day: datetime.date):
    zips = sorted(f for f in os.listdir(downloads) if f.lower().endswith('.zip')
                  and datetime.date.fromtimestamp(os.path.getmtime(os.path.join(downloads, f))) == day)
    print(f'zips dated {day}: {len(zips)}')
    seen, total = {}, 0
    for z in zips:
        path = os.path.join(downloads, z)
        digest = hashlib.sha256(open(path, 'rb').read()).hexdigest()
        if digest in seen:
            print(f'  skip {z}: identical to {seen[digest]}')
            continue
        seen[digest] = z
        pack = os.path.splitext(z)[0].replace(' (1)', '')
        dest = os.path.join(work, 'extract', pack)
        os.makedirs(dest, exist_ok=True)
        n, other = 0, []
        with zipfile.ZipFile(path) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                parts = re.split(r'[\\/]', info.filename)
                if len(parts) >= 2 and parts[-2] == 'svg' and parts[-1].lower().endswith('.svg'):
                    name = parts[-1]
                    if not name or name.startswith('.') or '..' in name:
                        continue
                    with zf.open(info) as src, open(os.path.join(dest, name), 'wb') as dst:
                        dst.write(src.read())
                    n += 1
                elif info.filename.lower().endswith('.svg') and '/font/' not in info.filename.replace('\\', '/'):
                    other.append(info.filename)
        total += n
        print(f'  {pack}: {n} svgs' + (f'  (other SVGs, not extracted: {", ".join(other[:5])})' if other else ''))
    print(f'total: {total}')


def profile(work: str):
    root = os.path.join(work, 'extract')
    for pack in sorted(os.listdir(root)):
        files = sorted(os.listdir(os.path.join(root, pack)))
        units, multi, stroke, grad = collections.Counter(), 0, 0, 0
        for f in files:
            s = open(os.path.join(root, pack, f), encoding='utf-8', errors='ignore').read()
            colors = {c.lower() for c in COLOR.findall(s)} - {'none', 'currentcolor'}
            multi += len(colors) > 1
            stroke += bool(re.search(r'stroke-width|stroke\s*[:=]', s))
            grad += 'Gradient' in s
            if m := re.search(r'<svg[^>]*\swidth="([0-9.]+)([a-z%]*)"', s):
                units[m.group(2) or 'px'] += 1
        print(f'  {pack:45s} n={len(files):3d} multicolor={multi:3d} stroke={stroke:3d} gradient={grad:2d} '
              f'units={dict(units)}')


if __name__ == '__main__':
    downloads, work, day = sys.argv[1], sys.argv[2], datetime.date.fromisoformat(sys.argv[3])
    extract(downloads, work, day)
    print('profile:')
    profile(work)
