# Backlog

Ordered by priority. Each item says what is wrong today, what done looks like, and where the design is.

## 1. `claude-sync revoke <name>`

**Today** there is no revoke command. The README describes a manual process: remove `recipients/<name>.pub`, re-key, and rotate secrets. That process leaves holes that the code does not close:

- **A revoked key stays trusted.** `cfg["trusted"]` only ever grows. When a key's `.pub` is removed from `recipients/`, every machine still has it in `trusted`. So a revoked machine that can still push only has to put its `.pub` back, and every machine encrypts to it again without a prompt (`check_trust` passes, and `enc` encrypts to whatever is in `recipients/`).
- **The name salt is not rotated.** The revoked machine keeps `salt.age`'s HMAC key, so it can still map blob names to paths.
- **Nothing records the revocation in the store.** Machines that were offline when the revocation happened never learn of it.

**Done when:**
- `revoke <name>` refuses to revoke this machine, shows the key, and asks for confirmation (`--yes` to skip).
- It moves `recipients/<name>.pub` to `revoked/<name>.pub`, writes a new salt, and re-encrypts every blob under the new names for the remaining recipients. All of this is one commit.
- Every machine removes any key listed in `revoked/` from its `trusted` on its next sync. It refuses to encrypt to that key even if the key reappears in `recipients/` or `pending/`, and it notifies the user once. A key is never un-revoked automatically: re-admitting a machine means a fresh `join` with a new key.
- `status` lists revoked machines.
- The command ends by printing the checklist it cannot do itself: cut the machine's access to the remote (item 2), rotate anything it could read (`auth-recipes/`, secrets mentioned in memory or `reference/`), and a reminder that the plaintext already in its `~/.claude` and the history it already fetched are out of reach.
- `--rewrite-history` (optional) squashes the `data` branch to one commit and force-pushes it, so the remote stops serving old ciphertext. This also needs sync to handle a `base` commit that no longer exists: treat it as a first sync and merge against an empty base.
- Tests in `test/test_sync.py` (three simulated machines) cover these cases:
  - the revoked machine cannot decrypt commits made after the revoke;
  - its `.pub` pushed back to `recipients/` is refused by the others;
  - a machine that was offline during the revoke drops the key on its next sync;
  - the salt changes.

This item is worth doing without AWS: it fixes real bugs. It is still not full revocation, for the reasons in [revocation.md](revocation.md).

## 2. Access controls so a revoked machine is fully revoked

**Today** a revoked machine keeps:
- its `key.txt`, which decrypts every commit up to the revoke;
- the plaintext in its `~/.claude`;
- whatever git credential it pushes with. That is usually the owner's own GitHub account, so it cannot be cut off without cutting off every machine.

Also, push access alone lets anyone forge blobs, including `settings.json` permissions and plugin marketplaces (see item 3).

**Goal:** do what claude-impersonator does for its machines (PLAN.md §5, "Revocation is complete"). A machine is revoked from elsewhere, without access to it. After that, nothing on its disk decrypts and nothing it can reach accepts its writes. Revoking one machine leaves the others working without re-keying.

**Done when** (design and open decisions in [revocation.md](revocation.md)):
- claude-sync uses claude-impersonator's machine identity: its enrolment, its IAM Roles Anywhere certificate and per-machine role, and its one-hour credentials. One enrolment and one revocation then cover both tools.
- The age identity that decrypts the store is stored only KMS-wrapped. It is unwrapped for each sync cycle into memory and passed to `age` through a pipe, never a file. `key.txt` is gone.
- Each machine reaches the remote with a credential of its own, which revocation removes.
- Synced plaintext on disk is inside a KMS-unlocked fscrypt directory. claude-impersonator's session-text directory already covers `projects/` (memory). The rest is an open decision.
- The no-AWS mode (age recipients, item 1) stays for anyone without an AWS account.

## 3. Authenticated writes

**Today** age gives confidentiality only. The recipients' public keys are in the store, so anyone who can push can write a blob that every machine decrypts and applies. That includes:
- `CLAUDE.md` and `rules/` (instructions to Claude);
- `settings.json`'s `permissions`;
- `extraKnownMarketplaces` plus `enabledPlugins` with a GitHub source, which makes every machine download and run a plugin and its hooks.

Pushes can also delete files below the mass-deletion backstop's threshold, and a new `pending/` or `recipients/` entry stops every machine's sync until someone acts.

**Done when:** every blob carries a signature by its writing machine, and sync applies only blobs signed by a machine in the current signer set. Changes to that set need the same local `trust` as recipients do today, and revoked signers are never accepted again. Design in [revocation.md](revocation.md), "Integrity".

## 4. `trust` shows who approved a key

**Today** `trust --yes`, as the README tells new machines to run it, accepts every new recipient without showing which machine approved it. One compromised approved machine can therefore approve an attacker's key, and everyone else trusts it.

**Done when:** `trust` shows each key's fingerprint and the approving machine (signed, once item 3 is done), and asks once per key. The README no longer tells users to pass `--yes`.
