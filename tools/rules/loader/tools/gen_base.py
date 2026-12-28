#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Generate presets/_base.json: the stock value of every `var THEME` key of the
# engine. A preset is applied on top of it, so nothing leaks from the values
# that happen to sit in the engine file.
#
#   gen_base.py [--check]
#
# The stock value is the last "(...)" of the key's comment. Keys without one are
# in OVERRIDES. --check only compares the file with the engine (exit 1 = stale).
#
# presets/_defaults.json, written by hand, holds the few values that Hearthglow
# itself sets differently. start_values() is what every theme starts from.
import argparse, json, re, subprocess, sys
from pathlib import Path

sys.dont_write_bytecode = True   # no __pycache__ in the source tree
from merge_theme import KEY_LINE, theme_block

THEME_DIR = Path(__file__).resolve().parent.parent / 'theme'
ENGINE = THEME_DIR / 'hearthglow.js'
BASE = THEME_DIR / 'presets' / '_base.json'
DEFAULTS = THEME_DIR / 'presets' / '_defaults.json'

STOCK = re.compile(r"\((true|false|-?\d+(?:\.\d+)?|'[^']*')\)\s*\*/\s*$")

# Keys whose comment has no parseable stock value. The numbers are the factory
# values of upstream ZhiThemes theme.js (its make_factory.py keeps them as is).
OVERRIDES = {
    'fixDetails': True,
    # only read with focusLineColorOn / focusGlowColorOn, both off in stock
    'focusLineR': 47, 'focusLineG': 208, 'focusLineB': 230, 'focusLineAlpha': 1,
    'focusGlowR': 47, 'focusGlowG': 208, 'focusGlowB': 230, 'focusGlowAlpha': 0.5,
    # only read with footer, off in stock
    'footerSpacing': 64, 'footerX': 96, 'footerY': 990, 'footerFontSize': 0,
    'footerColor': '#ffffff', 'footerOpacity': 0.8,
    # "(330, where the fake title starts)"
    'logoY': 330,
}
# Per-console data: never part of a theme.
EMPTY = ('folders', 'foldersIcon', 'favorites', 'customTileChoice', 'customBgChoice')


def kind(v):
    """Type of a THEME value as the README means it: a number is a number."""
    if isinstance(v, bool): return 'boolean'
    if isinstance(v, (int, float)): return 'number'
    if isinstance(v, str): return 'string'
    return type(v).__name__


def theme_values(engine_text):
    """The THEME object as JavaScript sees it (needs node)."""
    lines = engine_text.split('\n')
    start, end = theme_block(lines)
    body = '\n'.join(['({'] + lines[start + 1:end] + ['})'])
    js = ("let s='';process.stdin.on('data',d=>s+=d).on('end',()=>"
          "process.stdout.write(JSON.stringify((0,eval)(s))))")
    r = subprocess.run(['node', '-e', js], input=body, capture_output=True, text=True, encoding='utf-8')
    if r.returncode:
        raise ValueError('cannot evaluate the THEME block:\n' + r.stderr.strip())
    return json.loads(r.stdout)


def stock_values(engine_text):
    """Return (stock value per key, list of problems)."""
    lines = engine_text.split('\n')
    start, end = theme_block(lines)
    current = theme_values(engine_text)
    base, problems = {}, []
    for line in lines[start + 1:end]:
        m = KEY_LINE.match(line)
        if not m: continue
        key = m.group(2)
        if key not in current: continue   # text inside a block comment
        if key in EMPTY:
            base[key] = ''
        elif key in OVERRIDES:
            base[key] = OVERRIDES[key]
        else:
            s = STOCK.search(line)
            if not s:
                problems.append(f'{key}: no stock value in its comment; add it to OVERRIDES')
                continue
            t = s.group(1)
            base[key] = t[1:-1] if t[0] == "'" else json.loads(t)
        if kind(base[key]) != kind(current[key]):
            problems.append(f'{key}: stock is a {kind(base[key])}, the engine has a {kind(current[key])}')
    for key in current:
        if key not in base and not any(p.startswith(key + ':') for p in problems):
            problems.append(f'{key}: not on a line of its own, merge_theme.py cannot write it')
    return base, problems


def start_values(base=None):
    """The stock values with Hearthglow's own defaults over them."""
    if base is None: base = json.loads(BASE.read_text(encoding='utf-8'))
    own = json.loads(DEFAULTS.read_text(encoding='utf-8'))
    bad = [k for k, v in own.items() if k not in base or kind(v) != kind(base[k])]
    if bad:
        raise ValueError(f'{DEFAULTS}: not a setting or not of its type: ' + ', '.join(bad))
    return {**base, **own}


def main():
    ap = argparse.ArgumentParser(description='Generate presets/_base.json from the engine comments.')
    ap.add_argument('--check', action='store_true', help='only compare, write nothing')
    args = ap.parse_args()
    base, problems = stock_values(ENGINE.read_text(encoding='utf-8'))
    if problems:
        sys.exit('gen_base: ' + '\n          '.join(problems))
    start_values(base)
    text = json.dumps(base, indent=2, ensure_ascii=False) + '\n'
    if args.check:
        if not BASE.is_file() or BASE.read_text(encoding='utf-8') != text:
            sys.exit(f'gen_base: {BASE} is stale, run gen_base.py')
        print(f'gen_base: up to date, {len(base)} keys')
        return
    BASE.write_text(text, encoding='utf-8')
    print(f'gen_base: {len(base)} keys -> {BASE}')


if __name__ == '__main__':
    main()
