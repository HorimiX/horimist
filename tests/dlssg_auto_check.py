"""Check the dynamic DLSS-G multiplier controller (runtime/dlssg_auto.c) on modelled frame rates; no GPU needed.

python tests/dlssg_auto_check.py --cc clang
"""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cc', required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='totk-dlssg-auto-') as temp:
        exe = Path(temp) / ('check.exe' if os.name == 'nt' else 'check')
        subprocess.run([args.cc, '-O2', '-Wall', '-Werror', '-I', str(ROOT / 'runtime'), str(ROOT / 'runtime/dlssg_auto.c'),
                        str(Path(__file__).with_suffix('.c')), '-o', str(exe)], check=True, timeout=120)
        raise SystemExit(subprocess.run([str(exe)], timeout=30).returncode)


if __name__ == '__main__':
    main()
