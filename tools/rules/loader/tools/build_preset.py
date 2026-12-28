#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Validate a preset (rules: theme/FORMAT.md, theme/presets/README.md) and build
# it: a copy of the engine with _base.json + the preset's settings merged into
# its THEME block, plus the assets laid out as they sit on the console under
# Themes/Hearthglow/.
#
#   build_preset.py <id>[:<variant>]|all [--variants] [--out DIR] [--presets DIR]
#
# Output: DIR/<id>/ or DIR/<id>.<variant>/ with hearthglow.js, wallpapers/,
# icons/, sounds/, music/, fonts/ (DIR defaults to build/presets). --variants
# builds a preset and each of its variants. Exit code 1 if any preset is invalid.
#
# The console plays sounds in its video player: with ffmpeg installed the .wav
# files of the preset's "sounds" and its homeMusic become .mp4 (kept in
# build/cache).
import argparse, hashlib, json, re, shutil, struct, subprocess, sys, tempfile
from pathlib import Path

sys.dont_write_bytecode = True   # no __pycache__ in the source tree
from gen_base import BASE, ENGINE, EMPTY, THEME_DIR, kind, start_values, theme_values
from merge_theme import merge

TOOLS = Path(__file__).resolve().parent
PRESETS = THEME_DIR / 'presets'
CAPABILITIES = PRESETS / 'capabilities.json'
DEFAULT_OUT = TOOLS.parent.parent / 'build' / 'presets'
CACHE = TOOLS.parent.parent / 'build' / 'cache'

FORBIDDEN = re.compile(r'^(?:%s|avatar.*|debug.*|screenDump)$' % '|'.join(EMPTY))
REQUIRED = {'format': int, 'id': str, 'name': str, 'description': str, 'settings': dict}
OPTIONAL = {'author': str, 'version': str, 'layout': str, 'layoutOptions': dict, 'sounds': dict, 'variants': list}
VARIANT_REQUIRED = {'id': str, 'name': str}
VARIANT_OPTIONAL = {'swatch': list, 'settings': dict, 'layoutOptions': dict}
ID = r'[a-z0-9-]{2,32}'
LAYOUTS = THEME_DIR / 'layouts'
LAYOUT_MARK = '/*HG-LAYOUT-MODULES*/'
SOUNDS_KEY = 'navSounds'
# THEME keys that have their own field in preset.json
FIELDS = {SOUNDS_KEY: 'sounds', 'layout': 'layout', 'layoutOptions': 'layoutOptions'}
# a variant changes colours and pictures; these keys move or resize things
GEOMETRY = re.compile(r'(?:X|Y|Size|Gap|Width|Height|Spacing|Scale|Pad|Align|Corners)$|^row')
# capabilities.json statuses of keys that do nothing with the Hearthglow loader
NO_EFFECT = ('native', 'unused')

# Asset folder -> accepted extensions.
KINDS = {
    'wallpapers': ('.png', '.jpg', '.jpeg', '.mp4'),
    'icons': ('.png',),
    'sounds': ('.wav', '.mp4'),
    'music': ('.mp3', '.m4a', '.wav', '.mp4'),
    'fonts': ('.ttf', '.otf'),
}
# THEME keys that name a file, and the folder the engine reads it from
# (ztPath() in hearthglow.js; the fonts are read by the loader).
FILE_KEYS = {
    'wallpaper': 'wallpapers', 'bgOverlay': 'wallpapers', 'sysBg': 'wallpapers', 'homeMusic': 'music',
    'particlesImage': 'icons',
    'systemFont': 'fonts', 'systemFontBold': 'fonts', 'systemFontItalic': 'fonts',
    'systemFontBoldItalic': 'fonts', 'elementFont': 'fonts',
}
# What a number may be, and the layouts that work without the PS5's top bar: the
# one table for the console, this file and the editor.
RULES = (TOOLS.parent / 'src' / 'theme_rules.inc').read_text(encoding='utf-8')
RANGES = {k: (float(a), float(b)) for k, a, b in re.findall(r'\bHG_RANGE\((\w+), ([-\d.]+), ([-\d.]+)\)', RULES)}
ANY_NUMBER = (-4000.0, 4000.0)       # a key without a line there
OWN_BAR = re.findall(r'\bHG_OWN_BAR\((\w+)\)', RULES)
# Limits of the console's JSON reader (json_value.h) and of its texts.
MAX_VALUES = 20000
MAX_DEPTH = 16
MAX_NUMBER = 40
MAX_VALUE_TEXT = 1024
WORD = re.compile(r'(?!__)[A-Za-z0-9_-]{1,64}')     # keys in layoutOptions, sound events
# Seconds; the same in theme_preset.h.
MAX_SECONDS = {'sounds': 15, 'music': 600}
FFMPEG_SECONDS = 120                 # for one file
FILE_NAME = re.compile(r'\.(?:png|jpe?g|dds|gif|webp|mp4|m4v|mp3|m4a|aac|wav|at9|ttf|otf)$', re.I)


class PresetError(Exception):
    def __init__(self, problems):
        super().__init__('\n'.join(problems))
        self.problems = problems


def image_size(path):
    """(width, height) of a PNG or JPEG file, by content; None if neither."""
    d = path.read_bytes()
    if d[:8] == b'\x89PNG\r\n\x1a\n' and d[12:16] == b'IHDR':
        return struct.unpack('>II', d[16:24])
    if d[:2] != b'\xff\xd8':
        return None
    i = 2
    while i + 9 <= len(d):
        if d[i] != 0xFF: return None
        m = d[i + 1]
        if m == 0xFF: i += 1; continue                      # fill byte
        if m == 0x01 or 0xD0 <= m <= 0xD8: i += 2; continue  # no payload
        if 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack('>HH', d[i + 5:i + 9])
            return w, h
        i += 2 + struct.unpack('>H', d[i + 2:i + 4])[0]
    return None


def mp4_boxes(d, start, end):
    """(type, start, end) of each box between two offsets; the start is behind
    the head, which has 8 bytes or 16."""
    while start + 8 <= end:
        size, name, head = struct.unpack('>I', d[start:start + 4])[0], d[start + 4:start + 8], 8
        if size == 1 and start + 16 <= end: size, head = struct.unpack('>Q', d[start + 8:start + 16])[0], 16
        elif size == 0: size = end - start
        if size < head or start + size > end: return
        yield name, start + head, start + size
        start += size


def mp4_info(d):
    """([(video | audio, codec, width, height)], seconds) of an MP4 file, from its
    header; ([], 0) if it is none. The same reading as theme_check_mp4()."""
    if d[4:8] != b'ftyp':
        return [], 0
    level, seconds = [(0, len(d))], 0
    for want in (b'moov', b'trak', b'mdia', b'minf', b'stbl', b'stsd'):
        level = [(a, b) for start, end in level for name, a, b in mp4_boxes(d, start, end) if name == want]
        for name, a, b in ((n, a, b) for start, end in level for n, a, b in mp4_boxes(d, start, end)) if want == b'moov' else ():
            wide = d[a:a + 1] == b'\1'
            if name != b'mvhd' or b - a < (32 if wide else 20): continue
            scale, length = struct.unpack('>IQ', d[a + 20:a + 32]) if wide else struct.unpack('>II', d[a + 12:a + 20])
            if scale: seconds = max(seconds, length / scale)
    out = []
    for start, end in level:                       # stsd: version, count, then the entries
        for name, a, b in mp4_boxes(d, start + 8, end):
            if name in (b'avc1', b'avc3'):
                if b - a < 28: return [], 0
                out.append(('video', 'h264', *struct.unpack('>HH', d[a + 24:a + 28])))
            elif name == b'mp4a': out.append(('audio', 'aac', 0, 0))
            elif name in (b'hvc1', b'hev1', b'av01', b'vp09', b'mp4v'): out.append(('video', name.decode('latin-1'), 0, 0))
    return out, seconds


def mp4_problem(path, where):
    streams, seconds = mp4_info(path.read_bytes())
    video = [s for s in streams if s[0] == 'video']
    if not streams: return 'not an MP4 file with H.264 or AAC'
    if any(s[1] != 'h264' for s in video) or not video and path.suffix != '.m4a': return 'must have an H.264 picture'
    if video:
        w, h = max(s[2] for s in video), max(s[3] for s in video)
        if not w or not h or w > 1920 or h > 1080: return f'is {w}x{h}, must be 1920x1080 or smaller'
    if where == 'wallpapers': return None
    if not any(s[0] == 'audio' for s in streams): return 'has no sound'
    return length_problem(seconds, where)


def length_problem(seconds, where):
    if not seconds > 0: return 'its length cannot be read'
    return f'is longer than {MAX_SECONDS[where]} seconds' if seconds > MAX_SECONDS[where] else None


def wav_seconds(path):
    """Length of a WAV file whose header makes sense, else 0: its numbers must fit
    together, or it could claim to be days long."""
    d, i, rate = path.read_bytes(), 12, 0
    if d[:4] != b'RIFF' or d[8:12] != b'WAVE': return 0
    while i + 8 <= len(d):
        size = struct.unpack('<I', d[i + 4:i + 8])[0]
        if d[i:i + 4] == b'fmt ':
            if size < 16 or i + 24 > len(d): return 0
            form, channels, hertz, rate, block, bits = struct.unpack('<HHIIHH', d[i + 8:i + 24])
            if (form not in (1, 3, 0xFFFE) or not 1 <= channels <= 8 or not 8000 <= hertz <= 192000
                    or bits not in (8, 16, 24, 32, 64) or block != channels * bits // 8 or rate != hertz * block): return 0
        if d[i:i + 4] == b'data': return min(size, len(d) - i - 8) / rate if rate else 0
        i += 8 + size + size % 2
    return 0


def mp3_seconds(path):
    """Length of an MP3 file, frame by frame; 0 if it does not begin with frames."""
    d, i, seconds, frames = path.read_bytes(), 0, 0, 0
    if d[:3] == b'ID3' and len(d) > 10 and max(d[6:10]) < 128:
        i = 10 + (d[6] << 21 | d[7] << 14 | d[8] << 7 | d[9]) + (10 if d[5] & 16 else 0)
    while i + 4 <= len(d):
        head = struct.unpack('>I', d[i:i + 4])[0]
        version, layer, kbit, hertz = head >> 19 & 3, head >> 17 & 3, head >> 12 & 15, head >> 10 & 3
        if head >> 21 != 0x7FF or version == 1 or layer != 1 or kbit in (0, 15) or hertz == 3: break
        rate = (44100, 48000, 32000)[hertz] >> {3: 0, 2: 1, 0: 2}[version]
        speed = ((0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320) if version == 3 else
                 (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160))[kbit]
        samples = 1152 if version == 3 else 576
        i += samples // 8 * speed * 1000 // rate + (head >> 9 & 1)
        seconds += samples / rate
        frames += 1
    return seconds if frames > 1 else 0


def sound_problem(path, where):
    """What is wrong with a file of sounds/ or music/, by its content; else None."""
    if path.suffix in ('.mp4', '.m4a'): return mp4_problem(path, where)
    seconds = wav_seconds(path) if path.suffix == '.wav' else mp3_seconds(path)
    if not seconds: return f'not a {path.suffix[1:].upper()} file, or its header is wrong'
    return length_problem(seconds, where)


def sound_mp4(wav, where='sounds'):
    """The .wav (music: also .mp3, .m4a) as the console plays it: AAC with a
    small black picture. Made once for each content and recipe."""
    problem = sound_problem(wav, where)
    if problem:
        raise PresetError([f'{wav.name}: {problem}'])
    data = wav.read_bytes()
    seconds = wav_seconds(wav) if wav.suffix == '.wav' else mp3_seconds(wav) if wav.suffix == '.mp3' else mp4_info(data)[1]
    length = f'{max(0.25, seconds):.3f}'
    recipe = ['-f', 'lavfi', '-i', 'color=black:s=128x72:r=30', '-map', '1:v', '-map', '0:a',
              '-af', f'apad=whole_dur={length}', '-t', length, '-c:v', 'libx264', '-profile:v', 'baseline', '-level', '3.0',
              '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-ac', '2', '-movflags', '+faststart']
    made = CACHE / 'sounds' / (hashlib.sha256(data + ' '.join(recipe).encode()).hexdigest()[:32] + '.mp4')
    if made.is_file():
        return made
    made.parent.mkdir(parents=True, exist_ok=True)
    # The reader is chosen by the ending, not by ffmpeg: a playlist or a script that
    # is called .mp3 could make it open other files and addresses.
    reader = ['-protocol_whitelist', 'file', '-f', {'.wav': 'wav', '.mp3': 'mp3', '.m4a': 'mov'}[wav.suffix]]
    with tempfile.TemporaryDirectory(dir=made.parent) as tmp:
        part = Path(tmp) / 'out.mp4'
        try:
            r = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', *reader, '-i', str(wav), *recipe, str(part)],
                               capture_output=True, text=True, timeout=FFMPEG_SECONDS)
        except subprocess.TimeoutExpired:
            raise PresetError([f'ffmpeg, {wav.name}: not done after {FFMPEG_SECONDS} seconds'])
        problem = r.stderr.strip() if r.returncode else mp4_problem(part, where)
        if problem:
            raise PresetError([f'ffmpeg, {wav.name}: {problem}'])
        part.replace(made)
    return made


def load_capabilities():
    """key -> status, or {} without the file. Takes {key: status},
    {key: {"status": ...}}, a list of {"key", "status"}, or any of them under
    "keys" / "capabilities"."""
    if not CAPABILITIES.is_file():
        return {}
    data = json.loads(CAPABILITIES.read_text(encoding='utf-8'))
    if isinstance(data, dict):
        for wrap in ('keys', 'capabilities'):
            if isinstance(data.get(wrap), (dict, list)):
                data = data[wrap]
                break
    if isinstance(data, list):
        data = {e['key']: e for e in data if isinstance(e, dict) and 'key' in e}
    out = {}
    for k, v in data.items():
        s = v.get('status') if isinstance(v, dict) else v
        if isinstance(s, str): out[k] = s
    return out


def load_base(engine_text):
    """What a theme starts from, checked against the engine's current keys."""
    current = theme_values(engine_text)
    if not BASE.is_file():
        raise PresetError([f'{BASE} is missing, run gen_base.py'])
    base = json.loads(BASE.read_text(encoding='utf-8'))
    diff = sorted(set(base) ^ set(current))
    diff += [k for k in base if k in current and kind(base[k]) != kind(current[k])]
    if diff:
        raise PresetError(['_base.json does not match the engine, run gen_base.py: ' + ', '.join(diff)])
    return start_values(base)


def check_fields(obj, required, optional, where):
    bad = []
    for k, t in {**required, **optional}.items():
        if k not in obj:
            if k in required: bad.append(f'{where}: "{k}" is missing')
        elif not isinstance(obj[k], t) or isinstance(obj[k], bool):
            bad.append(f'{where}: "{k}" must be {t.__name__}')
    return bad + [f'{where}: unknown field "{k}"' for k in obj if k not in required and k not in optional]


def load_preset(folder, base, variant=None):
    """Validate a preset folder. Returns (preset with the variant laid over it,
    settings to merge, assets {folder: [Path]}, warnings); raises PresetError
    with every problem."""
    bad, warn = [], []
    manifest = folder / 'preset.json'

    def no_duplicates(pairs):
        seen = {}
        for k, v in pairs:
            if k in seen: bad.append(f'duplicate key "{k}"')
            seen[k] = v
        return seen

    if not manifest.is_file():
        raise PresetError([f'{manifest} not found'])
    def number(make):
        def read(text):
            if len(text) > MAX_NUMBER or abs(float(text)) == float('inf'):
                bad.append(f'preset.json: number {text[:20]} is out of range')
                return 0
            return make(text)
        return read

    try:
        preset = json.loads(manifest.read_text(encoding='utf-8'), object_pairs_hook=no_duplicates,
                            parse_constant=lambda c: bad.append(f'{c} is not allowed'),
                            parse_int=number(int), parse_float=number(float))
    except ValueError as e:
        raise PresetError([f'preset.json is not valid JSON: {e}'])
    except RecursionError:
        raise PresetError([f'preset.json: nested more than {MAX_DEPTH} deep'])
    if not isinstance(preset, dict):
        raise PresetError(['preset.json is not an object'])
    depth, count, level = 0, 0, [preset]
    while level:
        depth, count = depth + 1, count + len(level)
        level = [x for v in level if isinstance(v, (dict, list)) for x in (v.values() if isinstance(v, dict) else v)]
    if depth > MAX_DEPTH: raise PresetError([f'preset.json: nested more than {MAX_DEPTH} deep'])
    if count > MAX_VALUES: raise PresetError([f'preset.json: more than {MAX_VALUES} values'])

    bad += check_fields(preset, REQUIRED, OPTIONAL, 'preset.json')
    variants = preset.get('variants', [])
    for i, v in enumerate(variants if isinstance(variants, list) else []):
        where = f'variants[{i}]'
        if not isinstance(v, dict):
            bad.append(f'{where}: is not an object')
            continue
        bad += check_fields(v, VARIANT_REQUIRED, VARIANT_OPTIONAL, where)
        if isinstance(v.get('id'), str) and not re.fullmatch(ID, v['id']):
            bad.append(f'{where}: id "{v["id"]}" must be 2 to 32 of a-z 0-9 -')
        swatch = v.get('swatch') or []
        if len(swatch) > 4 or not all(isinstance(c, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', c) for c in swatch):
            bad.append(f'{where}: swatch must be up to 4 "#rrggbb"')
    if bad:
        raise PresetError(bad)
    pid, settings, sounds = preset['id'], preset['settings'], preset.get('sounds', {})
    names = [v['id'] for v in variants]
    bad += [f'variants: id "{n}" is used twice' for n in sorted(set(names)) if names.count(n) > 1]
    if variant is not None and variant not in names:
        raise PresetError([f'no variant "{variant}"' + (f', it has {", ".join(names)}' if names else ', it has none')])
    if preset['format'] != 1:
        bad.append(f'format {preset["format"]} is not supported (1)')
    if pid != folder.name or not re.fullmatch(ID, pid):
        bad.append(f'id "{pid}" must be 2 to 32 of a-z 0-9 - and equal the folder name "{folder.name}"')
    layout = preset.get('layout')
    if layout is not None and not re.fullmatch(ID, layout):
        bad.append(f'layout "{layout}" must be 2 to 32 of a-z 0-9 -')
    elif layout and not (LAYOUTS / f'{layout}.js').is_file():
        warn.append(f'layout: no {layout}.js in theme/layouts, the row is drawn as Sony\'s')
    if preset.get('layoutOptions') and not layout:
        warn.append('layoutOptions: no layout to use them')

    # assets
    prefix = pid + '-'
    assets = {}
    root = folder / 'assets'
    for d in sorted(root.iterdir()) if root.is_dir() else []:
        if d.name.startswith(('.', '@')): continue           # .DS_Store, @eaDir
        if d.name not in KINDS or not d.is_dir():
            bad.append(f'assets/{d.name}: not one of {", ".join(KINDS)}')
            continue
        for f in sorted(d.iterdir()):
            if f.name.startswith(('.', '@')): continue
            rel = f'assets/{d.name}/{f.name}'
            if not f.is_file():
                bad.append(f'{rel}: not a file (no sub-folders)')
                continue
            if not f.name.startswith(prefix):
                bad.append(f'{rel}: name must start with "{prefix}"')
            if f.suffix not in KINDS[d.name]:
                bad.append(f'{rel}: must be {" or ".join(KINDS[d.name])}')
            elif f.suffix == '.mp4' or d.name in MAX_SECONDS:
                problem = mp4_problem(f, d.name) if d.name == 'wallpapers' else sound_problem(f, d.name)
                if problem: bad.append(f'{rel}: {problem}')
            elif d.name in ('wallpapers', 'icons'):
                size = image_size(f)
                if size is None:
                    bad.append(f'{rel}: not a PNG or JPEG image')
                elif d.name == 'wallpapers' and size not in ((3840, 2160), (1920, 1080)):
                    bad.append(f'{rel}: is {size[0]}x{size[1]}, must be 3840x2160 or 1920x1080')
                elif d.name == 'icons' and max(size) > 512:
                    bad.append(f'{rel}: is {size[0]}x{size[1]}, must be 512x512 or smaller')
            assets.setdefault(d.name, []).append(f)
    files_in = {k: {f.name for f in v} for k, v in assets.items()}
    used = set()

    def need(what, name, where):
        used.add((where, name))
        if name not in files_in.get(where, ()):
            bad.append(f'{what}: assets/{where}/{name} does not exist')

    # settings, of the theme and of each variant
    caps = load_capabilities()

    def check_settings(given, below, where):
        for k, v in given.items():
            at = f'{where}settings.{k}'
            if FORBIDDEN.match(k):
                bad.append(f'{at}: per-console or debug key, not allowed in a preset')
            elif k in FIELDS:
                bad.append(f'{at}: use the "{FIELDS[k]}" field of preset.json')
            elif k not in base:
                bad.append(f'{at}: no such THEME key')
            elif kind(v) != kind(base[k]):
                bad.append(f'{at}: is a {kind(v)}, must be a {kind(base[k])}')
            else:
                if k == 'hideSettings' and v:
                    bad.append(f'{at}: Settings must stay reachable')
                if v == below[k]:
                    warn.append(f'{at}: same as {"the theme" if where else "stock"}, can be left out')
                if where and GEOMETRY.search(k):
                    warn.append(f'{at}: a variant changes colours and pictures, not geometry')
                if caps.get(k) in NO_EFFECT:
                    warn.append(f'{at}: "{caps[k]}", has no effect with the Hearthglow loader')
                if kind(v) == 'number':
                    low, high = RANGES.get(k, ANY_NUMBER)
                    if not low <= v <= high: bad.append(f'{at}: must be from {low:g} to {high:g}')
                if isinstance(v, str): check_text(at, v)
                if isinstance(v, str) and v.strip() and (k in FILE_KEYS or FILE_NAME.search(v.strip())):
                    need(at, v, FILE_KEYS.get(k, 'icons'))

    # rules that no single value shows: the tabs and Settings must stay on the
    # screen and big enough to see (Checker::reach() in theme_preset.cpp)
    def check_reach(given, where):
        v = {'topBarOpacity': 1, **base, **given}
        def wrong(k, why): bad.append(f'{where}settings.{k}: {why}')
        def num(k): return v.get(k) or 0
        if layout not in OWN_BAR:
            why = 'the tabs and Settings must stay visible, unless the layout draws its own'
            if num('topBarOpacity') < 0.3: wrong('topBarOpacity', why)
            if v.get('hideTabs'): wrong('hideTabs', why)
            for k in ('tabsColor', 'tabsPillTextColor'):
                m = re.fullmatch('#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?', v.get(k) or '#000000')
                if not m or int(m[1] or 'ff', 16) < 0x4d: wrong(k, 'must be #rrggbb, or #rrggbbaa that can be seen (aa from 4d)')
        elif 0 < num('topBarOpacity') < 0.3: wrong('topBarOpacity', 'must be 0 or at least 0.3')
        if not v.get('settingsDetached'):            # stock place 1439, 35; 104 x 56
            x, y = num('iconsX') - num('clockGap') + num('settingsX'), num('iconsY') + num('settingsY')
            if not -1430 <= x <= 370: wrong('settingsX', 'Settings would be off the screen')
            if not -30 <= y <= 950: wrong('settingsY', 'Settings would be off the screen')
        if 0 < num('tabsFontSize') < 12: wrong('tabsFontSize', 'too small to read (0 = stock)')
        if 0 < num('iconSize') < 16: wrong('iconSize', 'too small to see (0 = stock)')

    def check_text(at, text):
        if len(text.encode('utf-8', 'surrogatepass')) > MAX_VALUE_TEXT or re.search(r'[\x00-\x09\x0b-\x1f\x7f\ud800-\udfff]', text):
            bad.append(f'{at}: text is too long or has control characters')
        elif re.match(r'[\s\ufeff]*(?:/|file:|data:)', text, re.I) or '://' in text or '../' in text or '\\' in text:
            bad.append(f'{at}: paths and addresses are not allowed')

    def check_options(v, at):
        if isinstance(v, str):
            check_text(at, v)
            if FILE_NAME.search(v.strip()):
                need(at, v, 'sounds' if v.lower().endswith('.wav') else 'icons' if v.lower().endswith('.png') else 'wallpapers')
        for k, x in v.items() if isinstance(v, dict) else enumerate(v) if isinstance(v, list) else ():
            if isinstance(k, str) and not WORD.fullmatch(k):
                bad.append(f'{at}: has a bad key {k[:40]!r}')
                continue
            check_options(x, f'{at}.{k}')

    check_settings(settings, base, '')
    check_options(preset.get('layoutOptions', {}), 'layoutOptions')
    for v in variants:
        check_settings(v.get('settings', {}), {**base, **settings}, f'{v["id"]}: ')
        check_options(v.get('layoutOptions', {}), f'{v["id"]}: layoutOptions')
    if not bad:       # else the same mistake would be reported twice
        check_reach(settings, '')
        for v in [] if bad else variants:
            check_reach({**settings, **v.get('settings', {})}, f'{v["id"]}: ')
    for event, name in sounds.items():
        if not isinstance(name, str) or not name:
            bad.append(f'sounds.{event}: must be a file name')
        else:
            need(f'sounds.{event}', name, 'sounds')
    if bad:
        raise PresetError(bad)

    if variant is not None:
        over = variants[names.index(variant)]
        preset = {**preset, 'settings': {**settings, **over.get('settings', {})}}
        if over.get('layoutOptions'):
            preset['layoutOptions'] = {**preset.get('layoutOptions', {}), **over['layoutOptions']}
    merged = dict(preset['settings'])
    fields = {SOUNDS_KEY: sounds and json.dumps(sounds, separators=(',', ':'), sort_keys=True),
              'layout': layout,
              'layoutOptions': preset.get('layoutOptions') and json.dumps(preset['layoutOptions'], separators=(',', ':'),
                                                                        sort_keys=True)}
    for k, value in fields.items():
        if not value: continue
        if k not in base:
            warn.append(f'{FIELDS[k]}: the engine has no THEME key {k}, not used')
            continue
        merged[k] = value
        if caps.get(k) in NO_EFFECT:
            warn.append(f'{FIELDS[k]}: THEME.{k} is "{caps[k]}", no effect with the Hearthglow loader')
    for where, files in assets.items():
        warn += [f'assets/{where}/{f.name}: no setting uses it' for f in files if (where, f.name) not in used]
    return preset, merged, assets, warn


def check_js(engine_js, expected):
    """node --check, every THEME value as expected, ascii_js.py output ASCII."""
    text = engine_js.read_text(encoding='utf-8')
    try:
        actual = theme_values(text)
    except ValueError as e:
        raise PresetError([str(e)])
    wrong = [k for k in expected if k not in actual or actual[k] != expected[k]]
    if wrong:
        raise PresetError(['THEME values not as merged: ' + ', '.join(wrong)])
    with tempfile.TemporaryDirectory() as tmp:
        ascii_out = Path(tmp) / 'ascii.js'
        subprocess.run([sys.executable, str(TOOLS / 'ascii_js.py'), str(engine_js), str(ascii_out)], check=True)
        if not ascii_out.read_bytes().isascii():
            raise PresetError(['ascii_js.py output is not pure ASCII'])
        for f in (engine_js, ascii_out):
            r = subprocess.run(['node', '--check', str(f)], capture_output=True, text=True)
            if r.returncode:
                raise PresetError([f'node --check {f.name}:\n{r.stderr.strip()}'])


def clean(target):
    """Drop what an earlier build wrote, so a failed build leaves nothing old."""
    (target / 'hearthglow.js').unlink(missing_ok=True)
    for k in KINDS:
        shutil.rmtree(target / k, ignore_errors=True)


def label(folder, variant):
    return f'{folder.name}:{variant}' if variant else folder.name


def include_layouts(js, names):
    """The engine with these layout modules (theme/layouts/<name>.js) in it
    (theme_include_layout() in theme_merge.cpp does the same)."""
    if js.count(LAYOUT_MARK) != 1:
        raise PresetError([f'the engine has no single {LAYOUT_MARK}'])
    return js.replace(LAYOUT_MARK, '\n'.join((LAYOUTS / f'{n}.js').read_text(encoding='utf-8').rstrip('\n') for n in names))


def build(folder, out, engine_text, variant=None):
    """Build one preset. Returns (target folder, warnings)."""
    target = out / label(folder, variant).replace(':', '.')
    clean(target)
    base = load_base(engine_text)
    preset, settings, assets, warn = load_preset(folder, base, variant)
    files = {(where, f.name): f for where, found in assets.items() for f in found}
    wavs = {n: n[:-4] + '.mp4' for n in preset.get('sounds', {}).values() if n.endswith('.wav')}
    if wavs and not shutil.which('ffmpeg'):
        warn.append('sounds: no ffmpeg, they stay .wav, which the console may not play')
    elif wavs and SOUNDS_KEY in settings:
        for wav, mp4 in wavs.items():
            if ('sounds', mp4) in files:
                raise PresetError([f'assets/sounds/{mp4}: the name is needed for {wav}'])
            files['sounds', mp4] = sound_mp4(files['sounds', wav])
            if wav not in settings.get('layoutOptions', ''): del files['sounds', wav]
        settings[SOUNDS_KEY] = json.dumps({k: wavs.get(n, n) for k, n in preset['sounds'].items()},
                                          separators=(',', ':'), sort_keys=True)
    music = settings.get('homeMusic', '').strip()
    if music and not music.endswith('.mp4'):
        mp4 = Path(music).stem + '.mp4'
        if not shutil.which('ffmpeg'):
            warn.append(f'homeMusic: no ffmpeg, it stays {Path(music).suffix}, which the console may not play')
        elif ('music', mp4) in files:
            raise PresetError([f'assets/music/{mp4}: the name is needed for {music}'])
        else:
            files['music', mp4] = sound_mp4(files.pop(('music', music)), 'music')
            settings['homeMusic'] = mp4
    values = {**base, **settings}
    js, applied, _, _ = merge(engine_text, values)
    missing = set(values) - set(applied)
    if missing:
        raise PresetError(['THEME keys not written: ' + ', '.join(sorted(missing))])
    layout = values['layout']
    js = include_layouts(js, [layout] if (LAYOUTS / f'{layout}.js').is_file() else [])
    target.mkdir(parents=True, exist_ok=True)
    engine_js = target / 'hearthglow.js'
    engine_js.write_text(js, encoding='utf-8')
    try:
        check_js(engine_js, values)
    except PresetError:
        clean(target)
        raise
    for (where, name), f in files.items():
        (target / where).mkdir(exist_ok=True)
        shutil.copyfile(f, target / where / name)
    print(f'{label(folder, variant)}: {len(applied)} THEME keys written, {len(settings)} from the preset, '
          f'{len(files)} assets -> {target}')
    return target, warn


def targets(which, presets, variants=False):
    """[(preset folder, variant or None)] for <id>, <id>:<variant> or all;
    variants: each preset followed by its variants."""
    if which == 'all':
        found = [(p.parent, None) for p in sorted(presets.glob('*/preset.json'))]
        if not found:
            sys.exit(f'no presets in {presets}')
    else:
        pid, colon, variant = which.partition(':')
        if not re.fullmatch(ID, pid) or colon and not re.fullmatch(ID, variant):
            sys.exit(f'bad preset "{which}": <id> or <id>:<variant>')
        found = [(presets / pid, variant or None)]
    if not variants:
        return found
    out = []
    for folder, variant in found:
        out.append((folder, variant))
        if variant: continue
        try:
            listed = json.loads((folder / 'preset.json').read_text(encoding='utf-8')).get('variants', [])
            out += [(folder, v['id']) for v in listed if re.fullmatch(ID, v['id'])]
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            pass   # load_preset() says what is wrong
    return out


def run(items, work):
    """work(folder, variant) -> warnings, for each target; exits 1 if one failed."""
    failed, said = 0, set()
    for folder, variant in items:
        name = label(folder, variant)
        try:
            warn = work(folder, variant)
        except PresetError as e:
            failed += 1
            for p in e.problems: print(f'{name}: error: {p}', file=sys.stderr)
            continue
        for w in warn:
            if (folder, w) in said: continue   # the preset's, said with its first target
            said.add((folder, w))
            print(f'{name}: warning: {w}', file=sys.stderr)
    sys.exit(1 if failed else 0)


def main():
    ap = argparse.ArgumentParser(description='Validate and build Hearthglow presets.')
    ap.add_argument('preset', help='<id>, <id>:<variant> or "all"')
    ap.add_argument('--variants', action='store_true', help='also every variant of the preset')
    ap.add_argument('--out', type=Path, default=DEFAULT_OUT, metavar='DIR', help='default: build/presets')
    ap.add_argument('--presets', type=Path, default=PRESETS, metavar='DIR', help='folder holding the presets')
    args = ap.parse_args()
    engine_text = ENGINE.read_text(encoding='utf-8')
    run(targets(args.preset, args.presets.resolve(), args.variants),
        lambda folder, variant: build(folder, args.out.resolve(), engine_text, variant)[1])


if __name__ == '__main__':
    main()
