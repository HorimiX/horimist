"""A digest of a RomFS's files that is the same whether the RomFS is a folder or a packed image.

    python tools/romfs_digest.py --install DIR    # an install's romfs/romfs.bin read through romfs/index.json
    python tools/romfs_digest.py --folder DIR     # a RomFS folder as nxdumptool writes it

The installer checks the player's dump with it: a folder has no image hash to compare, and an image packed by us has
a different layout from the console's, so neither can be checked by the hash of the whole image. Files are taken in
the order of the UTF-8 bytes of their '/'-joined path; each adds `path + NUL + size (8 bytes, little-endian) +
contents` to one SHA-256. Prints `sha256 files bytes`.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

CHUNK = 1 << 20
# {version: {sha256, files, bytes}} of each supported update's RomFS. Kept out of expected-v*.json: installer/steps.py
# Extract.key fingerprints those files, and any change to them makes every existing install extract again.
CONTENT = Path(__file__).resolve().parent / 'data' / 'romfs-content.json'


def expected_content(version):
    """The recorded digest of an update's RomFS, {sha256, files, bytes}, or None for a version without one."""
    return json.loads(CONTENT.read_text(encoding='utf-8')).get(version)


def digest_entries(entries, progress=None):
    """(sha256 hex, file count, total bytes) of (path, size, opener) triples; opener() returns a binary stream
    positioned at the file's first byte. progress(done_bytes, total_bytes) is called after each chunk."""
    entries = sorted(entries, key=lambda entry: entry[0].encode('utf-8'))
    total = sum(size for _, size, _ in entries)
    digest, done = hashlib.sha256(), 0
    for path, size, opener in entries:
        digest.update(path.encode('utf-8') + b'\0' + size.to_bytes(8, 'little'))
        with opener() as stream:
            left = size
            while left:
                chunk = stream.read(min(CHUNK, left))
                if not chunk:
                    raise ValueError(f'{path}: file ends {left} bytes early')
                digest.update(chunk)
                left -= len(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    return digest.hexdigest(), len(entries), total


def folder_entries(root):
    """(path, size, opener) for every file under root, paths '/'-joined and relative to root."""
    root = Path(root)
    for path in root.rglob('*'):
        if path.is_file():
            yield path.relative_to(root).as_posix(), path.stat().st_size, (lambda p=path: open(p, 'rb'))


class _Range:
    """A stream over one file's bytes inside a packed image; shares nothing between files."""

    def __init__(self, image, offset):
        self.file = open(image, 'rb')
        self.file.seek(offset)

    def read(self, count):
        return self.file.read(count)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.file.close()


def indexed_entries(image, files):
    for entry in files:
        yield entry['path'], entry['size'], (lambda e=entry: _Range(image, e['offset']))


def digest_folder(root, progress=None):
    return digest_entries(list(folder_entries(root)), progress)


def digest_indexed(romfs_bin, files, progress=None):
    """The digest of an image's files, given their {path, offset, size} list (an install's index.json)."""
    return digest_entries(list(indexed_entries(Path(romfs_bin), files)), progress)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument('--install', type=Path, help='an install folder holding romfs/romfs.bin and romfs/index.json')
    where.add_argument('--folder', type=Path, help='a RomFS folder')
    args = parser.parse_args(argv)
    if args.install:
        romfs = args.install / 'romfs'
        files = json.loads((romfs / 'index.json').read_text(encoding='utf-8'))['files']
        result = digest_indexed(romfs / 'romfs.bin', files)
    else:
        result = digest_folder(args.folder)
    print(*result)
    return 0


if __name__ == '__main__':
    sys.exit(main())
