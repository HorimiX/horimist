"""Keyless RomFS input: the content digest, our own image reader and the font container.

    python tests/romfs_keyless_test.py

The installer no longer decrypts anything. It takes the RomFS the player dumped, as a folder or as a raw image, and
checks it by a digest of its files (tools/romfs_digest.py) that is the same whichever form it came in.
"""
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import romfs_digest  # noqa: E402
import romfs_read  # noqa: E402
import bfttf  # noqa: E402

FILES = {'Actor/a.bin': b'alpha' * 100, 'b.txt': b'bravo', 'Font/été.bfttf': bytes(range(256)) * 3}


def make_folder(root, order):
    for name in order:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(FILES[name])


def pack_by_hand(names):
    """A blob with the files at 16-byte aligned offsets after a 512-byte gap, and its {path, offset, size} list."""
    blob, files = bytearray(512), []
    for name in names:
        blob += b'\0' * (-len(blob) % 16)
        files.append({'path': name, 'offset': len(blob), 'size': len(FILES[name])})
        blob += FILES[name]
    return bytes(blob), files


class DigestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_folder_and_indexed_agree(self):
        make_folder(self.dir / 'f', list(FILES))
        blob, files = pack_by_hand(['b.txt', 'Font/été.bfttf', 'Actor/a.bin'])
        (self.dir / 'romfs.bin').write_bytes(blob)
        folder = romfs_digest.digest_folder(self.dir / 'f')
        indexed = romfs_digest.digest_indexed(self.dir / 'romfs.bin', files)
        self.assertEqual(folder, indexed)
        self.assertEqual(folder[1:], (3, sum(len(v) for v in FILES.values())))
        self.assertRegex(folder[0], '^[0-9a-f]{64}$')

    def test_order_independent(self):
        make_folder(self.dir / 'one', list(FILES))
        make_folder(self.dir / 'two', list(reversed(FILES)))
        self.assertEqual(romfs_digest.digest_folder(self.dir / 'one'), romfs_digest.digest_folder(self.dir / 'two'))

    def test_content_change_detected(self):
        make_folder(self.dir / 'f', list(FILES))
        before = romfs_digest.digest_folder(self.dir / 'f')
        data = bytearray(FILES['b.txt'])
        data[0] ^= 1
        (self.dir / 'f' / 'b.txt').write_bytes(bytes(data))
        self.assertNotEqual(before[0], romfs_digest.digest_folder(self.dir / 'f')[0])

    def test_rename_detected(self):
        make_folder(self.dir / 'f', list(FILES))
        before = romfs_digest.digest_folder(self.dir / 'f')
        (self.dir / 'f' / 'b.txt').rename(self.dir / 'f' / 'c.txt')
        self.assertNotEqual(before[0], romfs_digest.digest_folder(self.dir / 'f')[0])

    def test_expected_has_content(self):
        # Kept apart from expected-v*.json: steps.py Extract.key fingerprints those files, and a change there would
        # make every existing install extract again.
        content = json.loads((ROOT / 'tools' / 'data' / 'romfs-content.json').read_text())
        for version in ('1.1.0', '1.2.1', '1.4.3'):
            self.assertRegex(content[version]['sha256'], '^[0-9a-f]{64}$', version)
            self.assertGreater(content[version]['files'], 1000, version)
            self.assertGreater(content[version]['bytes'], 10**10, version)



INSTALL_143 = Path(r"C:\Claude\Zelda TOTK Hori's recomp\TotK full test install")
EMPTY = 0xFFFFFFFF


def build_image(tree, data_offset=0x200):
    """A RomFS image (Switchbrew's layout) of tree: {name: bytes | subtree}. Hash tables are one empty bucket: the
    reader walks the directory tree, not the hash tables. Returns (image bytes, expected [{path, offset, size}])."""
    dirs, files, data = bytearray(), bytearray(), bytearray()
    expected = []

    def entry_name(name):
        raw = name.encode('utf-8')
        return raw + b'\0' * (-len(raw) % 4), len(raw)

    def add_dir(name, parent, subtree, path):
        me = len(dirs)
        raw, size = entry_name(name)
        dirs.extend(struct.pack('<6I', parent, EMPTY, EMPTY, EMPTY, EMPTY, size) + raw)
        last_dir = last_file = None
        for child, value in subtree.items():
            full = f'{path}/{child}' if path else child
            if isinstance(value, dict):
                at = add_dir(child, me, value, full)
                if last_dir is None:
                    struct.pack_into('<I', dirs, me + 8, at)
                else:
                    struct.pack_into('<I', dirs, last_dir + 4, at)
                last_dir = at
            else:
                data.extend(b'\0' * (-len(data) % 16))
                at = len(files)
                raw_f, size_f = entry_name(child)
                files.extend(struct.pack('<IIQQII', me, EMPTY, len(data), len(value), EMPTY, size_f) + raw_f)
                expected.append({'path': full, 'offset': data_offset + len(data), 'size': len(value)})
                data.extend(value)
                if last_file is None:
                    struct.pack_into('<I', dirs, me + 12, at)
                else:
                    struct.pack_into('<I', files, last_file + 4, at)
                last_file = at
        return me

    add_dir('', 0, tree, '')
    tables = bytearray(struct.pack('<10Q', 0x50, 0, 0, 0, 0, 0, 0, 0, 0, data_offset))
    tables += b'\0' * (data_offset - len(tables))
    tables += data
    tables += b'\0' * (-len(tables) % 4)
    hashes = struct.pack('<I', EMPTY)
    layout = [(hashes, 1), (bytes(dirs), 3), (hashes, 5), (bytes(files), 7)]
    for blob, field in layout:
        struct.pack_into('<QQ', tables, field * 8, len(tables), len(blob))
        tables += blob
    return bytes(tables), sorted(expected, key=lambda e: e['path'])


class ReadIndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_reads_minimal_image(self):
        tree = {'b.txt': FILES['b.txt'], 'Actor': {'a.bin': FILES['Actor/a.bin']},
                'Font': {'\u00e9t\u00e9.bfttf': FILES['Font/\u00e9t\u00e9.bfttf'], 'Empty': {}}}
        image, expected = build_image(tree)
        (self.dir / 'r.bin').write_bytes(image)
        got = romfs_read.read_index(self.dir / 'r.bin')
        self.assertEqual(sorted(got, key=lambda e: e['path']), expected)
        make_folder(self.dir / 'f', list(FILES))
        self.assertEqual(romfs_digest.digest_indexed(self.dir / 'r.bin', got),
                         romfs_digest.digest_folder(self.dir / 'f'))

    def test_rejects_garbage(self):
        (self.dir / 'g.bin').write_bytes(b'not a romfs' * 50)
        with self.assertRaisesRegex(ValueError, 'not a RomFS image'):
            romfs_read.read_index(self.dir / 'g.bin')
        (self.dir / 'short.bin').write_bytes(b'\x50')
        with self.assertRaisesRegex(ValueError, 'not a RomFS image'):
            romfs_read.read_index(self.dir / 'short.bin')

    def test_rejects_entries_outside_the_image(self):
        image, _ = build_image({'b.txt': FILES['b.txt']})
        (self.dir / 'cut.bin').write_bytes(image[:-8])   # the file table ends past the image
        with self.assertRaisesRegex(ValueError, 'not a RomFS image'):
            romfs_read.read_index(self.dir / 'cut.bin')

    @unittest.skipUnless((INSTALL_143 / 'romfs' / 'index.json').is_file(), 'no 1.4.3 test install')
    def test_matches_installed_index(self):
        romfs = INSTALL_143 / 'romfs'
        index = json.loads((romfs / 'index.json').read_text(encoding='utf-8'))
        got = romfs_read.read_index(romfs / 'romfs.bin')
        key = lambda e: e['path']  # noqa: E731
        self.assertEqual(sorted(got, key=key),
                         sorted(({k: e[k] for k in ('path', 'offset', 'size')} for e in index['files']), key=key))
        expected = romfs_digest.expected_content('1.4.3')
        self.assertEqual(romfs_digest.digest_indexed(romfs / 'romfs.bin', got)[0], expected['sha256'])



class BfttfTest(unittest.TestCase):
    """tools/bfttf.py writes the container runtime/ov_system.c font_data reads for the shared fonts."""

    SFNT = b'OTTO' + bytes(range(256)) * 4 + b'tail'

    def test_bfttf_roundtrip(self):
        data = bfttf.encode(self.SFNT)
        self.assertEqual(len(data), len(self.SFNT) + 8)
        self.assertEqual(bfttf.decode(data), self.SFNT)
        key = int.from_bytes(data[:4], 'big') ^ bfttf.MAGIC
        self.assertEqual(bfttf.MAGIC, 0x7f9a0218)
        self.assertEqual(int.from_bytes(data[4:8], 'big') ^ key, len(self.SFNT))
        self.assertNotEqual(data[8:12], b'OTTO')   # the payload is encoded, as the console stores it

    def test_runtime_decoder_agrees(self):
        """ov_system.c: key = be32(p) ^ BFTTF_MAGIC, size = be32(p + 4) ^ key, then byte i of the file (i >= 8) is
        XORed with key byte (i & 3), most significant first; the decoded data starts with an sfnt tag."""
        source = (ROOT / 'runtime' / 'ov_system.c').read_text(encoding='utf-8')
        self.assertIn('#define BFTTF_MAGIC 0x7f9a0218u', source)
        self.assertIn('p[i] ^= (uint8_t)(key >> (24 - 8 * (i & 3)))', source)
        data = bfttf.encode(self.SFNT, key=0x12345678)
        key = int.from_bytes(data[:4], 'big') ^ 0x7f9a0218
        self.assertEqual(key, 0x12345678)
        decoded = bytes(b ^ ((key >> (24 - 8 * (i & 3))) & 0xff) for i, b in enumerate(data) if i >= 8)
        self.assertEqual(decoded, self.SFNT)

    def test_rejects_non_sfnt(self):
        with self.assertRaises(ValueError):
            bfttf.encode(b'not a font at all')
        with self.assertRaises(ValueError):
            bfttf.decode(b'\0' * 16)


if __name__ == '__main__':
    unittest.main()
