"""Frame-time report for the CSV totk.exe writes with TOTK_FRAME_CSV (runtime/vk_gpuprof.c).

    python tools/frametime_report.py <frames.csv> [<other.csv> ...] [--from S] [--to S] [--passes N]

One CSV: mean fps, 1% and 0.1% lows (mean fps of the slowest 1% / 0.1% of frames), percentiles, worst frame, stutters
(a frame at least twice the median and 8 ms over it), and the mean of every wait column, over the frames whose world
clock (game time since the save loaded) lies in [--from, --to]. Two or more CSVs: the same table side by side, with the
change of each against the first. --passes N also prints the N costliest pass shapes of each run from its
<name>-pass-summary.csv (TOTK_GPU_PASS_TIMES). Standard library only.
"""
import argparse
import csv
import statistics
import sys
from pathlib import Path

WAITS = ['replay_ms', 'wait_pace_ms', 'wait_fence_ms', 'wait_drain_ms', 'wait_pipeline_ms', 'wait_xlate_ms',
         'wait_texture_ms', 'wait_astc_ms', 'gpu_busy_ms']


def load(path, lo, hi):
    rows = []
    with open(path, newline='') as f:
        for r in csv.DictReader(f):
            w = float(r['world_s'])
            if (w < 0 <= lo) or w < lo or (hi is not None and w > hi):
                continue
            rows.append({k: float(v) for k, v in r.items() if k != 'frame'})
    return rows


def low_fps(desc, share):
    k = max(1, int(len(desc) * share))
    s = sum(desc[:k])
    return 1000.0 * k / s if s else 0.0


def stats(rows):
    ft = [r['frame_ms'] for r in rows]
    if len(ft) < 2:
        return None
    desc = sorted(ft, reverse=True)
    n, total = len(ft), sum(ft)
    med = statistics.median(ft)
    out = {
        'frames': n, 'seconds': total / 1000, 'mean fps': 1000 * n / total, 'mean ms': total / n, 'median ms': med,
        'p95 ms': desc[n // 20], 'p99 ms': desc[n // 100], 'p99.9 ms': desc[n // 1000],
        '1% low fps': low_fps(desc, 0.01), '0.1% low fps': low_fps(desc, 0.001), 'worst ms': desc[0],
        'stutters/min': sum(1 for x in ft if x >= 2 * med and x >= med + 8) * 60000 / total,
    }
    for k in WAITS:
        if k in rows[0]:
            out[k.replace('_ms', '') + ' avg ms'] = sum(r[k] for r in rows) / n
    return out


HIGHER_BETTER = {'mean fps', '1% low fps', '0.1% low fps'}


def passes(csv_path, n):
    p = Path(str(csv_path)[:-4] + '-pass-summary.csv') if str(csv_path).endswith('.csv') else None
    if not p or not p.is_file():
        return []
    with open(p, newline='') as f:
        return list(csv.DictReader(f))[:n]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('csv', nargs='+', type=Path)
    ap.add_argument('--from', dest='lo', type=float, default=0.0, help='world seconds to start at (default 0; -1 also takes the frames before the world clock: boot, title)')
    ap.add_argument('--to', dest='hi', type=float, help='world seconds to stop at')
    ap.add_argument('--passes', type=int, default=0, help='print the N costliest GPU pass shapes of each run')
    a = ap.parse_args()
    runs = []
    for p in a.csv:
        s = stats(load(p, a.lo, a.hi))
        if not s:
            sys.exit(f'{p}: fewer than two frames with a world clock in range')
        runs.append((p, s))
    keys = list(runs[0][1].keys())
    w = max(len(k) for k in keys) + 2
    head = ''.join(f'{p.stem[-22:]:>24}' for p, _ in runs)
    print(f'{"":<{w}}{head}')
    for k in keys:
        line = f'{k:<{w}}'
        base = runs[0][1].get(k)
        for i, (_, s) in enumerate(runs):
            v = s.get(k)
            cell = '-' if v is None else (f'{v:.0f}' if k == 'frames' else f'{v:.2f}')
            if i and v is not None and base:
                d = 100 * (v - base) / base
                good = d > 0 if k in HIGHER_BETTER else d < 0
                cell += f' ({d:+.1f}%{"" if abs(d) < 1 else " +" if good else " -"})'
            line += f'{cell:>24}'
        print(line)
    if a.passes:
        for p, _ in runs:
            rows = passes(p, a.passes)
            if not rows:
                continue
            print(f'\n{p.name}: costliest GPU passes (TOTK_GPU_PASS_TIMES)')
            for r in rows:
                print(f'  {float(r["share_pct"]):5.1f}%  {float(r["total_ms"]) / max(1, float(r["count"]) / max(0.01, float(r["per_frame"]))):7.3f} ms/frame'
                      f'  x{float(r["per_frame"]):.1f}  {r["name"]}')


if __name__ == '__main__':
    main()
