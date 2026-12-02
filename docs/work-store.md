# Work projects: a separate store (requirements)

Status: not implemented. No release is cut until it is: until then, any sync would push work-project memory to the personal store.

## Requirement
Memory (`projects/*/memory/`) for a project whose git remote belongs to an employer syncs only between that employer's machines, through a remote the employer controls. It is never pushed to the personal store, and a machine not approved for the work store never receives it.

## What it needs
1. **More than one store per machine.** Today a machine has one store (one remote, one recipient set, one `data` branch). A work machine needs the personal store plus a work store. Each store has its own remote, its own approved machines and its own trust list, so approving a machine for one store does not let it read the other.
2. **Routing by remote.** Each work store lists the remote prefixes it owns, for example `bitbucket.org/oneiota/`. A project's memory goes to the work store whose prefix matches the project's normalised remote (`git-…` id), and to no other store. Everything else (CLAUDE.md, rules, agents, commands, settings, other projects' memory) goes to the personal store.
3. **Projects with no remote match.** Memory keyed by folder name (`dir-…`, `enc-…`) cannot be matched to an employer by remote. Paths under a configured work root (for example a clone location such as `/mnt/sda/Development/oi/`) route to the work store too.
4. **Machines without the work store.** A personal machine has only the personal store. Memory for work projects is not synced to it and not written on it.
5. **Moving existing memory.** Work-project memory already pushed to the personal store by an earlier version is removed from it when the work store is set up, and the store's history is rewritten, since old commits stay decryptable by every machine approved for it (see [revocation.md](revocation.md)).
6. **Dry run.** `sync --dry-run` names the store each file would go to.

## Open decisions
- Which remote the employer controls for the work store.
- Whether the work store carries anything besides work-project memory.
