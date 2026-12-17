"""tools/release_scan.py: what must never be in the repository or a Horimist release.

    python tests/release_scan_test.py
"""
import subprocess
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import release_scan  # noqa: E402


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'NOTICE.txt').write_text('Horimist is an unofficial fan project.\n')

    def write(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        (path.write_bytes if isinstance(data, bytes) else path.write_text)(data)

    def test_clean_tree(self):
        self.write('installer/text/en.json', '{"ui.title": "Horimist setup", "x": "Games\\\\TotK Recomp\\\\rc"}')
        self.write('tools/ok.py', 'import hashlib\n')
        self.assertEqual(release_scan.scan(self.root, release=True), [])

    def test_scan_flags_each_rule(self):
        offenders = {
            'bin/hactool.exe': b'MZ',
            'keys/prod.keys': 'header_key = 00\n',
            'keys/title.keys': '00 = 00\n',
            'tools/a.py': 'from cryptography.hazmat.primitives.ciphers import Cipher\n',
            'tools/b.py': 'from Crypto.Cipher import AES\n',
            'tools/c.py': 'cipher = AES.new(key, AES.MODE_' + 'CTR)\n',   # split: this file is scanned too
            'runtime/ui_text.c': 'const char *t = "TotK Recomp %s";\n',
            'launcher/ui/text.js': "export const TEXT = {en: {name: 'TotK Recomp'}};\n",
            'installer/text/fr.json': '{"ui.title": "Installation de TotK Recomp"}',
            'runtime/totk.ico': b'',   # replaced below by the old icon's bytes
            'dump/game.nsp': b'x',
        }
        # The icon of the upstream project, as this repository had it before the Horimist icon.
        offenders['runtime/totk.ico'] = subprocess.run(['git', 'show', '4bb2dad:runtime/totk.ico'], cwd=ROOT,
                                                       capture_output=True, check=True).stdout
        for rel, data in offenders.items():
            self.write(rel, data)
        (self.root / 'NOTICE.txt').unlink()
        problems = release_scan.scan(self.root, release=True)
        for rel in offenders:
            self.assertEqual(len([p for p in problems if p.startswith(rel + ':')]), 1, (rel, problems))
        self.assertEqual(len([p for p in problems if p.startswith('NOTICE.txt:')]), 1, problems)
        self.assertEqual(len(problems), len(offenders) + 1, problems)

    def test_cli_exit_code(self):
        self.write('bin/hactool', b'x')
        r = subprocess.run([sys.executable, str(ROOT / 'tools' / 'release_scan.py'), str(self.root)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn('hactool', r.stdout)

    def test_repo_is_clean_of_decryption(self):
        tracked = subprocess.run(['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        files = [ROOT / line for line in tracked.splitlines() if line]
        problems = release_scan.scan_files(ROOT, files, rules=release_scan.DECRYPTION_RULES)
        self.assertEqual(problems, [])


    def test_repo_has_no_old_name(self):
        tracked = subprocess.run(['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        files = [ROOT / line for line in tracked.splitlines() if line]
        problems = release_scan.scan_files(ROOT, files, rules=(release_scan.rule_old_name, release_scan.rule_old_icon))
        self.assertEqual(problems, [])

    NOTICE = ('Horimist is an unofficial fan project. It is not affiliated with, endorsed or sponsored by Nintendo. The '
              'Legend of Zelda and Tears of the Kingdom are trademarks of Nintendo. Horimist contains no game code or '
              'data: it works only with your own copy of the game, dumped from your own console.')

    def test_release_needs_notice(self):
        """A release folder without NOTICE.txt fails the scan; the repository's NOTICE.txt (which make_release.py copies
        to the release root) carries the spec's text, and the README opens with it."""
        self.assertEqual(release_scan.scan(self.root, release=True), [])
        (self.root / 'NOTICE.txt').unlink()
        self.assertEqual([p.split(':')[0] for p in release_scan.scan(self.root, release=True)], ['NOTICE.txt'])
        first = (ROOT / 'NOTICE.txt').read_text(encoding='utf-8').split('\n\n')[0]   # then the licence pointer
        self.assertEqual(' '.join(first.split()), self.NOTICE)
        self.assertIn(self.NOTICE, ' '.join((ROOT / 'README.md').read_text(encoding='utf-8').split()[:120]))
        self.assertIn("'NOTICE.txt'", (ROOT / 'tools' / 'make_release.py').read_text(encoding='utf-8'))

    def test_notice_in_every_language(self):
        """The setup's 12 catalogs and the launcher's two languages carry the notice; the English ones are the spec's."""
        import json
        import re
        for f in sorted((ROOT / 'installer' / 'text').glob('*.json')):
            text = json.loads(f.read_text(encoding='utf-8')).get('ui.fan_notice', '')
            self.assertIn('Nintendo', text, f.name)
            if f.stem == 'en':
                self.assertEqual(text, self.NOTICE)
        js = (ROOT / 'launcher' / 'ui' / 'text.js').read_text(encoding='utf-8')
        found = re.findall(r"^\s*fan_notice: '((?:[^'\\]|\\.)*)',$", js, re.M)
        self.assertEqual(len(found), 2, found)
        self.assertEqual(found[0], self.NOTICE)
        self.assertIn('Nintendo', found[1])

    def test_public_tree_clean(self):
        """tools/make_public_tree.py exports the tracked files without the working notes into a fresh repository of
        one commit; the scan finds nothing there and no docs/superpowers is left."""
        out = self.root / 'public'
        r = subprocess.run([sys.executable, str(ROOT / 'tools' / 'make_public_tree.py'), '--out', str(out)],
                           capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((out / 'docs' / 'superpowers').exists())
        self.assertTrue((out / 'NOTICE.txt').is_file())
        self.assertEqual(release_scan.scan(out, release=True), [])
        log = subprocess.run(['git', 'log', '--format=%s'], cwd=out, capture_output=True, text=True, check=True).stdout
        version = (ROOT / 'VERSION').read_text(encoding='ascii').strip()
        self.assertEqual(log.splitlines(), [f'Horimist {version}'])
        remotes = subprocess.run(['git', 'remote'], cwd=out, capture_output=True, text=True, check=True).stdout
        self.assertEqual(remotes.strip(), '')

    def test_public_tree_onto_history(self):
        """--onto clones the public repository and commits the new tree on top of its history: the old commit stays,
        a file the new tree no longer has goes, and the clone keeps no remote."""
        base = self.root / 'base'
        base.mkdir()
        git = lambda *a, cwd=base: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *a], cwd=cwd,
                                                  capture_output=True, text=True, check=True).stdout
        git('init', '-q', '-b', 'main')
        (base / 'stale.txt').write_text('gone in the next release\n')
        git('add', '-A')
        git('commit', '-q', '-m', 'Horimist 1.0.0-rc1')
        out = self.root / 'public'
        r = subprocess.run([sys.executable, str(ROOT / 'tools' / 'make_public_tree.py'), '--out', str(out),
                            '--onto', str(base)], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        version = (ROOT / 'VERSION').read_text(encoding='ascii').strip()
        log = git('log', '--format=%s', cwd=out)
        self.assertEqual(log.splitlines(), [f'Horimist {version}', 'Horimist 1.0.0-rc1'])
        self.assertFalse((out / 'stale.txt').exists())
        self.assertTrue((out / 'NOTICE.txt').is_file())
        self.assertFalse((out / 'docs' / 'superpowers').exists())
        self.assertEqual(git('remote', cwd=out).strip(), '')
        self.assertEqual(git('status', '--porcelain', cwd=out).strip(), '')

    def test_release_carries_every_licence_text(self):
        """Licence texts the 1.0.0-rc1 audit found missing from the release folder (Dear ImGui and Roboto are built
        into the runtime, Ninja ships as bin/ninja.exe, Tcl/Tk with the bundled Python): make_release.py copies them
        into licenses/ in every mode, --kit included."""
        source = (ROOT / 'tools' / 'make_release.py').read_text(encoding='utf-8')
        for rel, name in (('runtime/third_party/imgui/LICENSE.txt', 'imgui-LICENSE.txt'),
                          ('runtime/ui/fonts/LICENSE-Roboto.txt', 'Roboto-LICENSE.txt'),
                          ('tools/data/licenses/ninja-COPYING.txt', 'ninja-COPYING.txt')):
            self.assertTrue((ROOT / rel).is_file(), rel)
            self.assertIn(f"'{name}'", source)
        self.assertIn("'Tcl-Tk-license.terms'", source)

class PublicTreeUiTest(unittest.TestCase):
    def test_no_key_ui_in_the_public_tree(self):
        """No page of the public tree shows the key path: the launcher's early mockups asked for prod.keys, NSP/XCI
        files and the console's firmware (final review, Important 3)."""
        sys.path.insert(0, str(ROOT / 'tools'))
        import make_public_tree
        pages = [rel for rel in make_public_tree.tracked() if rel.endswith(('.html', '.js', '.json', '.md'))
                 and not rel.startswith('tests/')]
        shown = [rel for rel in pages
                 if re.search(r'prod\.keys|NSP / XCI|console.s firmware', (ROOT / rel).read_text(encoding='utf-8', errors='replace'))]
        self.assertEqual(shown, [])


if __name__ == '__main__':
    unittest.main()
