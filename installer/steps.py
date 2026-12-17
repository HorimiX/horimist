"""The thirteen setup steps of docs/installer.md: check, kit, fonts, extract, lift, compile, prepare, pc_prompts,
shapes, dlss, dlssg, fsr, cleanup.

Extraction runs in this process through tools/extract.py (the package's sibling tools/, which ships with it): it copies
the ExeFS the player dumped and packs or copies their RomFS, checked by its content digest (tools/romfs_digest.py);
fonts downloads Noto Sans CJK for Chinese and Korean text (or copies the player's own fonts); lift, compile and
prepare run the bundled Python on recomp/gen.py, tools/build_game.py, tools/make_romfs_patches.py and tools/prepare_shaders.py, whose output goes to
<temp>/logs/<step>-<tool>.log and is read for progress. No Win32 call here: the host check is a small C program built
with the bundled clang (hostcheck.c).

Install folder: exefs/, romfs/ (romfs.bin, index.json), profile/, shared-fonts/ (Chinese and Korean text), totk.exe
and its DLLs, nvngx_dlss.dll (with --dlss), amd_fidelityfx_loader_vk.dll and amd_fidelityfx_upscaler_vk.dll (with
--fsr), romfs-index.bin, romfs-patches/, romfs-patches-xbox/,
romfs-patches-xbox-label/, romfs-patches-pc/, romfs-patches-<w>x<h>/ and romfs-patches-<style>-<w>x<h>/ (for the
screen shapes and the prompts style this player needs, installer/screens.py), totk_xlate.exe, the
shader state of totk.exe --prepare-shaders, totk.ini, totk-install.json, and on Windows build-kit/ (Kit): the release
folder the steps after the kit step run from, and the game's rebuild with them.
Temp folder (build-cache/work in the install folder on Windows, .setup-temp there on Linux, <temp>/<dest name>-<hash>
with --temp or in a repository; installer/layout.py temp_for): check/ (the host check), gen/ (C), build/ (objects),
logs/. The cleanup keeps gen/, build/ and
logs/: the next run lifts into the same gen/, where recomp/gen.py lifts again only the chunks whose inputs changed (its
lift cache, gen/<mod>/lift_cache.json) and rewrites only those whose C changed, and Ninja in build/ recompiles only
those. A change of the mods' code cheats then costs a few seconds of lift and the chunks holding its sites, not a full
lift or compile.

Install folder build-cache/: cheats.status (tools/cheats.py), exefs.status and exefs.data (tools/exefs_patches.py),
plugins.status (tools/exefs_plugins.py; plugins.stale is the game's list of plugins whose start differed) and
rebuild.txt, the command that starts this setup in its rebuild mode on the install folder (installer/gui.py --rebuild),
one argument per line, relative to the install folder for the build kit; totk.exe runs it at start when an enabled mod
has code cheats the build lacks (runtime/cheats.c).
"""
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import zipfile
import zlib
from pathlib import Path

if os.name == 'nt':
    import winreg
else:
    winreg = None

from . import ini, screens
from . import layout as layouts
from .layout import EXE, SUPPORTED, version_tag
from .runner import InstallError, Step

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import bfttf  # noqa: E402
import extract  # noqa: E402
import romfs_digest  # noqa: E402
import romfs_read  # noqa: E402
import shader_list  # noqa: E402

GiB = 1 << 30
DEST_EXTRA = 4 * GiB      # beside the RomFS: shader and pipeline caches (about 2 GB), exefs, totk.exe, seed files
TEMP_NEED = 3 * GiB       # generated C (about 0.9 GB) and objects
KIT_NEED = 1 * GiB        # the build kit (Kit), about 0.65 GB
HOSTCHECK = Path(__file__).resolve().parent / 'hostcheck.c'
STAMP = '.install-key'
PLUGIN_ENTRY_ROUNDS = 4   # plugin lifts at most: each finds where an init called into main past a function start


# ---- helpers

def file_sha256(path, progress=None):
    """SHA-256 hex of a file; progress(done, total) after each block."""
    h = hashlib.sha256()
    total = path.stat().st_size
    done = 0
    with open(path, 'rb', buffering=0) as f:
        buf = bytearray(8 << 20)
        view = memoryview(buf)
        while n := f.readinto(buf):
            h.update(view[:n])
            done += n
            if progress:
                progress(done, total)
    return h.hexdigest()


def fingerprint(*parts):
    """SHA-256 over strings and the contents of files and directory trees (a missing path counts as missing)."""
    h = hashlib.sha256()
    for p in parts:
        if isinstance(p, Path):
            if p.is_dir():
                for f in sorted(p.rglob('*')):
                    if f.is_file() and '__pycache__' not in f.parts:
                        h.update(f.relative_to(p).as_posix().encode() + b'\0' + bytes.fromhex(file_sha256(f)))
            elif p.is_file():
                h.update(p.name.encode() + b'\0' + bytes.fromhex(file_sha256(p)))
            else:
                h.update(b'missing\0' + p.name.encode())
        else:
            h.update(str(p).encode())
        h.update(b'\1')
    return h.hexdigest()


def remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()


def replace_file(src, dst):
    """Copy src over dst through a temporary name, so a cancelled copy never leaves half a file under dst's name."""
    tmp = dst.with_name(dst.name + '.tmp')
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def kill_tree(proc):
    if proc.poll() is not None:
        return
    if os.name == 'nt':
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], capture_output=True)
        return
    try:   # run_tool starts each tool in a session of its own: the group holds ninja, clang and the game
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        proc.kill()


def parse_host(text):
    """The host check's JSON object, or None when it did not finish (a crash leaves the parts it flushed)."""
    try:
        host = json.loads(text)
    except ValueError:
        return None
    return host if isinstance(host, dict) and 'devices' in host else None


def exit_code(code):
    """A process exit code as Windows reports crashes (0xC0000005 for an access violation), else as a number."""
    if os.name == 'nt' and code is not None and (code < 0 or code >= 0xC0000000):
        return f'0x{code & 0xFFFFFFFF:08X}'
    return str(code)


def layer_manifests():
    """Implicit Vulkan layer manifests where the Khronos loader looks for them (its docs, LoaderLayerInterface.md,
    "Layer Discovery"): the folders in VK_IMPLICIT_LAYER_PATH or VK_ADD_IMPLICIT_LAYER_PATH, then on Windows the
    manifests HKLM and HKCU\\SOFTWARE\\Khronos\\Vulkan\\ImplicitLayers enable with a DWORD 0, read in the 64-bit view
    the 64-bit probe and game use; elsewhere the implicit_layer.d folders. Layers a driver registers under its display
    adapter's key are not listed."""
    found = []
    for var in ('VK_IMPLICIT_LAYER_PATH', 'VK_ADD_IMPLICIT_LAYER_PATH'):
        for part in filter(None, os.environ.get(var, '').split(os.pathsep)):
            p = Path(part)
            found += sorted(p.glob('*.json')) if p.is_dir() else [p]
    if winreg:
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                key = winreg.OpenKey(root, r'SOFTWARE\Khronos\Vulkan\ImplicitLayers', 0,
                                     winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
            except OSError:
                continue
            with key:
                i = 0
                while True:
                    try:
                        path, enabled, _ = winreg.EnumValue(key, i)
                    except OSError:
                        break
                    i += 1
                    if enabled == 0:   # a DWORD 0 enables the manifest, anything else skips it
                        found.append(Path(path))
    else:
        home = Path.home()
        config = [os.environ.get('XDG_CONFIG_HOME') or home / '.config',
                  *(os.environ.get('XDG_CONFIG_DIRS') or '/etc/xdg').split(':'), '/usr/local/etc', '/etc']
        data = [os.environ.get('XDG_DATA_HOME') or home / '.local' / 'share',
                *(os.environ.get('XDG_DATA_DIRS') or '/usr/local/share:/usr/share').split(':')]
        for base in filter(None, config + data):
            found += sorted((Path(base) / 'vulkan' / 'implicit_layer.d').glob('*.json'))
    return found


def implicit_vulkan_layers():
    """(layer name, manifest path) of each readable implicit Vulkan layer manifest of layer_manifests(), for the
    search for the layer that crashes the host check. A manifest the loader cannot read loads no layer and is left
    out; a manifest listed twice counts once."""
    layers = []
    for path in dict.fromkeys(layer_manifests()):
        try:
            manifest = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        entries = (manifest.get('layers') or [manifest.get('layer')]) if isinstance(manifest, dict) else []
        for entry in entries:
            name = entry.get('name') if isinstance(entry, dict) else None
            if isinstance(name, str) and (name, path) not in layers:
                layers.append((name, path))
    return layers


def linux_glibc():
    """(major, minor) of the C library this Linux process runs on, None elsewhere or when it is not glibc."""
    try:
        name = os.confstr('CS_GNU_LIBC_VERSION') if sys.platform.startswith('linux') else None
    except (ValueError, OSError):
        return None
    m = re.match(r'glibc (\d+)\.(\d+)', name or '')
    return (int(m.group(1)), int(m.group(2))) if m else None


# The bundled clang, lld and the cryptography wheel are built against glibc 2.34 (tools/make_release_linux.py
# GLIBC_FLOOR); on an older one they cannot start
GLIBC_NEEDED = (2, 34)

# The libraries the release puts next to the game (libSDL3.so.0 from the Steam Runtime sysroot) link system libraries
# that a minimal system may lack: libXss.so.1 on AnataseOS (#1315, #1428), libdecor-0.so.0 on Batocera (#1419). The
# loader then stops the game before it runs, after the half hour of lift and compile, as `totk --prepare-shaders`
# with exit code 127. The package that provides a common one, by distribution family.
LIBRARY_PACKAGES = {
    'libXss.so.1': ('libXScrnSaver', 'libxss1', 'libxss'),
    'libdecor-0.so.0': ('libdecor', 'libdecor-0-0', 'libdecor'),
    'libXi.so.6': ('libXi', 'libxi6', 'libxi'),
    'libXrandr.so.2': ('libXrandr', 'libxrandr2', 'libxrandr'),
    'libXcursor.so.1': ('libXcursor', 'libxcursor1', 'libxcursor'),
    'libXinerama.so.1': ('libXinerama', 'libxinerama1', 'libxinerama'),
    'libXext.so.6': ('libXext', 'libxext6', 'libxext'),
    'libXfixes.so.3': ('libXfixes', 'libxfixes3', 'libxfixes'),
    'libX11.so.6': ('libX11', 'libx11-6', 'libx11'),
    'libxkbcommon.so.0': ('libxkbcommon', 'libxkbcommon0', 'libxkbcommon'),
    'libwayland-client.so.0': ('libwayland-client', 'libwayland-client0', 'wayland'),
    'libasound.so.2': ('alsa-lib', 'libasound2', 'alsa-lib'),
}
LDD_NOT_FOUND = re.compile(r'^\s*(\S+) => not found', re.M)
LOADER_NOT_FOUND = re.compile(r'error while loading shared libraries: (\S+?): cannot open shared object file')


def library_packages(libraries):
    """The packages that provide the known ones of libraries, as " (Fedora: ..., Debian/Ubuntu: ..., Arch: ...)" for
    the message; "" when none is known."""
    known = [LIBRARY_PACKAGES[n] for n in libraries if n in LIBRARY_PACKAGES]
    if not known:
        return ''
    return ' (' + ', '.join(f'{family}: {" ".join(p[i] for p in known)}'
                            for i, family in enumerate(('Fedora', 'Debian/Ubuntu', 'Arch'))) + ')'


def loader_missing(log):
    """The libraries the system's loader could not find in a tool's log ("error while loading shared libraries"), in
    order, each once."""
    log = Path(log)
    text = log.read_text(encoding='utf-8', errors='replace') if log.is_file() else ''
    return list(dict.fromkeys(LOADER_NOT_FOUND.findall(text)))


def missing_libraries(paths):
    """Linux: the shared libraries `ldd` reports as not found for paths, in order, each once; [] elsewhere, when ldd
    cannot run, or when nothing is missing."""
    if not sys.platform.startswith('linux'):
        return []
    found = []
    for p in paths:
        try:
            r = subprocess.run(['ldd', str(p)], capture_output=True, text=True, errors='replace', timeout=60)
        except (OSError, subprocess.SubprocessError):
            return []
        found += [n for n in LDD_NOT_FOUND.findall(r.stdout) if n not in found]
    return found


def linux_kernel():
    """(major, minor) of the running Linux kernel, None elsewhere."""
    if not sys.platform.startswith('linux'):
        return None
    m = re.match(r'(\d+)\.(\d+)', os.uname().release)
    return (int(m.group(1)), int(m.group(2))) if m else None


def link_output_locked(log):
    """Whether a build failed because another program holds the exe the linker writes: ld.lld cannot write it and clang
    cannot remove it (Permission denied). A game started from the temp build folder does that, and so does an
    antivirus that flagged or quarantined the new totk.exe there (#1122)."""
    try:
        text = Path(log).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return False
    return 'failed to write output' in text and 'Permission denied' in text


def run_tool(ctx, step, script, args, parse=None, cwd=None):
    """Run a tool script with the bundled Python. Its output goes to <temp>/logs/<step>-<script>.log and, line by line,
    to parse(line). Returns (exit code, log path)."""
    logs = ctx.temp / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / f'{step}-{Path(script).stem}.log'
    command = [str(ctx.layout.python), '-c', extract.RUN_SCRIPT, str(script), *map(str, args)]
    ctx.reporter.log('run ' + ' '.join(command[3:]))
    env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
    with open(log, 'w', encoding='utf-8', newline='\n') as out:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=cwd or ctx.layout.root,
                                env=env, text=True, encoding='utf-8', errors='replace', bufsize=1,
                                start_new_session=os.name != 'nt')
        try:
            for line in proc.stdout:
                out.write(line)
                if parse:
                    parse(line.rstrip())
            code = proc.wait()
        except BaseException:
            kill_tree(proc)
            raise
    ctx.reporter.log(f'{Path(script).name}: exit code {code}; output in {log}')
    return code, log


def free_bytes(path):
    """Free bytes on the disk of path (its nearest existing parent) and that parent's device."""
    p = Path(path)
    # An unavailable drive or share has no existing ancestor: let disk_usage report its OS error at the root.
    while not p.exists() and p.parent != p:
        p = p.parent
    return shutil.disk_usage(p).free, os.stat(p).st_dev


EXEFS_FILES = (*extract.EXEFS_CODE, 'main.npdm')


def dump_folder(value, marker=None):
    """The folder a picked ExeFS or RomFS path stands for: the folder itself, or the one subfolder of a folder that
    holds nothing else (nxdumptool writes each dump into a folder named after the title). marker: a file the folder
    must hold (main for the ExeFS)."""
    path = Path(value)
    for _ in range(2):
        if not path.is_dir() or (marker and (path / marker).is_file()):
            return path
        entries = list(path.iterdir())
        if len(entries) != 1 or not entries[0].is_dir():
            return path
        path = entries[0]
    return path


def dump_inputs(ctx):
    """(ExeFS folder, RomFS folder or image) the player gave, or None for either that was not given."""
    o = ctx.options
    exefs, romfs = getattr(o, 'exefs', None), getattr(o, 'romfs', None)
    return (dump_folder(exefs, 'main') if exefs else None), (dump_folder(romfs) if romfs else None)


def game_version(ctx):
    """The update this install is built from: what the check identified, else the recorded one. An install made before
    1.4.3 support records no version, and that install is 1.2.1: name it here rather than leaning on SUPPORTED's order."""
    return ctx.state.get('version', '1.2.1')


def expected_update(ctx):
    return extract.load_expected()[game_version(ctx)]


# Releases before 0.3.1 recorded the 0x20000 update as 1.1.1 (pull request #220); it is 1.1.0 (#371), with the same
# files, hashes and patch sites under new names.
RENAMED_VERSIONS = {'1.1.1': '1.1.0'}


def migrate_state(ctx):
    """Read a recorded update by its current name. The extraction it recorded stays: its record gets the key of the
    renamed expected file, and Extract.current and the full check of output another release kept
    (runner.Context.verify_kept) still test the files against the expected hashes."""
    old = ctx.state.get('version')
    if old not in RENAMED_VERSIONS:
        return
    ctx.state['version'] = RENAMED_VERSIONS[old]
    record = ctx.state['steps'].get('extract')
    if record:
        record['key'] = Extract().key(ctx)
    ctx.reporter.log(f'state: the update recorded as {old} is {ctx.state["version"]}')


def shader_list_text(layout):
    if layout.shader_list:
        return layout.shader_list.read_text(encoding='utf-8')
    try:
        return shader_list.history(layout.root / 'refs' / 'MacNativeGames')
    except subprocess.CalledProcessError:
        raise InstallError('prepare.shader_list_missing')


def size_of(paths):
    return sum(p.stat().st_size for p in paths if p.is_file())


# The Switch system shared fonts (runtime/ov_system.c): TotK asks the system for them for Chinese, Korean and
# Traditional Chinese text. The setup puts Noto Sans CJK (SIL Open Font License 1.1) for the language in all six slots
# (the game asks only for type 0), wrapped in the console's BFTTF container (tools/bfttf.py), or copies the player's
# own six files (--fonts).
SHARED_FONTS = 'shared-fonts'
SHARED_FONT_FILES = ('0-standard.bfttf', '1-chinese-simplified.bfttf', '2-chinese-simplified-extension.bfttf',
                     '3-chinese-traditional.bfttf', '4-korean.bfttf', '5-nintendo-extension.bfttf')
FONTS_NEED = 64 << 20     # the six files and their manifest
NOTO_VERSION = 'Sans2.004'
NOTO_URL = 'https://raw.githubusercontent.com/notofonts/noto-cjk/{version}/Sans/SubsetOTF/{path}'
NOTO_LICENSE = 'https://github.com/notofonts/noto-cjk/blob/main/Sans/LICENSE'
NOTO_FACES = {   # language: path in the release, size, SHA-256 (the region subsets: Latin plus that script)
    'zh-Hans': ('SC/NotoSansSC-Regular.otf', 8331336, 'faa6c9df652116dde789d351359f3d7e5d2285a2b2a1f04a2d7244df706d5ea9'),
    'zh-Hant': ('TC/NotoSansTC-Regular.otf', 5683368, '5bab0cb3c1cf89dde07c4a95a4054b195afbcfe784d69d75c340780712237537'),
    'ko': ('KR/NotoSansKR-Regular.otf', 4644748, '69975a0ac8472717870aefeab0a4d52739308d90856b9955313b2ad5e0148d68'),
}


def requested_lang(ctx):
    """The language this run uses: --lang, else the one recorded for the install (Check canonicalizes it)."""
    return ini.canonical_language(getattr(ctx.options, 'lang', None) or ctx.state.get('lang'))


def shared_fonts_ready(dest):
    """Whether dest/shared-fonts holds a complete set that the game can load."""
    folder = Path(dest) / SHARED_FONTS
    return (folder / 'manifest.json').is_file() and all((folder / name).is_file() for name in SHARED_FONT_FILES)


def shared_fonts_manifest(dest):
    try:
        data = json.loads((Path(dest) / SHARED_FONTS / 'manifest.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def shared_fonts_serve(dest, lang):
    """Whether the installed set has the glyphs of lang: a Noto set only for its own language; the player's own set,
    or the console's an older setup extracted from the firmware, for every language."""
    if not shared_fonts_ready(dest):
        return False
    manifest = shared_fonts_manifest(dest)
    return manifest.get('source') != 'noto' or manifest.get('lang') == lang


def fetch_noto(ctx, lang):
    """The pinned Noto Sans CJK face of lang, checked by size and SHA-256. OSError when the download fails or differs."""
    path, size, digest = NOTO_FACES[lang]
    url = NOTO_URL.format(version=NOTO_VERSION, path=path)
    ctx.reporter.log(f'fonts: {url} (license {NOTO_LICENSE})')
    ctx.reporter.progress('fonts', 'download', 0, size, 'bytes', force=True)
    data = bytearray()
    try:
        with urllib.request.urlopen(url, timeout=60) as r:
            while chunk := r.read(1 << 20):
                data += chunk
                if len(data) > size:
                    break
                ctx.reporter.progress('fonts', 'download', len(data), size, 'bytes')
    except (http.client.HTTPException, ValueError) as e:
        raise OSError(str(e)) from None
    found = hashlib.sha256(data).hexdigest()
    if len(data) != size or found != digest:
        raise OSError(f'{len(data)} bytes, SHA-256 {found[:16]}, not the expected file')
    return bytes(data)


def font_folder_stamp(folder):
    """Names, sizes and mtimes of the six files in a player's font folder (not their contents)."""
    rows = []
    for name in SHARED_FONT_FILES:
        try:
            st = (Path(folder) / name).stat()
            rows.append((name, st.st_size, st.st_mtime_ns))
        except OSError:
            rows.append((name, 'missing'))
    return rows


# ---- 1. check

class Check(Step):
    id = 'check'
    always = True

    def key(self, ctx):
        # The compile step fingerprints the CPU level, and every key is computed before a step runs: probe the host
        # here, once, so both steps see the same answer (the check step itself is always run). A failed probe is
        # reported by run(), where the error names this step.
        try:
            self.host(ctx)
        except InstallError:
            pass
        return ''

    def run(self, ctx):
        layout, rep, dest = ctx.layout, ctx.reporter, ctx.dest
        missing = layout.missing(getattr(ctx, 'cpu', 'v3'))
        if missing:
            raise InstallError('check.release_incomplete', paths=missing[:5])
        if dest.exists() and not dest.is_dir():
            raise InstallError('check.dest_not_folder', path=str(dest))
        own = (ctx.temp, *ctx.temp.parents)   # a temp folder inside the install folder (installer/cli.py) is ours
        if ctx.mode == 'install' and dest.is_dir() and any(p not in own for p in dest.iterdir()):
            raise InstallError('check.dest_not_empty', path=str(dest))
        lang = requested_lang(ctx)
        if not lang:
            raise InstallError('check.lang_missing')
        if lang not in ini.LANGUAGES:
            raise InstallError('check.lang_unknown', lang=lang, known=', '.join(ini.LANGUAGES))
        fonts = getattr(ctx.options, 'fonts', None)
        if fonts and not Path(fonts).is_dir():
            raise InstallError('check.input_missing', input='fonts', path=str(fonts))
        if (sys.platform == 'linux' and ctx.will_run('prepare')
                and not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY'))):
            # totk --prepare-shaders opens a window and needs a present-capable queue family; without a display it
            # fails after lift and compile (~15 min), so stop here
            raise InstallError('check.no_display')
        ctx.lang = lang
        ctx.temp.mkdir(parents=True, exist_ok=True)

        rep.progress('check', 'host', force=True)
        self.host(ctx)
        rep.progress('check', 'verify', force=True)
        ctx.verify_kept('check')
        romfs_bytes = 0
        if ctx.will_run('extract'):
            rep.progress('check', 'inputs', force=True)
            romfs_bytes = self.inputs(ctx)
        self.space(ctx, romfs_bytes)
        if ctx.will_run('extract'):
            rep.progress('check', 'versions', force=True)
            self.versions(ctx)
        return {}

    def host(self, ctx):
        """Builds and runs the host check once per run: key() asks first and run() reports, so a failure is kept on
        ctx and raised again rather than a crashing probe and its retries running twice."""
        if getattr(ctx, 'host', None) is not None:
            return
        if getattr(ctx, 'host_error', None) is not None:
            raise ctx.host_error
        try:
            self.check_host(ctx)
        except InstallError as e:
            ctx.host_error = e
            raise

    def check_host(self, ctx):
        layout, work = ctx.layout, ctx.temp / 'check'
        glibc = linux_glibc()
        if glibc and glibc < GLIBC_NEEDED and not layout.dev:
            raise InstallError('check.glibc_old', version='.'.join(map(str, glibc)),
                               need='.'.join(map(str, GLIBC_NEEDED)))
        work.mkdir(parents=True, exist_ok=True)
        exe = work / ('hostcheck' + EXE)
        command = [str(layout.clang), '-O1', str(HOSTCHECK), '-o', str(exe)]
        if layout.deps:
            command += ['-I', str(layout.deps / 'include')]
        if layout.sysroot:
            command += [f'--sysroot={layout.sysroot}', '-fuse-ld=lld']
        if os.name != 'nt':
            command.append('-ldl')
        r = subprocess.run(command, capture_output=True, text=True, errors='replace')
        if r.returncode:
            ctx.reporter.log(r.stdout + r.stderr)
            raise InstallError('check.toolchain_broken', detail=(r.stderr or r.stdout).strip()[-400:])
        host = self.probe_host(ctx, exe)
        if not host['x86_64_v2']:
            raise InstallError('check.cpu_too_old')
        # Before lift and compile: the game would not start without these (LIBRARY_PACKAGES); a repository build links
        # the system's own libraries
        missing = [] if layout.dev else missing_libraries(layout.dlls)
        if missing:
            raise InstallError('check.libraries_missing', libraries=', '.join(missing),
                               packages=library_packages(missing))
        # v3 is the faster build; v2 runs on CPUs without AVX2/FMA (runtime/fma.c supplies the fused multiply-add).
        ctx.cpu = 'v3' if host['x86_64_v3'] else 'v2'
        if not host['loader']:
            raise InstallError('check.vulkan_missing')
        devices = host['devices']
        if not devices:
            raise InstallError('check.vulkan_no_device')
        if not any(tuple(d['api'][:2]) >= (1, 3) for d in devices):
            raise InstallError('check.vulkan_too_old',
                               devices=', '.join(f'{d["name"]} ({d["api"][0]}.{d["api"][1]})' for d in devices))
        kernel = linux_kernel()
        if kernel and kernel < (6, 7):
            # Without userfaultfd's asynchronous write protection nothing tracks the CPU's writes: the game copies whole
            # pools to the GPU at each submit and its texture checks see every page as changed (docs/building.md, Linux)
            ctx.reporter.warning('warn.kernel_old', version='.'.join(map(str, kernel)))
        ctx.host = host

    # Windows refuses to start a program a policy does not trust (issue #875): Smart App Control and other App Control
    # policies (4551 "An Application Control policy has blocked this file"; 4556-4559 and 4580-4583 the same with the
    # reputation verdict, among them 4559 "Unable to contact reputation service for unknown file"), group policy (1260
    # "This program is blocked by group policy") and an antivirus that flags or removes the file (225, 226). hostcheck
    # is the first program the setup builds on this PC; totk.exe is built the same way and unsigned too, so the install
    # cannot go on.
    BLOCKED_WINERRORS = {225, 226, 1260, 4551, 4556, 4557, 4558, 4559, 4580, 4581, 4582, 4583}
    LAYER_TRIES = 16   # implicit layers tried one by one in the search for the one that crashes the probe

    def probe_host(self, ctx, exe):
        """Runs the host check check_host() built and returns its JSON. A probe that crashes inside Vulkan is run again
        with the implicit Vulkan layers off (VK_LOADER_LAYERS_DISABLE=~implicit~, Vulkan loader 1.3.234 or later):
        overlays, recorders and tuning tools install such layers, and a broken one kills every Vulkan program at
        vkCreateInstance (issue #1345, exit code 0xC0000005 after "Checking the processor and the graphics card").
        When that run passes, each listed layer is turned off alone to name the one that crashes. The install stops
        either way: totk.exe --prepare-shaders in the prepare step and the game itself load the same layers
        (runtime/vk_device.c create_instance), so going on would fail after lift and compile."""
        rep = ctx.reporter
        r = self.run_probe(exe)
        host = parse_host(r.stdout)
        if host is not None:
            rep.log(f'host: {r.stdout.strip()}')
            return host
        code = exit_code(r.returncode)
        rep.log(f'host: the check stopped with exit code {code}; it printed {r.stdout.strip()!r}')
        if '"loader": true' not in r.stdout:
            raise InstallError('check.host_probe_failed', code=code)
        retry = self.run_probe(exe, dict(os.environ, VK_LOADER_LAYERS_DISABLE='~implicit~'))
        if parse_host(retry.stdout) is None:
            rep.log(f'host: without implicit Vulkan layers too: exit code {exit_code(retry.returncode)}, '
                    f'{retry.stdout.strip()!r}')
            raise InstallError('check.vulkan_crash', code=code)
        layers = implicit_vulkan_layers()
        rep.log(f'host: passes with the implicit Vulkan layers off; installed: '
                f'{", ".join(f"{n} ({p})" for n, p in layers) or "none listed"}')
        culprits = [(name, path) for name, path in layers[:self.LAYER_TRIES]
                    if parse_host(self.run_probe(exe, dict(os.environ, VK_LOADER_LAYERS_DISABLE=name)).stdout)]
        if culprits:
            rep.log(f'host: passes without {", ".join(n for n, _ in culprits)}')
            raise InstallError('check.vulkan_layer_crash', code=code,
                               layers=', '.join(f'{n} ({p})' for n, p in culprits),
                               disable=','.join(n for n, _ in culprits))
        raise InstallError('check.vulkan_layers_crash', code=code,
                           layers=', '.join(f'{n} ({p})' for n, p in layers) or '?')

    def run_probe(self, exe, env=None):
        try:
            return subprocess.run([str(exe)], capture_output=True, text=True, errors='replace', env=env)
        except OSError as e:
            if getattr(e, 'winerror', None) in self.BLOCKED_WINERRORS:
                raise InstallError('check.host_blocked', path=str(exe), detail=e.strerror or str(e)) from None
            raise InstallError('check.host_probe_failed',
                               code=f'{getattr(e, "winerror", None) or e.errno}: {e.strerror or e}') from None

    def inputs(self, ctx):
        """Check the dump the player gave: an ExeFS folder with the five code files and a RomFS folder or raw image.
        Returns the bytes the installed romfs.bin will take."""
        exefs, romfs = dump_inputs(ctx)
        if exefs is None or romfs is None:
            raise InstallError('check.inputs_needed')
        for name, path in (('exefs', exefs), ('romfs', romfs)):
            if not path.exists():
                raise InstallError('check.input_missing', input=name, path=str(path))
        if not exefs.is_dir():
            raise InstallError('check.exefs_not_folder', path=str(exefs))
        missing = [name for name in EXEFS_FILES if not (exefs / name).is_file()]
        if missing:
            raise InstallError('check.exefs_incomplete', path=str(exefs), files=', '.join(missing))
        if romfs.is_dir():
            entries = list(romfs_digest.folder_entries(romfs))
            if not entries:
                raise InstallError('check.romfs_empty', path=str(romfs))
            ctx.romfs_entries = [(path, size) for path, size, _ in entries]   # Check.versions compares the counts
            return extract.packed_size(entries)
        try:
            listed = romfs_read.read_index(romfs)
        except (ValueError, OSError) as e:
            raise InstallError('check.romfs_not_image', path=str(romfs), detail=str(e)) from None
        ctx.romfs_entries = [(e['path'], e['size']) for e in listed]
        return romfs.stat().st_size

    def space(self, ctx, romfs_bytes):
        dest_need = temp_need = 0
        if ctx.will_run('extract'):
            dest_need += romfs_bytes   # the packed or copied romfs.bin (Check.inputs)
            for old in ('romfs.bin', 'romfs.bin.part'):   # a resumed extraction removes both first
                path = ctx.dest / 'romfs' / old
                if path.is_file():
                    dest_need -= path.stat().st_size
        if ctx.will_run('fonts'):
            dest_need += FONTS_NEED
        if ctx.will_run('kit') and layouts.uses_kit(ctx.layout):
            dest_need += KIT_NEED
        if ctx.will_run('prepare') or ctx.will_run('extract'):
            dest_need += DEST_EXTRA
        if ctx.will_run('lift') or ctx.will_run('compile'):
            temp_need += TEMP_NEED
        dest_free, dest_dev = free_bytes(ctx.dest)
        temp_free, temp_dev = free_bytes(ctx.temp)
        ctx.reporter.log(f'space: install folder needs {dest_need / GiB:.1f} GiB of {dest_free / GiB:.1f} free, '
                         f'temp folder {temp_need / GiB:.1f} GiB of {temp_free / GiB:.1f}')
        if dest_dev == temp_dev:
            dest_need += temp_need
            temp_need = 0
        ctx.reporter.emit('space', dest=str(ctx.dest), need=dest_need, free=dest_free, temp=str(ctx.temp),
                          temp_need=temp_need, temp_free=temp_free, same_disk=dest_dev == temp_dev)
        for path, need, free in ((ctx.dest, dest_need, dest_free), (ctx.temp, temp_need, temp_free)):
            if need > free:
                raise InstallError('check.disk_space', path=str(path), need_gb=round(need / 1e9, 1),
                                   free_gb=round(free / 1e9, 1))

    def versions(self, ctx):
        """Identify the dumped update by the hash of its main (expected-v*.json) and check its other code files."""
        exefs, _ = dump_inputs(ctx)
        versions = extract.load_expected()
        digest = extract.sha256(exefs / 'main')
        found = next((e for e in versions.values() if e['exefs_sha256']['main'] == digest), None)
        if found is not None and found['version'] == 0:
            raise InstallError('extract.base_only')
        name = found['display_version'] if found else 'unknown'
        if name not in SUPPORTED:
            raise InstallError('extract.wrong_version', found=name, wanted=' / '.join(SUPPORTED))
        problems = extract.exefs_problems(exefs, found)
        if problems:
            raise InstallError('extract.exefs_mismatch', version=name, modules=', '.join(problems))
        # The RomFS's file count and size against the update's, before Kit and Extract change anything in the install
        # folder: only the bytes themselves wait for Extract's one read of the dump.
        entries = getattr(ctx, 'romfs_entries', None)
        content = romfs_digest.expected_content(name)
        if entries is not None and content:
            try:
                extract.check_counts(entries, content)
            except extract.RomfsMismatch as e:
                raise romfs_mismatch(e, name) from None
        if name != game_version(ctx):   # another update than the recorded one: every step builds again from it
            ctx.reporter.log(f'check: update {name} (recorded {game_version(ctx)})')
            ctx.state['version'] = name
            ctx.keys = {}
            ctx.plan(ctx.forced | {'extract', 'lift', 'compile', 'prepare'})
        ctx.state['version'] = name


# ---- 1b. build kit

def romfs_mismatch(e, version):
    """The InstallError for an extract.RomfsMismatch: the files an operating system added, named; the update's count
    and size with other bytes (a damaged or partly copied file); or another file count and size."""
    if e.system:
        return InstallError('extract.romfs_extra_files', count=len(e.system), files=', '.join(e.system[:5]))
    if e.damaged:
        return InstallError('extract.romfs_content_damaged', version=version)
    return InstallError('extract.romfs_content_mismatch', version=version, files=e.files,
                        expected_files=e.expected['files'], found=e.found or 'unknown')


class Kit(Step):
    """The build kit (installer/layout.py, Windows release): the release folder without TotK-Setup.exe, copied into
    <install>/build-kit. Every step after this one runs its tools from there (settle), and the game's rebuild for its
    mods starts the setup window from there, so the setup folder can go once the install is done and the install
    folder can move. A newer setup replaces the kit; the kit's own rebuild keeps it. The steps' keys fingerprint file
    contents, not paths, so the kit, a copy of the setup's files, keeps every step the setup recorded."""

    id = 'kit'

    def key(self, ctx):
        return fingerprint('kit-1', ctx.layout.release if layouts.uses_kit(ctx.layout) else 'none')

    def current(self, ctx, record):
        if not layouts.uses_kit(ctx.layout):
            return True
        kit = layouts.kit_folder(ctx.dest)
        if not layouts.is_release(kit):
            return False
        found = layouts.release_layout(kit)
        return found.release == ctx.layout.release and not found.missing(getattr(ctx, 'cpu', 'v3'))

    def run(self, ctx):
        layout, rep = ctx.layout, ctx.reporter
        if not layouts.uses_kit(layout):
            return {}
        kit = layouts.kit_folder(ctx.dest)
        if layout.root.resolve() == kit.resolve():   # the kit's own rebuild: it is in place
            return {}
        new, old = kit.with_name(layouts.KIT + '.new'), kit.with_name(layouts.KIT + '.old')
        try:
            remove(new)   # what a cancelled or failed run left
            remove(old)
        except OSError as e:
            raise InstallError('kit.in_use', path=str(e.filename or old)) from None
        files = []
        for name in layouts.KIT_ITEMS:
            src = layout.root / name
            if src.is_dir():
                files += [f for f in sorted(src.rglob('*')) if f.is_file() and '__pycache__' not in f.parts]
            elif src.is_file():
                files.append(src)
        total, done = size_of(files), 0
        rep.progress('kit', 'copy', 0, total, 'bytes', force=True)
        try:
            for f in files:
                dst = new / f.relative_to(layout.root)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dst)
                done += f.stat().st_size
                rep.progress('kit', 'copy', done, total, 'bytes')
        except OSError as e:
            raise InstallError('kit.copy_failed', path=str(e.filename or new), detail=str(e)) from None
        # An open rebuild window, or a layout generator the game's settings menu started, holds files of the old kit:
        # then nothing is replaced, and the message asks to close the game and run the setup again
        moved = False
        try:
            if kit.exists():
                os.replace(kit, old)
                moved = True
            os.replace(new, kit)
        except OSError:
            if moved and not kit.exists():
                os.replace(old, kit)   # the game keeps the kit it had
            raise InstallError('kit.in_use', path=str(kit)) from None
        try:
            remove(old)
        except OSError as e:
            rep.log(f'kit: the old kit stays until the next run: {e}')
        rep.log(f'kit: {len(files)} files, {total / GiB:.2f} GiB in {kit}')
        return {'bytes': total}

    def settle(self, ctx):
        if not layouts.uses_kit(ctx.layout):
            return
        kit = layouts.kit_folder(ctx.dest).resolve()
        if ctx.layout.root.resolve() != kit:
            ctx.layout = layouts.release_layout(kit)
            ctx.reporter.log(f'kit: the next steps run from {kit}')


def adopt_old_temp(layout, dest, temp):
    """An install by a setup before the build kit has its temp folder (generated C, lift cache, objects) in that
    setup's folder: <setup>/temp/<install name>-<hash>, the setup build-cache/rebuild.txt names. The first run of a
    setup with the build kit moves it into the install folder when both are on one disk, and the steps' keys decide
    what of it still holds. On another disk the new temp folder starts empty: an update recompiles everything anyway
    (the compiler's path is in every compile command), so a copy would save only part of the lift.
    Runs before the run's log opens in temp; returns the line for the log, None when there was nothing to move."""
    if not layouts.uses_kit(layout) or temp != dest / layouts.TEMP_IN_DEST or temp.exists():
        return None
    try:
        lines = (dest / 'build-cache' / 'rebuild.txt').read_text(encoding='utf-8').splitlines()
    except OSError:
        return None
    if len(lines) < 4 or lines[1] != '-c' or not os.path.isabs(lines[3]):
        return None
    old = layouts.temp_folder(Path(lines[3]) / 'temp', dest)
    if not (old / 'gen').is_dir():
        return None
    try:
        temp.parent.mkdir(parents=True, exist_ok=True)
        os.replace(old, temp)
        return f'temp: moved the temp folder of the setup in {lines[3]} to {temp}'
    except OSError as e:
        return f'temp: the temp folder {old} stays where it is ({e}); {temp} starts empty'


# ---- 2. fonts

class Fonts(Step):
    """The fonts the game's Chinese, Korean and Traditional Chinese text needs from the system: the player's own six
    BFTTF files (--fonts), else the pinned Noto Sans CJK face of the language. A set already installed by an older
    setup from the console's firmware is kept. A failed download warns and is tried again on the next run; the game
    stops in that language until the fonts are there."""

    id = 'fonts'

    def key(self, ctx):
        lang = requested_lang(ctx)
        if lang not in ini.NEED_SHARED_FONTS:
            return fingerprint('fonts-2', 'not-needed')
        own = getattr(ctx.options, 'fonts', None)
        if own:
            return fingerprint('fonts-2', 'player', str(Path(own)), font_folder_stamp(own))
        return fingerprint('fonts-2', 'noto', lang, NOTO_VERSION, NOTO_FACES[lang])

    def current(self, ctx, record):
        target = ctx.dest / SHARED_FONTS
        if not target.exists() and target.with_name(SHARED_FONTS + '.old').exists():
            return False
        lang = requested_lang(ctx)
        return lang not in ini.NEED_SHARED_FONTS or shared_fonts_serve(ctx.dest, lang)

    def verify(self, ctx, record):
        lang = requested_lang(ctx)
        return lang not in ini.NEED_SHARED_FONTS or shared_fonts_serve(ctx.dest, lang)

    def stage(self, ctx, lang, out):
        """Write the six files and manifest.json into out; returns False when nothing could be staged (warned)."""
        own = getattr(ctx.options, 'fonts', None)
        if own:
            own = Path(own)
            missing = [name for name in SHARED_FONT_FILES if not (own / name).is_file()]
            if missing:
                raise InstallError('check.fonts_incomplete', path=str(own), files=', '.join(missing))
            for name in SHARED_FONT_FILES:
                data = (own / name).read_bytes()
                try:
                    bfttf.decode(data)
                except ValueError as e:
                    raise InstallError('check.fonts_invalid', path=str(own / name), detail=str(e)) from None
                (out / name).write_bytes(data)
            manifest = {'source': 'player'}
        else:
            try:
                font = fetch_noto(ctx, lang)
            except OSError as e:
                ctx.reporter.warning('warn.fonts_download_failed', lang=lang,
                                     url=NOTO_URL.format(version=NOTO_VERSION, path=NOTO_FACES[lang][0]),
                                     detail=str(e)[:300])
                return False
            data = bfttf.encode(font)
            for name in SHARED_FONT_FILES:
                (out / name).write_bytes(data)
            # The OFL asks that its text travel with the font.
            shutil.copy2(ctx.layout.tools / 'data' / 'noto-cjk-OFL.txt', out / 'OFL.txt')
            manifest = {'source': 'noto', 'lang': lang, 'version': NOTO_VERSION, 'file': NOTO_FACES[lang][0],
                        'license': 'SIL Open Font License 1.1', 'license_url': NOTO_LICENSE}
        (out / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='utf-8')
        return True

    def run(self, ctx):
        target = ctx.dest / SHARED_FONTS
        new, old = target.with_name(SHARED_FONTS + '.new'), target.with_name(SHARED_FONTS + '.old')
        # Recover a run stopped between the two renames, even when this run needs no fonts.
        try:
            if not target.exists() and old.exists():
                os.replace(old, target)
        except OSError as e:
            raise InstallError('fonts.copy_failed', path=str(target), detail=str(e)) from None
        lang = getattr(ctx, 'lang', None) or requested_lang(ctx)
        if lang not in ini.NEED_SHARED_FONTS:
            return {}
        if not getattr(ctx.options, 'fonts', None) and shared_fonts_ready(ctx.dest) \
                and shared_fonts_manifest(ctx.dest).get('source') != 'noto':
            return {'files': len(SHARED_FONT_FILES), 'kept': True}   # the console's or the player's own set
        out = ctx.temp / 'shared-fonts'
        remove(out)
        out.mkdir(parents=True)
        if not self.stage(ctx, lang, out):
            remove(out)
            if shared_fonts_ready(ctx.dest):
                return {'files': len(SHARED_FONT_FILES), 'kept': True}
            return {}
        ctx.reporter.progress('fonts', 'copy', force=True)

        def clean(path):
            try:
                remove(path)
            except OSError as e:
                ctx.reporter.log(f'fonts: could not remove {path}: {e}')

        try:
            ctx.dest.mkdir(parents=True, exist_ok=True)
            remove(new)
            # Stage on the destination's volume: the temp folder may be on another drive (--temp).
            shutil.copytree(out, new)
            remove(old)   # target is present whenever an earlier backup needed recovery
            if target.exists():
                os.replace(target, old)
            os.replace(new, target)
        except (OSError, KeyboardInterrupt) as e:
            if not target.exists() and old.exists():
                try:
                    os.replace(old, target)
                except OSError as rollback_error:
                    ctx.reporter.log(f'fonts: the previous set remains in {old}: {rollback_error}')
            clean(new)
            if isinstance(e, KeyboardInterrupt):
                raise
            raise InstallError('fonts.copy_failed', path=str(target), detail=str(e)) from None
        clean(old)
        clean(out)
        return {'files': len(SHARED_FONT_FILES)}


# ---- 3. extract

class Extract(Step):
    id = 'extract'

    def key(self, ctx):
        # The output is whatever matches the expected hashes, whichever files and tools produced it.
        return fingerprint('extract-1', ctx.layout.expected(game_version(ctx)))

    def current(self, ctx, record):
        # A dump of another update than the installed one (1.2.1 -> 1.4.3) installs again; the check identifies it.
        exefs, _ = dump_inputs(ctx)
        installed = ctx.dest / 'exefs' / 'main'
        if exefs is not None and (exefs / 'main').is_file() and installed.is_file() \
                and extract.sha256(exefs / 'main') != extract.sha256(installed):
            return False
        expected = expected_update(ctx)
        romfs = ctx.dest / 'romfs'
        if extract.exefs_problems(ctx.dest / 'exefs', expected) or not extract.romfs_verified(romfs, expected):
            return False
        st = (romfs / 'romfs.bin').stat()
        return st.st_size == record.get('romfs_size') and st.st_mtime_ns == record.get('romfs_mtime_ns')

    def verify(self, ctx, record):
        rep = ctx.reporter
        return extract.verify_romfs_full(ctx.dest / 'romfs', expected_update(ctx),
                                         lambda d, t: rep.progress('check', 'verify_romfs', d, t, 'bytes'))

    def run(self, ctx):
        dest, rep = ctx.dest, ctx.reporter
        expected = expected_update(ctx)
        exefs, romfs_input = dump_inputs(ctx)
        if exefs is None or romfs_input is None:
            raise InstallError('check.inputs_needed')
        ctx.state['inputs'] = {'exefs': {'path': str(exefs)},
                               'romfs': {'path': str(romfs_input), 'kind': 'folder' if romfs_input.is_dir() else 'image'}}
        ctx.save()

        dest.mkdir(parents=True, exist_ok=True)
        rep.progress('extract', 'exefs', force=True)
        staged = dest / 'exefs.new'
        try:
            remove(staged)
            staged.mkdir()
            for name in EXEFS_FILES:
                shutil.copy2(exefs / name, staged / name)
            problems = extract.exefs_problems(staged, expected)
            if problems:
                raise InstallError('extract.exefs_mismatch', version=game_version(ctx), modules=', '.join(problems))
            remove(dest / 'exefs')
            os.replace(staged, dest / 'exefs')
        finally:
            remove(staged)
        if extract.sha256(dest / 'exefs' / 'main.npdm') != expected['exefs_sha256']['main.npdm']:
            rep.warning('warn.npdm_differs', version=game_version(ctx))

        romfs = dest / 'romfs'
        if self.id in ctx.forced:
            remove(romfs)   # the full check failed: index.json still claims the earlier result
        if not extract.romfs_verified(romfs, expected):
            phase = 'pack' if romfs_input.is_dir() else 'copy_image'
            rep.progress('extract', phase, force=True)
            work = extract.pack_romfs_folder if romfs_input.is_dir() else extract.adopt_romfs_image
            try:
                work(romfs_input, romfs, expected, lambda d, t: rep.progress('extract', phase, d, t, 'bytes'))
            except extract.RomfsMismatch as e:
                raise romfs_mismatch(e, game_version(ctx)) from None
            except ValueError as e:
                raise InstallError('check.romfs_not_image', path=str(romfs_input), detail=str(e)) from None
            except OSError as e:
                raise InstallError('extract.romfs_write_failed', path=str(romfs), detail=str(e)) from None
        (dest / 'profile').mkdir(exist_ok=True)
        st = (romfs / 'romfs.bin').stat()
        return {'romfs_size': st.st_size, 'romfs_mtime_ns': st.st_mtime_ns}


# ---- 4. lift

EMITTED = re.compile(r'^emitted (\d+)/(\d+) chunks')
DISCOVERED = re.compile(r'^(\w+): \d+ functions \(.*discovery')


CHEAT_PLACES = ('cheats', 'atmosphere/contents/0100F2C0115B6000/cheats', 'contents/0100F2C0115B6000/cheats',
                '0100F2C0115B6000/cheats')


def cheat_files(ctx):
    """The Atmosphere cheat files of the mods folder (<dest>/mods/<mod>/cheats/*.txt and the Atmosphere places, as
    tools/cheats.py finds them), for the lift key. All of them: the ones the build reads go by the build id of the
    installed main, and the keys are computed before Extract runs (runner plan), when a fresh install has no main and an
    update may still have another version's."""
    mods = ctx.dest / 'mods'
    if not mods.is_dir():
        return []
    return sorted(f for mod in mods.iterdir() if mod.is_dir() for where in CHEAT_PLACES
                  for f in ((mod / where).glob('*.txt') if (mod / where).is_dir() else ()))


EXEFS_PLACES = ('exefs', 'atmosphere/contents/0100F2C0115B6000/exefs', 'contents/0100F2C0115B6000/exefs',
                '0100F2C0115B6000/exefs')


def exefs_files(ctx):
    """The ExeFS patch files of the mods folder (.ips and .pchtxt in each mod's exefs places and its
    atmosphere/exefs_patches/<name>/, as tools/exefs_patches.py finds them), for the lift key."""
    mods = ctx.dest / 'mods'
    if not mods.is_dir():
        return []
    out = []
    for mod in (m for m in mods.iterdir() if m.is_dir()):
        folders = [mod / w for w in EXEFS_PLACES if (mod / w).is_dir()]
        patches = mod / 'atmosphere' / 'exefs_patches'
        folders += [d for d in patches.iterdir() if d.is_dir()] if patches.is_dir() else []
        out += [f for d in folders for f in d.iterdir() if f.is_file() and f.suffix.lower() in ('.ips', '.pchtxt')]
    return sorted(out)


def plugin_files(ctx):
    """The exlaunch plugins of the mods folder (each mod's exefs/subsdk*, in the first ExeFS place, as
    tools/exefs_plugins.py finds them), by mod name, for the lift key and the plugin stage."""
    mods = ctx.dest / 'mods'
    if not mods.is_dir():
        return []
    out = []
    for mod in sorted((m for m in mods.iterdir() if m.is_dir()), key=lambda m: m.name):
        exefs = next((mod / w for w in EXEFS_PLACES if (mod / w).is_dir()), None)
        if exefs:
            out += sorted((f for f in exefs.iterdir() if f.is_file() and f.name.lower().startswith('subsdk')),
                          key=lambda f: f.name.lower())
    return out


def plugins_status(ctx):
    """The build's plugin status file (tools/exefs_plugins.py --status), which runtime/mods.c reads."""
    return ctx.dest / 'build-cache' / 'plugins.status'


def plugins_stale(ctx):
    """True when the game listed a plugin whose start differed from the build (build-cache/plugins.stale, runtime/mods.c
    mods_plugin_off): the plugin's record comes from the lift's service run and the exe's patch sets from the compile,
    so both are out of date, while their keys, made of the files the steps read, are unchanged. Only Lift.run clears
    the file."""
    try:
        return bool((ctx.dest / 'build-cache' / 'plugins.stale').read_text(encoding='utf-8', errors='replace').strip())
    except OSError:
        return False


def built_plugins(status, files, mods):
    """The files of the plugins the status file lists as built (kind `plugin`), in the order of files. The key is
    FNV-1a 32 of "<mod folder>/<path in the mod>", as tools/exefs_plugins.py and runtime/mods.c compute it."""
    if not status.is_file():
        return []
    built = {line.split('\t')[0] for line in status.read_text(encoding='utf-8').splitlines()
             if len(line.split('\t')) >= 3 and line.split('\t')[2] == 'plugin'}

    def key(f):
        rel = f.relative_to(mods).as_posix()
        h = 0x811C9DC5
        for b in rel.encode():
            h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
        return f'{h:08X}'
    return [f for f in files if key(f) in built]


def exefs_status(ctx):
    """The build's ExeFS patch status file (tools/exefs_patches.py --status), which runtime/mods.c reads."""
    return ctx.dest / 'build-cache' / 'exefs.status'


def exefs_data(ctx):
    """The data writes of the mods' ExeFS patch files (tools/exefs_patches.py --data), which runtime/mods.c stores into
    main before the game runs."""
    return ctx.dest / 'build-cache' / 'exefs.data'


def cheats_status(ctx):
    """The build's cheat status file (tools/cheats.py --status), which runtime/cheats.c reads: in build-cache, not in a
    mod's own cheats folder, which the player (or TKMM's merge) may empty."""
    return ctx.dest / 'build-cache' / 'cheats.status'


class Lift(Step):
    id = 'lift'
    transient = True

    def key(self, ctx):
        # fingerprint takes a file's name and content only; the paths under mods/ go in too, because tools/cheats.py
        # and tools/exefs_patches.py name each patch set after its mod folder, so a renamed folder needs a lift
        # A mod plugin is built by running its init on a totk.exe of this build (tools/exefs_plugins.py), so the
        # runtime is in the key too when there is one, and this file, which runs that stage: a plugin stage that failed
        # (warn.plugins_skipped, the game built without the plugins) runs again once a release changes it.
        files = cheat_files(ctx) + exefs_files(ctx) + plugin_files(ctx)
        extra = [ctx.layout.tools / 'exefs_plugins.py', Path(__file__), runtime_key(ctx)] if plugin_files(ctx) else []
        return fingerprint('lift-5', ctx.keys['extract'], ctx.layout.recomp, ctx.layout.patches(game_version(ctx)),
                           ctx.layout.tools / 'cheats.py', ctx.layout.tools / 'exefs_patches.py', *extra, *files,
                           *(f.relative_to(ctx.dest / 'mods').as_posix() for f in files))

    def current(self, ctx, record):
        gen = ctx.temp / 'gen'
        stamp = gen / STAMP
        return ((gen / 'layout.json').is_file() and stamp.is_file() and stamp.read_text().strip() == ctx.keys['lift']
                and not plugins_stale(ctx))

    def run(self, ctx):
        # gen/ of the last run stays: gen.py lifts again only the chunks whose inputs changed
        # (gen/<mod>/lift_cache.json; TOTK_LIFT_CACHE=0 lifts all), rewrites only those whose C changed (and removes
        # the ones a smaller partition no longer has), so Ninja recompiles only those
        layout, rep, gen = ctx.layout, ctx.reporter, ctx.temp / 'gen'
        (gen / STAMP).unlink(missing_ok=True)
        rep.progress('lift', 'discover', force=True)

        def parse(line):
            m = EMITTED.match(line)
            if m:
                rep.progress('lift', 'emit', int(m.group(1)), int(m.group(2)), 'chunks')

        # The code cheats of the mods' cheat files and the mods' ExeFS patch files become patch sets and data writes
        # (tools/cheats.py, tools/exefs_patches.py); their status files tell the runtime what the build has. Both are
        # the player's downloads, so files the tools refuse cost those cheats or patches, not the install: the game is
        # built without them and the setup warns.
        plain = layout.patches(game_version(ctx))
        # (tool, patch file it writes, its outputs for the runtime: the status first, then the data file, the files it
        # reads, the warning when it fails)
        stages = [('cheats.py', 'patches-cheats.txt', [cheats_status(ctx)], cheat_files(ctx), 'warn.cheats_skipped'),
                  ('exefs_patches.py', 'patches-exefs.txt', [exefs_status(ctx), exefs_data(ctx)], exefs_files(ctx),
                   'warn.exefs_skipped')]
        patches, skipped = plain, {}

        def drop(outputs):   # no status: the runtime treats every such file as not built
            for f in outputs:
                f.unlink(missing_ok=True)

        for tool, out, outputs, inputs, warn in stages:
            drop(outputs)
            if not inputs:
                continue
            code, log = run_tool(ctx, 'lift', layout.tools / tool,
                                 ['--exefs', ctx.dest / 'exefs', '--mods', ctx.dest / 'mods', '--patches', patches,
                                  '--out', ctx.temp / out, '--status', outputs[0],
                                  *(['--data', outputs[1]] if len(outputs) > 1 else [])])
            if code:
                drop(outputs)
                skipped[warn] = log
            else:
                patches = ctx.temp / out
        args = ['--exefs', ctx.dest / 'exefs', '--out', gen]
        # The mods' exlaunch plugins (tools/exefs_plugins.py, after the design in #845 by itaskaev2): a lift with the
        # plugins in the layout, a totk.exe of it in build/ (the compile step's folder, so it recompiles only what
        # the hook sites change after), the plugin service run, and the plugins' patch sets for the lift below. A
        # refused plugin gets its reason in plugins.status; a failed stage costs the plugins, not the install.
        plugins = plugin_files(ctx)
        drop([plugins_status(ctx), ctx.dest / 'build-cache' / 'plugins.stale'])
        lift_plugins = []
        if plugins:
            listed = ['--plugins', ','.join(str(f) for f in plugins)]
            # An init that calls into main where the lift has no function start crashes its service run; the tool
            # names those addresses (--entries-out), and one more lift with them as `entry` lines lets the init go on
            # (Zonai Fieldworks calls the second word of a 1.4.3 function). Each round adds what the last one found.
            lift_patches, found = patches, []
            for _ in range(PLUGIN_ENTRY_ROUNDS):
                code, log = run_tool(ctx, 'lift', layout.recomp / 'gen.py', args + ['--patches', lift_patches] + listed,
                                     parse)
                if not code:
                    code, log = run_tool(ctx, 'lift', layout.tools / 'build_game.py', build_args(ctx, gen))
                if not code:
                    # the service run's totk.exe loads its DLLs from its own folder, as the installed one does
                    for dll in layout.dlls:
                        replace_file(dll, ctx.temp / 'build' / dll.name)
                    entries_file = ctx.temp / 'plugin-entries.txt'
                    entries_file.unlink(missing_ok=True)
                    code, log = run_tool(ctx, 'lift', layout.tools / 'exefs_plugins.py', [
                        '--exe', ctx.temp / 'build' / ('totk' + EXE), '--out', ctx.temp / 'plugins', '--mods',
                        ctx.dest / 'mods', '--exefs', ctx.dest / 'exefs', '--patches', lift_patches,
                        '--patches-out', ctx.temp / 'patches-plugins.txt', '--status', plugins_status(ctx),
                        '--entries-out', entries_file])
                    # exit 1 with a status file: refused plugins, their reasons in it; the rest goes on
                    if plugins_status(ctx).is_file() and (ctx.temp / 'patches-plugins.txt').is_file():
                        code = 0
                if code:
                    break
                new = [line for line in (entries_file.read_text(encoding='utf-8').splitlines()
                                         if entries_file.is_file() else []) if line and line not in found]
                if not new:
                    break
                found += new
                lift_patches = ctx.temp / 'patches-entries.txt'
                lift_patches.write_text(Path(patches).read_text(encoding='utf-8') + '\n' + '\n'.join(found) + '\n',
                                        encoding='utf-8')
            if code:
                drop([plugins_status(ctx)])
                skipped['warn.plugins_skipped'] = log
            else:
                patches = ctx.temp / 'patches-plugins.txt'
                # With one plugin built, the layout keeps every plugin of the service runs: the records hold addresses
                # of that layout. A refused plugin stays loaded at play, its init never runs (no patch set).
                if built_plugins(plugins_status(ctx), plugins, ctx.dest / 'mods'):
                    lift_plugins = plugins
        if lift_plugins:
            args += ['--plugins', ','.join(str(f) for f in lift_plugins)]
        code, log = run_tool(ctx, 'lift', layout.recomp / 'gen.py', args + ['--patches', patches], parse)
        if code and patches != plain:
            for tool, out, outputs, inputs, warn in stages:
                if inputs and warn not in skipped:
                    drop(outputs)
                    skipped[warn] = log
            if lift_plugins:
                drop([plugins_status(ctx)])
                skipped.setdefault('warn.plugins_skipped', log)
            args = ['--exefs', ctx.dest / 'exefs', '--out', gen]
            code, log = run_tool(ctx, 'lift', layout.recomp / 'gen.py', args + ['--patches', plain], parse)
        if code:
            raise InstallError('lift.failed', code=code, log=str(log))
        # The mods' data writes must stay off the bytes the lifted code reads as constants (its jump tables), which only
        # the lift knows: gen.py lists them in folded.txt, and a file that writes them becomes unsupported
        if exefs_data(ctx).is_file():
            code, log = run_tool(ctx, 'lift', layout.tools / 'exefs_patches.py',
                                 ['--exefs', ctx.dest / 'exefs', '--status', exefs_status(ctx), '--data',
                                  exefs_data(ctx), '--folded', gen / 'main' / 'folded.txt'])
            if code:
                drop([exefs_status(ctx), exefs_data(ctx)])
                skipped.setdefault('warn.exefs_skipped', log)
        for warn, log in skipped.items():
            rep.warning(warn, log=str(log))
        (gen / STAMP).write_text(ctx.keys['lift'] + '\n')
        return {}


# ---- 5. compile

NINJA_LINE = re.compile(r'^\[(\d+)/(\d+)\] ')


def runtime_key(ctx):
    """Fingerprint of what totk.exe is built from besides the lifted code: the runtime, the toolchain and the build
    tools. Shader preparation depends on these, not on the code cheats a lift adds."""
    layout, cpu = ctx.layout, getattr(ctx, 'cpu', 'v3')
    # without the lines that name clang's folder: the build kit of a moved install folder is the same toolchain
    clang = '\n'.join(line for line in subprocess.run([str(layout.clang), '--version'], capture_output=True,
                                                       text=True).stdout.splitlines()
                      if not line.startswith(('InstalledDir:', 'Configuration file:')))
    tools = [layout.tools / n for n in ('build_game.py', 'romfs_index.py', 'check_content.py', 'check_isa.py')]
    return fingerprint('runtime-1', cpu, layout.runtime_lib_for(cpu), layout.runtime, layout.deps or 'system',
                       layout.sysroot or 'host', *tools, clang, *[d.name for d in layout.dlls])


def build_args(ctx, gen):
    """tools/build_game.py's arguments for a totk.exe of the lifted C in gen, built in <temp>/build."""
    layout, dest = ctx.layout, ctx.dest
    cpu = getattr(ctx, 'cpu', 'v3')
    lib = layout.runtime_lib_for(cpu)
    pgo = layout.pgo(game_version(ctx))
    return ['--gen', gen, '--out', ctx.temp / 'build', '--toolchain', layout.llvm, '--cpu', cpu,
            *(['--deps', layout.deps] if layout.deps else []), *(['--sysroot', layout.sysroot] if layout.sysroot else []),
            '--runtime', layout.runtime, *(['--runtime-lib', lib] if lib else ()), *(['--pgo', pgo] if pgo else ()),
            '--ninja', layout.ninja,
            '--version', version_tag(game_version(ctx)), '--expected', layout.expected(game_version(ctx)),
            '--exefs', dest / 'exefs', '--romfs', dest / 'romfs',
            '--profile', dest / 'profile',
            # the build kit and the temp folder move with the install folder: Ninja's paths relative to the kit
            *(['--portable'] if layouts.uses_kit(layout) else [])]


class Compile(Step):
    id = 'compile'

    def key(self, ctx):
        # The release string too: build_game.py bakes the VERSION of the tools' folder into totk.exe (the menu's title
        # line), and a release that leaves the lift and the runtime alone would otherwise keep the old exe and its
        # old version.
        return fingerprint('compile-4', ctx.keys['lift'], runtime_key(ctx), ctx.layout.release,
                           ctx.layout.pgo(game_version(ctx)) or 'no profile')

    def current(self, ctx, record):
        exe = ctx.dest / ('totk' + EXE)
        if not exe.is_file() or not (ctx.dest / 'romfs-index.bin').is_file():
            return False
        if plugins_stale(ctx):   # the lift runs (Lift.current), and a transient step runs only with the step after it
            return False
        if not all((ctx.dest / d.name).is_file() for d in ctx.layout.dlls):
            return False
        return file_sha256(exe) == record.get('exe_sha256')

    def run(self, ctx):
        layout, rep, dest = ctx.layout, ctx.reporter, ctx.dest
        build = ctx.temp / 'build'
        phase = ['compile']

        def parse(line):
            m = NINJA_LINE.match(line)
            if m:
                rep.progress('compile', phase[0], int(m.group(1)), int(m.group(2)), 'objects')
            elif line.startswith('compile: '):
                phase[0] = 'link'
                rep.progress('compile', 'link', force=True)

        rep.progress('compile', 'compile', force=True)
        cpu = getattr(ctx, 'cpu', 'v3')
        code, log = run_tool(ctx, 'compile', layout.tools / 'build_game.py', build_args(ctx, ctx.temp / 'gen'), parse)
        exe = build / ('totk' + EXE)
        if code and link_output_locked(log):
            raise InstallError('compile.exe_locked', path=str(exe), log=str(log))
        if code or not exe.is_file():
            raise InstallError('compile.failed', code=code, log=str(log))
        try:
            replace_file(exe, dest / exe.name)
        except PermissionError:
            raise InstallError('compile.exe_in_use', path=str(dest / exe.name)) from None
        replace_file(build / 'romfs-index.bin', dest / 'romfs-index.bin')
        for dll in layout.dlls:
            replace_file(dll, dest / dll.name)
        return {'exe_sha256': file_sha256(dest / exe.name), 'cpu': cpu}


# ---- 6. prepare

TRANSLATED = re.compile(r'gfx_shader: prepare: (\d+) of (\d+) pairs')
# runtime/vk_pipeline.c lb_warm_prepared: variants the driver crashed on in an earlier run (tools/prepare_shaders.py
# runs the driver step again after such a crash)
SKIPPED = re.compile(r'prepare-shaders: (\d+) variants skipped: the graphics driver crashed')


ASPECT_SIZES = screens.ASPECT_SIZES


class Prepare(Step):
    id = 'prepare'

    def key(self, ctx):
        layout = ctx.layout
        xlate_id = layout.xlate.with_suffix('.id')
        tools = [layout.tools / n for n in ('prepare_shaders.py', 'shader_census.py', 'make_romfs_patches.py',
                                            'pack_shader_cache.py', 'ultrawide_layout.py', 'button_icons.py')]
        # not the compile key: a rebuild for the mods' code cheats keeps the prepared shaders
        return fingerprint('prepare-2', ctx.keys['extract'], runtime_key(ctx), layout.xlate, xlate_id,
                           shader_list_text(layout), *tools)

    def current(self, ctx, record):
        dest = ctx.dest
        xlate = dest / ctx.layout.xlate.name
        return ((dest / 'shader-prepared.bin').is_file() and (dest / 'romfs-patches' / 'manifest.tsv').is_file()
                and xlate.is_file() and file_sha256(xlate) == record.get('xlate_sha256'))

    def run(self, ctx):
        layout, rep, dest = ctx.layout, ctx.reporter, ctx.dest
        xlate = dest / layout.xlate.name
        if xlate.is_file() and file_sha256(xlate) != file_sha256(layout.xlate):
            # Another translator: its cache keys differ, so the old translations would only take space.
            for name in ('shader-cache', 'shader-prepared.bin'):
                remove(dest / name)
        # totk.exe starts totk_xlate.exe as a child while it prepares shaders; a preparation that was stopped from
        # outside leaves that child holding this file, and Windows then refuses to replace it (issue #174).
        try:
            replace_file(layout.xlate, xlate)
        except PermissionError:
            raise InstallError('prepare.xlate_in_use', path=str(xlate)) from None
        xlate_id = layout.xlate.with_suffix('.id')
        if xlate_id.is_file():
            try:
                replace_file(xlate_id, xlate.with_suffix('.id'))
            except PermissionError:
                raise InstallError('prepare.xlate_in_use', path=str(xlate.with_suffix('.id'))) from None
        else:
            remove(xlate.with_suffix('.id'))

        rep.progress('prepare', 'romfs_patches', force=True)
        remove(dest / 'romfs-patches')
        code, log = run_tool(ctx, 'prepare', layout.tools / 'make_romfs_patches.py',
                             ['--version', version_tag(game_version(ctx)), '--romfs', dest / 'romfs', '--out',
                              dest / 'romfs-patches'])
        if code:
            raise InstallError('prepare.romfs_patches_failed', code=code, log=str(log))
        # The same with Xbox and PlayStation button icons in the prompts, for prompts = xbox and playstation
        # (make_romfs_patches.py --prompts): romfs-patches-xbox for the Nintendo pad layout, romfs-patches-xbox-label
        # for xbox and auto, and romfs-patches-playstation / -playstation-xbox likewise (runtime/input_map.c
        # input_prompts_folder). All are written on every install, so the menu choices work without another run of
        # the setup. Optional: when one fails, the game keeps the Switch prompts with that layout and the menu says the
        # files are missing, so the setup warns once and goes on. The keyboard and mouse prompts are the PcPrompts
        # step's: they follow totk.ini's bindings.
        failed = None
        for style in screens.PAD_PROMPTS:
            out = dest / f'romfs-patches-{style}'
            remove(out)
            code, log = run_tool(ctx, f'prepare-{style}', layout.tools / 'make_romfs_patches.py',
                                 ['--version', version_tag(game_version(ctx)), '--romfs', dest / 'romfs', '--out', out,
                                  '--prompts', style])
            if code:
                remove(out)
                failed = failed or (code, log)
        if failed:
            rep.warning('warn.xbox_prompts_failed', code=failed[0], log=str(failed[1]))

        shader_list = layout.shader_list
        if not shader_list:
            shader_list = ctx.temp / 'shader_list.tsv'
            shader_list.write_text(shader_list_text(layout), encoding='utf-8', newline='\n')

        skipped = [0]

        def parse(line):
            m = TRANSLATED.search(line)
            if m:
                rep.progress('prepare', 'translate', int(m.group(1)), int(m.group(2)), 'shaders')
            elif SKIPPED.search(line):
                skipped[0] = int(SKIPPED.search(line).group(1))
            elif 'listed variants' in line:
                rep.progress('prepare', 'translate', force=True)
            elif 'gfx_shader: prepare:' in line and 'translated' in line and 'programs' in line:
                rep.progress('prepare', 'libraries', force=True)

        rep.progress('prepare', 'seed', force=True)
        code, log = run_tool(ctx, 'prepare', layout.tools / 'prepare_shaders.py',
                             [dest, '--version', version_tag(game_version(ctx)), '--romfs', dest / 'romfs', '--exefs',
                              dest / 'exefs', '--list', shader_list], parse)
        if code or not (dest / 'shader-prepared.bin').is_file():
            # The loader stopped the game before it ran: name the library rather than exit code 127
            missing = loader_missing(log)
            if missing:
                raise InstallError('prepare.libraries_missing', libraries=', '.join(missing),
                                   packages=library_packages(missing), log=str(log))
            raise InstallError('prepare.shaders_failed', code=code, log=str(log))
        if skipped[0]:
            rep.warning('warn.shaders_skipped', count=skipped[0], log=str(log))

        # One shader-cache.pack instead of four files per shader (~117,000): totk.exe reads the pack first.
        rep.progress('prepare', 'pack', force=True)
        code, log = run_tool(ctx, 'prepare', layout.tools / 'pack_shader_cache.py', [dest / 'shader-cache'])
        if code:
            raise InstallError('prepare.pack_failed', code=code, log=str(log))
        return {'xlate_sha256': file_sha256(xlate)}


# ---- 6b. Keyboard and mouse prompts

def bind_lines(dest):
    """The bind_ lines of the install's totk.ini (the Controls tab writes them), '' without the file."""
    try:
        text = (dest / 'totk.ini').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''
    return '\n'.join(s for s in (line.split('#')[0].split(';')[0].strip() for line in text.splitlines())
                     if s.lower().startswith('bind_'))


def pc_binds(dest):
    """make_romfs_patches.py's --binds argument for the keyboard and mouse prompts: totk.ini when it has bind_ lines."""
    return ['--binds', dest / 'totk.ini'] if bind_lines(dest) else []


class PcPrompts(Step):
    """romfs-patches-pc (16:9), for prompts = pc: the prompts drawn as the keys and mouse buttons of totk.ini's bind_
    lines (make_romfs_patches.py --prompts pc --binds), the keyboard defaults without them. Its own step, keyed by those
    lines, so running the setup again after a change of the bindings draws the prompts again and leaves the shaders
    alone. The shaped romfs-patches-pc-<w>x<h> are the Shapes step's, which follows this key. Optional like the Xbox
    prompts: a failure warns, and the game keeps the Switch prompts."""
    id = 'pc_prompts'

    def key(self, ctx):
        layout = ctx.layout
        tools = [layout.tools / n for n in ('make_romfs_patches.py', 'ultrawide_layout.py', 'button_icons.py')]
        return fingerprint('pc-prompts-1', ctx.keys['extract'], *tools, bind_lines(ctx.dest))

    def current(self, ctx, record):
        return record.get('failed') or (ctx.dest / 'romfs-patches-pc' / 'manifest.tsv').is_file()

    def run(self, ctx):
        layout, rep, dest = ctx.layout, ctx.reporter, ctx.dest
        rep.progress('pc_prompts', 'draw', force=True)
        plain = dest / 'romfs-patches-pc'
        remove(plain)
        code, log = run_tool(ctx, 'prepare-pc', layout.tools / 'make_romfs_patches.py',
                             ['--version', version_tag(game_version(ctx)), '--romfs', dest / 'romfs', '--out', plain,
                              '--prompts', 'pc', *pc_binds(dest)])
        if code:
            remove(plain)
            rep.warning('warn.xbox_prompts_failed', code=code, log=str(log))
            return {'failed': True}
        return {}


# ---- 6b. screen shapes

SHAPED_FOLDER = re.compile(r'^romfs-patches(?:-(?:%s))?-\d+x\d+(?:-hud(?:16|21)x9)?$'
                           % '|'.join(map(re.escape, screens.PROMPTS_STYLES)))
# make_romfs_patches.py writes <folder>.part-<pid> and renames it to <folder> when it is complete. A run that was
# stopped (the PC turned off under a generator the game started, runtime/romfs.c romfs_folders_prepare) leaves its
# folder behind: one whose files did not change for PART_STALE_S is such a leftover, a younger one may belong to a
# generator running now. SHAPED_FOLDER matches neither.
PART_FOLDER = re.compile(r'^romfs-patches[\w.-]*\.part-[\w-]+$')
PART_STALE_S = 3600


def stale_parts(dest, now=None):
    """The leftover .part folders of make_romfs_patches.py runs in dest."""
    now = time.time() if now is None else now
    found = []
    for folder in dest.iterdir() if dest.is_dir() else ():
        if not (folder.is_dir() and not folder.is_symlink() and PART_FOLDER.match(folder.name)):
            continue
        try:
            newest = max([folder.stat().st_mtime] + [f.stat().st_mtime for f in folder.rglob('*')])
        except OSError:
            continue
        if now - newest > PART_STALE_S:
            found.append(folder)
    return found


def hud_width(dest):
    """The selected HUD cap, with the same default as runtime/cfg.c."""
    try:
        text = (dest / 'totk.ini').read_text(encoding='utf-8-sig', errors='replace')
    except OSError:
        text = ''
    value = (screens.ini_value(text, 'hud_width') or 'full').lower()
    return value if value in ('16:9', '21:9') else 'full'


def shape_hud(size, hud):
    """The selected cap when at least 1% narrower than the shape, as make_romfs_patches.py requires."""
    w, h = (int(v) for v in size.split('x'))
    cap = {'16:9': 16 / 9, '21:9': 21 / 9}.get(hud)
    return hud if cap and cap < w / h * 0.99 else None


class Shapes(Step):
    """romfs-patches-<w>x<h> (the UI laid out for a shape, make_romfs_patches.py --aspect) and, with Xbox, PlayStation or
    PC prompts
    in totk.ini, romfs-patches-<style>-<w>x<h> (that layout with those prompts), for the shapes this player needs:
    those of the connected displays and of the totk.ini output_res, one folder per shape (installer/screens.py; the
    game maps its resolution to the folder in runtime/romfs.c overlay_init). A setup before this step wrote all 15
    sizes for every prompts style, 64 folders. The key holds the shapes, prompts style and selected HUD width, so a run after a
    monitor or settings change (or its rebuild mode) writes only these again; the game also starts the generator for a
    folder its settings need and the install lacks, at start and from its menu (runtime/romfs.c romfs_folders_prepare,
    make_romfs_patches.py --background), whose unfinished .part folders the clean-up below leaves alone."""

    id = 'shapes'

    def wanted(self, ctx):
        if not hasattr(ctx, 'shapes_wanted'):
            ctx.shapes_wanted = screens.wanted(ctx.dest)
        return ctx.shapes_wanted

    def key(self, ctx):
        sizes, style = self.wanted(ctx)
        # The pc prompts' shaped folders are drawn from the same bindings as romfs-patches-pc, so they follow its key
        prompts = ctx.keys.get('pc_prompts', '') if style == 'pc' else ''
        # Without a capped folder to write (hud_width full, or no shape wider than the cap) the key stays the one a
        # setup before hud_width wrote, so an existing install does not prepare its shaped folders again
        hud = hud_width(ctx.dest)
        if not any(shape_hud(size, hud) for size in sizes):
            return fingerprint('shapes-2', ctx.keys.get('prepare', ''), prompts, style or 'nintendo', *sizes)
        return fingerprint('shapes-3', ctx.keys.get('prepare', ''), prompts, style or 'nintendo', hud, *sizes)

    def current(self, ctx, record):
        return not record.get('failed') and all((ctx.dest / name / 'manifest.tsv').is_file()
                                               for name in record.get('folders', []))

    def run(self, ctx):
        layout, rep, dest = ctx.layout, ctx.reporter, ctx.dest
        sizes, style = self.wanted(ctx)
        rep.log(f'shapes: displays {screens.displays()}, layouts for {sizes or "none"}, prompts {style or "nintendo"}')
        for old in dest.iterdir() if dest.is_dir() else ():
            if old.is_dir() and SHAPED_FOLDER.match(old.name):
                remove(old)
        version = version_tag(game_version(ctx))
        plain = dest / f'romfs-patches-{style}' if style else None
        folders, failed = [], None
        hud = hud_width(dest)
        for i, size in enumerate(sizes):
            rep.progress('shapes', 'layouts', i, len(sizes), 'shapes', force=True)
            cap = shape_hud(size, hud)
            # Keep the full layout as a fallback, plus only the cap this player selected for this shape.
            for variant in (None, cap) if cap else (None,):
                suffix = '-hud' + variant.replace(':', 'x') if variant else ''
                hud_args = ['--hud', variant] if variant else []
                out = dest / f'romfs-patches-{size}{suffix}'
                code, log = run_tool(ctx, 'shapes', layout.tools / 'make_romfs_patches.py',
                                     ['--version', version, '--romfs', dest / 'romfs', '--out', out, '--aspect', size,
                                      *hud_args])
                if code:
                    raise InstallError('prepare.romfs_patches_failed', code=code, log=str(log))
                folders.append(out.name)
                # Reuse the selected prompts' fonts/messages/table; PC layouts retain the player's bindings.
                if not plain or not (plain / 'manifest.tsv').is_file():
                    continue
                out = dest / f'romfs-patches-{style}-{size}{suffix}'
                code, log = run_tool(ctx, f'shapes-{style}', layout.tools / 'make_romfs_patches.py',
                                     ['--version', version, '--romfs', dest / 'romfs', '--out', out, '--prompts', style,
                                      '--aspect', size, *hud_args, '--reuse', plain,
                                      *(pc_binds(dest) if style == 'pc' else ())])
                if code:
                    remove(out)
                    failed = failed or (code, log)
                else:
                    folders.append(out.name)
        rep.progress('shapes', 'layouts', len(sizes), len(sizes), 'shapes', force=True)
        if failed:
            rep.warning('warn.xbox_prompts_failed', code=failed[0], log=str(failed[1]))
        return {'folders': folders, 'sizes': sizes, 'style': style, 'hud': hud, 'failed': bool(failed)}


# ---- 7. NVIDIA DLSS

# NVIDIA's DLSS library, which NGX loads from the folder of totk.exe (runtime/vk_dlaa.c). The setup does not ship it:
# with --dlss it downloads NVIDIA's own copy from the DLSS SDK repository (NVIDIA RTX SDK license) at a pinned tag and
# checks its hash. The game runs without it; dlaa and the DLSS modes then do nothing.
DLSS_DLL = 'nvngx_dlss.dll'
DLSS_VERSION = '310.9.1'
DLSS_URL = f'https://raw.githubusercontent.com/NVIDIA/DLSS/v{DLSS_VERSION}/lib/Windows_x86_64/rel/{DLSS_DLL}'
DLSS_SIZE = 58956912
DLSS_SHA256 = '3975567b8943c53acce397f2b72380092f84f162d00b0d2c7d08a1025c563983'
DLSS_LICENSE = 'https://github.com/NVIDIA/DLSS/blob/main/LICENSE.txt'


def nvidia_rtx(host):
    """An NVIDIA RTX GPU among the host check's Vulkan devices: the GPUs DLSS runs on."""
    return any('NVIDIA' in d['name'].upper() and 'RTX' in d['name'].upper() for d in (host or {}).get('devices', []))


class Dlss(Step):
    """With --dlss on Windows and an NVIDIA RTX GPU: nvngx_dlss.dll next to totk.exe. A DLSS library the player put
    there (another version) is kept. A failed download warns and is tried again on the next run; the game runs
    without it."""

    id = 'dlss'

    def key(self, ctx):
        if not getattr(ctx.options, 'dlss', False):
            return fingerprint('dlss-1', 'off')
        return fingerprint('dlss-1', DLSS_VERSION, DLSS_SHA256)

    def current(self, ctx, record):
        if record.get('failed'):
            return False
        # The host check runs before planning: a portable install may now have an RTX GPU or be on Windows.
        if record.get('skipped') == 'no_rtx':
            return os.name != 'nt' or not nvidia_rtx(getattr(ctx, 'host', None))
        if record.get('skipped') == 'not_windows':
            return os.name != 'nt'
        if record.get('installed') or record.get('kept'):
            return (ctx.dest / DLSS_DLL).is_file()
        return True

    def run(self, ctx):
        if not getattr(ctx.options, 'dlss', False):
            return {}
        if os.name != 'nt':
            return {'skipped': 'not_windows'}
        if not nvidia_rtx(getattr(ctx, 'host', None)):
            # The box is ticked by default, so most players without an RTX GPU never chose it: a log line, no warning
            ctx.reporter.log('dlss: no NVIDIA RTX GPU among the Vulkan devices, nothing downloaded')
            return {'skipped': 'no_rtx'}
        rep, target = ctx.reporter, ctx.dest / DLSS_DLL
        if target.is_file():
            if file_sha256(target) == DLSS_SHA256:
                return {'installed': DLSS_VERSION}
            rep.warning('warn.dlss_kept', path=str(target))
            return {'kept': True}
        part = ctx.temp / (DLSS_DLL + '.part')
        rep.progress('dlss', 'download', 0, DLSS_SIZE, 'bytes', force=True)
        rep.log(f'dlss: {DLSS_URL} (license {DLSS_LICENSE})')
        try:
            part.parent.mkdir(parents=True, exist_ok=True)
            h, done = hashlib.sha256(), 0
            with urllib.request.urlopen(DLSS_URL, timeout=60) as r, open(part, 'wb') as f:
                while block := r.read(1 << 20):
                    f.write(block)
                    h.update(block)
                    done += len(block)
                    rep.progress('dlss', 'download', min(done, DLSS_SIZE), DLSS_SIZE, 'bytes')
            if done != DLSS_SIZE or h.hexdigest() != DLSS_SHA256:
                raise OSError(f'{done} bytes, SHA-256 {h.hexdigest()[:16]}, not the expected file')
            replace_file(part, target)
            remove(part)
        # urllib's errors, timeouts and a bad file; a connection cut mid-file raises http.client.IncompleteRead,
        # which is not an OSError
        except (OSError, http.client.HTTPException) as e:
            remove(part)
            rep.warning('warn.dlss_download_failed', url=DLSS_URL, detail=str(e)[:300])
            return {'failed': True}
        return {'installed': DLSS_VERSION}


# ---- 7b. NVIDIA DLSS frame generation

# frame_gen = dlssg (runtime/vk_dlssg.cpp) runs through NVIDIA Streamline: five Streamline DLLs (MIT) and NVIDIA's DLSS
# frame generation library (NVIDIA RTX SDK license), which totk.exe loads from its folder. The setup does not ship them:
# with --dlss on an RTX GPU it reads those six files out of NVIDIA's own SDK release zip on GitHub at a pinned version,
# with HTTP range requests (about 11 MB of the 276 MB zip), and checks their hashes. The game runs without them.
SL_VERSION = '2.14.16'
SL_URL = f'https://github.com/NVIDIA-RTX/Streamline/releases/download/v{SL_VERSION}/streamline-sdk-v{SL_VERSION}.zip'
SL_ZIP_SIZE = 276016170
SL_DIR = 'bin/x64/'   # the release builds; bin/x64/development holds others under the same names
SL_FILES = (   # name, size, SHA-256; the list launcher/src/installs.rs DLSSG_FILES checks
    ('sl.interposer.dll', 652928, 'b1d7395aebd7b9722841d64dcf7433680020b6a8e421f851c16d5ba0c2182edf'),
    ('sl.common.dll', 843904, '38eea3b4209afc455636ea372b5933d65fcc13becec6c84d101dcfc4d8648f75'),
    ('sl.dlss_g.dll', 637056, '3ed9538df724993bea8a050195a6a78b9c8c8a566d5b05ade477aab3c390e90f'),
    ('sl.reflex.dll', 388736, '443577e869352436ff7ec8f4d9c90418d3e95368436ce219261e0f4f07a38122'),
    ('sl.pcl.dll', 360064, '5698c38e722318681f215c9fe68e45b9bedd51378acc699d8eee26e961e57770'),
    ('nvngx_dlssg.dll', 7506544, '8d59d49b36410dd6b62fef2503a5871d347415bd85d943fa0848563a95dd50c7'),
)
SL_LICENSE = 'https://github.com/NVIDIA-RTX/Streamline (license.txt; nvngx_dlssg.dll: NVIDIA RTX SDK license)'


class RangeReader(io.RawIOBase):
    """A read-only, seekable view of a remote file of a known size, fetched in 1 MiB blocks by HTTP Range requests, for
    zipfile: reading a few members of a large zip fetches its central directory and those members only. A server that
    answers with the whole file, or a file of another size, raises OSError."""

    BLOCK = 1 << 20

    def __init__(self, url, size):
        super().__init__()
        self.url, self.size, self.pos, self.blocks = url, size, 0, {}

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self.pos, io.SEEK_END: self.size}[whence]
        self.pos = max(0, base + offset)
        return self.pos

    def block(self, i):
        if i not in self.blocks:
            start = i * self.BLOCK
            end = min(start + self.BLOCK, self.size) - 1
            req = urllib.request.Request(self.url, headers={'Range': f'bytes={start}-{end}'})
            with urllib.request.urlopen(req, timeout=60) as r:
                total = (r.headers.get('Content-Range') or '').rpartition('/')[2]
                if getattr(r, 'status', None) != 206 or total != str(self.size):
                    raise OSError(f'no range answer for bytes {start}-{end} of {self.size} '
                                  f'(status {getattr(r, "status", None)}, Content-Range total {total or "none"})')
                data = r.read()
            if len(data) != end - start + 1:
                raise OSError(f'{len(data)} bytes for the range {start}-{end}')
            if len(self.blocks) >= 8:   # zipfile reads forward: a few blocks are enough
                self.blocks.pop(next(iter(self.blocks)))
            self.blocks[i] = data
        return self.blocks[i]

    def readinto(self, b):
        n = min(len(b), self.size - self.pos)
        if n <= 0:
            return 0
        i, off = divmod(self.pos, self.BLOCK)
        chunk = self.block(i)[off:off + n]
        b[:len(chunk)] = chunk
        self.pos += len(chunk)
        return len(chunk)


class Dlssg(Step):
    """With --dlss on Windows and an NVIDIA RTX GPU: the Streamline files of frame_gen = dlssg next to totk.exe. Files
    the player put there (another Streamline version) are kept, all six, as the FSR step does: a mix of versions does
    not load. A failed download warns and is tried again on the next run; the game runs without them."""

    id = 'dlssg'

    def key(self, ctx):
        if not getattr(ctx.options, 'dlss', False):
            return fingerprint('dlssg-1', 'off')
        return fingerprint('dlssg-1', SL_VERSION, *(sha for _, _, sha in SL_FILES))

    def current(self, ctx, record):
        if record.get('failed'):
            return False
        if record.get('skipped') == 'no_rtx':
            return os.name != 'nt' or not nvidia_rtx(getattr(ctx, 'host', None))
        if record.get('skipped') == 'not_windows':
            return os.name != 'nt'
        if record.get('kept'):
            # as in Fsr.current: a differing file still belongs to the player; with only pinned files left, a missing
            # one is downloaded again
            present = [(ctx.dest / name, sha) for name, _, sha in SL_FILES if (ctx.dest / name).is_file()]
            return any(file_sha256(path) != sha for path, sha in present) or len(present) == len(SL_FILES)
        return not record.get('installed') or all((ctx.dest / name).is_file() for name, _, _ in SL_FILES)

    def run(self, ctx):
        if not getattr(ctx.options, 'dlss', False):
            return {}
        if os.name != 'nt':
            return {'skipped': 'not_windows'}
        rep = ctx.reporter
        if not nvidia_rtx(getattr(ctx, 'host', None)):
            rep.log('dlssg: no NVIDIA RTX GPU among the Vulkan devices, nothing downloaded')
            return {'skipped': 'no_rtx'}
        other = [ctx.dest / name for name, _, sha in SL_FILES
                 if (ctx.dest / name).is_file() and file_sha256(ctx.dest / name) != sha]
        if other:
            rep.warning('warn.dlssg_kept', path=str(other[0]))
            return {'kept': True}
        missing = [(name, size, sha) for name, size, sha in SL_FILES if not (ctx.dest / name).is_file()]
        if not missing:
            return {'installed': SL_VERSION}
        total, done = sum(size for _, size, _ in missing), 0
        rep.progress('dlssg', 'download', 0, total, 'bytes', force=True)
        rep.log(f'dlssg: {SL_URL}, {len(missing)} files from {SL_DIR} (license {SL_LICENSE})')
        parts, published = [], []
        try:
            ctx.temp.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(io.BufferedReader(RangeReader(SL_URL, SL_ZIP_SIZE), RangeReader.BLOCK)) as z:
                for name, size, sha in missing:
                    part = ctx.temp / (name + '.part')
                    parts.append(part)
                    h, got = hashlib.sha256(), 0
                    with z.open(SL_DIR + name) as src, open(part, 'wb') as f:
                        while block := src.read(1 << 20):
                            f.write(block)
                            h.update(block)
                            got += len(block)
                            rep.progress('dlssg', 'download', min(done + got, total), total, 'bytes')
                    if got != size or h.hexdigest() != sha:
                        raise OSError(f'{name}: {got} bytes, SHA-256 {h.hexdigest()[:16]}, not the expected file')
                    done += size
            # every file checked before any is published, as the FSR step does
            for (name, _, _), part in zip(missing, parts):
                target = ctx.dest / name
                replace_file(part, target)
                published.append(target)
                remove(part)
        # urllib's errors, timeouts, a bad file, a zip without the member (KeyError) or a broken one (BadZipFile, and
        # zlib.error, EOFError or NotImplementedError from a damaged member)
        except (OSError, http.client.HTTPException, KeyError, zipfile.BadZipFile, zlib.error, EOFError,
                NotImplementedError, KeyboardInterrupt) as e:
            for path in [*published, *parts]:
                try:
                    remove(path)
                except OSError as cleanup_error:
                    rep.log(f'dlssg: could not remove incomplete install file {path}: {cleanup_error}')
            if isinstance(e, KeyboardInterrupt):
                raise
            rep.warning('warn.dlssg_download_failed', url=SL_URL, detail=str(e)[:300])
            return {'failed': True}
        return {'installed': SL_VERSION}


# ---- 8. AMD FSR

# AMD's FSR 4 for scene_upscaler = fsr4 (runtime/vk_ffx.c): the ffx-api loader and the upscaler effect, which the
# loader finds next to itself. AMD's FSR SDK license lets them be redistributed in binary form with its notice
# (THIRD_PARTY_NOTICES.md); the setup still does not ship them: with --fsr it downloads AMD's signed copies from the SDK
# repository at a pinned tag and checks their hashes. The game runs without them; scene_upscaler = fsr4 then does
# nothing.
FSR_VERSION = '2.4.0'   # the FSR SDK release; the upscaler DLL is FSR 4.1.2 (FSR 3.1.6 inside goes unused)
FSR_BASE = (f'https://raw.githubusercontent.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/v{FSR_VERSION}/'
            'Kits/FidelityFX/signedbin/')
FSR_FILES = (   # name, size, SHA-256
    ('amd_fidelityfx_loader_vk.dll', 39184, '38a56a01fb3565c0757d9f5c1e4e69de4b65e5f2e5769b323b200dc1f142bab9'),
    ('amd_fidelityfx_upscaler_vk.dll', 36135696, '4a7e895af6e0b615d40a84d59eb8c2b1054ad91cdd0c739567940270d51bdab7'),
)
FSR_LICENSE = f'https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/blob/v{FSR_VERSION}/docs/license.md'


class Fsr(Step):
    """With --fsr on Windows: AMD's FSR loader and upscaler next to totk.exe; the game pins FSR 4 where they offer it
    for the GPU. Libraries the player put there (other versions) are kept. A failed download warns and is tried again
    on the next run; the game runs without them."""

    id = 'fsr'

    def key(self, ctx):
        if not getattr(ctx.options, 'fsr', False):
            return fingerprint('fsr-2', 'off')
        return fingerprint('fsr-2', FSR_VERSION, *(sha for _, _, sha in FSR_FILES))

    def current(self, ctx, record):
        if record.get('failed'):
            return False
        if record.get('kept'):
            present = [(ctx.dest / name, sha) for name, _, sha in FSR_FILES if (ctx.dest / name).is_file()]
            # Older runs kept an interrupted install's matching half as if it belonged to the player.
            # A differing library still belongs to the player; only a missing pinned member needs repair.
            return any(file_sha256(path) != sha for path, sha in present) or len(present) == len(FSR_FILES)
        return not record.get('installed') or all((ctx.dest / name).is_file() for name, _, _ in FSR_FILES)

    def run(self, ctx):
        if not getattr(ctx.options, 'fsr', False):
            return {}
        if os.name != 'nt':
            return {'skipped': 'not_windows'}
        rep = ctx.reporter
        present = [ctx.dest / name for name, _, _ in FSR_FILES if (ctx.dest / name).is_file()]
        if any(path.is_file() and file_sha256(path) != sha for name, _, sha in FSR_FILES
               for path in (ctx.dest / name,)):
            # Never mix the pinned SDK with a library from another version, even if only one is present.
            rep.warning('warn.fsr_kept', path=str(present[0]))
            return {'kept': True}
        missing = [(name, size, sha) for name, size, sha in FSR_FILES if not (ctx.dest / name).is_file()]
        if not missing:
            return {'installed': FSR_VERSION}
        total, done = sum(size for _, size, _ in missing), 0
        rep.progress('fsr', 'download', 0, total, 'bytes', force=True)
        rep.log(f'fsr: {FSR_BASE} (license {FSR_LICENSE})')
        parts, published = [], []
        try:
            for name, size, sha in missing:
                url, part = FSR_BASE + name, ctx.temp / (name + '.part')
                parts.append(part)
                part.parent.mkdir(parents=True, exist_ok=True)
                h, got = hashlib.sha256(), 0
                with urllib.request.urlopen(url, timeout=60) as r, open(part, 'wb') as f:
                    while block := r.read(1 << 20):
                        f.write(block)
                        h.update(block)
                        got += len(block)
                        rep.progress('fsr', 'download', min(done + got, total), total, 'bytes')
                if got != size or h.hexdigest() != sha:
                    raise OSError(f'{name}: {got} bytes, SHA-256 {h.hexdigest()[:16]}, not the expected file')
                done += size
            # Check all missing members before publishing. A killed run may leave a matching subset, which the
            # next run completes without replacing its existing files.
            for (name, _, _), part in zip(missing, parts):
                target = ctx.dest / name
                replace_file(part, target)
                published.append(target)
                remove(part)
        # urllib's errors, timeouts and a bad file; a connection cut mid-file raises http.client.IncompleteRead,
        # which is not an OSError
        except (OSError, http.client.HTTPException, KeyboardInterrupt) as e:
            for path in [*published, *parts]:
                try:
                    remove(path)
                except OSError as cleanup_error:
                    rep.log(f'fsr: could not remove incomplete install file {path}: {cleanup_error}')
            if isinstance(e, KeyboardInterrupt):
                raise
            rep.warning('warn.fsr_download_failed', url=FSR_BASE, detail=str(e)[:300])
            return {'failed': True}
        return {'installed': FSR_VERSION}


# ---- 9. clean up

class Cleanup(Step):
    id = 'cleanup'
    always = True

    def run(self, ctx):
        rep, dest = ctx.reporter, ctx.dest
        rep.progress('cleanup', 'ini', force=True)
        try:
            ini.write(dest, ctx.lang, ctx.layout.ini_example)
        except OSError as e:
            raise InstallError('cleanup.ini_failed', detail=str(e)) from None
        ctx.state['lang'] = ctx.lang
        (dest / 'profile').mkdir(exist_ok=True)
        rep.progress('cleanup', 'temp', force=True)
        for stale in [*dest.glob('update-merge-*'), *stale_parts(dest)]:
            remove(stale)
        for name in ('check', 'unpacked', 'shader_list.tsv', 'shared-fonts'):   # gen/ and build/ stay for the next rebuild
            remove(ctx.temp / name)
        romfs_problem(dest / 'romfs', expected_update(ctx))
        write_rebuild_command(ctx)
        return {}


# Puts the release folder or the build kit (the argument after -c, made absolute: the kit's is relative to the install
# folder) on sys.path and runs installer.gui with the rest. `-m installer.gui` finds the package only through the
# release Python's ._pth: the Linux release's Python and the dev-mode embeddable one lack that entry, and totk.exe
# starts the command in the install folder.
REBUILD_BOOT = ('import os, runpy, sys; sys.path.insert(0, os.path.abspath(sys.argv.pop(1))); '
                "runpy.run_module('installer.gui', run_name='__main__', alter_sys=True)")


def rebuild_command(ctx):
    """The command that starts the setup window in its rebuild mode on this install folder (installer/gui.py
    --rebuild): pythonw beside the setup's Python on Windows, so no console opens. In a repository that is the Python
    running this setup: the tools' embeddable Python there has no tkinter.
    In the Linux AppImage the release folder is the AppImage's mount (/tmp/.mount_*), which goes away when the setup
    exits, so a path into it would fail to start later and the game would keep its old code. The command starts the
    AppImage file itself instead ($APPIMAGE, set by the AppImage runtime); its AppRun passes the arguments to
    installer.gui."""
    layout = ctx.layout
    appimage = os.environ.get('APPIMAGE', '')
    if not layout.dev and appimage and Path(appimage).is_file():
        return [str(Path(appimage).resolve()), '--rebuild', str(ctx.dest)]
    python = Path(sys.executable) if layout.dev else layout.python
    if os.name == 'nt' and python.with_name('pythonw.exe').is_file():
        python = python.with_name('pythonw.exe')
    root, dest = str(layout.root), str(ctx.dest)
    if layouts.uses_kit(layout) and layout.root.resolve() == layouts.kit_folder(ctx.dest).resolve():
        # the build kit: paths relative to the install folder, which totk.exe resolves against its own folder and
        # starts the command in, so a moved install folder keeps its rebuild
        python = Path(layouts.KIT) / python.relative_to(layout.root)
        root, dest = layouts.KIT, '.'
    return [str(python), '-c', REBUILD_BOOT, root, '--root', root, '--rebuild', dest]


def write_rebuild_command(ctx):
    """build-cache/rebuild.txt in the install folder: rebuild_command, one argument per line, for totk.exe."""
    cache = ctx.dest / 'build-cache'
    cache.mkdir(exist_ok=True)
    tmp = cache / 'rebuild.txt.tmp'
    tmp.write_text('\n'.join(rebuild_command(ctx)) + '\n', encoding='utf-8', newline='\n')
    os.replace(tmp, cache / 'rebuild.txt')


def romfs_problem(romfs, expected):
    """Raise cleanup.romfs_unreadable unless romfs/ still holds the verified image. The game opens romfs.bin at start;
    an install whose romfs/ went empty and unreadable after the extraction verified it (a folder Windows was still
    deleting, #107) reported success and the game stopped at its first file read."""
    try:
        ok = extract.romfs_verified(romfs, expected)   # checks romfs.bin has the size index.json records
        if ok:
            with open(romfs / 'romfs.bin', 'rb') as f:
                f.read(1)
    except (OSError, ValueError):
        ok = False
    if not ok:
        raise InstallError('cleanup.romfs_unreadable', path=str(romfs))


def all_steps():
    return [Check(), Kit(), Fonts(), Extract(), Lift(), Compile(), Prepare(), PcPrompts(), Shapes(), Dlss(), Dlssg(), Fsr(),
            Cleanup()]
