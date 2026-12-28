#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Say whether a pull request needs the owner of this repository:
#
#   git diff --name-only -z --no-renames BASE HEAD | owner_check.py AUTHOR
#
# Anybody may send in files in community/<id>/. When that theme is there already, whoever
# approves has to see to it that its maker sent the change: this check cannot know, so it
# names those themes. Everything else, above all official/, tools/ and .github/, is the
# owner's: the accounts named in .github/CODEOWNERS.
# --no-renames matters: a theme moved to official/ is then seen in both places.
#
# This only makes it plain to see. What enforces it are the settings of the
# repository (README.md): a pull request could change this check itself.
import re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]     # main, not the pull request
OWNERS = ROOT / '.github' / 'CODEOWNERS'
FREE = re.compile(r'community/([a-z0-9-]{2,32})/.+', re.S)
REASONS = (('official/', 'official themes are chosen by the owner'), ('tools/', 'the checks'), ('.github/', 'the workflow and the owners'),
           ('retired.txt', 'ids that nobody may use again'))


def owners(text):
    lines = (line.split('#')[0].split()[1:] for line in text.splitlines())
    return {name.lstrip('@').lower() for names in lines for name in names}


def main():
    if len(sys.argv) != 2: sys.exit('usage: owner_check.py AUTHOR < names')
    names = [n.decode('utf-8', 'replace') for n in sys.stdin.buffer.read().split(b'\0') if n]
    if not names: sys.exit('error: no changed files given')
    held = [n for n in names if not FREE.fullmatch(n)]
    ids = sorted({FREE.fullmatch(n).group(1) for n in names if n not in held})
    there = [i for i in ids if (ROOT / 'community' / i).exists() or (ROOT / 'official' / i).exists()]
    if there:
        print('This pull request changes or removes themes that exist already: ' + ', '.join(there))
        print(f'Opened by {ascii(sys.argv[1])}. Before you approve: is it the maker of each of them, or does the maker agree?')
    if not held:
        new = [i for i in ids if i not in there]
        if new: print('New community themes: ' + ', '.join(new))
        print('The files of the owner are not touched, so a reviewer with write access may approve it.')
        return
    print('This pull request changes files that belong to the owner:')
    for name in held[:50]:
        why = next((why for start, why in REASONS if name.startswith(start)), '')
        print(f'  {ascii(name)}' + (f'  ({why})' if why else ''))
    if len(held) > 50: print(f'  and {len(held) - 50} more')
    if sys.argv[1].lower() in owners(OWNERS.read_text(encoding='utf-8')):
        print('The owner opened it, so that is fine.')
        return
    print('Only the owner can accept that. To send in a theme, change nothing but community/<id>/ (CONTRIBUTING.md).')
    sys.exit(1)


if __name__ == '__main__':
    main()
