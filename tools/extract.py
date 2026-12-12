"""Install the game the player dumped into a work folder, checked against known hashes, for the tools that build it.

    python tools/extract.py --exefs DUMP/ExeFS --romfs DUMP/RomFS [--work build]

Takes the ExeFS folder (main, main.npdm, rtld, sdk, subsdk0) and the RomFS, as a folder or as one raw image, that the
player dumped from their own console with the update applied (nxdumptool). Nothing is decrypted: the update is
identified by the SHA-256 of its `main` (tools/data/expected-v*.json), the code files must match byte for byte, and
the RomFS must have the content digest recorded for that update (tools/romfs_digest.py, tools/data/romfs-content.json).
A RomFS folder is packed into romfs.bin; an image is copied (tools/romfs_read.py lists its files). Output:
<work>/extracted/v<version>/{exefs, romfs/romfs.bin, romfs/index.json}, the layout tools/build_game.py,
tools/romfs_index.py and the installer read. --exefs, --romfs and --work default to [input] exefs, romfs and
[work] dir of config.local.toml.

The installer (installer/steps.py, Extract) imports the same functions.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'tools' / 'data'
sys.path.insert(0, str(ROOT / 'tools'))
import romfs_digest  # noqa: E402
import romfs_read  # noqa: E402

EXEFS_CODE = ('main', 'sdk', 'subsdk0', 'rtld')
EXEFS_FILES = (*EXEFS_CODE, 'main.npdm')


# The embeddable Python (a ._pth file) does not put a script's directory on sys.path, so a tool that imports its
# siblings fails when started by path. installer/steps.py run_tool starts every tool through this stub: it adds the
# directory, then runs the script as __main__.
RUN_SCRIPT = ('import os, runpy, sys; p = sys.argv[1]; sys.path.insert(0, os.path.dirname(p)); sys.argv = sys.argv[1:]; '
              "runpy.run_path(p, run_name='__main__')")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def say(message):
    print(message, flush=True)


def shown(path):
    """path relative to the repository when it is below it (log lines), else as given."""
    return path.relative_to(ROOT) if path.is_relative_to(ROOT) else path


def sha256(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def load_expected():
    versions = {}
    for path in sorted(DATA.glob('expected-v*.json')):
        data = json.loads(path.read_text())
        versions[data['display_version']] = data
    return versions


def version_dir(expected):
    return 'v0' if expected['version'] == 0 else 'v' + expected['display_version'].replace('.', '')


def exefs_problems(exefs, expected):
    """Code modules must match byte for byte. main.npdm differs between dumps that a repacking tool re-signed."""
    problems = []
    for name in EXEFS_CODE:
        path = exefs / name
        if not path.is_file() or sha256(path) != expected['exefs_sha256'][name]:
            problems.append(name)
    return problems


def identify_update(exefs, versions):
    digest = sha256(exefs / 'main')
    for expected in versions.values():
        if expected['version'] and expected['exefs_sha256']['main'] == digest:
            return expected
    raise ValueError(f'Update main {digest[:16]}... matches no supported version ({", ".join(versions)})')


def report_npdm(exefs, expected):
    if sha256(exefs / 'main.npdm') != expected['exefs_sha256']['main.npdm']:
        say(f'  main.npdm differs from the reference {expected["display_version"]} dump; only the code modules are used')


def romfs_report(romfs):
    """romfs/index.json as a dict, or None when it is missing or unreadable."""
    try:
        report = json.loads((romfs / 'index.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):   # damaged on disk (a flipped bit made it unreadable): extract again
        return None
    return report if isinstance(report, dict) else None


def romfs_verified(romfs, expected):
    """Whether romfs/ holds a verified RomFS of the expected update: the console image an older setup decrypted
    (its image hash), or an image this setup packed from a dump or copied (its content digest, tools/romfs_digest.py).
    The image must still have the size index.json records; a .part file is never read."""
    report = romfs_report(romfs)
    image = romfs / 'romfs.bin'
    if report is None or not image.is_file():
        return False
    try:
        if image.stat().st_size != report.get('romfs_size'):
            return False
    except OSError:
        return False
    if report.get('romfs_sha256') == expected['romfs']['sha256'] and report.get('romfs_size') == expected['romfs']['size']:
        return True
    content = romfs_digest.expected_content(expected['display_version'])
    return bool(content) and report.get('source') in ('packed', 'image') and report.get('content_digest') == content['sha256']


def check_romfs(romfs, expected):
    require(romfs_verified(romfs, expected), f'RomFS in {shown(romfs)} does not match {expected["display_version"]}')
    report = romfs_report(romfs)
    say(f'  RomFS {expected["display_version"]}: {report["romfs_size"]:,} bytes, {len(report["files"]):,} files, '
        'verified')


# Files an operating system adds to a folder it shows or copies (macOS AppleDouble ._ files and .DS_Store, Windows
# desktop.ini and Thumbs.db): never RomFS files, so they are named for the player to delete.
SYSTEM_FILE = re.compile(r'(?:^|/)(?:\._[^/]*|\.DS_Store|desktop\.ini|Thumbs\.db)$', re.I)


class RomfsMismatch(ValueError):
    """A dumped RomFS whose files are not those of the expected update. files/size: what was found; found: the
    supported version whose file count and size match, or None; system: the paths of the files an operating system
    added (SYSTEM_FILE), when any is there; damaged: the count and size are the update's but the bytes are not."""

    def __init__(self, files, size, expected, found=None, system=(), damaged=False):
        self.files, self.size, self.expected, self.found = files, size, expected, found
        self.system, self.damaged = list(system), damaged
        super().__init__(f'RomFS has {files:,} files ({size:,} bytes), expected {expected["files"]:,} '
                         f'({expected["bytes"]:,} bytes)')


def _content_or_fail(expected):
    content = romfs_digest.expected_content(expected['display_version'])
    require(content is not None, f'no RomFS content digest for {expected["display_version"]}')
    return content


def _matching_version(files, size):
    for version, content in json.loads(romfs_digest.CONTENT.read_text(encoding='utf-8')).items():
        if isinstance(content, dict) and (content.get('files'), content.get('bytes')) == (files, size):
            return version
    return None


def check_counts(entries, content):
    """RomfsMismatch unless the (path, size, ...) entries have the update's file count and total size; files an
    operating system added are listed on it. Cheap: no file is read (installer/steps.py Check.versions)."""
    files, size = len(entries), sum(entry[1] for entry in entries)
    system = sorted(entry[0] for entry in entries if SYSTEM_FILE.search(entry[0]))
    if system or (files, size) != (content['files'], content['bytes']):
        raise RomfsMismatch(files, size, content, _matching_version(files, size), system)


_check_counts = check_counts


def _publish(dest_romfs, part, report):
    """Rename the checked .part image into place, then write index.json: an image without its index.json is never
    taken as verified, so a stop between the two packs again."""
    os.replace(part, dest_romfs / 'romfs.bin')
    tmp = dest_romfs / 'index.json.tmp'
    tmp.write_text(json.dumps(report, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    os.replace(tmp, dest_romfs / 'index.json')
    return report


def _start(dest_romfs):
    dest_romfs.mkdir(parents=True, exist_ok=True)
    for name in ('index.json', 'romfs.bin', 'romfs.bin.part', 'index.json.tmp'):
        (dest_romfs / name).unlink(missing_ok=True)
    return dest_romfs / 'romfs.bin.part'


PACK_ALIGN = 16


def packed_size(entries):
    """Bytes of the image pack_romfs_folder writes for (path, size, ...) entries: each file 16-byte aligned."""
    return sum(-(-size // PACK_ALIGN) * PACK_ALIGN for _, size, *_ in entries)


def pack_romfs_folder(src, dest_romfs, expected, progress=None):
    """Pack a dumped RomFS folder into dest_romfs/romfs.bin and its index.json, the pair runtime/romfs.c and the build
    read. Files go in content-digest order, each at a 16-byte aligned offset, into romfs.bin.part; the digest of what
    was read must equal the expected update's (RomfsMismatch otherwise, and the .part is removed) before it is renamed.
    One read of the dump, one write; the packed image's SHA-256 is computed as it is written."""
    content = _content_or_fail(expected)
    entries = sorted(romfs_digest.folder_entries(src), key=lambda entry: entry[0].encode('utf-8'))
    _check_counts(entries, content)
    part = _start(dest_romfs)
    digest, image_hash, files, offset, done = hashlib.sha256(), hashlib.sha256(), [], 0, 0
    total = content['bytes']
    try:
        with open(part, 'wb') as out:
            for path, size, opener in entries:
                pad = -offset % PACK_ALIGN
                if pad:
                    out.write(bytes(pad))
                    image_hash.update(bytes(pad))
                    offset += pad
                files.append({'path': path, 'offset': offset, 'size': size})
                digest.update(path.encode('utf-8') + b'\0' + size.to_bytes(8, 'little'))
                with opener() as f:
                    left = size
                    while left:
                        chunk = f.read(min(romfs_digest.CHUNK, left))
                        if not chunk:
                            raise RomfsMismatch(len(entries), total, content)   # a file shrank while packing
                        digest.update(chunk)
                        image_hash.update(chunk)
                        out.write(chunk)
                        left -= len(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, total)
                offset += size
            pad = -offset % PACK_ALIGN
            out.write(bytes(pad))
            image_hash.update(bytes(pad))
            offset += pad
        if digest.hexdigest() != content['sha256']:
            raise RomfsMismatch(len(entries), total, content, damaged=True)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return _publish(dest_romfs, part, dict(status='pass', romfs_size=offset, romfs_sha256=image_hash.hexdigest(),
                                           files=files, source='packed', content_digest=content['sha256']))


def adopt_romfs_image(image, dest_romfs, expected, progress=None):
    """Copy a dumped raw RomFS image to dest_romfs/romfs.bin and index it with tools/romfs_read.py. The copy is read
    back for the index and the content digest, so what is checked is what the game will read."""
    content = _content_or_fail(expected)
    image = Path(image)
    listed = romfs_read.read_index(image)
    _check_counts([(e['path'], e['size']) for e in listed], content)
    part = _start(dest_romfs)
    try:
        total = image.stat().st_size
        image_hash, done = hashlib.sha256(), 0
        with open(image, 'rb') as src, open(part, 'wb') as out:
            while chunk := src.read(romfs_digest.CHUNK):
                image_hash.update(chunk)
                out.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total * 2)
        files = romfs_read.read_index(part)
        found = romfs_digest.digest_indexed(part, files, progress and (lambda d, t: progress(total + d, total * 2)))
        if found[0] != content['sha256']:
            raise RomfsMismatch(found[1], found[2], content, damaged=True)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return _publish(dest_romfs, part, dict(status='pass', romfs_size=done, romfs_sha256=image_hash.hexdigest(),
                                           files=files, source='image', content_digest=content['sha256']))


def verify_romfs_full(romfs, expected, progress=None):
    """Read the whole installed image again: its image hash for a console image, its content digest otherwise."""
    report = romfs_report(romfs)
    if report is None:
        return False
    image = romfs / 'romfs.bin'
    if report.get('source') in ('packed', 'image'):
        content = romfs_digest.expected_content(expected['display_version'])
        return bool(content) and romfs_digest.digest_indexed(image, report['files'], progress)[0] == content['sha256']
    h, total, done = hashlib.sha256(), image.stat().st_size, 0
    with open(image, 'rb') as f:
        while chunk := f.read(8 << 20):
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return h.hexdigest() == expected['romfs']['sha256']


def install_dump(exefs, romfs, extracted, versions, progress=None):
    """Copy a dump's ExeFS and pack or copy its RomFS into extracted/v<version>/; returns the expected json used."""
    require((exefs / 'main').is_file(), f'{exefs} holds no main: choose the dumped ExeFS folder')
    expected = identify_update(exefs, versions)
    out = extracted / version_dir(expected)
    problems = exefs_problems(exefs, expected)
    require(not problems, f'Update {expected["display_version"]}: {", ".join(problems)} differ')
    say(f'  ExeFS {expected["display_version"]}: main, sdk, subsdk0, rtld match')
    report_npdm(exefs, expected)
    (out / 'exefs').mkdir(parents=True, exist_ok=True)
    for name in EXEFS_FILES:
        shutil.copy2(exefs / name, out / 'exefs' / name)
    if not romfs_verified(out / 'romfs', expected):
        say('  packing the RomFS folder' if romfs.is_dir() else '  copying the RomFS image')
        (pack_romfs_folder if romfs.is_dir() else adopt_romfs_image)(romfs, out / 'romfs', expected, progress)
    check_romfs(out / 'romfs', expected)
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', type=Path, default=ROOT / 'config.local.toml')
    parser.add_argument('--exefs', type=Path, help='the dumped ExeFS folder (default: input.exefs of the config)')
    parser.add_argument('--romfs', type=Path, help='the dumped RomFS folder or image (default: input.romfs)')
    parser.add_argument('--work', type=Path, help='output directory with extracted/ (default: work.dir of the config, '
                                                  'else build)')
    args = parser.parse_args()
    config = {}
    if not (args.exefs and args.romfs and args.work):
        config = tomllib.loads(args.config.read_text(encoding='utf-8'))
    given = config.get('input', {})
    exefs = args.exefs or Path(given['exefs'])
    romfs = args.romfs or Path(given['romfs'])
    work = args.work or ROOT / config.get('work', {}).get('dir', 'build')
    say(f'Dump {exefs}')
    install_dump(exefs, romfs, work / 'extracted', load_expected())


if __name__ == '__main__':
    try:
        main()
    except ValueError as error:
        sys.exit(f'error: {error}')
