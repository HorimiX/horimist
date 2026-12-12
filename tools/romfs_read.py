"""The file list of a raw RomFS image: what a dump tool writes when it saves the game's RomFS as one file.

    python tools/romfs_read.py IMAGE     # prints the file count and total bytes

Written from Switchbrew's description of the RomFS format (https://switchbrew.org/wiki/RomFS); no code copied. The
image starts with a header of ten little-endian u64: header size (0x50), directory hash table offset and size,
directory metadata table offset and size, file hash table offset and size, file metadata table offset and size, file
data offset. A directory entry is u32 parent, sibling, first child directory, first child file, hash-chain next, name
length, then the UTF-8 name padded to 4 bytes; a file entry is u32 parent, sibling, u64 data offset, u64 size, u32
hash-chain next, u32 name length, then the name. Entry links are byte offsets into their table, 0xFFFFFFFF for none,
and the root directory is the entry at offset 0. This reader walks the directory tree and does not use the hash
tables. Reads only metadata, never decrypts: the image is already plain data.
"""
import struct
import sys
from pathlib import Path

HEADER = struct.Struct('<10Q')
DIR = struct.Struct('<6I')
FILE = struct.Struct('<IIQQII')
NONE = 0xFFFFFFFF


def _bad(image, why):
    return ValueError(f'not a RomFS image: {image} ({why})')


def read_index(image):
    """[{path, offset, size}] of every file in the image, offsets absolute in the file, paths '/'-joined without a
    leading slash. ValueError('not a RomFS image: ...') for a header or table that does not fit the file."""
    image = Path(image)
    length = image.stat().st_size
    with image.open('rb') as f:
        head = f.read(HEADER.size)
        if len(head) < HEADER.size:
            raise _bad(image, 'shorter than its header')
        (size, _, _, dir_off, dir_len, _, _, file_off, file_len, data_off) = HEADER.unpack(head)
        if size != HEADER.size:
            raise _bad(image, f'header size {size:#x}')
        for off, n in ((dir_off, dir_len), (file_off, file_len)):
            if n == 0 or off + n > length:
                raise _bad(image, 'metadata table outside the file')
        if data_off > length:
            raise _bad(image, 'data offset outside the file')
        f.seek(dir_off)
        dirs = f.read(dir_len)
        f.seek(file_off)
        files = f.read(file_len)

    def entry(table, at, layout, what):
        if at + layout.size > len(table):
            raise _bad(image, f'{what} entry {at:#x} outside its table')
        fields = layout.unpack_from(table, at)
        start = at + layout.size
        if start + fields[-1] > len(table):
            raise _bad(image, f'{what} name at {at:#x} outside its table')
        try:
            name = table[start:start + fields[-1]].decode('utf-8')
        except UnicodeDecodeError:
            raise _bad(image, f'{what} name at {at:#x} is not UTF-8') from None
        return fields, name

    out, seen = [], set()
    stack = [(0, '')]
    while stack:
        at, path = stack.pop()
        if at in seen:
            raise _bad(image, 'directory loop')
        seen.add(at)
        (_, _, child_dir, child_file, _, _), _ = entry(dirs, at, DIR, 'directory')
        file_at, count = child_file, 0
        while file_at != NONE:
            (_, sibling, offset, fsize, _, _), name = entry(files, file_at, FILE, 'file')
            start = data_off + offset
            if start + fsize > length:
                raise _bad(image, f'{path}/{name} ends past the file')
            out.append({'path': f'{path}/{name}' if path else name, 'offset': start, 'size': fsize})
            file_at = sibling
            count += 1
            if count > len(files):
                raise _bad(image, 'file list loop')
        sub = child_dir
        while sub != NONE:
            (_, sibling, _, _, _, _), name = entry(dirs, sub, DIR, 'directory')
            stack.append((sub, f'{path}/{name}' if path else name))
            sub = sibling
            if len(stack) > len(dirs):
                raise _bad(image, 'directory list loop')
    return out


if __name__ == '__main__':
    entries = read_index(sys.argv[1])
    print(len(entries), sum(e['size'] for e in entries))
