"""Check that the F1 menu still draws every settings row it drew before a reorganisation (runtime/ui/menu.cpp).

A row is an opt_toggle, opt_choice, opt_choice_list, opt_slider or opt_button call with a string literal first argument
(the cfg key or button id), or a call of a row_* helper (counted by its name: its own key may be a variable). Rows are
collected from every page function (tab_* or cat_*) and from the rows_* functions those pages call, at any depth. The
page a row sits on is not recorded, so moving a row between pages keeps the inventory the same.

tests/data/menu_rows_baseline.txt is the inventory to keep: one identifier per line, sorted, a row drawn twice listed
twice. The check fails when a baseline row is missing or drawn more often than the baseline says; rows that are new
are listed and allowed.

    python tests/menu_rows_check.py                    # compare with the baseline
    python tests/menu_rows_check.py --write-baseline   # record the current menu as the baseline
"""
import argparse
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MENU = ROOT / 'runtime' / 'ui' / 'menu.cpp'
BASELINE = ROOT / 'tests' / 'data' / 'menu_rows_baseline.txt'

FUNC = re.compile(r'^static\s+[\w:<>*& ]+?\b(\w+)\s*\([^;{]*\)\s*\{', re.M)
ROW_CALL = re.compile(r'\bopt_(?:toggle|choice_list|choice|slider|button)\s*\(\s*"([^"]+)"')
HELPER_CALL = re.compile(r'\b((?:row|rows)_\w+)\s*\(')


def strip_comments(src):
    src = re.sub(r'/\*.*?\*/', lambda m: '\n' * m.group(0).count('\n'), src, flags=re.S)
    return re.sub(r'//[^\n]*', '', src)


def bodies(src):
    """Name -> body of every top-level static function (the body ends at the first '}' in column 0)."""
    out = {}
    for m in FUNC.finditer(src):
        end = src.find('\n}', m.end())
        if end < 0:
            continue
        out[m.group(1)] = src[m.end():end]
    return out


def inventory(src):
    funcs = bodies(strip_comments(src))
    rows = Counter()

    def walk(name, depth=0):
        if depth > 8:
            raise SystemExit(f'menu_rows_check: rows_* calls nest too deep at {name}')
        body = funcs[name]
        for key in ROW_CALL.findall(body):
            rows[key] += 1
        for helper in HELPER_CALL.findall(body):
            if helper.startswith('rows_') and helper in funcs:
                walk(helper, depth + 1)
            elif helper.startswith('row_') and helper in funcs:
                rows[helper] += 1

    pages = [n for n in funcs if n.startswith(('tab_', 'cat_'))]
    if not pages:
        raise SystemExit('menu_rows_check: no tab_* or cat_* page functions found in ' + str(MENU))
    for page in pages:
        walk(page)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--write-baseline', action='store_true')
    a = ap.parse_args()
    rows = inventory(MENU.read_text(encoding='utf-8'))
    if a.write_baseline:
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_text(''.join(f'{k}\n' for k in sorted(rows.elements())), encoding='utf-8', newline='\n')
        print(f'menu_rows_check: baseline of {sum(rows.values())} rows written to {BASELINE.relative_to(ROOT)}')
        return 0
    base = Counter(l.strip() for l in BASELINE.read_text(encoding='utf-8').splitlines() if l.strip())
    missing = sorted((base - rows).elements())
    doubled = sorted(k for k in base if rows[k] > base[k])
    added = sorted(k for k in rows if k not in base)
    for k in missing:
        print(f'missing: {k}')
    for k in doubled:
        print(f'duplicated: {k} (drawn {rows[k]} times, baseline {base[k]})')
    for k in added:
        print(f'added: {k}')
    print(f'menu_rows_check: {sum(rows.values())} rows, {len(missing)} missing, {len(doubled)} duplicated')
    return 1 if missing or doubled else 0


if __name__ == '__main__':
    sys.exit(main())
