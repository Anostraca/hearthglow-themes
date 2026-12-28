#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Themes on the computer: check and pack them, download shared ones, and lay
# them out as they sit on the console. Rules: loader/theme/FORMAT.md.
#
#   themes.py list                      shared themes of the repository, official ones first
#   themes.py get <id>...               download, check, unpack
#   themes.py add <folder|.hgtheme>...  check, unpack
#   themes.py builtin                   the themes shipped with Hearthglow
#   themes.py use <id>[:<variant>]      make it the active one
#   themes.py check <folder|.hgtheme>...
#   themes.py pack <folder>...          write <id>.hgtheme
#   themes.py sounds <folder>...        turn its sounds into .mp4, in place
#   themes.py categories get <file>     the user's own lists of games: console -> <file>
#   themes.py categories set <file>     <file> -> console; format in docs/themes/STORE.md
#   themes.py folders get|set <file>    the same for the folders of the Home
#
# The console plays sound only as .mp4. get, add, builtin and pack convert other
# sounds on the way when ffmpeg is installed; sounds changes the folder itself.
# get, add, builtin, use, categories set and folders set fill one folder (--out, default
# build/console): copy its content to /data/hearthglow/ on the console. categories get
# reads categories.json there: copy it from the console first. The repository address is
# HG_THEME_REPO_URL in loader/src/theme_repo.h; --repo takes another one, or a
# local folder with an index.json.
import argparse, hashlib, io, json, math, re, shutil, stat, sys, tempfile, urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path

sys.dont_write_bytecode = True   # no __pycache__ in the source tree
import build_preset as rules
from gen_base import start_values

TOOLS = Path(__file__).resolve().parent
SRC = TOOLS.parent / 'src'
DEFAULT_OUT = TOOLS.parent.parent / 'build' / 'console'
HOST = 'raw.githubusercontent.com'

# The same numbers as loader/src/theme_preset.{h,cpp}; files as in gen_editor.py
# (the console takes 200 entries, folders counted).
MAX_MANIFEST = 256 * 1024
MAX_FILES = 120
MAX_TOTAL = 48 * 1024 * 1024
MAX_VARIANTS = 24
MAX_PREVIEW = 6 * 1024 * 1024
MAX_LICENSE = 128 * 1024
MAX_ASSET = {'wallpapers': 6 * 1024 * 1024, 'icons': 1024 * 1024, 'sounds': 2 * 1024 * 1024, 'music': 16 * 1024 * 1024}
MAX_TEXT = {'name': 80, 'description': 500, 'author': 80, 'version': 32}

ID = re.compile(rules.ID)
FOLDER_ART = rules.THEME_DIR / 'folder-art'
FOLDER_ID = re.compile('f[1-9][0-9]?')
TITLE = re.compile('(emu:)?[A-Z0-9]{9}(?(1):[0-9a-f]{8,16})')   # a title, or a game of an emulator
NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9._-]{0,99}')
VERSION = re.compile(r'[A-Za-z0-9.+-]{1,32}')
# Control characters, invisible ones, and those that turn the direction of the text:
# with them a shared theme could pass for another one in a list.
HIDDEN = re.compile('[\x00-\x1f\x7f-\x9f\u00ad\u061c\u115f\u1160\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\u3164\ufeff\ufff0-\uffff]')


class ThemeError(Exception):
    pass


def constant(header, name):
    """Value of a #define or constexpr number (or product of them) in loader/src."""
    m = re.search(rf'{name}\s*=?\s*("[^"]*"|[\d *]+)', (SRC / header).read_text(encoding='utf-8'))
    return json.loads(m.group(1)) if m.group(1)[0] == '"' else math.prod(int(n) for n in m.group(1).split('*'))


def engine_api():
    return constant('theme_preset.h', 'HG_ENGINE_API')


MAX_INDEX = constant('theme_fetch.h', 'THEME_MAX_INDEX')
MAX_REPO = constant('theme_fetch.h', 'THEME_MAX_REPO')
MAX_INDEX_VALUES = constant('theme_fetch.h', 'THEME_MAX_INDEX_VALUES')


def newer(a, b):
    """Whether version a is higher than b; the same as theme_version_newer() in
    theme_preset.cpp, which says how."""
    def pieces(s): return [(0, int(p or 0), '') if re.fullmatch('[0-9]*', p) else (1, 0, p) for p in s.split('.')]
    if not a or not b: return bool(a)
    (x, dx, rx), (y, dy, ry) = (v.split('+')[0].partition('-') for v in (a, b))
    x, y = pieces(x), pieces(y)
    x, y = (v + [(0, 0, '')] * (max(len(x), len(y)) - len(v)) for v in (x, y))
    if x != y: return x > y
    if not dx or not dy: return not dx and bool(dy)
    return pieces(rx) > pieces(ry)


# ---- checks ------------------------------------------------------------------

def check_text(where, value, limit):
    size = len(value.encode('utf-8', 'surrogatepass'))
    if not value.strip() or size > limit or re.search(r'[\x00-\x1f\x7f\ud800-\udfff]', value):
        raise ThemeError(f'{where} must be plain text of 1 to {limit} bytes')


def check_folder(folder):
    """Check a theme folder: the rules of build_preset.py, then the limits of the
    console. Returns (preset.json as a dict, {path in the package: Path},
    warnings). Files that do not belong in a package are left out."""
    folder = folder.resolve()
    manifest = folder / 'preset.json'
    if manifest.is_file() and manifest.stat().st_size > MAX_MANIFEST:
        raise ThemeError('preset.json is too large')
    for f in folder.rglob('*'):
        if f.is_symlink(): raise ThemeError(f'{f.relative_to(folder)} is a link')
    try:
        _, _, assets, warn = rules.load_preset(folder, start_values())
    except rules.PresetError as e:
        raise ThemeError('\n'.join(e.problems))
    preset = json.loads(manifest.read_text(encoding='utf-8'))

    for key, limit in MAX_TEXT.items():
        if key in preset: check_text(key, preset[key], limit)
    if 'version' in preset and not VERSION.fullmatch(preset['version']): raise ThemeError('version is not a version')
    variants = preset.get('variants', [])
    if len(variants) > MAX_VARIANTS: raise ThemeError(f'more than {MAX_VARIANTS} variants')
    for v in variants: check_text(f'{v["id"]}: name', v['name'], MAX_TEXT['name'])
    for event in preset.get('sounds', {}):
        if not rules.WORD.fullmatch(event): raise ThemeError(f'sounds: bad sound name {event!r}')

    files = {'preset.json': manifest}
    for where, found in assets.items():
        if where not in MAX_ASSET: raise ThemeError(f'assets/{where}: not supported in a package')
        for f in found:
            rel = f'assets/{where}/{f.name}'
            if not NAME.fullmatch(f.name): raise ThemeError(f'{rel}: only A-Z a-z 0-9 . _ - in file names')
            if f.stat().st_size > MAX_ASSET[where]: raise ThemeError(f'{rel}: larger than {MAX_ASSET[where]} bytes')
            files[rel] = f
    for name, limit in (('preview.png', MAX_PREVIEW), ('LICENSE.txt', MAX_LICENSE)):
        f = folder / name
        if not f.is_file(): continue
        if f.stat().st_size > limit: raise ThemeError(f'{name}: larger than {limit} bytes')
        if name == 'preview.png' and (f.read_bytes()[:4] != b'\x89PNG' or rules.image_size(f) != (1920, 1080)):
            raise ThemeError('preview.png must be a 1920x1080 PNG')
        files[name] = f
    if len(files) > MAX_FILES: raise ThemeError(f'more than {MAX_FILES} files')
    if sum(f.stat().st_size for f in files.values()) > MAX_TOTAL: raise ThemeError('the files are too large together')
    return preset, files, warn


def convert_sounds(folder, target):
    """Write the checked theme `folder` to `target`/<id> with its sounds and Home
    music as .mp4 and preset.json naming them. Returns (folder, warnings)."""
    preset, files, warn = check_folder(folder)
    parts = [part.get('settings', {}) for part in [preset, *preset.get('variants', [])]]
    sounds = preset.get('sounds', {})
    todo = {('sounds', n) for n in sounds.values()} | {('music', s['homeMusic']) for s in parts if s.get('homeMusic')}
    todo = {(where, n) for where, n in todo if not n.endswith('.mp4')}
    if todo and not shutil.which('ffmpeg'):
        warn.append('no ffmpeg: the sounds stay as they are, and the console may not play them')
        todo = set()
    options = json.dumps([part.get('layoutOptions', {}) for part in [preset, *preset.get('variants', [])]])
    for where, name in sorted(todo):
        new = f'assets/{where}/{Path(name).stem}.mp4'
        if new in files: raise ThemeError(f'{new}: the name is needed for {name}')
        try:
            files[new] = rules.sound_mp4(files[f'assets/{where}/{name}'], where)
        except rules.PresetError as e:
            raise ThemeError('\n'.join(e.problems))
        if name not in options: del files[f'assets/{where}/{name}']
    if 'sounds' in preset: preset['sounds'] = {k: Path(n).stem + '.mp4' if ('sounds', n) in todo else n for k, n in sounds.items()}
    for s in parts:
        if ('music', s.get('homeMusic')) in todo: s['homeMusic'] = Path(s['homeMusic']).stem + '.mp4'
    out = target / preset['id']
    for rel, f in files.items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(f, out / rel)
    if todo: (out / 'preset.json').write_text(json.dumps(preset, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    check_folder(out)     # the new files keep to the limits too
    return out, warn


# ---- packages ----------------------------------------------------------------

def pack(files):
    """The package as bytes. Stored, sorted and without dates, so the same theme
    always gives the same package; pictures would not get smaller anyway."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_STORED) as z:
        for rel in sorted(files):
            info = zipfile.ZipInfo(rel, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            z.writestr(info, files[rel].read_bytes())
    return out.getvalue()


def unpack(package, target):
    """Unpack a .hgtheme into target/<id> after checking every name and size.
    Returns the folder. The content is checked by check_folder()."""
    if len(package) > MAX_TOTAL: raise ThemeError('the package is too large')
    try:
        with zipfile.ZipFile(io.BytesIO(package)) as z:
            infos = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith('__MACOSX/')
                     and i.filename.split('/')[-1] != '.DS_Store']
            if len(infos) > MAX_FILES: raise ThemeError(f'more than {MAX_FILES} files')
            if sum(i.file_size for i in infos) > MAX_TOTAL: raise ThemeError('the files are too large together')
            seen = set()
            for i in infos:
                parts = i.orig_filename.split('/')
                if len(parts) > 6 or not all(NAME.fullmatch(p) for p in parts): raise ThemeError('unsafe file name in the package')
                if i.filename.lower() in seen: raise ThemeError(f'two files named {i.filename}')
                seen.add(i.filename.lower())
                if stat.S_ISLNK(i.external_attr >> 16): raise ThemeError(f'{i.filename} is a link')
                if i.flag_bits & 1: raise ThemeError('the package is encrypted')
                if i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED): raise ThemeError('unknown compression')
            names = [i.filename for i in infos]
            top = '' if 'preset.json' in names else (names[0].split('/')[0] + '/' if names else '')
            if top + 'preset.json' not in names or not all(n.startswith(top) for n in names):
                raise ThemeError('no preset.json in the package')

            def read(info):
                with z.open(info) as f: data = f.read(info.file_size + 1)
                if len(data) != info.file_size: raise ThemeError(f'{info.filename}: damaged')
                return data

            manifest = z.getinfo(top + 'preset.json')
            if manifest.file_size > MAX_MANIFEST: raise ThemeError('preset.json is too large')
            try:
                pid = json.loads(read(manifest).decode('utf-8')).get('id')
            except (ValueError, AttributeError, RecursionError):
                raise ThemeError('preset.json is not valid')
            if not isinstance(pid, str) or not ID.fullmatch(pid): raise ThemeError('bad id in preset.json')
            if top and top != pid + '/': raise ThemeError(f'the folder in the package must be named {pid}')
            folder = target / pid
            for i in infos:
                rel = i.filename[len(top):]
                if rel not in ('preset.json', 'preview.png', 'LICENSE.txt') and not re.fullmatch(r'assets/[a-z]+/[^/]+', rel):
                    raise ThemeError(f'{rel} does not belong in a theme')
                f = folder / rel
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(read(i))
            return folder
    except (zipfile.BadZipFile, NotImplementedError, EOFError, OSError, RuntimeError, zipfile.zlib.error) as e:
        raise ThemeError(f'damaged package: {e}')


def opened(path, tmp):
    """The theme folder of a folder or a package."""
    if path.is_dir(): return path
    if not path.is_file(): raise ThemeError('no such file')
    if path.stat().st_size > MAX_TOTAL: raise ThemeError('the package is too large')
    return unpack(path.read_bytes(), tmp)


# ---- repository --------------------------------------------------------------

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args): return None


def fetch(repo, rel, limit):
    """A file of the repository. HTTPS with certificate checks (Python's default
    context), one host, no redirects."""
    if '://' not in repo:
        f = Path(repo) / rel
        if not f.is_file(): raise ThemeError(f'{f} not found')
        data = f.read_bytes()[:limit + 1]
    else:
        url = f'{repo.rstrip("/")}/{rel}'
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != 'https' or parts.netloc != HOST: raise ThemeError(f'the repository must be at https://{HOST}/')
        request = urllib.request.Request(url, headers={'User-Agent': 'hearthglow'})
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as r: data = r.read(limit + 1)
        except (urllib.error.URLError, OSError) as e:
            raise ThemeError(f'{url}: {e}')
    if len(data) > limit: raise ThemeError(f'{rel} is too large')
    return data


def check_index(text):
    """The themes of an index.json, checked against the limits that the console has
    in theme_fetch.h: past one of them it refuses the whole list."""
    if len(text.encode('utf-8')) > MAX_INDEX: raise ThemeError(f'index.json: larger than {MAX_INDEX} bytes')
    try:
        index = json.loads(text)
        if index['format'] != 1: raise ThemeError('index.json: unknown format')
        if len(index['themes']) > MAX_REPO: raise ThemeError(f'index.json: more than {MAX_REPO} themes')
        count, level = 0, [index]
        while level:
            count += len(level)
            level = [x for v in level if isinstance(v, (dict, list)) for x in (v.values() if isinstance(v, dict) else v)]
        if count > MAX_INDEX_VALUES: raise ThemeError(f'index.json: more than {MAX_INDEX_VALUES} values')
        if len({t['id'] for t in index['themes']}) != len(index['themes']): raise ThemeError('index.json: an id is there twice')
        for t in index['themes']:
            ok = (ID.fullmatch(t['id']) and re.fullmatch(r'[0-9a-f]{64}', t['sha256']) and 0 < t['size'] <= MAX_TOTAL
                  and t['file'].endswith('.hgtheme') and all(NAME.fullmatch(p) for p in t['file'].split('/'))
                  and len(t['file']) <= 200 and type(t['engine']) is int and t['engine'] > 0
                  and len(t.get('variants', [])) <= MAX_VARIANTS)
            if not ok: raise ThemeError(f'index.json: bad entry {t["id"]!r}')
            for key in ('name', 'author', 'version', 'description', 'license'): check_text(key, t[key], MAX_TEXT.get(key, 80))
            for text in [t[key] for key in MAX_TEXT] + [v['name'] for v in t.get('variants', [])]:
                if HIDDEN.search(text): raise ThemeError(f'index.json: {t["id"]!r}: a text has characters that nobody can see')
            if 'preview_sha256' in t and not (re.fullmatch(r'[0-9a-f]{64}', t['preview_sha256']) and type(t['preview_size']) is int
                                              and 0 < t['preview_size'] <= MAX_PREVIEW):
                raise ThemeError(f'index.json: bad preview of {t["id"]!r}')
        return index['themes']
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
        raise ThemeError(f'index.json is not valid: {e!r}')


def section(theme):
    """Which group a shared theme is in. Only the exact word makes it an official one."""
    return 'official' if theme.get('section') == 'official' else 'community'


def read_index(repo):
    if not repo: raise ThemeError('no repository: set HG_THEME_REPO_URL in loader/src/theme_repo.h or use --repo')
    try:
        return check_index(fetch(repo, 'index.json', MAX_INDEX).decode('utf-8'))
    except UnicodeDecodeError:
        raise ThemeError('index.json is not UTF-8 text')


def download(repo, theme):
    if theme['engine'] > engine_api(): raise ThemeError(f'{theme["id"]} needs a newer Hearthglow')
    data = fetch(repo, theme['file'], theme['size'])
    if len(data) != theme['size'] or hashlib.sha256(data).hexdigest() != theme['sha256']:
        raise ThemeError(f'{theme["id"]}: the download does not match the index')
    return data


# ---- commands ----------------------------------------------------------------

def builtin_ids():
    return {p.parent.name for p in rules.PRESETS.glob('*/preset.json')}


def place(folder, out, root, tmp):
    """Check a theme folder and copy what belongs on the console to out/root/<id>."""
    made, warn = convert_sounds(folder, tmp / 'made')
    if root == 'themes' and made.name in builtin_ids(): raise ThemeError(f'{made.name} is the name of a built-in theme')
    target = out / root / made.name
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(made, target)
    print(f'{made.name}: {sum(f.is_file() for f in target.rglob("*"))} files -> {target}')
    return warn


def sounds_in_place(folder, tmp):
    made, warn = convert_sounds(folder, tmp / 'made')
    if folder.resolve().name != made.name: raise ThemeError('not a theme folder')
    kept = {f.relative_to(made) for f in made.rglob('*') if f.is_file()}
    for rel in sorted(kept):
        if not (folder / rel).is_file() or (folder / rel).read_bytes() != (made / rel).read_bytes(): shutil.copyfile(made / rel, folder / rel)
    for where in ('sounds', 'music'):
        for f in (folder / 'assets' / where).glob('*'):
            if f.is_file() and f.suffix in rules.KINDS[where] and f.relative_to(folder) not in kept: f.unlink()
    print(f'{made.name}: sounds are .mp4')
    return warn


def use(selection, out):
    pid, colon, variant = selection.partition(':')
    if not ID.fullmatch(pid) or colon and not ID.fullmatch(variant): raise ThemeError('give <id> or <id>:<variant>')
    found = [out / root / pid / 'preset.json' for root in ('builtin', 'themes') if (out / root / pid / 'preset.json').is_file()]
    if not found: raise ThemeError(f'{pid} is not in {out}')
    variants = [v['id'] for v in json.loads(found[0].read_text(encoding='utf-8')).get('variants', [])]
    if variant and variant not in variants: raise ThemeError(f'no such variant, {pid} has: {", ".join(variants) or "none"}')
    (out / 'active.json').write_text(json.dumps({'format': 1, 'theme': pid, 'variant': variant}) + '\n', encoding='utf-8')
    print(f'active: {selection} -> {out / "active.json"}')


def check_categories(text, key='categories'):
    """The categories or the folders of categories.json, by the rules of read_own() in
    theme_store.cpp; ids and places that are missing are filled in. None: the file has no such list."""
    titles_most, name_most, size = (constant('theme_store.h', 'CATEGORY_' + n) for n in ('MAX_TITLES', 'MAX_NAME', 'MAX_FILE'))
    folders = key == 'folders'
    most = constant('theme_store.h', 'FOLDER_MAX' if folders else 'CATEGORY_MAX')
    if len(text) > size: raise ThemeError(f'larger than {size} bytes')
    try:
        v = json.loads(text.decode('utf-8-sig'))
    except (ValueError, RecursionError) as e:
        raise ThemeError(f'not valid JSON: {e}')
    if not isinstance(v, dict) or v.get('format') != 1 or isinstance(v['format'], bool): raise ThemeError('"format" must be 1')
    if folders and key not in v: return None
    if not isinstance(v.get(key), list): raise ThemeError(f'"{key}" must be a list')
    if len(v[key]) > most: raise ThemeError(f'more than {most} {key}')
    out, ids, in_folders, places = [], set(), set(), set()
    for i, c in enumerate(v[key], 1):
        where = f'folder {i}' if folders else f'category {i}'
        if not isinstance(c, dict) or not isinstance(c.get('name'), str): raise ThemeError(f'{where}: "name" must be text')
        check_text(f'{where}: "name"', c['name'], name_most)
        if 'id' in c:
            if not isinstance(c['id'], str) or not (FOLDER_ID if folders else ID).fullmatch(c['id']): raise ThemeError(f'{where}: bad "id"')
            if c['id'] in ids: raise ThemeError(f'{where}: "id" is used twice')
            ids.add(c['id'])
        titles = c.get('titles')
        if not isinstance(titles, list): raise ThemeError(f'{where}: "titles" must be a list')
        if len(titles) > titles_most: raise ThemeError(f'{where}: more than {titles_most} titles')
        for t in titles:
            if not isinstance(t, str) or not TITLE.fullmatch(t): raise ThemeError(f'{where}: {t!r} is not a title id like PPSA01234')
        made = {'id': c.get('id', ''), 'name': c['name'], 'titles': list(dict.fromkeys(titles))}
        if folders:  # a title is in the first folder that has it
            made['titles'] = [t for t in made['titles'] if t not in in_folders]
            in_folders.update(made['titles'])
            place = c.get('place', -1)
            if 'place' in c and (type(place) is not int or not 0 <= place <= constant('theme_store.h', 'FOLDER_MAX_PLACE')): raise ThemeError(f'{where}: bad "place"')
            made['place'] = -1 if place in places else place
            places.add(place)
            if 'image' in c:
                if not isinstance(c['image'], str) or not ID.fullmatch(c['image']): raise ThemeError(f'{where}: bad "image"')
                made['image'] = c['image']
        out.append(made)
    free = (i for i in (f'{key[0]}{n}' for n in range(1, 2 * most + 1)) if i not in ids)
    free_place = (n for n in range(1, 2 * most + 1) if n not in places)
    for c in out:
        c['id'] = c['id'] or next(free)
        if c.get('place') == -1: c['place'] = next(free_place)
    return out


def categories(what, file, out, key='categories'):
    """get and set touch one of the two lists; the rest of build/console's file stays."""
    kept, other = out / 'categories.json', 'categories' if key == 'folders' else 'folders'
    source, target = (kept, file) if what == 'get' else (file, kept)
    if what == 'get' and not kept.exists(): raise ThemeError(f'no {kept}; copy it from /data/hearthglow/ first')
    try:
        found = check_categories(source.read_bytes(), key)
        rest = check_categories(kept.read_bytes(), other) if what == 'set' and kept.exists() else None
    except OSError as e:
        raise ThemeError(f'{e.filename}: {e.strerror}')
    if found is None:
        if what == 'set': raise ThemeError(f'"{key}" must be a list')
        found = []
    v = {'format': 1, key: found}
    if what == 'set':
        if not kept.exists(): print(f'note: no {kept} yet, so the {other} of the console are not in it. To keep them copy /data/hearthglow/categories.json there first')
        v = {'format': 1, 'categories': found, 'folders': rest or []} if key == 'categories' else {'format': 1, 'categories': rest or [], 'folders': found}
        if not v['folders']: del v['folders']
        # the games of emulators that are tiles of their own; places that are taken now the console moves
        home = json.loads(kept.read_bytes().decode('utf-8-sig')).get('home') if kept.exists() else None
        if home: v['home'] = home
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(v, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'{len(found)} {key}, {sum(len(c["titles"]) for c in found)} titles -> {target}')


def main():
    ap = argparse.ArgumentParser(description='Check, pack, download and lay out Hearthglow themes.')
    ap.add_argument('command', choices=('list', 'get', 'add', 'builtin', 'use', 'check', 'pack', 'sounds', 'categories', 'folders'))
    ap.add_argument('what', nargs='*', help='theme ids, folders or .hgtheme files; for categories and folders: get or set, and a file')
    ap.add_argument('--out', type=Path, metavar='DIR', help='default: build/console, for pack: the current folder')
    ap.add_argument('--repo', default=constant('theme_repo.h', 'HG_THEME_REPO_URL'), help='address or local folder')
    args = ap.parse_args()
    out = (args.out or DEFAULT_OUT).resolve()
    needs = args.command not in ('list', 'builtin')
    if needs != bool(args.what) or args.command == 'use' and len(args.what) != 1:
        ap.error(f'{args.command}: ' + ('say which theme' if needs else 'takes no names'))

    if args.command in ('categories', 'folders'):
        if len(args.what) != 2 or args.what[0] not in ('get', 'set'): ap.error(f'{args.command}: say get <file> or set <file>')
        try:
            return categories(args.what[0], Path(args.what[1]), out, args.command)
        except ThemeError as e:
            sys.exit(f'themes: {e}')

    if args.command == 'builtin' and FOLDER_ART.is_dir():
        shutil.copytree(FOLDER_ART, out / 'builtin-art' / 'folders', dirs_exist_ok=True, ignore=shutil.ignore_patterns('.*'))
        print(f'pictures for folders -> {out / "builtin-art" / "folders"}')

    failed = False
    index = {}
    try:
        if args.command in ('list', 'get'): index = {t['id']: t for t in read_index(args.repo)}
    except ThemeError as e:
        sys.exit(f'themes: {e}')
    if args.command == 'list':
        shown = ''
        for t in sorted(index.values(), key=lambda t: section(t) != 'official'):
            if section(t) != shown:
                shown = section(t)
                print({'official': 'Official themes', 'community': 'Community themes, made by other people'}[shown])
            note = '  (needs a newer Hearthglow)' if t['engine'] > engine_api() else ''
            print(f'  {t["id"]:<20} {t["version"]:<8} {t["size"] / 1e6:6.1f} MB  {t["license"]:<12} {t["name"]}, {t["author"]}{note}')
        return
    for what in sorted(builtin_ids()) if args.command == 'builtin' else args.what:
        warn = []
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                if args.command == 'builtin':
                    warn = place(rules.PRESETS / what, out, 'builtin', tmp)
                elif args.command == 'use':
                    use(what, out)
                elif args.command == 'get':
                    if what not in index: raise ThemeError('not in the repository')
                    folder = unpack(download(args.repo, index[what]), tmp)
                    if folder.name != what: raise ThemeError(f'the package holds {folder.name}')
                    have = out / 'themes' / what / 'preset.json'
                    if have.is_file() and newer(json.loads(have.read_text(encoding='utf-8')).get('version', ''), index[what]['version']):
                        raise ThemeError(f'version {index[what]["version"]} is older than the one in {out}; delete that one first')
                    warn = place(folder, out, 'themes', tmp)
                elif args.command == 'add':
                    warn = place(opened(Path(what), tmp), out, 'themes', tmp)
                elif args.command == 'sounds':
                    warn = sounds_in_place(Path(what), tmp)
                else:
                    folder = opened(Path(what), tmp)
                    if args.command == 'check':
                        preset, files, warn = check_folder(folder)
                        print(f'{preset["id"]}: ok, {len(files)} files, {len(preset.get("variants", []))} variants')
                    else:
                        folder, warn = convert_sounds(folder, tmp / 'made')
                        preset, files, _ = check_folder(folder)
                        target = (args.out or Path.cwd()) / f'{preset["id"]}.hgtheme'
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(pack(files))
                        print(f'{preset["id"]}: {target.stat().st_size} bytes -> {target}')
        except ThemeError as e:
            failed = True
            for line in str(e).split('\n'): print(f'{what}: error: {line}', file=sys.stderr)
        for w in warn: print(f'{what}: warning: {w}', file=sys.stderr)
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
