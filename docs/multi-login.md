# Several logins on one machine (design note)

Status: not implemented. This note records the plan and its open questions, so it can be checked with `test/multi-login-check.sh` and then built.

## Requirements
- Several Claude logins on one machine, all equal: no login is a primary one that the others hang off.
- Everything claude-sync syncs is shared by every login on the machine.
- Set up a brand-new machine with no login yet, and migrate a machine that already has one login in `~/.claude`.
- Machines with one login and machines with several share one store.

## How logins work
- A login is a config folder. Claude Code uses `~/.claude` unless `CLAUDE_CONFIG_DIR` names another folder. Nothing is chosen when Claude Code is installed.
- Each folder holds its own `.credentials.json` and `.claude.json`. With `CLAUDE_CONFIG_DIR` set, `.claude.json` is inside the folder; without it, it is `~/.claude.json`.

## Layout
```
~/.claude/       the shared files, for real; what claude-sync syncs, as today; nobody signs in here
~/.claude-a/     login A: its own files, plus a link to every other entry in ~/.claude
~/.claude-b/     login B: the same
...
```
- **`~/.claude` holds everything shared** and is not a login. claude-sync keeps syncing it, unchanged.
- **Each login is `~/.claude-<name>`**, started with `CLAUDE_CONFIG_DIR=~/.claude-<name>`, through its alias `claude-<name>`.
- **A login holds only its own files**: `.credentials.json`, `.claude.json`, and Claude Code's working files (history, sessions, shell snapshots, file history and the like). Everything else in it is a link to the entry of the same name in `~/.claude`.
- **New entries Claude Code makes in a login stay in that login,** because they are not links. Only entries already in `~/.claude` are shared.
- **Every machine has this layout,** with one login or several. Adding a login later moves nothing.
- **Installers that write to `~/.claude`** (hooks, skills, `bin/`, `settings.json` entries) write into the shared folder, and every login sees the result through its links.

## How a login gets each shared path
| Path | Route | Risk |
|---|---|---|
| `CLAUDE.md` | A link, so an edit made from any login reaches the one synced file. If a save replaces the link, or a login ever needs text of its own, that login's file becomes the import line `@<home>/.claude/CLAUDE.md` plus its own lines; an edit made there then stays in that login and does not sync. | Medium |
| Folders: `rules/`, `agents/`, `commands/`, `output-styles/`, `reference/`, `auth-recipes/`, `skills/`, `hooks/`, `plugins/`, `bin/`, ... | A link to the whole folder. A write through a linked folder lands in the real folder; a linked file can be replaced by a plain one when it is saved. | Low |
| `projects/` (per-project memory) | A link to the whole folder. Transcripts are shared too, so `/resume` lists every login's sessions. claude-sync finds a project's memory through its transcripts, so it keeps working unchanged. | Medium |
| `settings.json` | A link, if Claude Code keeps it when it saves settings. Otherwise, see below. | High |
| `keybindings.json` | As `settings.json`. | Medium |

Which entries are a login's own is one list in claude-sync, kept next to the list of what it syncs (Claude Code's working files, already listed as not synced, plus `.credentials.json` and `.claude.json`). Every other entry in `~/.claude` is linked.

## Settings
Shared settings could go three ways:
1. **Link `settings.json`.** Simplest, and needs nothing from claude-sync. It works only if Claude Code saves through the link rather than replacing it.
2. **claude-sync copies settings into each login.** `~/.claude/settings.json` stays the synced one; claude-sync merges the synced keys into each login's `settings.json` and picks up changes made there, with the key-by-key merge it already uses between machines. The most robust option, and real work in claude-sync.
3. **Managed settings** (`/etc/claude-code/managed-settings.d/`). Not chosen: they override every login's own settings, so a `/config` change in a login neither sticks against them nor reaches the other logins; claude-sync would have to sync that file instead of `settings.json`; and it needs root once.

Plan: route 1 if the checks below pass, else route 2. Managed settings are kept only for registering packages (change 2 of the package plan below). claude-sync already leaves those entries on each machine, because their source is a folder on that machine.

## What differs per login, and where it goes
Almost nothing belongs in a login's own `CLAUDE.md`. What usually differs between logins depends on the project or on the identity used for git, not on the Claude account, and anything that matters is better enforced than written as advice:

| What differs | Where it goes |
|---|---|
| Git identity and credentials (email, SSH key, GitHub account) | Mechanical: `~/.ssh/config` host aliases, `includeIf "gitdir:..."` in `.gitconfig`, `gh` signed in per host. It is tied to where the code lives, and applies outside Claude too. |
| An org's rules, tools and conventions | The project's own `CLAUDE.md` and project memory. Work code is work code whichever login opens it. |
| What a login may touch | Mechanical: permission deny rules, or no credentials for the other side. A line in `CLAUDE.md` is only advice. |
| Environment per login (`GH_CONFIG_DIR`, `GIT_SSH_COMMAND`, keys) | The login's launch alias, e.g. `alias claude-work='CLAUDE_CONFIG_DIR=~/.claude-work GH_CONFIG_DIR=~/.config/gh-work claude'`. It is enforced, and covers what Claude runs, not only what it reads. |
| Labels per login | Shared settings: org-label keys its labels by account. |
| Preferences, working style, global rules | The shared `CLAUDE.md`. |

A login's own text is only for something true of the account itself, whatever the project: who pays for it, or a smaller usage allowance. Even then it matters only if the same project is opened from more than one login. Until that comes up, every login links `CLAUDE.md`.

## The `claude-sync login` commands
Part of claude-sync, because which entries are shared and which are a login's own sit next to what it syncs.

**`login add <name> [--env KEY=VALUE ...]`**: a new login, on a new machine or an existing one.
1. Make `~/.claude` if it is missing (a new machine), and `~/.claude-<name>/`, private to you (mode 700).
2. Link every shared entry of `~/.claude` into it. A correct link already there is left alone, so re-running is safe; anything else at that path stops the command, which says what is there and changes nothing.
3. Write the login's alias, `claude-<name>`, with any `--env`, to `~/.config/claude-sync/logins.sh`. The shell profile sources that file; the line is added once.
4. Open Claude in the login for `/login` (`--no-login` prints the command instead).
5. Check the links, as `login check` does.

On a new machine: install claude-sync, `init` or `join` (which fills `~/.claude` from the store), then `login add` for each login. The order does not matter: a login made first sees the files through its links once they arrive.

**`login migrate <name>`**: a machine whose `~/.claude` is a login today.
1. Refuse while Claude Code is running; stop the claude-sync service.
2. Back up `~/.claude` and `~/.claude.json` to one archive.
3. Make `~/.claude-<name>/` and move the login's own entries into it from `~/.claude`, and `~/.claude.json` from `$HOME`. The login keeps its credentials, history and sessions.
4. Link everything else, as `login add` does.
5. Start the service again. claude-sync's folder is still `~/.claude` and no synced file moved, so the next sync has nothing to do.
6. `--dry-run` lists each move and link, and does none.

**`login check`**: check every login's links, and link any entry added to `~/.claude` since. Worth running after a Claude Code update, in case a new version replaces links when it saves; `status` runs it too.

**`login remove <name>`**: remove the login's alias and folder. Its own files (credentials, `.claude.json`, history) are deleted only when confirmed; the links go, and nothing in `~/.claude` is touched.

## Changes to claude-sync
- The `login` commands above, and the list of a login's own entries.
- Nothing else: claude-sync still syncs `~/.claude`, its store holds logical paths, and one-login, multi-login and not-yet-migrated machines share it.

## Decided
### Package state folders are shared
Every package's state in `~/.claude` is shared by all logins; none goes on the list of a login's own entries. Checked against the eight package repos (package-kit, claude-impersonator, claude-hooks, claude-skills, claude-mods, claude-branch-guard, claude-notify, maestro-drive) on 11 Dec 2026:

| Folder | Package | Holds | Verdict |
|---|---|---|---|
| `handoff-gate/` | handoff-gate (claude-hooks) | A decision and marker per session id, and a log | Shared |
| `inventory-guard/` | inventory-guard (claude-hooks) | A "told" file per session id, cleared after 7 days | Shared |
| `voice-decision-pipeline/` | voice-decision-pipeline (claude-impersonator) | The owner's corpus and builds: data about the person, not the account | Shared |
| `skills/git-scrub/state/` | git-scrub (claude-skills) | Config per repo | Shared |
| `claude-guard-hooks/` | claude-guard-hooks (claude-hooks) | Nothing: its last upgrade removes `pending/` | Leftover: delete before migrating |
| `statusline-state/`, `session-colors/` | None of the eight; most likely the deprecated session-colour | | Leftover: delete before migrating, with `bin/claude-session` |

- The hooks hard-code `$HOME/.claude/<name>`, not `CLAUDE_CONFIG_DIR`; in this layout that is the shared folder, so they work from every login as they are.
- The kit's update-check state is in `~/.local/state/<package>`, outside `~/.claude`: per machine, as it should be.
- org-label already reads the running login's `.claude.json` through `CLAUDE_CONFIG_DIR`.
- Mods and the older installers install into `~/.claude`, so every login gets them.

**Dependency: repo-remote-control-session and -server (`rrc`, `rrcd`).** Remote Control belongs to the account that starts it, and both assume one login: trust is written to `~/.claude.json`, servers' units start Claude without `CLAUDE_CONFIG_DIR` (so they would run as `~/.claude` itself), and state is keyed by repo alone. The change is item 2 in claude-skills' `packages/repo-remote-control-server/BACKLOG.md`; until it is made, use Remote Control from one login per machine, and not through `rrcd` servers.

## Open questions
- **Settings route 1 or 2:** decided by the `/config` check.
- **`CLAUDE.md` as a link or an import line:** decided by the edit checks.
- **Shared transcripts:** is `/resume` listing every login's sessions acceptable, or should only `memory/` folders be shared?
- **`plugins/`:** shared, so a plugin installed in one login is installed in all; its records hold paths under `~/.claude`. Check Claude Code is happy reading them through a link from another folder.
- **Starting Claude without a login chosen** (the desktop app, an IDE extension, a plain `claude`): it uses `~/.claude` itself as a login and would sign in there, putting credentials and working files in the shared folder. claude-sync does not sync them, but they are out of place. Either give each launcher a login, or make that fail visibly.
- **fscrypt:** if `~/.claude` or folders in it are fscrypt-encrypted, a login's own entries moved out by `migrate` must not become plaintext copies. A move between folders with different policies falls back to a copy, so login folders need the same protection, and `migrate` refuses while any of them is locked.

## Relation to the package plan
"Make every package a plugin, and one update reaches every login" (written for the tools on this machine, not in this repo) covers packages: skills, commands and hooks installed as plugins read from the tools folder, registered for every login through managed settings. That does not touch claude-sync's paths, except:
- **Output styles:** that plan ships them in a plugin, but claude-sync syncs `output-styles/` as hand-written files. Keep them in claude-sync and link the folder.
- **Shared settings in managed settings:** replaced here by the settings routes above.
- **Skills, hooks and `bin/`:** linked from `~/.claude` into every login, so a package installed once into `~/.claude` works in every login. That covers much of what changes 1 and 2 of that plan are for.

## Checks before building: `test/multi-login-check.sh`
Runs in a scratch folder laid out as above: a stand-in for `~/.claude` and one login linking into it, `CLAUDE.md` included. The real `~/.claude` is not touched, and your credentials are never copied: the scratch login is signed in once with `/login`, or uses `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` if set.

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
