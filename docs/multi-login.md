# Several logins on one machine (design note)

Status: not implemented. This note records the plan and its open questions, so it can be checked with `test/multi-login-check.sh` and then built.

## Requirements
- Several Claude logins on one machine, all equal: no login is the "real" one that the others hang off.
- Everything claude-sync syncs is shared by every login on the machine.
- Set up a brand-new machine with no login yet, and migrate a machine that already has one login in `~/.claude`.
- Machines with one login and machines with several share one store.

## How logins work
- A login is a config folder. Claude Code uses `~/.claude` unless `CLAUDE_CONFIG_DIR` names another folder. Nothing is chosen when Claude Code is installed.
- Each folder holds its own `.credentials.json` and `.claude.json`. With `CLAUDE_CONFIG_DIR` set, `.claude.json` is inside the folder; without it, it is `~/.claude.json`.
- Anything started without the variable uses `~/.claude`: apps not started from your shell, and installers that hard-code `~/.claude`.

## Layout
```
~/.claude-shared/            the synced files, for real; claude-sync's claude_dir; not a login
  CLAUDE.md  settings.json  keybindings.json
  rules/  agents/  commands/  output-styles/  reference/  auth-recipes/  projects/
~/.claude-logins/<name>/     one per login: its own credentials, .claude.json, history, sessions
  CLAUDE.md -> ~/.claude-shared/CLAUDE.md, rules/ -> ~/.claude-shared/rules, ... (every synced path)
~/.claude -> ~/.claude-logins/<default>
```
- **Every login is a named folder** under `~/.claude-logins/`, linking each synced path into `~/.claude-shared/`.
- **The shared folder is not a login.** Nothing signs in there, so it holds only what syncs. claude-sync syncs it in place of `~/.claude`: `claude_dir` in its config already names the folder.
- **One login is the default, chosen by name, and can be changed.** `CLAUDE_CONFIG_DIR` is set to it for your shell and for apps started outside it (systemd's `~/.config/environment.d/` on Linux, `launchctl setenv` on macOS). Each other login is started by its alias, which sets the variable to its own folder.
- **`~/.claude` is a link to the default login.** Anything that ignores the variable, or hard-codes `~/.claude` (most package installers), lands in the default login, never in the shared folder. Its writes to `settings.json` go through the login's link to the shared file.
- **Every machine has this layout,** with one login or several. Adding a login later is one command, with nothing to move.

Left: something started with neither the variable nor its own config reads `~/.claude.json`, not the default login's. It is still signed in (credentials come through the `~/.claude` link), but keeps separate per-project state in `~/.claude.json`.

## How a login gets each synced path
| Synced path | Route | Risk |
|---|---|---|
| `CLAUDE.md` | A link to the shared file, so an edit made from any login reaches the one synced file. If a save replaces the link, or a login ever needs text of its own, that login's file becomes the import line `@<home>/.claude-shared/CLAUDE.md` plus its own lines; an edit made there then stays in that login and does not sync. | Medium |
| `rules/`, `agents/`, `commands/`, `output-styles/`, `reference/`, `auth-recipes/` | A link to the whole folder, not to each file. A write through a linked folder lands in the real folder; a linked file can be replaced by a plain one when it is saved. | Low |
| `projects/` (per-project memory) | A link to the whole folder. Transcripts are shared too, so `/resume` lists every login's sessions. claude-sync finds a project's memory through its transcripts, so it keeps working unchanged. Linking each `memory/` folder instead is fiddly: Claude Code makes project folders as sessions start. | Medium |
| `settings.json` | A link, if Claude Code keeps it when it saves settings. Otherwise, see below. | High |
| `keybindings.json` | As `settings.json`. | Medium |

The list of paths comes from claude-sync's own `INCLUDE_FILES` and `INCLUDE_DIRS`, so what is linked and what is synced cannot drift apart.

## Settings
Shared settings could go three ways:
1. **Link `settings.json`.** Simplest, and needs nothing from claude-sync. It works only if Claude Code saves through the link rather than replacing it.
2. **claude-sync copies settings into each login.** It merges the synced keys into each login's `settings.json` and picks up changes made there, with the key-by-key merge it already uses between machines. The most robust option, and real work in claude-sync.
3. **Managed settings** (`/etc/claude-code/managed-settings.d/`). Not chosen: they override every login's own settings, so a `/config` change in a login neither sticks against them nor reaches the other logins; claude-sync would have to sync that file instead of `settings.json`; and it needs root once.

Plan: route 1 if the checks below pass, else route 2. Managed settings are kept only for registering packages (change 2 of the package plan below). claude-sync already leaves those entries on each machine, because their source is a folder on that machine.

## What differs per login, and where it goes
Almost nothing belongs in a login's own `CLAUDE.md`. What usually differs between logins depends on the project or on the identity used for git, not on the Claude account, and anything that matters is better enforced than written as advice:

| What differs | Where it goes |
|---|---|
| Git identity and credentials (email, SSH key, GitHub account) | Mechanical: `~/.ssh/config` host aliases, `includeIf "gitdir:..."` in `.gitconfig`, `gh` signed in per host. It is tied to where the code lives, and applies outside Claude too. |
| An org's rules, tools and conventions | The project's own `CLAUDE.md` and project memory. Work code is work code whichever login opens it. |
| What a login may touch | Mechanical: permission deny rules, or no credentials for the other side. A line in `CLAUDE.md` is only advice. |
| Environment per login (`GH_CONFIG_DIR`, `GIT_SSH_COMMAND`, keys) | The login's launch alias, e.g. `alias claude-work='CLAUDE_CONFIG_DIR=~/.claude-logins/work GH_CONFIG_DIR=~/.config/gh-work claude'`. It is enforced, and covers what Claude runs, not only what it reads. |
| Labels per login | Shared settings: org-label keys its labels by account. |
| Preferences, working style, global rules | The shared `CLAUDE.md`. |

A login's own text is only for something true of the account itself, whatever the project: who pays for it, or a smaller usage allowance. Even then it matters only if the same project is opened from more than one login. Until that comes up, every login links `CLAUDE.md`.

## The `claude-sync login` commands
Part of claude-sync, because the paths to link are the paths it syncs.

**`login setup <name>`**: a machine with no login yet.
1. Refuse if `~/.claude` or `~/.claude.json` exists: that is `migrate`'s job.
2. Make `~/.claude-shared/` with the synced folders, empty, and `{}` for the JSON files, so no link points at nothing.
3. Make the login as `login add` does, and make it the default as `login default` does.
4. Then `claude-sync init` or `join` syncs `~/.claude-shared/`, and every login sees what arrives.

**`login migrate <name>`**: a machine with one login in `~/.claude`.
1. Refuse while Claude Code is running; stop the claude-sync service.
2. Back up `~/.claude` and `~/.claude.json` to one archive.
3. Move `~/.claude` to `~/.claude-logins/<name>`, and `~/.claude.json` into it. The login keeps its credentials, history and sessions.
4. Move each synced path out of the login into `~/.claude-shared/`, and link it back.
5. Point claude-sync's `claude_dir` at `~/.claude-shared/`. Its state is keyed by logical path and the files are unchanged, so the next sync has nothing to do.
6. Make the login the default, and start the service again.
7. `--dry-run` lists each move and link, and does none.

**`login add <name> [--env KEY=VALUE ...]`**: one more login.
1. Make `~/.claude-logins/<name>/`, private to you (mode 700).
2. Link each synced path into `~/.claude-shared/`. A correct link already there is left alone, so re-running is safe; anything else at that path stops the command, which says what is there and changes nothing.
3. Write the login's alias, `claude-<name>`, with any `--env`, to `~/.config/claude-sync/logins.sh`. The shell profile sources that file; the line is added once.
4. Open Claude in the login for `/login` (`--no-login` prints the command instead).
5. Check the links, as `login check` does.

**`login default <name>`**: point `~/.claude` and the `CLAUDE_CONFIG_DIR` set for the shell and for apps at that login.

**`login check`**: check every login's links. Worth running after a Claude Code update, in case a new version replaces links when it saves; `status` runs it too.

**`login remove <name>`**: remove the login's links and alias. Its own files (credentials, `.claude.json`, history) are deleted only when confirmed. Refused for the default login.

## Changes to claude-sync
- The `login` commands above.
- `init`, `join`, and `sync --dry-run` on an unconfigured machine use `~/.claude-shared/` when it exists, else `~/.claude`, with `--claude-dir` to say. Today all three assume `~/.claude`.
- `cmd_install` links the skill into `$HOME/.claude/skills`; with `~/.claude` a link to the default login, only that login gets it. See the open questions.
- Machines keep their own layout: the store holds logical paths, so one-login, multi-login and not-yet-migrated machines share it.

## Open questions
- **Skills, hooks and `bin/` between logins.** claude-sync does not sync `skills/` and `hooks/` between machines, because each machine runs its own installers. Between logins on one machine, linking them into one place would make every package work in every login: with `settings.json` linked, hook entries are shared already and point at scripts installers put in `~/.claude/hooks/`. That could cover most of what changes 1 and 2 of the package plan are for. Where would they live (the shared folder, a second shared folder that does not sync, or the default login)?
- **Package state folders** (`statusline-state/`, `session-colors/`, ...): shared between logins or per login? Probably per package; start per login.
- **Settings route 1 or 2:** decided by the `/config` check.
- **`CLAUDE.md` as a link or an import line:** decided by the edit checks.
- **Shared transcripts:** is `/resume` listing every login's sessions acceptable, or should only `memory/` folders be shared?
- **fscrypt:** if `~/.claude` or folders in it are fscrypt-encrypted, `migrate` must not turn them into plaintext copies. A move between folders with different policies falls back to a copy, so the shared folder and logins need the same protection, and `migrate` refuses while any of them is locked.
- **Apps and the default login:** check that the desktop app and IDE extensions pick up `CLAUDE_CONFIG_DIR` from `environment.d` or `launchctl setenv`; otherwise they use `~/.claude`, which is the default login anyway, with `~/.claude.json` as above.
- **Names:** `~/.claude-shared/` and `~/.claude-logins/<name>/`, or somewhere under `~/.config` or `~/.local/share`.

## Relation to the package plan
"Make every package a plugin, and one update reaches every login" (written for the tools on this machine, not in this repo) covers packages: skills, commands and hooks installed as plugins read from the tools folder, registered for every login through managed settings. That does not touch claude-sync's paths, except:
- **Output styles:** that plan ships them in a plugin, but claude-sync syncs `output-styles/` as hand-written files. Keep them in claude-sync and link the folder.
- **Shared settings in managed settings:** replaced here by the settings routes above.
- **claude-sync's own skill** becomes a plugin with the other packages.
- **Skills and hooks:** see the first open question; linking may make much of it unnecessary.

## Checks before building: `test/multi-login-check.sh`
Runs in a scratch folder laid out as above: a shared folder and one login linking into it, `CLAUDE.md` included. The real `~/.claude` is not touched, and your credentials are never copied: the scratch login is signed in once with `/login`, or uses `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` if set.

| Check | Needs sign-in |
|---|---|
| `settings.json` link survives settings writes (`claude plugin marketplace add`, `install`, `disable`), and keys already there survive | No |
| The linked `CLAUDE.md` is loaded | Yes |
| Claude editing `CLAUDE.md` from the login, by path and when just asked to, keeps the link and writes to the shared file (reported, not failed, if Claude declines the edit) | Yes |
| Rules are read through a linked `rules/` | Yes |
| A session gets `env` from the linked `settings.json` | Yes |
| Transcripts land in the shared `projects/`, and the link stays | Yes |
| A file written into the login's `memory/` lands in the shared one | Yes |
| Auto-memory saves into the shared folder and a new session reads it back (reported, not failed, if Claude saves nothing) | Yes |
| A `/config` change in a real session keeps the settings link (`--interactive`) | Yes, and you |

    test/multi-login-check.sh --dir ~/multi-login-check            # all checks; keeps the scratch login for reruns
    test/multi-login-check.sh --dir ~/multi-login-check --interactive
    test/multi-login-check.sh --no-model                           # settings writes only

Results so far: the settings-write checks passed on Linux with Claude Code 2.1.345 (each write kept the link and went to the shared file). The checks that need sign-in, including the `CLAUDE.md` edits, and `/config`, have not been run yet.
