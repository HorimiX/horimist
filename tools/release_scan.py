"""Check a folder (a Horimist release, or the repository) for what must never be published with it.

    python tools/release_scan.py DIR [--repo]    # exit 1 and one line per problem

Rules: no decryption tool or key file (a path naming hactool, prod.keys or title.keys); no Python that imports a
cryptography library or sets up the AES-CTR or AES-XTS modes a Switch NCA is decrypted with; the upstream project's
name "TotK Recomp" nowhere in the texts the player reads (runtime/ui_text.c, launcher/ui/text.js,
installer/text/*.json), except inside a folder path, as the install and settings folders keep that name for
existing installs; not the upstream project's icon; no file of a suffix tools/check_content.py blocks (game files,
dumps); and a release carries NOTICE.txt at its root. tools/make_release.py runs it on the release folder before
packing; tests/release_scan_test.py runs the decryption rules on every tracked file.
"""
import argparse
import hashlib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_content import BLOCKED_SUFFIXES  # noqa: E402

OLD_NAME = 'TotK Recomp'
# runtime/totk.ico of the upstream project; Horimist has its own (launcher/icons/icon.png).
OLD_ICON_SHA256 = 'c4aca9169740b27cc574ac3fb40566147268530d0e2eb73f8bffa27176d0d279'
KEY_FILES = {'prod.keys', 'title.keys'}
CRYPTO_IMPORT = re.compile(r'^\s*(?:from|import)\s+(?:Crypto|Cryptodome|cryptography)\b', re.M)
NCA_MODES = re.compile(r'\bMODE_(?:CTR|XTS)\b|\bmodes\.(?:CTR|XTS)\b')
# The texts a player reads, as paths relative to the scanned root.
TEXT_TABLES = re.compile(r'^(?:runtime/ui_text\.c|launcher/ui/text\.js|installer/text/[^/]+\.json)$')
OLD_NAME_SHOWN = re.compile(r'(?<![\\/])' + re.escape(OLD_NAME) + r'(?![\\/])')
SKIP_DIRS = {'.git', '__pycache__', 'node_modules', 'target', '.superpowers'}


def rule_decryption_tool(rel, path):
    name = path.name.lower()
    if any('hactool' in part.lower() for part in rel.split('/')):
        return 'a hactool file (a Switch decryption tool, or what builds it)'
    if name in KEY_FILES:
        return 'a console key file'
    return None


def rule_crypto_python(rel, path):
    if path.suffix != '.py':
        return None
    text = path.read_text(encoding='utf-8', errors='replace')
    if CRYPTO_IMPORT.search(text):
        return 'Python that imports a cryptography library'
    if NCA_MODES.search(text):
        return 'Python that sets up AES-CTR or AES-XTS (NCA decryption)'
    return None


def rule_old_name(rel, path):
    if not TEXT_TABLES.match(rel):
        return None
    text = path.read_text(encoding='utf-8', errors='replace')
    count = len(OLD_NAME_SHOWN.findall(text))
    return f'the name "{OLD_NAME}" shown to players {count} time(s)' if count else None


def rule_old_icon(rel, path):
    if path.suffix.lower() != '.ico':
        return None
    return "the upstream project's icon" if hashlib.sha256(path.read_bytes()).hexdigest() == OLD_ICON_SHA256 else None


def rule_blocked_suffix(rel, path):
    if path.name.lower() in KEY_FILES:
        return None   # rule_decryption_tool names it
    return f'a {path.suffix} file (game data or dump)' if path.suffix.lower() in BLOCKED_SUFFIXES else None


DECRYPTION_RULES = (rule_decryption_tool, rule_crypto_python)
ALL_RULES = DECRYPTION_RULES + (rule_old_name, rule_old_icon, rule_blocked_suffix)


def scan_files(root, files, rules=ALL_RULES):
    """Problems of the given files under root, 'relative/path: what' each."""
    problems = []
    for path in files:
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        for rule in rules:
            why = rule(rel, path)
            if why:
                problems.append(f'{rel}: {why}')
    return problems


def walk(root):
    for path in sorted(Path(root).rglob('*')):
        if not SKIP_DIRS.intersection(path.relative_to(root).parts):
            yield path


def scan(root, release=False, rules=ALL_RULES):
    """Problems of every file under root; release also asks for NOTICE.txt at the root."""
    root = Path(root)
    problems = scan_files(root, list(walk(root)), rules)
    if release and not (root / 'NOTICE.txt').is_file():
        problems.append('NOTICE.txt: missing (the non-affiliation notice every release carries)')
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('root', type=Path)
    ap.add_argument('--repo', action='store_true', help='a git checkout: its tracked files, NOTICE.txt not required')
    args = ap.parse_args(argv)
    if args.repo:   # the tracked files only: build/ and the other ignored folders hold the game's own files
        import subprocess
        tracked = subprocess.run(['git', 'ls-files', '-z'], cwd=args.root, capture_output=True, text=True,
                                 check=True).stdout.split('\0')
        problems = scan_files(args.root.resolve(), [args.root.resolve() / t for t in tracked if t])
    else:
        problems = scan(args.root, release=True)
    for line in problems:
        print(line)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
