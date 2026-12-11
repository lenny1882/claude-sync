# Several logins on one machine (design note)

Status: not implemented. This note records the plan, so it can be checked with `test/multi-login-check.sh` and then built.

## Goal
One machine runs several Claude logins. Everything claude-sync syncs is shared by every login on the machine, and machines with one login and machines with several share one store.

## How logins work
- A login is a config folder. Claude Code uses `~/.claude` unless `CLAUDE_CONFIG_DIR` names another folder. Nothing is chosen when Claude Code is installed.
- Each folder holds its own `.credentials.json` and `.claude.json`. With `CLAUDE_CONFIG_DIR` set, `.claude.json` is inside the folder, not in `$HOME`.
- Anything started without the variable uses `~/.claude`: the desktop app, IDE extensions, and installers that hard-code `~/.claude`.

## The plan: `~/.claude` stays the home of the synced files
- `~/.claude` stays the default login and the only place the synced files really are. claude-sync keeps syncing it, unchanged.
- Each extra login is a thin folder, `CLAUDE_CONFIG_DIR=<folder>`, whose shared parts point back into `~/.claude`.
- A machine with one login needs nothing. Adding a login later is one script run (below). No wrapper around the Claude Code install is needed.
- The store records logical paths (`CLAUDE.md`, `rules/x.md`, `projects/<id>/memory/...`), not where they sit on disk, so machines with different layouts share one store.
- claude-sync already skips symlinks, so the links in extra logins are never synced as files of their own.

The alternative, every login a separate folder with the shared files in a folder of their own, makes the logins equal. It is not chosen: anything started without `CLAUDE_CONFIG_DIR` would quietly make `~/.claude` a login of its own.

## How an extra login gets each synced path
| Synced path | Route in the extra login | Risk |
|---|---|---|
| `CLAUDE.md` | One line: `@<home>/.claude/CLAUDE.md`. The login's own file can hold anything specific to it. | Low |
| `rules/`, `agents/`, `commands/`, `output-styles/`, `reference/`, `auth-recipes/` | A link to the whole folder in `~/.claude`, not to each file. A write through a linked folder lands in the real folder; a linked file can be replaced by a plain one when it is saved. | Low |
| `projects/` (per-project memory) | A link to the whole of `~/.claude/projects`. Transcripts are shared too, so `/resume` lists every login's sessions. claude-sync finds a project's memory through its transcripts, so it keeps working unchanged. Linking each `memory/` folder instead is fiddly: Claude Code makes project folders as sessions start. | Medium |
| `settings.json` | A link, if Claude Code keeps it when it saves settings. Otherwise, see below. | High |
| `keybindings.json` | As `settings.json`. | Medium |

## Settings
Shared settings could go three ways:
1. **Link `settings.json`.** Simplest, and needs nothing from claude-sync. It works only if Claude Code saves through the link rather than replacing it.
2. **claude-sync copies settings into each login.** It is told the extra login folders, merges the synced keys into each one's `settings.json` and picks up changes made there, with the key-by-key merge it already uses between machines. The most robust option, and real work in claude-sync.
3. **Managed settings** (`/etc/claude-code/managed-settings.d/`). Not chosen: they override every login's own settings, so a `/config` change in a login neither sticks against them nor reaches the other logins; claude-sync would have to sync that file instead of `settings.json`; and it needs root once.

Plan: route 1 if the checks below pass, else route 2. Managed settings are kept only for registering packages (change 2 of the package plan below). claude-sync already leaves those entries on each machine, because their source is a folder on that machine.

## The new-login script
1. Make the folder.
2. Write its `CLAUDE.md` import line.
3. Link `rules/`, `agents/`, `commands/`, `output-styles/`, `reference/`, `auth-recipes/` and `projects/` into `~/.claude`, and `settings.json` and `keybindings.json` if route 1 is chosen.
4. Start `CLAUDE_CONFIG_DIR=<folder> claude` and `/login`.

claude-sync needs nothing per login: its key, store and service are per machine.

## Relation to the package plan
"Make every package a plugin, and one update reaches every login" (written for the tools on this machine, not in this repo) covers packages: skills, commands and hooks installed as plugins read from the tools folder, registered for every login through managed settings. That does not touch claude-sync's paths, except:
- **Output styles:** that plan ships them in a plugin, but claude-sync syncs `output-styles/` as hand-written files. Keep them in claude-sync and link the folder.
- **Shared settings in managed settings:** replaced here by the settings routes above.
- **claude-sync's own skill**, now linked into `~/.claude/skills/` by `install.sh`, becomes a plugin with the other packages.

## Checks before building: `test/multi-login-check.sh`
Runs in a scratch folder: a stand-in for `~/.claude` and a thin login linking into it. The real `~/.claude` is not touched, and your credentials are never copied: the scratch login is signed in once with `/login`, or uses `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` if set.

| Check | Needs sign-in |
|---|---|
| `settings.json` link survives settings writes (`claude plugin marketplace add`, `install`, `disable`), and keys already there survive | No |
| A `CLAUDE.md` holding only the import line loads the shared one | Yes |
| Rules are read through a linked `rules/` | Yes |
| A session gets `env` from the linked `settings.json` | Yes |
| Transcripts land in the shared `projects/`, and the link stays | Yes |
| A file written into the login's `memory/` lands in the shared one | Yes |
| Auto-memory saves into the shared folder and a new session reads it back (reported, not failed, if Claude saves nothing) | Yes |
| A `/config` change in a real session keeps the settings link (`--interactive`) | Yes, and you |

    test/multi-login-check.sh --dir ~/multi-login-check            # all checks; keeps the scratch login for reruns
    test/multi-login-check.sh --dir ~/multi-login-check --interactive
    test/multi-login-check.sh --no-model                           # settings writes only

Results so far: the settings-write checks passed on Linux with Claude Code 2.1.345 (each write kept the link and went to the shared file). The checks that need sign-in, and `/config`, have not been run yet.
