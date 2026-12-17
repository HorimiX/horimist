"""Command line: python -m installer --exefs DIR --romfs PATH --lang CODE --dest DIR [--fonts DIR]
                                     [--root DIR] [--temp DIR] [--verify] [--dlss] [--fsr]

--exefs and --romfs name the game the player dumped from their own console with the update applied (nxdumptool):
the ExeFS folder (main, main.npdm, rtld, sdk, subsdk0) and the RomFS as a folder or as one raw image file. Nothing is
decrypted: the setup checks the code files by hash and the RomFS by the digest of its files (tools/romfs_digest.py).

A first install needs every option but --fonts. For Chinese, Korean or Traditional Chinese text the setup downloads
the Noto Sans CJK face of the language (SIL Open Font License 1.1); --fonts names a folder with the player's own six
shared font files (0-standard.bfttf .. 5-nintendo-extension.bfttf) to use instead. On a folder with totk-install.json (resume after a cancel or failure, or update with a newer
release) only --dest is needed: --lang defaults to the recorded language, and the dump is needed only when the
extraction has to run again. Prints JSON events on stdout (events.py). Exit code: 0 done, 1 failed, 2 bad command
line, 3 cancelled (Ctrl+C or Ctrl+Break).

--dlss downloads NVIDIA's DLSS library (nvngx_dlss.dll) from NVIDIA's DLSS SDK repository, and the six DLSS frame
generation files from NVIDIA's Streamline SDK release, into the install folder on
Windows with an NVIDIA RTX GPU (steps.py, Dlss and Dlssg). --fsr downloads AMD's FSR loader and upscaler
(amd_fidelityfx_loader_vk.dll, amd_fidelityfx_upscaler_vk.dll) from AMD's FSR SDK repository into the install folder on
Windows, for scene_upscaler = fsr4; the libraries decide which GPUs get FSR 4 (steps.py, Fsr).
"""
import argparse
import signal
import sys
import time
from pathlib import Path

from . import layout as layouts
from . import state as statefile
from .events import Reporter
from .runner import Context, run_steps
from .steps import adopt_old_temp, all_steps, migrate_state

EXIT = {'ok': 0, 'failed': 1, 'cancelled': 3}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        Reporter().error('cli.usage', {'detail': message})
        sys.exit(2)


def cancel(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    ap = Parser(prog='python -m installer', description=__doc__.splitlines()[0])
    ap.add_argument('--exefs', type=Path, help='the dumped ExeFS folder (main, main.npdm, rtld, sdk, subsdk0) of '
                                               'update 1.1.0, 1.2.1 or 1.4.3')
    ap.add_argument('--romfs', type=Path, help='the dumped RomFS with that update applied: a folder or a raw image')
    for old in ('--base', '--update', '--keys', '--firmware'):   # the decrypting setup's; refused with the reason
        ap.add_argument(old, type=Path, help=argparse.SUPPRESS)
    ap.add_argument('--fonts', type=Path, help='a folder with your own six shared font files (BFTTF) for Chinese and '
                                               'Korean text; without it the setup downloads Noto Sans CJK')
    ap.add_argument('--lang', help='game language, a Switch language code (en-US, en-GB, ja, de, ru, ...)')
    ap.add_argument('--dest', type=Path, required=True, help='install folder')
    ap.add_argument('--root', type=Path, help='release folder or repository (default: the folder above installer/)')
    ap.add_argument('--temp', type=Path, help='temp folder (default: build-cache/work in the install folder on Windows, '
                                              '.setup-temp there on Linux, build/install-temp in a repository)')
    ap.add_argument('--verify', action='store_true', help='hash every kept file, also those this release made')
    ap.add_argument('--dlss', action='store_true', help="download NVIDIA's nvngx_dlss.dll (NVIDIA RTX SDK license) next "
                                                      'to the game, for dlaa and the DLSS modes')
    ap.add_argument('--fsr', action='store_true', help="download AMD's FSR loader and upscaler DLLs (AMD FSR SDK "
                                                     'license) next to the game, for scene_upscaler = fsr4')
    args = ap.parse_args(argv)
    if args.base or args.update or args.keys or args.firmware:
        ap.error('Horimist no longer decrypts: give the ExeFS folder and RomFS you dumped (--exefs, --romfs)')

    # The window cancels with Ctrl+Break to the installer's process group (CREATE_NEW_PROCESS_GROUP), which also reaches
    # the tools it runs; Python's default for it ends the process without recording anything.
    for name in ('SIGBREAK', 'SIGTERM'):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), cancel)
    layout = layouts.find(args.root)
    dest = args.dest.resolve()
    temp = layouts.temp_for(layout, dest, args.temp)
    adopted = adopt_old_temp(layout, dest, temp)
    log = temp / 'logs' / time.strftime('install-%Y%m%d-%H%M%S.log')
    rep = Reporter(log_path=log)
    if adopted:
        rep.log(adopted)
    t0 = time.monotonic()
    try:
        state = statefile.load(dest)
    except statefile.StateError as e:
        rep.error(e.id, {'path': str(e.path)})
        rep.emit('end', result='failed', seconds=0)
        return 1
    ctx = Context(layout, dest, temp, rep, args, state=state, verify=args.verify)
    migrate_state(ctx)
    steps = all_steps()
    rep.emit('start', release=layout.release, mode=ctx.mode, dev=layout.dev, dest=str(dest), log=str(log),
             steps=[s.id for s in steps])
    result = run_steps(steps, ctx)
    rep.emit('end', result=result, seconds=round(time.monotonic() - t0, 1))
    rep.close()
    return EXIT[result]
