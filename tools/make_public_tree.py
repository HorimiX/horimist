"""Export the repository as the public Horimist tree: one fresh git repository with one commit, never pushed.

    python tools/make_public_tree.py --out DIR [--onto REPO]

Copies the tracked files (git ls-files) except the working notes that are not part of the project (EXCLUDED), then
checks the copy as CI and a release are checked: tools/check_content.py over every file (no game file, key or
generated code) and tools/release_scan.py with its release rules (no decryption tool, key file or cryptography code,
no upstream name or icon, NOTICE.txt present). Only then does it run git init and commit everything as
"Horimist <VERSION>", authored by this repository's configured user. It adds no remote; publishing is the owner's
step. DIR must not exist yet.

--onto REPO (a URL or a folder, such as https://github.com/HorimiX/horimist.git) clones the public repository's main
branch into DIR first and commits the new tree on top of its history instead of starting a fresh one: a later release
then reaches GitHub as one more commit, without rewriting what people cloned. Files the new tree no longer has are
removed. The clone's remote is dropped, so pushing stays the owner's step.
"""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import release_scan  # noqa: E402

# Working notes of the release (plans, specs, review kits of this fork), the launcher's design mockups (the early
# ones drew the key path this release removed) and upstream checkouts
EXCLUDED = ('docs/superpowers/', 'refs/', '.superpowers/', 'launcher/design/')
MESSAGE = 'Horimist ' + (ROOT / 'VERSION').read_text(encoding='ascii').strip()


def git(*args, cwd=ROOT, **kw):
    return subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True, check=True, **kw).stdout


def tracked():
    return [p for p in git('ls-files', '-z').split('\0') if p and not p.startswith(EXCLUDED)]


def export(out):
    out.mkdir(parents=True, exist_ok=True)
    files = tracked()
    for rel in files:
        src = ROOT / rel
        if src.is_file():   # a file deleted in the working tree but still tracked is left out
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out / rel)
    return files


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--onto', help='the public repository to add the commit to (URL or folder)')
    args = ap.parse_args(argv)
    out = args.out.resolve()
    if out.exists():
        sys.exit(f'{out} exists; give a new folder')
    if args.onto:
        subprocess.run(['git', 'clone', '-q', '--branch', 'main', args.onto, str(out)], check=True)
        git('remote', 'remove', 'origin', cwd=out)
        for p in out.iterdir():   # the new tree replaces the old one whole; only the history stays
            if p.name != '.git':
                shutil.rmtree(p) if p.is_dir() else p.unlink()
    files = export(out)
    problems = release_scan.scan(out, release=True)
    if problems:
        sys.exit('release scan:\n  ' + '\n  '.join(problems))
    name, email = git('config', 'user.name').strip(), git('config', 'user.email').strip()
    ident = ['-c', f'user.name={name}', '-c', f'user.email={email}', '-c', 'core.autocrlf=false']
    if not args.onto:
        git('init', '-q', '-b', 'main', cwd=out)
    git(*ident, 'add', '-A', cwd=out)
    check = subprocess.run([sys.executable, str(out / 'tools' / 'check_content.py'), '--staged'], cwd=out,
                           capture_output=True, text=True)
    if check.returncode:
        sys.exit('check_content:\n' + check.stdout + check.stderr)
    git(*ident, 'commit', '-q', '-m', MESSAGE, cwd=out)
    print(f'{out}: {len(files)} files, commit "{MESSAGE}"{" on top of " + args.onto if args.onto else ""}, no remote')
    return 0


if __name__ == '__main__':
    sys.exit(main())
