"""The BFTTF container the Switch keeps its shared fonts in, as runtime/ov_system.c font_data reads it.

    python tools/bfttf.py FONT.otf OUT.bfttf     # wrap a TrueType or OpenType font

Layout, from ov_system.c ov_bfttf_size and font_data: two big-endian u32, then the font. key = word0 ^ MAGIC;
word1 ^ key is the font's size; every following byte i (counted from the start of the file) is XORed with byte
(i & 3) of key, most significant first, so each 4-byte word of the font is XORed with key as a big-endian word. Any
key works; the console's own files use the one in KEY. The setup wraps free fonts (Noto Sans CJK, SIL OFL 1.1) this
way so the game's Chinese and Korean text has the glyphs it asks the system for, without the console's firmware.
"""
import sys
from pathlib import Path

MAGIC = 0x7f9a0218
KEY = 0x49621806
SFNT_TAGS = (b'\0\1\0\0', b'OTTO')


def _xor(data, key, start):
    """data XORed with key as a repeating big-endian word, aligned so that offset start of the file is byte 0."""
    pad = key.to_bytes(4, 'big')
    mask = (pad * (len(data) // 4 + 2))[start % 4:start % 4 + len(data)]
    return (int.from_bytes(data, 'big') ^ int.from_bytes(mask, 'big')).to_bytes(len(data), 'big')


def encode(sfnt, key=KEY):
    """The BFTTF file of a TrueType (00 01 00 00) or OpenType CFF (OTTO) font."""
    if sfnt[:4] not in SFNT_TAGS:
        raise ValueError('not a TrueType or OpenType font')
    header = (MAGIC ^ key).to_bytes(4, 'big') + (len(sfnt) ^ key).to_bytes(4, 'big')
    return header + _xor(sfnt, key, 8)


def decode(data):
    """The font inside a BFTTF file; ValueError when the header or the decoded data is not a font."""
    if len(data) < 12:
        raise ValueError('not a BFTTF file: too short')
    key = int.from_bytes(data[:4], 'big') ^ MAGIC
    size = int.from_bytes(data[4:8], 'big') ^ key
    if size + 8 != len(data):
        raise ValueError('not a BFTTF file: size field does not match')
    font = _xor(data[8:], key, 8)
    if font[:4] not in SFNT_TAGS:
        raise ValueError('not a BFTTF file: no font after decoding')
    return font


if __name__ == '__main__':
    Path(sys.argv[2]).write_bytes(encode(Path(sys.argv[1]).read_bytes()))
