# Several logins on one machine (design note)

Status: built, as `claude-sync login` (below); tested in `test/test_sync.py` (`LoginTest`, and login cases in the sync and fscrypt tests). This note records the design, the decisions behind it, and `test/multi-login-check.sh`, which checked Claude Code's side before building.

## Requirements
- Several Claude logins on one machine, all equal: no login is a primary one that the others hang off.
- Everything claude-sync syncs is shared by every login on the machine.
- Set up a brand-new machine with no login yet, and migrate a machine that already has one login in `~/.claude`.
- Machines with one login and machines with several share one store.

## How logins work
- A login is a config folder. Claude Code uses `~/.claude` unless `CLAUDE_CONFIG_DIR` names another folder. Nothing is chosen when Claude Code is installed.
- Each folder holds its own `.credentials.json` and `.claude.json`. With `CLAUDE_CONFIG_DIR` set, `.claude.json` is inside the folder; without it, it is `~/.claude.json`.
- This is the documented way to run several accounts: a folder and an alias per account (authentication docs, "Log in with multiple accounts"). It separates claude.ai logins. A Console (API) sign-in is stored outside the folder, in `~/.config/anthropic`, so two Console accounts are not kept apart without an API key.

## Layout
```
~/.claude/       the shared files, for real; what claude-sync syncs, as today; nobody signs in here
~/.claude-a/     login A: its own files, plus a link to every other entry in ~/.claude
~/.claude-b/     login B: the same
...
```
- **`~/.claude` holds everything shared** and is not a login. claude-sync keeps syncing it, unchanged.
- **Each login is `~/.claude-<name>`**, started with `CLAUDE_CONFIG_DIR=~/.claude-<name>`, through its launcher `~/.local/bin/claude-<name>` (see "Decided").
- **A login holds only its own files**: `.credentials.json`, `.claude.json`, `remote/` (the desktop app's helper and its sign-in), and Claude Code's working files (history, sessions, shell snapshots, file history and the like). Everything else in it is a link to the entry of the same name in `~/.claude`.
- **New entries Claude Code makes in a login stay in that login,** because they are not links. Only entries already in `~/.claude` are shared.
- **Every machine has this layout,** with one login or several. Adding a login later moves nothing.
- **Installers that write to `~/.claude`** (hooks, skills, `bin/`, `settings.json` entries) write into the shared folder, and every login sees the result through its links.

## How a login gets each shared path
| Path | Route | Risk |
|---|---|---|
| `CLAUDE.md` | A link, so an edit made from any login reaches the one synced file. A login's own text, if any, is a separate file passed by its launcher (see "Decided"). | Medium |
| Folders: `rules/`, `agents/`, `commands/`, `output-styles/`, `reference/`, `auth-recipes/`, `skills/`, `hooks/`, `plugins/`, `bin/`, ... | A link to the whole folder. A write through a linked folder lands in the real folder; a linked file can be replaced by a plain one when it is saved. | Low |
| `projects/` (per-project memory) | A link to the whole folder. Transcripts are shared too, so `/resume` lists every login's sessions. claude-sync finds a project's memory through its transcripts, so it keeps working unchanged. | Medium |
| `settings.json` | A link, if Claude Code keeps it when it saves settings. Otherwise, see below. | High |
| `keybindings.json` | As `settings.json`. | Medium |

Which entries are a login's own is one list in claude-sync, kept next to the list of what it syncs (Claude Code's working files, already listed as not synced, plus `.credentials.json` and `.claude.json`). Every other entry in `~/.claude` is linked.

## Settings
Decided: `settings.json` is a link, and a login's own settings come from a file passed with `--settings`. See "Decided" below.

## What differs per login, and where it goes
Almost nothing belongs in a login's own `CLAUDE.md`. What usually differs between logins depends on the project or on the identity used for git, not on the Claude account, and anything that matters is better enforced than written as advice:

| What differs | Where it goes |
|---|---|
| Git identity and credentials (email, SSH key, GitHub account) | Mechanical: `~/.ssh/config` host aliases, `includeIf "gitdir:..."` in `.gitconfig`, `gh` signed in per host. It is tied to where the code lives, and applies outside Claude too. |
| An org's rules, tools and conventions | The project's own `CLAUDE.md` and project memory. Work code is work code whichever login opens it. |
| What a login may touch | Mechanical: permission deny rules, or no credentials for the other side. A line in `CLAUDE.md` is only advice. |
| Environment per login (`GH_CONFIG_DIR`, `GIT_SSH_COMMAND`, keys) | The login's launcher, `~/.local/bin/claude-<name>`, which exports them (`login add --env GH_CONFIG_DIR=~/.config/gh-work`). It is enforced, and covers what Claude runs, not only what it reads. |
| Labels per login | Shared settings: org-label keys its labels by account. |
| Preferences, working style, global rules | The shared `CLAUDE.md`. |

A login's own text is only for something true of the account itself, whatever the project: who pays for it, or a smaller usage allowance. Even then it matters only if the same project is opened from more than one login. When it comes up, it goes in `~/.claude/login-settings/<name>.md`, passed by the launcher; every login still links `CLAUDE.md`.

## The `claude-sync login` commands
Part of claude-sync, because which entries are shared and which are a login's own sit next to what it syncs.

**`login add <name> [--env KEY=VALUE ...] [--no-login]`**: a new login, on a new machine or an existing one.
1. Make `~/.claude` if it is missing (a new machine), with the shared folders empty (the synced folders, `projects/`, `plugins/`, `skills/`, `hooks/`, `plans/`, `bin/`, `dev-mods/`), and `~/.claude-<name>/`, private to you (mode 700), encrypted like `~/.claude` (see "Decided").
2. Link every shared entry of `~/.claude` into it (see "Which entries are shared" below), and the synced files even before they exist (Claude Code creates the shared file through the link; tested). A correct link already there is left alone, so re-running is safe; anything else at that path stops the command, which says what is there and changes nothing.
3. Write the login's launcher, `~/.local/bin/claude-<name>` (see "Decided"), with any `--env` (added to the login's earlier ones; `~` is expanded). Record the login in `~/.config/claude-sync/logins.json`. Write the `claude` guard function to `~/.config/claude-sync/logins.sh`, and add one line sourcing it to `~/.bashrc` and `~/.zshrc` (whichever exist).
4. Sign in: runs `claude-<name> auth login`. With `--no-login`, or with no terminal, it prints that command instead.
5. Check the links, as `login check` does. If `~/.claude` is still signed in as a login of its own, it says so and names `login migrate`.

The name is lower-case letters, digits, `-` and `_`, and not `sync`. A file at `~/.local/bin/claude-<name>` not written by claude-sync stops the command.

On a new machine: install claude-sync, `init` or `join` (which fills `~/.claude` from the store), then `login add` for each login. The order does not matter: a login made first sees the files through its links once they arrive.

**`login migrate <name> [--dry-run]`**: a machine whose `~/.claude` is a login today.
1. Refuse while Claude Code is running with `~/.claude` (Linux: found from each process's command line and environment; elsewhere, any `claude` process), while `~/.claude` or a folder in it is locked, when `~/.claude` holds no login (nothing to move), or when the login folder already holds one of the entries to move. Stop the claude-sync service.
2. Back up `~/.claude` and `~/.claude.json` to one archive, `~/.local/state/claude-sync/backups/migrate-<name>-<time>.tar.gz` (mode 600).
3. Make `~/.claude-<name>/` and move the login's own entries into it from `~/.claude`, and `~/.claude.json` from `$HOME`. The login keeps its credentials, history and sessions.
4. Link everything else, as `login add` does, and write the launcher and guard.
5. Start the service again if it was running. claude-sync's folder is still `~/.claude` and no synced file moved, so the next sync has nothing to do.
6. `--dry-run` lists each move and link, and each entry on no list that it would not link, and does none. Claude Code running with `~/.claude` does not stop it: it prints a warning naming the PIDs, since the real run would refuse.

**`login check [--dry-run]`**: for every login, link any shared entry added to `~/.claude` since; report each entry of `~/.claude` on no list (linked into no login); re-link a plain file Claude Code left where a link was, when its content is the shared file's; report anything else in the way, a missing or locked login folder, and a login folder less protected than `~/.claude`, and exit 1 if there is any. Rewrite launchers and the guard if they changed, and plugin paths recorded through a login (`~/.claude-<name>/plugins/...` in `installed_plugins.json` and `known_marketplaces.json`) to `~/.claude/plugins/`. Worth running after a Claude Code update, in case a new version replaces links when it saves; `status` runs it too. `--dry-run` reports only.

**`login list`**: each login, its folder, its launcher and its `--env`.

**`login remove <name> [--yes]`**: refuse while Claude Code is running as that login. Run `login check`, so plugin paths through this login are fixed first. Remove the launcher and the links; nothing in `~/.claude` is touched. The login's own files (credentials, `.claude.json`, history) are deleted with `--yes` or when confirmed at the prompt; otherwise the folder is kept with only them in it. The guard is rewritten without it, and with no logins left it no longer refuses anything.

## Which entries are shared
Every top-level entry of `~/.claude` is on one of three lists, or on none:

- **A login's own entries**, `OWN_ENTRIES` in `bin/claude-sync`: `.credentials.json`, `.claude.json`, `remote/`, `policy-limits.json*`, `remote-settings.json*` (per account: seen in a fresh login), `statsig/`, and Claude Code's working files as listed in the README. Moved by `migrate`, never linked. This list wins over the others.
- **Never linked**, `_SKIP_LINK` in `bin/claude-sync`: claude-sync's own `.cs-*` temporary files, `*.tmp`, `.DS_Store`, and backups (`*.bak*`: `settings.json.bak-*`, which installers write on every run, and `CLAUDE.md.bak`). Not reported either, so an install does not leave `login check` failing.
- **Shared**, linked into every login: the synced files and folders and the shared folders (`projects/`, `plugins/`, `skills/`, `hooks/`, `plans/`, `bin/`, `dev-mods/`), built in; and every name or `fnmatch` pattern in `~/.claude/login-settings/shared.txt`, one per line, `#` starting a comment. That file is in `login-settings/`, so it syncs: a name classified on one machine is classified on every machine. Package folders go there (see "Package state folders are shared" under "Decided"). `bin/` is built in because installers write to it, as to `skills/` and `hooks/`, so every login on a machine uses the same installs. `dev-mods/` is built in because Claude Code keys it by session id, like the session data in `projects/`: a session resumed from another login finds its mod build folders.

An entry on no list is linked into no login, and `login check` (so `status`) reports it and exits 1 until it is added to `shared.txt` or deleted. A new entry from a Claude Code update or a new package is therefore never shared across accounts without a decision; the cost is that a new package's folder is missing from every login until its name is added. An entry that is per account belongs in `OWN_ENTRIES`, which is a change to claude-sync. A link a login already has is left alone when its name leaves the list.

## Changes to claude-sync (made)
- The `login` commands above, and the list of a login's own entries.
- The list of shared entries, `login-settings/shared.txt`, and the report of entries on no list.
- `login-settings/` added to the synced folders (`INCLUDE_DIRS`).
- `status` runs `login check` when there are logins.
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

**Dependency: aws-workspace's Master Control Program.** Its unit starts `claude --continue` with no `CLAUDE_CONFIG_DIR`, and with `projects/` shared `--continue` could resume another login's conversation; its `claude` function in `~/.bashrc` would clash with the guard function `login add` writes. The change is item 218 in aws-workspace's `planning/BACKLOG.md`; it is needed before that machine moves to several logins.

### Settings: a linked `settings.json`, and a per-login file passed with `--settings`
- Every login's `settings.json` is a link to `~/.claude/settings.json`. `/config` (most options) and `/model` save there, so a change made in one login applies to all. Confirmed for settings writes by `claude plugin`; the `/config` check in `test/multi-login-check.sh --interactive` is still to run. If it replaces the link, claude-sync merges the shared settings into each login's own file instead, as it already does between machines.
- Settings that must differ per login go in that login's own file, passed by its launcher: `claude --settings <file>`. Command-line settings rank above user settings and below managed ones, for that session only. The docs say nothing about linking settings between config folders; they assume each folder has its own.
- No environment variable stands in for `--settings`. Only what is started with the flag gets the file: the launcher, and `rrc`/`rrcd` once they pass it (below). Anything else gets the shared settings alone.

**Keys a `--settings` file can set** (settings and settings-reference docs, read 11 Dec 2026; the rule is the Scope column of the settings index):
- Yes: keys whose scope is "Any file". Those that matter here: `permissions` (`allow`, `ask`, `deny`), `model`, `env`, `hooks`, `statusLine`, `enabledPlugins`, `extraKnownMarketplaces`, `outputStyle`, `apiKeyHelper`, `sandbox` (its top level, and some sub-keys marked "User or managed" that name `--settings`, such as `sandbox.credentials`). `env` is allowed by its scope, but the docs do not say so outright.
- No: "Global config" keys, which live in `~/.claude.json` and are per login already (`autoConnectIde`, `diffTool`, `copyOnSelect` and the like); managed-only keys (`availableModelsMatch`, `deniedModels`, `modelPricing`, `sandbox.bwrapPath` and others); `prependPlugins` and `appendPlugins`.
- Not stated: `worktree.location` (scope "User").

**How it combines with the shared file:**
- Lists combine. A login's `permissions.deny` adds to the shared rules; it cannot take away a shared `allow`. A deny rule wins over an allow rule, so adding denies is enough to fence a login off.
- Hooks combine too: a login can add hooks, not remove shared ones.
- Single values (`model`, `outputStyle`, `statusLine`): the login's file wins. Whether objects such as `env` merge key by key or are replaced whole is not documented; check before relying on it.
- `/model` in a login still saves to the shared file. Where the login's file sets `model`, that wins in that login.

**`rrc` and `rrcd`.** Both start `claude remote-control`: `rrc` with `--spawn session` (`rrc:126`), `rrcd serve` with `--spawn worktree` and the arguments stored in the repo's env file (`rrcd:443`). `claude remote-control` takes its own `--settings <file>` (`claude remote-control --help`, Claude Code 2.1.345):
- It applies to the sessions the server starts, and is read once, at start: after a change, no session starts until the server restarts (`rrcd restart`).
- Its help says to keep the file "where sessions can't write".
- With it, sessions started from a project lose two things Remote Control otherwise turns on for them: auto-compact, and auto mode ahead of the machine's own settings. A per-login file used for Remote Control has to set what it wants of those itself.

Item 2 of claude-skills' `repo-remote-control-server/BACKLOG.md` (servers under a chosen login) covers this: with a login recorded, `rrcd serve` and `rrc session` pass `--settings ~/.claude/login-settings/<login>.json`, when it exists, along with `CLAUDE_CONFIG_DIR`.

**Where the per-login files live: `~/.claude/login-settings/<name>.json`.** A login lives on every machine where its account signs in, so its settings follow it: they sit in the shared folder, and claude-sync syncs `login-settings/` with everything else. The login's launcher passes it.

- Login names have to match between machines: `work` on one machine is `work` on every other.
- The launcher adds `--settings` only when the file exists, checked each time it runs; `login check` reports a file with no login.
- Sessions can write to `~/.claude`, and Remote Control's help says to keep its settings file where they cannot. Accepted: the file is only as writable as the rest of the shared folder, whose `settings.json` every session can already change.
- Not chosen: keeping each file in its login's folder and teaching claude-sync to sync it per login. More code, and names still have to match.

### `CLAUDE.md` is a link; a login's own text is a file its launcher adds
- Every login's `CLAUDE.md` is a link to `~/.claude/CLAUDE.md`, so an edit made from any login reaches the one synced file.
- Text that belongs to one login goes in `~/.claude/login-settings/<name>.md`, next to its settings file, and syncs the same way. The launcher adds it with `--append-system-prompt-file` (`claude --help`, Claude Code 2.1.345), which adds it to the end of the system prompt for that session:
 The launcher adds each flag only when its file exists. Like `--settings`, only what is started with the flag gets the text. `claude remote-control` has no such flag (`--help`, Claude Code 2.1.345), so sessions started by `rrc`/`rrcd` do not get a login's text; anything they need goes in the shared `CLAUDE.md` or the project's.
- If Claude replaces the link when it edits the file, `login check` puts the link back and says so; the edit is then in the login's plain file, and is copied to the shared one before re-linking when the shared one has not changed since. Only if that keeps happening does a login's `CLAUDE.md` become the import line `@<home>/.claude/CLAUDE.md`, under which an edit stays in that login and does not sync.
- To confirm: the two `CLAUDE.md` edit checks in `test/multi-login-check.sh`.

### `projects/` is shared whole, on each machine
- Every login links all of `projects/`, not just each project's `memory/`. This is sharing between logins on one machine; it does not change what syncs between machines (memory syncs, transcripts and session data do not).
- `/resume` in any login lists every login's sessions on that machine, and a resumed session carries on under the login it is resumed in: a conversation can move to another account when one hits its usage limit.
- claude-sync keeps finding a project's memory through its transcripts, which are all in `~/.claude/projects`.
- Not chosen: linking each project's `memory/` folder. Claude Code makes project folders as sessions start, so the links would need adding as they appear, and claude-sync would fall back to matching memory by folder name.

### `plugins/` is shared; `login check` fixes paths recorded through a login
Tested with Claude Code 2.1.345 and two scratch logins linking `plugins/` and `settings.json` into a shared folder, no sign-in needed:
- A plugin installed from one login is listed, installed and enabled, in the other at once. Its records (`installed_plugins.json`, `known_marketplaces.json`) and cache land in the shared folder.
- The install path is recorded through the login it was installed from: `~/.claude-a/plugins/cache/...`, not `~/.claude/plugins/cache/...`. Installed with `CLAUDE_CONFIG_DIR=~/.claude`, it is recorded as the real path.
- A plugin from a directory marketplace is read from its source folder, not the cache: with the installing login's folder gone, the other login still had it enabled. That covers the mods, and the kit's other packages if they become plugins (change 1 of the package plan).
- A third-party plugin, from a GitHub, git or URL marketplace, runs from the cache through the recorded path, so it would break for every login if the login it was installed from were removed. Not tested here: it needs another repo fetched.

So `login check` rewrites `~/.claude-<name>/plugins/` to `~/.claude/plugins/` in `installed_plugins.json`, and `login remove` runs it before removing anything. That also covers plugins installed inside a session with `/plugin`.

### Starting Claude with no login chosen is refused in the terminal
Anything started without `CLAUDE_CONFIG_DIR` uses `~/.claude` itself as a login: a plain `claude`, apps not given the variable, scripts and services. It can sign in there, with credentials and working files in `~/.claude` and its own `~/.claude.json`. Nothing leaks: those are a login's own entries, never linked into the named logins and never synced. But it is an unnamed login, easy to land in by accident.

- `login add` also writes a `claude` shell function to `~/.config/claude-sync/logins.sh`. With no `CLAUDE_CONFIG_DIR` set, it refuses to start a session and lists the logins' launchers.
- `claude plugin ...` still runs with no login, and so do package installers: both should write to `~/.claude`, and a plugin installed that way records its real path.
- Apps are not covered: each is pointed at a login when it is used (IDE extensions through their environment settings; the desktop app if it honours `CLAUDE_CONFIG_DIR`). Until then an app uses `~/.claude` as above.

### Login folders get the same fscrypt protection as `~/.claude`
- Shared files stay in `~/.claude`, so whatever is encrypted there today stays encrypted, and claude-sync's checks for locked folders are unchanged. A login's link into a locked folder fails to read until it is unlocked, as the folder itself does today.
- A login's own entries move out to `~/.claude-<name>`, and they include the most sensitive files: `.credentials.json`, `history.jsonl` (prompts, pasted text included), `file-history/`, `paste-cache/`, `shell-snapshots/`. If `~/.claude` is encrypted as a whole, those are encrypted today. Moved out to a plain folder they would stay encrypted, but every new file Claude writes there would not.
- So when `~/.claude` itself is encrypted, `login add` and `login migrate` make `~/.claude-<name>` empty, encrypt it with the same fscrypt protector, then move the login's entries in. A move between two folders with different policies becomes a copy, decrypted and encrypted again under the new folder's key: never plaintext, only slower for a large `file-history/`. Both refuse while `~/.claude` or the login folder is locked.
- When only folders inside `~/.claude` are encrypted (`projects/`, `memory/`, `rules/`), the login's own entries are not encrypted today, and nothing extra is done.
- `login check` reports a login folder less protected than `~/.claude`.

### Claude Code saves through links by design
A debug log of `claude plugin marketplace add` in a login (`claude --debug-file`), on the owner's machine:

    Writing through symlink: …/login/settings.json -> …/shared/settings.json
    Writing to temp file: …/shared/settings.json.tmp.<pid>.<id>
    Renaming …/shared/settings.json.tmp.<pid>.<id> to …/shared/settings.json
    File …/shared/settings.json written atomically

It follows the link, writes the temporary file beside the real file, and renames it over the real file, so the link is never replaced. That is why every link check passed, and it is the evidence for linking `settings.json` and `CLAUDE.md`.

### `claude plugin` hangs on the owner's machine: not ours to fix
In a fresh config folder, `claude plugin marketplace add`, `install` and `disable` do their work within a second (the marketplace is added and the setting saved), then never exit. The debug log ends at "Found 0 plugins"; in a cloud container the next step is "Remote settings: …", a request to Anthropic, after which it exits in about a second. So on that machine the remote-settings request never returns, signed in or not, and nothing times it out. Interactive sessions are not affected.
- A Claude Code fault, worth reporting with `/bug` and the debug log. Until then, a plugin command there finishes its work and waits until stopped.
- Nothing here depends on it: `login check` edits `installed_plugins.json` itself, and installs with no login complete before the wait.
- The check script caps plugin commands at 20 s, runs them with no terminal input, and `SKIP_PLUGINS=1` skips them.

### Remote Control: one account per repo per machine at a time
`claude remote-control` records its session in the project folder's `bridge-pointer.json` and resumes the session recorded there (with `--continue`, and, by a comment in `rrc`, on a plain start too). With `projects/` shared, every login reads the same pointer.
- Only two accounts using Remote Control in one repo on one machine meet it: the second finds the first's pointer and tries to resume a session that belongs to the other account. That should be refused, not taken over: a failed start, not a leak. Not tested; it needs two accounts.
- `rrc` already deletes a pointer no live Remote Control process holds (`clearPointer`, `rrc:111`), so a stale pointer from another login is cleared; one held by another login's live session is kept, and the start fails.
- Accepted as a limit, like the "already served" limit one account already has. Item 2 of claude-skills' `repo-remote-control-server/BACKLOG.md` adds a clear refusal once servers and sessions know their login.

### Each login has a launcher script; each app is pointed at one
`login add` writes `~/.local/bin/claude-<name>`, not a shell alias: an alias works only in an interactive shell, a script everywhere. It exports `CLAUDE_CONFIG_DIR=~/.claude-<name>` and the login's `--env` variables, and runs `claude` with `--settings ~/.claude/login-settings/<name>.json` and `--append-system-prompt-file ~/.claude/login-settings/<name>.md` when each file exists, then the arguments it was given. When its first argument is a path to a `claude` binary, it runs that binary instead, which is how VS Code's wrapper setting calls it.

How each app gets a login (Claude Code docs, read 11 Dec 2026):
- **Terminal:** `claude-<name>`.
- **JetBrains:** the plugin runs its "Claude command" setting in the IDE's terminal; set it to `claude-<name>`.
- **VS Code:** `claudeCode.claudeProcessWrapper` names a program to start the extension's Claude through, given the bundled binary's path: set it to `claude-<name>`. The docs do not describe this use, so test it on first use. Without it, `claudeCode.environmentVariables` can set `CLAUDE_CONFIG_DIR` (an absolute path; `~` is not expanded), but not the flags. Whether either can differ per workspace is not documented.
- **Desktop app** (Linux: beta, Debian-based only): reads `CLAUDE_CONFIG_DIR` only from the environment it starts with, so one login for the whole app. Set it in the app's local environment editor, not the shell profile, which would give every terminal that login and defeat the guard. It cannot pass flags. Test on first use.
- **Services** (aws-workspace's Master Control Program, `rrcd`): call the launcher, or set the same variable and flags (item 218 there; item 2 in claude-skills' `repo-remote-control-server/BACKLOG.md`).
- **`remote/`**: the desktop app installs its helper and a copy of Claude Code in `~/.claude/remote/`, and Claude reads a sign-in token from it, so it is on the list of each login's own entries, not linked.

## Open questions
None: every question is decided above. Left to test on first use: VS Code's wrapper setting and the desktop app with `CLAUDE_CONFIG_DIR`; and, only if two accounts ever use Remote Control in one repo, the refused resume.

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
| `env` from a per-login `--settings` file: reaches the session, merges with the shared `env` or replaces it, and wins for a variable set in both | Yes |
| Transcripts land in the shared `projects/`, and the link stays | Yes |
| A file written into the login's `memory/` lands in the shared one | Yes |
| Auto-memory saves into the shared folder and a new session reads it back (reported, not failed, if Claude saves nothing) | Yes |
| A `/config` change in a real session keeps the settings link (`--interactive`) | Yes, and you |

    test/multi-login-check.sh --dir ~/multi-login-check            # all checks; keeps the scratch login for reruns
    test/multi-login-check.sh --dir ~/multi-login-check --interactive
    test/multi-login-check.sh --no-model                           # settings writes only

Results, on the owner's Linux machine, 11 Dec 2026 (`SKIP_PLUGINS=1 ... --interactive`): 14 passed, none failed.
- `settings.json` stays a link through sign-in and through `/model` saving a default model, and the change lands in the shared file. Settings route 1 (a link) holds; the merge route is not needed.
- `CLAUDE.md` stays a link when Claude edits it, given the path or just asked, and the edit lands in the shared file.
- `env` from a per-login `--settings` file merges with the shared `env` key by key, and the login's value wins for a variable set in both. A login's file needs only what differs.

After building, in a cloud container with Claude Code and a scratch `HOME`: `login add a`, then `claude-a plugin marketplace add` and `install` from a directory marketplace. The links held, the plugin was recorded through `~/.claude-a/plugins/`, `login check` rewrote that to `~/.claude/plugins/`, and `claude-a plugin list` still listed it. A bare `claude` was refused by the guard.
- Linked `rules/` are read; transcripts land in the shared `projects/`, which stays a link; a file written in the login's `memory/` lands in the shared one.
- Auto-memory: Claude chose not to save, so nothing to conclude; the direct memory write covers the link.
- Not run there: the settings writes by `claude plugin`, which hang (open questions). They passed in a cloud container with Claude Code 2.1.345.
