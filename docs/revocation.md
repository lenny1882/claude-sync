# Access control and revocation (design note)

Status: not implemented. Tracked as backlog items 1 to 4 in [backlog.md](backlog.md). This note records what a revoked machine keeps today, the target design, and the decisions still open.

## Goal
A machine is **fully revoked** when, after a revocation done elsewhere and without access to that machine:
- nothing on its disk decrypts: no store key, no synced file, no history;
- nothing it can reach accepts its writes or serves it new data;
- the other machines keep working, with no re-keying needed for a lost or retired machine.

This is the standard claude-impersonator sets for its machines (its PLAN.md §5, "Revocation is complete"), and the design below reuses its machinery.

**What no design can withdraw:** what the machine read while it was approved, and anything still readable while it runs unlocked before the revocation takes effect. A machine suspected of being compromised, as opposed to lost, also needs a rotation of everything it could read (see "Rotation").

## What a revoked machine keeps today
| What it keeps | Why | Fixed by |
|---|---|---|
| Every commit up to the revoke | `~/.config/claude-sync/key.txt` decrypts them, and it has already fetched them | KMS-wrapped store key (backlog 2) |
| The plaintext in its `~/.claude` | sync writes plaintext there; fscrypt is optional and not tied to approval | KMS-unlocked fscrypt (backlog 2) |
| Reading new commits, if its key is put back | `trusted` never shrinks, so a `.pub` pushed back into `recipients/` is encrypted to without a prompt | `revoked/` list (backlog 1) |
| Blob names → paths | it holds the HMAC salt | salt rotation on revoke (backlog 1) |
| Fetch and push access to the remote | the remote credential is usually the owner's GitHub account, shared by every machine | per-machine remote credential (backlog 2) |
| Writing blobs every machine applies | age does not authenticate the sender, and the recipients' public keys are in the store | signed writes (backlog 3) |

The last row matters beyond confidentiality. A forged `settings.json` can widen `permissions`, or add a GitHub marketplace to `extraKnownMarketplaces` with a plugin in `enabledPlugins`. Claude Code then downloads that plugin, hooks included, on every machine. A forged `CLAUDE.md` or `rules/` file instructs every session.

## Target design

### Machine identity: reuse claude-impersonator's
claude-impersonator enrols each machine once:
- a private key, in the TPM where there is one, otherwise a mode-600 file the sessions are denied reading;
- a certificate signed by a CA whose key is a KMS asymmetric key;
- an IAM role per machine, whose trust policy accepts only that certificate's subject;
- one-hour credentials from IAM Roles Anywhere, through the credential helper.

Its revocation:
- remove the subject from the role's trust policy, or delete the role, so the machine gets no new credentials;
- add an IAM deny on token issue time, so the credentials it already holds stop working at once.

claude-sync should use that identity rather than build its own. One enrolment admits a machine to both tools, and one revocation cuts it off from both. claude-sync's daemon gets credentials the same way claude-impersonator's hooks and boot unit do (an AWS profile with `credential_process`). Like them, it runs outside any session's sandbox, so no AWS host goes on a sandbox allowlist.

### Store key: KMS-wrapped, never on disk
- Replace the per-machine age keys with one **store identity** per epoch: an age X25519 key. Blobs and `salt.age` are encrypted to its recipient.
- The identity is stored in the store as a wrapped record, in claude-impersonator's format: `{"wrapper": "kms", "key": <ARN>, "context": {"purpose": "claude-sync-store", "epoch": N}, "wrapped": <base64>}`. claude-sync should share its wrap and unwrap function, or copy it, rather than invent a second format.
- KMS key `claude-sync-store`:
  - every machine role may `kms:Decrypt` with that context;
  - only the admin role may `kms:Encrypt` (a new epoch) or change the policy;
  - deletion is refused except by the named admin role, as for claude-impersonator's keys.
- Each sync cycle unwraps the identity with the machine's one-hour credentials and keeps it in memory. It passes the identity to `age -d -i /dev/fd/N` through a pipe (`pass_fds`), never a temp file, and drops it when the cycle ends.
- Revocation is the identity revocation above. The disk holds only the wrapped identity, so after revocation nothing on it decrypts, history included. Nothing is re-encrypted.
- Offline: a machine that can't reach AWS can't sync. Local edits wait and are pushed on the next cycle that can unwrap. No unwrapped key is cached between cycles: the window before a revocation takes effect is then at most one cycle.
- CloudTrail logs every unwrap, per machine.

### Remote access: a credential per machine
The store repo must stop being reachable with a credential every machine shares. Two options:
- **(a) A GitHub deploy key per machine** on the store repo, with write access. Revocation deletes that machine's deploy key. The key can stay a file on the machine, because revocation is done on the server. This is a small change: `join` prints the public key to add, and `revoke` prints the deploy key to delete (or deletes it with an admin token).
- **(b) Move the store to S3**, under the same per-machine role. The one revocation then also cuts the remote. A machine may write only its own prefix, and a head pointer is advanced with conditional writes (`If-Match`). This replaces git's push race and the base commit used for three-way merges, so it is a large change.

Recommendation: (a) now; (b) only if the store moves into claude-impersonator's AWS account anyway.

### Integrity: signed writes
- Each machine signs what it pushes. Each commit carries `manifest.json`, which lists every blob name with its hash, a sequence number and the parent commit, plus `manifest.sig` by the writing machine. Deletions are then signed too, since a deletion is a blob's absence from the manifest.
- Sync applies a commit only if its manifest is signed by a machine in `signers/`, matches the blobs, and has a sequence number above the last one this machine applied. The sequence number stops a replay of an old, validly signed state.
- `signers/` changes need the same local `trust` that `recipients/` changes need today. A machine in `revoked/` is never accepted as a signer again.
- Signing key: `ssh-keygen -Y sign -n claude-sync` with a per-machine ed25519 key (OpenSSH 8.1 or later, no new dependency). Where there is a TPM, a TPM-held key is better; see the open decisions.
- With signatures in place, `trust` can show which machine approved a new key (backlog 4).

### Plaintext on disk
- claude-impersonator's session-text directory already holds `~/.claude/projects` (so synced memory), `history.jsonl`, `paste-cache/` and `file-history/`. It is an fscrypt directory whose key is a KMS data key with context `machine=<id>`, unwrapped at boot and re-keyed monthly. After revocation and a reboot, none of it decrypts.
- The rest of the synced set is outside it: `CLAUDE.md`, `rules/`, `agents/`, `commands/`, `output-styles/`, `settings.json`, `keybindings.json`, `reference/`, `auth-recipes/`, `login-settings/`. claude-sync already handles a locked directory (README, "Missing and locked files"), so moving these under the same directory needs no new sync logic. Whether to do it is an open decision.

### Rotation
A revocation alone suffices for a lost or retired machine, since its disk holds nothing usable. Where the machine may have been compromised while it ran, `revoke --rotate` does more:
- starts a new epoch: a new store identity and a new salt, with every blob re-encrypted;
- rewrites the `data` branch history (`--rewrite-history`, backlog 1);
- prints the secrets to rotate by hand: anything in `auth-recipes/`, and credentials named in memory or `reference/`.

### Without AWS
The age-recipient mode stays, for users without an AWS account (the repo is public). In that mode, revocation is backlog item 1 plus a per-machine deploy key. It stops future reads and writes but not the history the machine already holds. The README must say so plainly.

## Migration for an existing store
1. Enrol each machine with claude-impersonator, if it is not already.
2. On one machine, run `claude-sync kms init`: create epoch 1, re-encrypt every blob, write the wrapped record, and push.
3. Run `--rewrite-history`, so commits under the old per-machine keys leave the remote.
4. On each machine, run `kms adopt`: check that it can unwrap, then delete `key.txt`.
5. Replace the shared remote credential with deploy keys.

Copies of the old history already fetched by each machine remain decryptable with that machine's old `key.txt` until it is deleted. Deleting it is the last step on each machine.

## Open decisions
- **Same AWS account and identity as claude-impersonator, or separate?** The recommendation is the same, so one revoke covers both; the cost is that claude-sync then depends on claude-impersonator's enrolment being set up.
- **Remote:** deploy keys (a) or S3 (b).
- **Signing key:** a file per machine, or TPM-held (through `tpm2-pkcs11` and ssh-agent). The Roles Anywhere key itself is not usable as-is, since `ssh-keygen -Y` needs an SSH key.
- **Synced files outside `projects/`:** move them into the KMS-unlocked fscrypt directory or not. This is mainly about `auth-recipes/` and `reference/`.
- **Offline grace:** none (the recommendation above), or a cached unwrapped key for a set period, which is also how long a revocation takes to bite.
- **Memory:** whether it should sync at all to machines that may need revoking. That is a per-machine flag, and a simpler fallback than any of the above.
