"""Write a simulated nxdumptool dump from an existing install, for the end-to-end setup runs (tests/installer_e2e.py).

    python tests/make_dump_fixture.py --install DIR --out DIR

<out>/ExeFS/ gets the install's exefs/ files (main, main.npdm, rtld, sdk, subsdk0); <out>/RomFS/ gets every file of
the install's romfs/romfs.bin, written out by romfs/index.json under its own path (the layout nxdumptool's "RomFS
section" dump writes). The image form of the same dump is the install's romfs/romfs.bin itself. Game data: write
the fixture outside the repository (it is about 17 GB) and never commit it.
"""
import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import extract  # noqa: E402


def make(install, out):
    if out.exists():
        sys.exit(f'{out} exists; give a new folder')
    start = time.monotonic()
    (out / 'ExeFS').mkdir(parents=True)
    for name in extract.EXEFS_FILES:
        shutil.copy2(install / 'exefs' / name, out / 'ExeFS' / name)
    files = json.loads((install / 'romfs' / 'index.json').read_text(encoding='utf-8'))['files']
    total = 0
    with open(install / 'romfs' / 'romfs.bin', 'rb') as image:
        for entry in files:
            path = out / 'RomFS' / entry['path']
            path.parent.mkdir(parents=True, exist_ok=True)
            image.seek(entry['offset'])
            left = entry['size']
            with open(path, 'wb') as f:
                while left:
                    chunk = image.read(min(left, 1 << 20))
                    if not chunk:
                        sys.exit(f'{entry["path"]}: romfs.bin ends early')
                    f.write(chunk)
                    left -= len(chunk)
            total += entry['size']
    print(f'{out}: {len(files)} RomFS files, {total} bytes, in {time.monotonic() - start:.0f} s')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--install', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    a = ap.parse_args()
    make(a.install, a.out)


if __name__ == '__main__':
    main()
