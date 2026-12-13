# Access control and revocation (design)

Status: design, not implemented. Work items are in [backlog.md](backlog.md).

claude-sync is designed around AWS KMS from the start. The current mode (an age key per machine in `~/.config/claude-sync/key.txt`) exists only until a store is migrated. It is then removed, so there is one access model to build and test.

## Goal
A machine is **fully revoked** when a revocation done from elsewhere, without access to that machine, leaves it in this state:
- **nothing on its disk decrypts**: no store key, no synced file, no history, no login folder;
- **nothing it can reach accepts its writes or serves it data**: not AWS, not the store's remote, not the other machines;
- **the other machines keep working** without re-keying.

**Limits:** what a machine read while approved can't be withdrawn. A machine that is running and unlocked when revoked keeps what is already in its kernel keyring until it locks or shuts down. A suspected compromise, as opposed to a lost machine, needs a rotation as well (see "Rotation").

## Pieces
| Piece | What it is | Held where | Cut off by revocation through |
|---|---|---|---|
| Machine key | private key behind the machine's certificate | TPM where there is one, else a mode-600 file in `~/.config/claude-sync/` | the role refusing its certificate |
| Machine role | an IAM role per machine; credentials last at most 1 hour, through IAM Roles Anywhere | AWS | trust policy edit + deny on older sessions |
| Store key | an age X25519 identity per epoch, which every blob and `salt.age` is encrypted to | wrapped by KMS key `claude-sync-store`, in the store as `keys/store.json` | the role losing `kms:Decrypt` |
| Disk key | the fscrypt raw key for `~/.claude` (and so every `~/.claude-<name>`, which share its policy) | wrapped by KMS key `claude-sync-disk`, context `machine=<id>`, in `~/.config/claude-sync/disk.json` | the role losing `kms:Decrypt` |
| Deploy key | SSH key with write access to the store repo | `~/.config/claude-sync/deploy_key` | deleting it from the repo |
| Signing key | ed25519 key that signs this machine's pushes | `~/.config/claude-sync/signing_key` | `revoked/<name>.json`, which every machine honours |

### Why these choices
- **The store key stays an age identity.** Blobs remain age files, so the sync engine doesn't change. Python's stdlib has no AES, so encrypting each blob under its own KMS data key would add a dependency. One wrapped identity per epoch needs one `kms:Decrypt` per cycle.
- **Two KMS keys, by purpose.** Every machine decrypts the store key. Each machine may decrypt only its own disk key, which the key policy enforces with the `machine` encryption context. A single key would rest both rules on one condition.
- **A per-machine signing key, not KMS signing.** Verifying a KMS signature locally needs a crypto library, and calling `kms:Verify` on every cycle costs money and time. `ssh-keygen -Y sign/verify` is already on every machine. After revocation the file is useless, because no machine accepts its signatures.
- **The machine key is a TPM key or a file; nothing long-lived is an AWS key.** Static IAM access keys can't be tied to the hardware, and a copied one works from anywhere until someone deletes it.

## Flows

### Bootstrap (once, by you, under a 1-hour admin session with MFA)
`claude-sync aws bootstrap [--print]` creates:
- the two KMS keys. Their key policies refuse deletion except by the admin role. They allow the machine roles only what is in the table above.
- the CA used to sign machine certificates (see the open decisions), and the Roles Anywhere trust anchor and profile.
- `keys/store.json` (epoch 1) in a new store.

It signs out as its last step. `--print` prints the AWS commands instead of running them, so you can do it by hand in CloudShell.

### Adding a machine
1. **Request.** On the new machine, `claude-sync join <remote> --name <name>` creates:
   - the machine key and a certificate request;
   - the deploy key and the signing key;
   - an enrolment id, used in place of the hostname.

   It writes `<name>.request.json` holding only the public parts. It pushes nothing, since it has no access yet.
2. **Enrol.** You copy the request to a trusted machine or to CloudShell and run `claude-sync aws enrol <request>` under an admin session. This:
   - signs the certificate;
   - creates the role, whose trust policy accepts only that certificate's subject;
   - adds the deploy key to the store repo;
   - commits `signers/<name>.pub`.

   It writes `<name>.enrolment.json` with the certificate.
3. **Finish.** Back on the new machine, `claude-sync join --finish <enrolment>`:
   - writes the AWS profile (`credential_process` = `aws_signing_helper` with the certificate and machine key);
   - checks that it can unwrap the store key;
   - creates the disk key, encrypts `~/.claude` with it (see below), and runs the first sync.
4. **Trust.** Every other machine sees the new entry in `signers/` and asks you to trust it once, showing its fingerprint and the admin session that enrolled it. This replaces today's `approve` and `trust`: there is no re-keying, because the new machine reads the same store key.

### At login
1. **Unlock.** A user unit, `claude-sync-unlock`, runs first:
   - it gets credentials for the machine role;
   - it unwraps the disk key and passes it to `fscrypt unlock --key=/dev/fd/N`;
   - it drops the key from its own memory.

   The sync service and the `claude-<name>` launchers start only after it. A launcher started while `~/.claude` is locked says so and exits.
2. **Offline.** If AWS can't be reached, the unlock retries, and nothing that needs `~/.claude` starts until it succeeds.

### Each sync cycle
1. **Fetch.** Fetch with the deploy key.
2. **Work check.** If nothing changed remotely or locally, stop here. No KMS call is made, so an idle machine doesn't unwrap the store key.
3. **Verify.** Check the new commit's `manifest.json` and `manifest.sig`:
   - signed by a trusted signer not listed in `revoked/`;
   - every blob's hash matches;
   - its `seq` is higher than the last one this machine applied.

   If any check fails, refuse and notify.
4. **Unwrap.** Get credentials, `kms:Decrypt` `keys/store.json`, and hold the result in memory.
5. **Decrypt.** Decrypt and merge as today (`age -d -i /dev/fd/N`). Encrypt local changes to the store key's recipient.
6. **Push.** Write and sign a new manifest, and push.
7. **Drop.** Drop the store key.

The one-hour credential lifetime is the longest a copied set could be used. It is not how long anything stays unlocked: the store key lives for one cycle, and revocation voids credentials at once (below).

### Revoking a machine (from any trusted machine, or CloudShell)
`claude-sync revoke <name>`, under an admin session:
1. **AWS access.** Removes the machine's subject from its role's trust policy and attaches a deny on credentials issued before now (`aws:TokenIssueTime`), so credentials it already holds stop at once. If it was enrolled with a CA that publishes revocation lists, it also adds its certificate to the CRL (`ImportCrl`).
2. **Remote access.** Deletes its deploy key from the store repo.
3. **Store record.** Commits `revoked/<name>.json`, holding its signing key, deploy key fingerprint, role ARN and certificate serial. Every machine stops accepting its signatures at its next sync and never re-trusts them, even if the key reappears in `signers/`. The entry is keyed by machine and lists every identity it held, so a new kind of identity is added as a field rather than as a new format.
4. **Checklist.** Prints what it can't do itself: secrets to rotate, and whether `--rotate` is advised.

`--print` prints steps 1 and 2 as commands instead of running them. No blob is re-encrypted: the revoked machine's disk holds only wrapped keys it can no longer unwrap.

**After revocation, on the revoked machine:**
- **Next cycle:** it can't fetch, unwrap or push. If its daemon is still the real one, as on a stolen laptop rather than a hostile one, it sees `AccessDenied`, locks `~/.claude` (`fscrypt lock`) and stops.
- **Next login or reboot:** the unlock fails, and `~/.claude` and every login folder stay locked for good.
- **Before either:** whatever is already unlocked stays readable. Short screen-lock timeouts and encrypted swap reduce that window; claude-sync can't.

### Rotation (suspected compromise)
`claude-sync revoke <name> --rotate` also does the following:
- **New store key.** Starts a new epoch: a new store key wrapped as `keys/store.json`, a new salt, and every blob re-encrypted. A compromised machine could have copied the old store key from memory during a cycle.
- **History.** Squashes the `data` branch to one commit and force-pushes it, so older epochs leave the remote. Every machine treats a last-synced commit that no longer exists as a first sync and merges against an empty base.
- **Secrets list.** Lists what to rotate by hand: anything in `auth-recipes/`, and credentials named in memory or `reference/`.

Disk keys need no rotation for this: a revoked machine's disk key is only ever unwrapped by that machine.

## Migration from the age-key mode
1. **Bootstrap.** Run `aws bootstrap` without creating a store.
2. **Enrol.** Run `aws enrol` for each existing machine (a request from `join --existing`).
3. **Re-key the store.** On one machine, `claude-sync migrate`: create epoch 1, re-encrypt every blob, delete `recipients/`, write the first signed manifest, squash history, and force-push.
4. **Each machine.** Run `migrate --finish`, which:
   - checks that it can unwrap;
   - switches to its deploy key;
   - adds the KMS-wrapped protector to `~/.claude` and removes the old one, after confirming that the new one unlocks;
   - deletes `key.txt`.
5. **Remove the old remote credential.** Remove the store repo's access from the credential every machine shared until now, usually your GitHub account's SSH key or `gh` token. If that credential stays on the machines, deleting a deploy key cuts nothing.

`key.txt` on a machine still decrypts the history that machine already fetched until step 4 deletes it.

## Dependencies added
AWS CLI v2, `aws_signing_helper` (Roles Anywhere), `fscrypt` (Linux), and `ssh-keygen` from OpenSSH 8.1 or later. The tests run against fake `aws`, `aws_signing_helper` and `fscrypt` commands on `PATH`. The existing root-only loop-mounted ext4 run also covers a real `fscrypt` unlock with a raw key.

## Open decisions
1. **CA for machine certificates.**
   - (a) A KMS asymmetric key, with certificates built by a small DER encoder in claude-sync: no CA private key exists anywhere. This is recommended.
   - (b) An OpenSSL CA key kept offline.
   - (c) AWS Private CA, which is simplest but carries a monthly charge far above everything else here.

   An existing Roles Anywhere trust anchor can be named in the config instead, if one already exists.
2. **macOS.** There is no fscrypt there, so a revoked Mac loses AWS and remote access but keeps the plaintext in `~/.claude`, behind FileVault only. Options:
   - accept that and document it;
   - make full revocation Linux-only and refuse KMS mode on macOS.
3. **Offline at login.** No grace (recommended: a machine without AWS can't open `~/.claude`), or a cached unwrapped disk key for a set period, which is also how long a revocation takes to lock a rebooted machine.
4. **Machine key on machines without a TPM.** A mode-600 file is the only option there, but sessions must be denied reading it. This needs the sandbox's `denyRead`, which is a per-machine setting claude-sync would write.
5. **Who may run `revoke`.** Admin session only (recommended), or any trusted machine for steps 3 and 4 with the AWS steps left for later. That second option is faster in an emergency but leaves AWS access open until someone runs them.
