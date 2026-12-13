# Backlog

Ordered by dependency. Everything is built for AWS KMS from the start (design: [revocation.md](revocation.md)). The current age-key mode is kept only until stores are migrated (item 8), then removed.

**Until item 9 ships, revocation does not work.** The manual process the README describes leaves the revoked key trusted on every machine. A machine that can still push can then put its key back in `recipients/`, and everyone encrypts to it again. Anyone who can push can also forge blobs, including `settings.json` permissions and plugin marketplaces. Neither is fixed in the age mode, which is going away; the fix is items 1 to 9.

## 0. Decisions (blocking)
The open decisions in [revocation.md](revocation.md):
- the CA (blocks 2);
- macOS scope (blocks 6);
- offline policy (blocks 6);
- the machine key without a TPM (blocks 2);
- who may revoke (blocks 9).

## Foundations

### 1. AWS bootstrap
`claude-sync aws bootstrap [--print]` runs under a 1-hour admin session with MFA and signs out when it's done. It creates:
- KMS keys `claude-sync-store` and `claude-sync-disk`, with key policies that refuse deletion except by the admin role;
- the CA;
- the Roles Anywhere trust anchor and profile.

`--print` prints the AWS commands instead. Tests use a fake `aws`.

### 2. Machine identity and enrolment
- `join` creates the machine key (TPM, or a file), the certificate request, the deploy key, the signing key and the enrolment id, and writes the request file.
- `aws enrol <request>` (admin) signs the certificate, creates the machine role, adds the deploy key to the store repo, and commits `signers/<name>.pub`.
- `join --finish` writes the AWS profile through `aws_signing_helper`.
- `status` shows whether this machine can get credentials.

This replaces `approve` and `trust` for adding machines.

### 3. Store key in KMS
- `keys/store.json` holds the wrapped store key, with an epoch number. `init` creates epoch 1.
- Each cycle unwraps it only when there is work to do, and passes it to `age` through `/dev/fd`. Nothing is written to disk.
- `recipients/` and `key.txt` go away in KMS mode.

Tests:
- an unwrap failure aborts the cycle without changing anything;
- the key is never written to a file.

### 4. Per-machine remote access
- Push and fetch with the machine's deploy key (`GIT_SSH_COMMAND`). The remote must be an SSH URL.
- `status` warns if the store repo can also be reached through another credential on the machine, such as your GitHub account's SSH key or a `gh` token.

### 5. Signed writes
- Each push carries `manifest.json` (blob names, hashes, `seq`, parent) and `manifest.sig` (`ssh-keygen -Y sign -n claude-sync`).
- Sync applies only manifests signed by a trusted signer not in `revoked/`, with matching blobs and a higher `seq`.
- A new signer needs one local confirmation on each machine, which shows its fingerprint and who enrolled it. There is no `--yes`.

Tests:
- a forged blob, a forged deletion, a replayed older manifest and an unknown signer are each refused.

### 6. Disk key and unlock
- `join --finish` creates a raw fscrypt key, wraps it under `claude-sync-disk` with context `machine=<id>`, and adds it as a protector on `~/.claude`. Login folders share that policy already.
- The `claude-sync-unlock` user unit unwraps it at login and unlocks. The sync service and the `claude-<name>` launchers wait for it.
- `claude-sync lock` locks the folders.

Linux only, subject to the macOS decision. Tests use a fake `fscrypt`, plus a real one in the root ext4 run.

### 7. Revocation record
`revoked/<name>.json` lists the revoked machine's signing key, deploy key fingerprint, role ARN and certificate serial. Every machine reads it on each sync:
- it never accepts those signatures again;
- it shows the entry in `status`.

Built before item 9 so that item 5's checks honour revocation from the start.

### 8. Migration from the age-key mode
- `join --existing` makes a request file from an already-joined machine.
- `migrate` (one machine) moves the store to epoch 1, writes the first signed manifest, squashes history and force-pushes.
- `migrate --finish` (each machine) switches to its deploy key, replaces the fscrypt protector after checking that the new one unlocks, and deletes `key.txt`.

After every store is migrated, delete the age-key mode: `approve`, `trust`, `recipients/`, `key.txt`. The README's upgrade notes list the steps.

Sync must treat a last-synced commit that no longer exists as a first sync (this is also needed by item 10).

## Revoke

### 9. `claude-sync revoke <name> [--print]`
Run under an admin session:
- remove the machine from its role's trust policy, and deny credentials issued before now;
- add its certificate to the CRL where the CA has one;
- delete its deploy key;
- commit `revoked/<name>.json`;
- print the secrets checklist.

No blob is re-encrypted. Refuses to revoke this machine. `--print` gives the AWS and GitHub steps as commands.

Also, a daemon whose credentials are refused with `AccessDenied` runs `claude-sync lock` and stops. That only helps a lost machine, not a hostile one.

Tests, with fake `aws` and `fscrypt`:
- the revoked machine's next cycle can't unwrap;
- its pushes are refused by the others;
- its unlock fails;
- the other machines carry on unchanged.

### 10. `revoke --rotate`
For a suspected compromise:
- a new store key epoch and a new salt, with every blob re-encrypted;
- history squashed and force-pushed;
- a list of the secrets to rotate by hand.

Tests: a machine holding the old store key can decrypt nothing pushed after the rotation.

## Later

### 11. `claude-sync audit`
Lists `kms:Decrypt` calls per machine role from CloudTrail, with the last unwrap of each machine. Shows whether a revoked machine tried, or managed, to unwrap anything after revocation.

### 12. Disk key re-key
Periodically move `~/.claude` to a new fscrypt key: a new directory, the files copied across, the old one deleted. A disk key unwrapped and copied while the machine was trusted then stops working. This needs Claude Code stopped, so it runs at login, before the launchers start.
