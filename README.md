# Hearthglow community themes

Themes for Hearthglow, a theme engine for the PS5 Home, made by its users.
Hearthglow does not ship them: you pick the ones you want and download them.

- **Official** themes (`official/`) are chosen by the owner of the project.
- **Community** themes (`community/`) come from anybody, by pull request. They passed
  the checks and a person looked at them, no more than that.

> The automatic checks are not switched on yet. Until then the owner runs
> `tools/validate.py` on every pull request and publishes the branch `dist` by hand.

## Using a theme

On a computer, in a checkout of Hearthglow:

```sh
REPO=https://raw.githubusercontent.com/Anostraca/hearthglow-themes/dist
python3 loader/tools/themes.py list --repo $REPO
python3 loader/tools/themes.py get quiet-dusk --repo $REPO
python3 loader/tools/themes.py use quiet-dusk:dawn
```

Then copy the content of `build/console/` to `/data/hearthglow/` on the console.
`--repo` can be left out once the address is in `loader/src/theme_repo.h`
(`HG_THEME_REPO_URL`).

## What is where

| Path | Content |
|---|---|
| `official/<id>/` | a theme chosen by the owner: `preset.json`, `assets/`, `preview.png`, `LICENSE.txt`, `repo.json` |
| `community/<id>/` | a theme from a pull request, with the same files |
| `tools/validate.py` | checks themes, builds packages and index |
| `tools/owner_check.py` | says whether a pull request needs the owner, and which themes it changes that exist already |
| `retired.txt` | ids of themes that were taken out; nobody can use them again |
| `.github/CODEOWNERS` | who that is |
| `index.schema.json` | format of `index.json` |
| branch `dist` | `index.json`, `packages/`, `previews/`: written by the workflow, never by hand |

An id is used once over both folders. The folder alone makes a theme official or
not: `index.json` gets it as `section`, and a file of a theme that tries to say it is
refused.

Every package and preview is listed in `index.json` with its size and SHA-256. A download
that does not match is thrown away, and the content is checked again before it is
stored. A theme holds values, pictures and sounds, never code. `index.json` is not
signed: whoever can push here can publish, so keep that circle small.

## Setting up the repository

1. `.github/workflows/themes.yml`: do the TODOs (repository of Hearthglow).
   `.github/CODEOWNERS`: put the owner's account in place of `@OWNER`.
2. Push to `main`. The workflow creates the branch `dist`.
3. **Settings, Rules, Rulesets**, a branch ruleset for `main`:
   - *Restrict deletions* and *Block force pushes*;
   - *Require a pull request before merging*: 1 approval, *Dismiss stale approvals when
     new commits are pushed*, **Require review from Code Owners**. This is what keeps
     `official/`, `tools/` and `.github/` with the owner;
   - *Require status checks to pass*: `themes`. Leave `owner` out: it is red on purpose
     when somebody else changes the owner's files, and the owner may still accept that;
   - *Bypass list*: only the owner, for pull requests only. Nobody can approve a pull
     request of their own, so the owner needs it for theirs.
4. A ruleset for `dist`: *Restrict deletions* and *Block force pushes*. Whoever can
   push there can publish anything, so give write access to nobody who does not need it.
5. **Settings, Actions, General**:
   - *Workflow permissions*: read repository contents, and pull requests cannot be
     approved by Actions;
   - *Approval for running fork pull request workflows*: at least for all first-time
     contributors;
   - allow only actions by GitHub, pinned to a full commit SHA.
6. No secrets are needed. Do not add any, and never change `pull_request` to
   `pull_request_target`: that would give the files of strangers a token that can write.

## For the owner: looking at a pull request

1. The check `themes` is green. `owner` is red when more than `community/<id>/` is
   changed: then read every line, or ask for a pull request without it.
2. Look at every picture and listen to every sound, and read `LICENSE.txt`. The check
   cannot tell who made something. When in doubt, no.
3. A change of a theme that exists (the check `owner` names them): is it from the same
   person, or do they agree? No check can tell.
4. Name, author and description must not pretend to be the project or another person.
5. Merge. A few minutes later the theme is in `index.json`.

**Making a theme official**: move it, with nothing else in the commit. An unchanged
theme keeps its version, and the consoles that have it need no download.

```sh
git mv community/<id> official/<id>
```

Only you can do that: a pull request that touches `official/` needs your approval.
Choose themes that you would keep working yourself, for from then on they carry the
name of the project. The same way back makes one a community theme again.

**Taking a theme out**: delete its folder and write its id into `retired.txt`. Consoles that
have it keep it, and would take a later theme with that id for an update of it. The check
`themes` is red until the id is there.

To add a theme, see [CONTRIBUTING.md](CONTRIBUTING.md).
