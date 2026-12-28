#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Check the themes of this repository and build what consoles download.
#
#   validate.py [<id>...]        check these themes (default: all), in official/ and
#                                community/
#   validate.py --build DIR      check all, then write DIR/index.json,
#                                DIR/packages/<id>-<version>.hgtheme and
#                                DIR/previews/<id>.png
#   --previous FILE              index.json published now: a changed theme must
#                                have a higher version
#   --root DIR                   the repository to check (default: the one of this
#                                file). The workflow checks a pull request with the
#                                tools of main, so nothing of the pull request runs
#   --hearthglow DIR             a checkout of Hearthglow (default: the folder
#                                above this repository); its rules are used
#
# Needs Python 3.9 and nothing else. Exit code 1 if anything is wrong.
import argparse, hashlib, json, re, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECTIONS = ('official', 'community')    # the folders, and "section" in index.json; this order
LICENSES = ('CC0-1.0', 'CC-BY-4.0', 'CC-BY-SA-4.0', 'GPL-3.0-or-later', 'MIT', '0BSD')
NEEDED = {'preset.json', 'repo.json', 'preview.png', 'LICENSE.txt'}
MAX_REPO_JSON = 4096
RETIRED = 'retired.txt'      # ids that nobody may use again, one in each line, # begins a comment
VERSION = re.compile(r'\d{1,4}\.\d{1,4}\.\d{1,4}')


def say(folder, text, kind=''):
    """One line for each problem. Names in it come from strangers: nothing in them can
    begin a new line (a command for GitHub) or steer a terminal."""
    for line in text.split('\n'):
        line = ''.join(c if c.isprintable() else ascii(c)[1:-1] for c in f'{folder.parent.name}/{folder.name}: {kind}{line}')
        print(line, file=sys.stderr if kind else sys.stdout)


def retired_ids(root):
    try:
        lines = (root / RETIRED).read_text(encoding='utf-8').splitlines()
    except FileNotFoundError:
        return set()
    except (OSError, ValueError) as e:
        sys.exit(f'error: {RETIRED} cannot be read: {ascii(str(e))}')
    return {line.split('#')[0].strip() for line in lines} - {''}


def theme_folders(root, ids):
    """The folders of all themes or of these ids, official ones first."""
    out = []
    for section in SECTIONS:
        where = root / section
        if where.is_symlink() or not where.is_dir(): sys.exit(f'error: {section}/ is missing or not a folder')
        out += sorted(f for f in where.iterdir() if f.name not in ('.DS_Store', 'README.md') and (not ids or f.name in ids))
    for i in ids:
        if i not in {f.name for f in out}: sys.exit(f'error: {ascii(i)} is not in {" or ".join(s + "/" for s in SECTIONS)}')
    return out


def check(folder, tools):
    """Returns (index entry, package, warnings); raises ThemeError."""
    fail = tools.ThemeError
    if folder.is_symlink() or not folder.is_dir(): raise fail('not a folder')
    if not tools.ID.fullmatch(folder.name): raise fail('the name of the folder must be the id: 2 to 32 of a-z, 0-9 and -')
    names = {f.name for f in folder.iterdir()} - {'.DS_Store'}
    if NEEDED - names: raise fail('missing: ' + ', '.join(sorted(NEEDED - names)))
    if names - NEEDED - {'assets'}: raise fail('does not belong here: ' + ', '.join(sorted(names - NEEDED - {'assets'})))
    preset, files, warn = tools.check_folder(folder)
    if folder.name in tools.builtin_ids(): raise fail('this id is taken by a theme shipped with Hearthglow')
    if 'author' not in preset: raise fail('preset.json: "author" is missing')
    if not VERSION.fullmatch(preset.get('version', '')): raise fail('preset.json: "version" must be like 1.0.0')
    if len((folder / 'LICENSE.txt').read_bytes().strip()) < 20: raise fail('LICENSE.txt says nothing')
    if (folder / 'repo.json').stat().st_size > MAX_REPO_JSON: raise fail('repo.json is too large')
    unused = [w for w in warn if w.endswith('no setting uses it')]
    if unused: raise fail('\n'.join(unused))
    music = [part.get('settings', {}).get('homeMusic') for part in [preset, *preset.get('variants', [])]]
    silent = sorted(n for n in {*preset.get('sounds', {}).values(), *filter(None, music)} if not n.endswith('.mp4'))
    if silent:
        raise fail(f'the console plays sound only as .mp4: {", ".join(silent)}. '
                   f'Run loader/tools/themes.py sounds <this folder> in Hearthglow')
    try:
        repo = json.loads((folder / 'repo.json').read_text(encoding='utf-8'))
    except (ValueError, RecursionError) as e:
        raise fail(f'repo.json is not valid JSON: {e}')
    if not isinstance(repo, dict) or set(repo) != {'license', 'engine'}:
        raise fail('repo.json must have "license" and "engine" and nothing else')
    if repo['license'] not in LICENSES: raise fail('repo.json: license must be one of ' + ', '.join(LICENSES))
    if type(repo['engine']) is not int or not 1 <= repo['engine'] <= tools.engine_api():
        raise fail(f'repo.json: engine must be a number from 1 to {tools.engine_api()}')
    package = tools.pack(files)
    if len(package) > tools.MAX_TOTAL: raise fail('the package is too large')
    pid = preset['id']
    preview = (folder / 'preview.png').read_bytes()
    entry = {key: preset[key] for key in ('id', 'name', 'author', 'version', 'description')}
    # The folder alone decides the section: no file of a theme can say it.
    entry.update(section=folder.parent.name, license=repo['license'], engine=repo['engine'], size=len(package),
                 sha256=hashlib.sha256(package).hexdigest(), file=f'packages/{pid}-{preset["version"]}.hgtheme',
                 preview=f'previews/{pid}.png', preview_size=len(preview), preview_sha256=hashlib.sha256(preview).hexdigest(),
                 variants=[{'id': v['id'], 'name': v['name'], 'swatch': v.get('swatch', [])} for v in preset.get('variants', [])])
    tools.check_index(json.dumps({'format': 1, 'themes': [entry]}))
    return entry, package, warn


def main():
    ap = argparse.ArgumentParser(description='Check the themes and build the index.')
    ap.add_argument('ids', nargs='*')
    ap.add_argument('--build', type=Path, metavar='DIR')
    ap.add_argument('--previous', type=Path, metavar='FILE')
    ap.add_argument('--hearthglow', type=Path, default=ROOT.parent, metavar='DIR')
    ap.add_argument('--root', type=Path, default=ROOT, metavar='DIR')
    args = ap.parse_args()
    if args.ids and args.build: ap.error('--build takes all themes')
    rules = args.hearthglow.resolve() / 'loader' / 'tools'
    if not (rules / 'themes.py').is_file(): ap.error(f'no Hearthglow in {args.hearthglow}, use --hearthglow')
    sys.dont_write_bytecode = True   # no __pycache__ in that checkout
    sys.path.insert(0, str(rules))
    import themes as tools

    before = {}
    if args.previous and args.previous.is_file():
        # An unchanged theme that only moved between the folders keeps its version.
        before = {t['id']: t for t in json.loads(args.previous.read_text(encoding='utf-8'))['themes']}
    folders = theme_folders(args.root, args.ids)
    # Those of main too: a pull request cannot free an id by leaving out its line.
    retired = retired_ids(ROOT) | retired_ids(args.root)
    done, failed, seen = [], 0, {}
    # Consoles that have a theme take a newer one with its id for an update of it.
    for i in sorted(before.keys() - {f.name for f in folders} - retired) if not args.ids else ():
        failed += 1
        print(f'error: {ascii(i)} was published and is gone. Put its id into {RETIRED}, so that nobody else can use it', file=sys.stderr)
    for folder in folders:
        try:
            twice = seen.setdefault(folder.name, folder)
            if twice is not folder: raise tools.ThemeError(f'this id is taken by {twice.parent.name}/{folder.name}')
            if folder.name in retired: raise tools.ThemeError(f'this id is in {RETIRED}: it was used before and cannot be used again')
            entry, package, warn = check(folder, tools)
            old = before.get(entry['id'])
            if old and old['sha256'] != entry['sha256'] and not tools.newer(entry['version'], old['version']):
                raise tools.ThemeError(f'changed, so its version must be higher than {old["version"]}, not {entry["version"]}')
        except tools.ThemeError as e:
            failed += 1
            say(folder, str(e), 'error: ')
            continue
        for w in warn: say(folder, w, 'warning: ')
        say(folder, f'ok, version {entry["version"]}, {entry["size"]} bytes, {len(entry["variants"])} variants')
        done.append((folder, entry, package))
    if failed: sys.exit(1)
    if args.build:
        for name in ('packages', 'previews'):
            shutil.rmtree(args.build / name, ignore_errors=True)
            (args.build / name).mkdir(parents=True)
        for folder, entry, package in done:
            (args.build / entry['file']).write_bytes(package)
            shutil.copyfile(folder / 'preview.png', args.build / entry['preview'])
        # One line for each theme: easy to compare, and small (the limit is in bytes).
        lines = [json.dumps(entry, ensure_ascii=False, separators=(',', ':')) for _, entry, _ in done]
        text = '{"format":1,"themes":[\n' + ',\n'.join(lines) + '\n]}\n'
        try:
            tools.check_index(text)     # past one of its limits a console refuses the whole list
        except tools.ThemeError as e:
            sys.exit(f'error: {e}')
        (args.build / 'index.json').write_text(text, encoding='utf-8')
        print(f'index.json: {len(done)} themes -> {args.build}')


if __name__ == '__main__':
    main()
