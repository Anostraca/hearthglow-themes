# Adding a theme

1. Make the theme in Hearthglow's editor (`editor/`) or by hand.
2. Export it. The `.hgtheme` file is a ZIP archive with the folder `<id>/` in it:
   unpack it into `community/` of your fork of this repository.
3. Add `preview.png`, `LICENSE.txt` and `repo.json`.
4. [Check it](#checking-a-theme), if you can.
5. Open a pull request with this one theme and nothing else. The files in `official/`,
   `tools/` and `.github/` belong to the owner; a pull request that changes them is
   marked and waits for them.

```
community/<id>/
  preset.json      format: loader/theme/FORMAT.md in Hearthglow
  assets/{wallpapers,icons,sounds,music}/<id>-*
  preview.png      1920x1080 PNG, up to 6 MB
  LICENSE.txt      who made what, and under which licence
  repo.json        { "license": "CC0-1.0", "engine": 1 }
```

`engine` is the lowest `HG_ENGINE_API` (`loader/src/theme_preset.h`) the theme
works with.

`preview.png` is what people see before they download: a picture of the Home with
this theme, without text or effects that the theme does not have. The console loads
it, so keep it under 1 MB if you can. The covers of games in it do not have to be
real: the preview tool [below](#checking-a-theme) draws its own.

## Rules

- **Only your own work, or work whose licence allows sharing it**, pictures and
  sounds alike. Nothing of Sony, Microsoft, Nintendo or any other console maker: no
  logos, no start-up or menu sounds, no pictures, icons or fonts, also not redrawn
  after the original or recorded from a console. Nothing from games, films or other
  themes. A
  theme may be in the style of an old console, with everything in it drawn anew.
  Name every source in `LICENSE.txt`.
- Licence, as SPDX identifier in `repo.json`: CC0-1.0, CC-BY-4.0, CC-BY-SA-4.0,
  GPL-3.0-or-later, MIT or 0BSD.
- **No code**, no web addresses, no paths, no fonts. Only the files shown above.
- Nothing hateful or sexual, nothing about a private person.
- `author` and `version` (`1.0.0`) are required. Every change needs a
  higher version; Hearthglow refuses the same or a lower one.
- The id (2 to 32 of `a`-`z`, `0`-`9` and `-`) must not be taken: not in `official/`,
  not in `community/`, not by a theme shipped with Hearthglow.
- Name, author and description say what is true: not somebody else's name, not
  "official". Whether a theme is official says only the folder, and the owner moves
  themes there. No invisible characters.
- Change the theme of somebody else only when they agree.

| Limit | |
|---|---|
| whole theme | 48 MB, 120 files, 24 variants |
| `preset.json` | 256 KB |
| wallpaper | PNG or JPEG, 3840x2160 (best) or 1920x1080, or MP4 (H.264) up to 1920x1080; 6 MB |
| icon | PNG, up to 512x512, 1 MB |
| sound | MP4, 2 MB, 15 seconds; keep it under a second |
| music | MP4, 16 MB, 10 minutes |
| all themes together | 1000 themes, `index.json` 1 MB |

Smaller is better: the console downloads the whole theme.

## Sounds

The console plays sound only as MP4 (AAC with a small H.264 picture). This turns
the sounds of a theme into it and corrects `preset.json` (needs ffmpeg). Run it in
Hearthglow, before the check:

```sh
python3 loader/tools/themes.py sounds <this repository>/community/<id>
```

## Checking a theme

```sh
python3 tools/validate.py --hearthglow <checkout of Hearthglow> <id>
```

A preview picture without a console (run in Hearthglow, needs Node.js and Chrome):

```sh
python3 loader/tools/preview_preset.py <id> --presets <this repository>/community
```

The pull request runs the same check: the files that belong to a theme and no
others, the values in `preset.json`, type and size of every picture and sound, the
version, the id, the limits. A person still looks at every theme: the check cannot tell
who drew a picture.

## Official themes

The owner of the project picks them from here and moves them to `official/`. There is
nothing to apply for, and it changes nothing about your licence or your name in it. For
an update of your theme you then send a pull request for `official/<id>/`, which the
owner has to approve.

## Problem with a theme

If a theme here uses your work without permission, open an issue with the id of
the theme. It is taken out first and discussed afterwards.
