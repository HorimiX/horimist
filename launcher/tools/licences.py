"""Checks the licences of the Rust crates linked into horimist.exe, and writes their notices for a release.

    python launcher/tools/licences.py              check: exit 1 when a crate's licence is not one we accept
    python launcher/tools/licences.py --out FILE   check, then write every crate with its licence texts to FILE

The crates are the ones `cargo metadata` resolves for the Windows target, followed from the launcher through normal
dependencies only: build scripts, proc-macros and dev-dependencies run on the build machine and are not in the exe.
Licence texts are read from each crate's own files in the local cargo registry, so `cargo build` (or `cargo fetch`)
must have run once; nothing is downloaded.

Accepted: the permissive licences of THIRD_PARTY_NOTICES.md and MPL-2.0. MPL-2.0 is copyleft per file: the crates
under it are used unmodified, their source stays on crates.io, and the notices file says where. Anything else (GPL,
LGPL, AGPL, an unknown or missing licence) fails the check, so a new dependency cannot slip in unnoticed.
"""
import argparse
import hashlib
import json
import pathlib
import re
import subprocess
import sys

LAUNCHER = pathlib.Path(__file__).resolve().parent.parent
TARGET = 'x86_64-pc-windows-msvc'
PERMISSIVE = ['MIT', 'Apache-2.0', 'BSD-3-Clause', 'BSD-2-Clause', 'ISC', 'Zlib', 'Unicode-3.0', 'Unicode-DFS-2016',
              'Unlicense', 'CC0-1.0', 'MIT-0', '0BSD', 'BSL-1.0']
WEAK_COPYLEFT = ['MPL-2.0']
TEXT_FILE = re.compile(r'^(licen[cs]e|copying|notice|copyright)', re.I)

# Linked into the exe without being a crate of their own; THIRD_PARTY_NOTICES.md has the same rows.
EXTRA = [
    ('Rust standard library', 'MIT OR Apache-2.0', 'https://github.com/rust-lang/rust',
     'Compiled into every Rust program.'),
    ('Microsoft WebView2 SDK loader (WebView2LoaderStatic.lib)', 'BSD-3-Clause (Microsoft)',
     'https://www.nuget.org/packages/Microsoft.Web.WebView2',
     'Linked statically by webview2-com-sys. Copyright (C) Microsoft Corporation. Its licence is the LICENSE.txt of '
     'the Microsoft.Web.WebView2 NuGet package; the release copies that file next to this one.'),
    ('Microsoft Visual C++ runtime (vcruntime)', 'Visual Studio redistributable code', 'https://visualstudio.microsoft.com/license-terms/',
     'Linked statically by tauri-build; the Universal C Runtime is part of Windows and is not shipped.'),
]


def tokens(expr):
    expr = expr.replace('/', ' OR ')
    return re.findall(r'\(|\)|[A-Za-z0-9.+-]+', expr)


def parse(toks):
    """SPDX expression to a tree: ('or'|'and', [children]) or a licence id. WITH exceptions keep the base id."""
    def alt(i):
        node, i = conj(i)
        items = [node]
        while i < len(toks) and toks[i].upper() == 'OR':
            node, i = conj(i + 1)
            items.append(node)
        return (items[0] if len(items) == 1 else ('or', items)), i

    def conj(i):
        node, i = atom(i)
        items = [node]
        while i < len(toks) and toks[i].upper() == 'AND':
            node, i = atom(i + 1)
            items.append(node)
        return (items[0] if len(items) == 1 else ('and', items)), i

    def atom(i):
        if toks[i] == '(':
            node, i = alt(i + 1)
            return node, i + 1
        node = toks[i]
        i += 1
        if i < len(toks) and toks[i].upper() == 'WITH':
            i += 2
        return node, i

    node, _ = alt(0)
    return node


def choose(node):
    """The licence ids we take under node, preferring permissive ones; None when no choice is acceptable."""
    if isinstance(node, str):
        return [node] if node in PERMISSIVE + WEAK_COPYLEFT else None
    kind, items = node
    picks = [choose(n) for n in items]
    if kind == 'and':
        return None if any(p is None for p in picks) else [x for p in picks for x in p]
    ok = [p for p in picks if p is not None]
    ok.sort(key=lambda p: any(x in WEAK_COPYLEFT for x in p))
    return ok[0] if ok else None


def linked_crates():
    meta = json.loads(subprocess.run(['cargo', 'metadata', '--format-version', '1', '--filter-platform', TARGET],
                                     cwd=LAUNCHER, capture_output=True, check=True).stdout)
    packages = {p['id']: p for p in meta['packages']}
    nodes = {n['id']: n for n in meta['resolve']['nodes']}
    root = meta['resolve']['root']
    seen, stack = set(), [root]
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        for dep in nodes[pid]['deps']:
            if not any(k['kind'] is None for k in dep['dep_kinds']):
                continue
            if any('proc-macro' in t['kind'] for t in packages[dep['pkg']]['targets']):
                continue
            stack.append(dep['pkg'])
    seen.discard(root)
    return sorted((packages[p] for p in seen), key=lambda p: (p['name'], p['version']))


def texts(package):
    folder = pathlib.Path(package['manifest_path']).parent
    files = [f for f in sorted(folder.iterdir()) if f.is_file() and TEXT_FILE.match(f.name)]
    if package.get('license_file'):
        extra = folder / package['license_file']
        if extra.is_file() and extra not in files:
            files.append(extra)
    return [(f.name, f.read_text(encoding='utf-8', errors='replace').strip()) for f in files]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--out', type=pathlib.Path, help='write the notices of every linked crate to this file')
    args = ap.parse_args()

    crates = linked_crates()
    bad, rows = [], []
    for p in crates:
        expr = p.get('license')
        picked = choose(parse(tokens(expr))) if expr else None
        if picked is None:
            bad.append(f"{p['name']} {p['version']}: {expr or 'no licence field (' + str(p.get('license_file')) + ')'}")
        rows.append((p, expr, picked))
    mpl = [f"{p['name']} {p['version']}" for p, _, picked in rows if picked and any(x in WEAK_COPYLEFT for x in picked)]
    print(f'{len(crates)} crates linked into horimist.exe; {len(bad)} with a licence we do not accept')
    if mpl:
        print('MPL-2.0, used unmodified: ' + ', '.join(mpl))
    for line in bad:
        print('  not accepted: ' + line)
    if bad:
        return 1
    if args.out:
        write(args.out, rows)
        print(f'wrote {args.out}')
    return 0


def write(out, rows):
    shown, lines = {}, []
    # The non-affiliation notice first (the repository's NOTICE.txt, its first paragraph), then the notices
    notice = (LAUNCHER.parent / 'NOTICE.txt').read_text(encoding='utf-8').split('\n\n')[0].splitlines()
    lines += notice + ['']
    lines += ['Horimist: third-party notices', '',
              'horimist.exe contains the Rust crates below and the components after them. Each entry gives the licence',
              'we use it under; where the crate ships its licence files, their text follows, once per distinct text.',
              'The source of every crate is on https://crates.io under the same name and version.', '']
    for name, licence, url, note in EXTRA:
        lines += [f'== {name}', f'Licence: {licence}', f'Source: {url}', note, '']
    for p, expr, picked in rows:
        lines.append(f"== {p['name']} {p['version']}")
        lines.append(f"Licence: {expr}" + (f"  (used under {' AND '.join(picked)})" if 'OR' in expr.upper() or '/' in expr else ''))
        if p.get('repository'):
            lines.append(f"Source: {p['repository']}")
        if any(x in WEAK_COPYLEFT for x in picked):
            lines.append(f"Used unmodified. Its source: https://crates.io/crates/{p['name']}/{p['version']}")
        found = texts(p)
        if not found:
            lines.append('The crate ships no licence file; the standard text of its licence applies (see another entry '
                         'under the same licence, or https://spdx.org/licenses/).')
        for fname, text in found:
            digest = hashlib.sha256(text.encode()).hexdigest()[:12]
            if digest in shown:
                lines.append(f'{fname}: same text as in {shown[digest]}.')
            else:
                shown[digest] = f"{p['name']} {p['version']} ({fname})"
                lines += [f'--- {fname}', text, '---']
        lines.append('')
    out.write_text('\n'.join(lines), encoding='utf-8', newline='\n')


if __name__ == '__main__':
    sys.exit(main())
