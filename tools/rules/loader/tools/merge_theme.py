#!/usr/bin/env python3
# Fold a ZhiThemes format-2 theme.json "settings" into the engine theme.js
# var THEME block, exactly like ZhiThemes merged_script(): replace the value of
# each THEME key that the theme overrides, keep everything else (engine logic,
# comments, defaults). One key per line, top (4-space) indent only.
#
#   merge_theme.py <engine.js> <theme.json> <out.js>
#
# Also imported by gen_base.py and build_preset.py.
import json, re, sys

KEY_LINE = re.compile(r'^(    )([A-Za-z0-9_]+):\s*')

def to_js(v):
    if isinstance(v, bool):  return 'true' if v else 'false'
    if isinstance(v, int):   return str(v)
    if isinstance(v, float): return repr(v)
    if v is None:            return 'null'
    if isinstance(v, str):
        return "'" + v.replace('\\','\\\\').replace("'","\\'").replace('\n','\\n') + "'"
    return json.dumps(v)  # list/dict -> valid JS literal

def theme_block(lines):
    """Indexes of the `var THEME = {` line and of its closing `};` line."""
    start = next(i for i,l in enumerate(lines) if re.match(r'\s*var THEME\s*=\s*\{', l))
    end = next(i for i in range(start+1, len(lines)) if re.match(r'^  \};', lines[i]))
    return start, end

def merge(engine, settings):
    """Return (merged engine text, applied keys, start, end of the block)."""
    lines = engine.split('\n')
    start, end = theme_block(lines)
    applied_keys = []
    for i in range(start+1, end):
        m = KEY_LINE.match(lines[i])
        if not m: continue
        key = m.group(2)
        if key not in settings: continue
        ci = lines[i].find('/*', m.end())
        comment = ('  ' + lines[i][ci:]) if ci != -1 else ''
        lines[i] = f'{m.group(1)}{key}: {to_js(settings[key])},{comment}'
        applied_keys.append(key)
    return '\n'.join(lines), applied_keys, start, end

def main():
    engine_path, theme_json_path, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
    engine = open(engine_path, 'r', encoding='utf-8').read()
    settings = json.load(open(theme_json_path, 'r', encoding='utf-8'))['settings']
    merged, applied_keys, start, end = merge(engine, settings)
    open(out_path, 'w', encoding='utf-8').write(merged)
    print(f'THEME block lines {start+1}..{end+1}; applied {len(applied_keys)} keys')
    for k in ['tileSize','focusSize','tileCorners','rowOffsetY','wallpaperOn','rowX','rowGapAfter']:
        print(f'  {k}:', 'APPLIED' if k in applied_keys else 'engine-default', '->', to_js(settings[k]) if k in settings else '(absent)')

if __name__ == '__main__':
    main()
