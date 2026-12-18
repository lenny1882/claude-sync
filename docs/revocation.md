# Access control and revocation (design)

Status: design, not implemented. Work items are in [backlog.md](backlog.md).

claude-sync uses AWS KMS for access control from the start. The design targets Linux; macOS is added later as described under "macOS (later)". The current mode (an age key per machine in `~/.config/claude-sync/key.txt`) exists only until a store is migrated. It is then removed.

## Goal
A machine is **fully revoked** when a revocation done from elsewhere, without access to that machine, leaves it in this state:
- **nothing on its disk decrypts**: no store key, no synced file, no history, no login folder;
- **nothing it can reach accepts its writes or serves it data**: not AWS, not the store's remote, not the other machines;
- **the other machines keep working** without re-keying.

**Limits:** what a machine read while approved can't be withdrawn. A machine that is running and unlocked when revoked keeps what is already in its kernel keyring until it locks or shuts down. A suspected compromise, as opposed to a lost machine, needs a rotation as well (see "Rotation").

## Two layers
claude-impersonator's PLAN.md §5 designs a machine identity and a set of KMS keys for the same purpose. That layer is built now, in its own repo, to that specification, rather than waiting for claude-impersonator (decided 2026-12-14):

- **The machine layer** is product-neutral. It covers:
  - the machine identity, enrolment and machine-level revocation;
  - the CA;
  - the session-text key and the unlock of `~/.claude` at boot.

  It ships as its own command, `claude-identity`, from its own repo (decided 2026-12-14). claude-sync depends on it, and claude-impersonator adopts it when it reaches §5, instead of building its own. Nothing in this layer names claude-sync.
- **The claude-sync layer** is everything only claude-sync needs: the store key, the deploy keys, signed writes, the `revoked/` record and the store's side of revocation. It calls `claude-identity` and is attached to machines as a policy of its own.

### Compatibility contract with claude-impersonator
The machine layer follows PLAN.md §5 exactly where §5 already decides something, so adopting it changes nothing that is already enrolled:
- **AWS account.** One AWS account of its own, with one admin role used only through a 1-hour IAM Identity Center session with MFA. Every admin command signs out as its last step and has `--print`, which prints the AWS commands for CloudShell instead of running them.
- **Machine identity.**
  - A machine key held as the shared doc ranks it ("Where the machine key lives"): in the TPM; else a file on a machine with a static IP, under the IP lock. A file on a machine without a static IP is not enrolled. A YubiKey (the doc's third kind) is deferred (decision 3).
  - An enrolment id generated once and stored in `~/.config/claude-identity/` beside the key, so it survives a rebuild that keeps the home volume. The hostname is never used.
  - A certificate whose subject CN is the enrolment id, signed by a CA whose key is a KMS asymmetric key (the CA certificate is signed by that same key).
  - IAM Roles Anywhere, giving credentials that last at most 1 hour.
- **Machine roles.** One IAM role per machine, named by enrolment id. Its trust policy accepts only that CN. Each product attaches its permissions as a separate policy (`claude-sync`, later `claude-impersonator`). The role itself grants nothing.
- **Keys.** One KMS key per purpose:
  - each key's policy refuses deletion except by the admin role;
  - revocation never disables a key;
  - a wrapped key is stored as `{"wrapper": "kms", "key": <ARN>, "context": {...}, "wrapped": <base64>}`, with one shared wrap/unwrap function that refuses an unknown wrapper.
- **Session text.**
  - An fscrypt directory per machine, whose key is a data key under the session-text key with context `purpose=session-text, machine=<id>`.
  - It is unwrapped at boot by a system unit, before the owner's session.
  - It is re-keyed monthly.
  - On a TPM machine that isn't rebuildable, the fscrypt key is derived with HKDF-SHA256 from the data key and a 32-byte secret sealed in the TPM.
- **Machine revocation.** Remove the CN from the role's trust policy, and add a deny on credentials issued before now (`aws:TokenIssueTime`).

**Where this design departs from §5:**
- **Session-text scope.** §5 puts only `projects/`, `history.jsonl`, `paste-cache/` and `file-history/` in the session-text directory. fscrypt allows one policy per directory tree, so `~/.claude` and its subfolders can't carry two keys. The machine layer therefore encrypts **all of `~/.claude`**, plus every `~/.claude-<name>` login folder, which share its policy already. claude-impersonator's PLAN should be updated to match when it adopts the layer.
- **Enrolment and revocation commands.** These are `claude-identity enrol` and `claude-identity revoke`, which products extend, rather than claude-impersonator's own `enrol`. claude-impersonator's extra revocation step (removing the build machine's signing key from its workflow branch) plugs in the same way as claude-sync's.

## The shared machine-keys doc
[Machine keys: KMS as a TPM replacement](https://claude.ai/artifact/YUY65iGbPApqS4GHEYuhcj) is the cross-repo design for machine identity and unlocking without a TPM, shared by claude-impersonator, claude-sync and aws-workspace. Where it and this note disagree, the open decisions below say which way it goes. Read on 2026-12-14.

**Agrees with this note:**
- a separate AWS account, a CA whose key is in KMS, Roles Anywhere, one role per machine, and credentials of at most an hour;
- shared keys separated by encryption-context conditions;
- the fscrypt session-text folder unlocked at boot from KMS and re-keyed monthly, retrying while AWS can't be reached;
- swap that never reaches disk (zram) and `/tmp` in memory.

**Differs, and changes this design (open decisions 2 to 7):**
1. **Ownership.** The doc has claude-impersonator owning and building the KMS keys, CA, Roles Anywhere, renewal service and alerts. This note has the machine layer's own repo building them first, as `claude-identity` (decided 2026-12-14); the doc now says so.
2. **Short-lived certificates.**
   - Certificates last 7 days and are renewed daily with a new private key.
   - A renewal Lambda signs each one with the CA's KMS key, logs it, and revokes the previous serial through an imported revocation list (`update-crl`, effective at once).
   - Enrolment then issues a first certificate rather than a long-lived one. A machine off longer than its certificate lasts must be re-enrolled by hand.
3. **IP lock and where the key lives.** Each machine role whose key is a file may use KMS and the renewal Lambda only from the machine's fixed public IP (`aws:SourceIp`). The doc ranks key locations as follows:
   1. **TPM**, any machine, laptops included. The IP lock adds little there, since malware on the machine calls AWS from the same IP.
   2. **A file, with a static IP**, under the IP lock: the WorkSpace, a rented server.
   3. **A YubiKey (PIV)**, its PIN entered once per boot, for a laptop without a TPM. Such a machine doesn't boot unattended.

   A file on a machine without a static IP is not enrolled. Credentials are exchanged hourly, and each exchange signs with the key.
4. **Machine key location.** The doc keeps a file key and its certificate on the plain system disk, readable by root only. A TPM key or a YubiKey key isn't a readable file at all. Either way, claude-sync's daemon runs as the user and can't use the key itself, so something has to stand in between: the broker (decision 4, decided).
5. **Disk encryption already has two kinds on Linux.**
   - **Rented server:** `/home` is a LUKS partition unlocked through KMS.
   - **WorkSpace:** `~/.claude` is an fscrypt directory unlocked that way (decision 7; the doc said only a session-text folder until 2026-12-18); the rest of the disk is under AWS's volume encryption.

   The machine layer therefore needs a disk interface from the start, with LUKS and fscrypt behind it.
6. **Recovery passphrase.** The doc keeps a YubiKey-protected recovery passphrase, stored off the machine, for unlocking by hand when KMS can't be reached. This note has no manual way in.
7. **Alerts.** CloudTrail alerts on a KMS decrypt or a Roles Anywhere `CreateSession` from another IP, or on a decrypt outside a boot or a push.

**What this note adds to the doc:**
- **Revocation at once.** An imported revocation list stops new sessions only; credentials already issued last up to an hour. Revocation must also deny sessions issued before it (`aws:TokenIssueTime`), as "Revoking a machine" below does.
- **Expected decrypts.** claude-sync decrypts its store key on every cycle that has work. The alert rule must treat those as expected: alert on IP and encryption context, not on timing.
- **A seventh key.** `claude-sync-store` is a seventh KMS key, about $1 a month more. claude-sync's per-cycle decrypts add to the doc's estimate of about 10,000 requests a month for 3 machines, possibly past the 20,000 free tier, at $0.03 per 10,000.

## Pieces
| Piece | Layer | What it is | Held where | Cut off by revocation through |
|---|---|---|---|---|
| Machine key | machine | private key behind the machine's certificate | TPM; else a root-only file on a static-IP machine (a YubiKey deferred, decision 3) | the role refusing its CN |
| CA key | machine | KMS asymmetric key that signs machine certificates | KMS | (not per machine) |
| Machine role | machine | IAM role per machine, 1-hour credentials | AWS | trust policy edit + deny on older sessions |
| Session-text key | machine | KMS key wrapping each machine's fscrypt data key, context `machine=<id>` | KMS; wrapped data key in `~/.config/claude-identity/` | the role losing `kms:Decrypt` |
| Store key | claude-sync | age X25519 identity per epoch; every blob and `salt.age` is encrypted to it | wrapped by KMS key `claude-sync-store`, in the store as `keys/store.json` | the role losing `kms:Decrypt` |
| Deploy key | claude-sync | SSH key with write access to the store repo | `~/.config/claude-sync/deploy_key` | deleting it from the repo |
| Signing key | claude-sync | ed25519 key signing this machine's pushes | `~/.config/claude-sync/signing_key` | `revoked/<name>.json`, honoured by every machine |

The machine layer creates two KMS keys, the CA key and the session-text key. claude-sync adds one, `claude-sync-store`, which every machine role may decrypt (through the `claude-sync` policy). None of claude-impersonator's own keys (upload, distribution, records, pipeline state) allows that, so the store key would be new in any case.

### Why these choices
- **The store key stays an age identity.** Blobs remain age files, so the sync engine doesn't change. Python's stdlib has no AES. One wrapped identity per epoch needs one `kms:Decrypt` per cycle.
- **A per-machine signing key, not KMS signing.** Verifying a KMS signature locally needs a crypto library, and calling `kms:Verify` on every cycle costs money and time. `ssh-keygen -Y sign/verify` is already on every machine, and after revocation the file is useless because no machine accepts its signatures.
- **The CA key in KMS.** No CA private key exists anywhere to steal. Certificates are built by a small DER encoder (stdlib only) and signed with `kms:Sign`. AWS Private CA would be simpler but costs far more than everything else here.

## Flows

### Bootstrap (once, admin session)
1. **Machine layer.** `claude-identity bootstrap [--print]` creates:
   - the CA key and the self-signed CA certificate;
   - the Roles Anywhere trust anchor and profile;
   - the session-text key.
2. **claude-sync.** `claude-sync aws bootstrap [--print]` creates:
   - the `claude-sync-store` key;
   - the `claude-sync` role policy;
   - `keys/store.json` (epoch 1) in a new store.

### Adding a machine
1. **Request.** On the new machine, `claude-identity request` creates:
   - the machine key: in the TPM, or as a root-only file (static-IP machines only);
   - the enrolment id;
   - a certificate request.

   It writes `<id>.request.json`, holding only the public parts.
2. **claude-sync's part of the request.** `claude-sync join <remote> --name <name>` adds the deploy key and signing key to the same request file. It pushes nothing, since it has no access yet.
3. **Enrol.** On a trusted machine or in CloudShell, run `claude-identity enrol <request>`. It:
   - signs the certificate;
   - creates the role;
   - runs each product's enrol hook. claude-sync's attaches the `claude-sync` policy, adds the deploy key to the store repo, and commits `signers/<name>.pub`.

   It writes `<id>.enrolment.json`.
4. **Finish.** On the new machine, `claude-identity finish <enrolment>`:
   - writes the broker's AWS profile (`credential_process` = `aws_signing_helper`), readable by root only, and installs the broker and the managed-settings drop-in;
   - creates the session-text data key and moves `~/.claude` and the login folders into an fscrypt directory under it;
   - installs the boot unit.

   Then `claude-sync join --finish` checks that it can unwrap the store key and runs the first sync.
5. **Trust.** Every other machine sees the new entry in `signers/` and asks you to trust it once, showing its fingerprint and who enrolled it. Today's `approve` and `trust` go away: there is no re-keying, because the new machine reads the same store key.

### At boot
1. **Unlock.** The `claude-identity-unlock` system unit:
   - gets credentials for the machine role;
   - unwraps the session-text data key (and, on a TPM machine that isn't rebuildable, derives the fscrypt key with the sealed secret);
   - unlocks `~/.claude` with `fscrypt unlock --key=/dev/fd/N`;
   - drops the key.
2. **Ordering.** Every unit or launcher that needs `~/.claude` waits for it: the claude-sync service and the `claude-<name>` launchers. A launcher started while `~/.claude` is locked says so and exits.
3. **Offline.** If AWS can't be reached, the unit retries, and everything that needs `~/.claude` waits.

### Each sync cycle
1. **Fetch.** Fetch with the deploy key. If nothing changed remotely or locally, stop here: no KMS call is made.
2. **Verify.** Check the new commit's `manifest.json` and `manifest.sig`:
   - signed by a trusted signer not listed in `revoked/`;
   - every blob's hash matches;
   - its `seq` is higher than the last one this machine applied.

   If any check fails, refuse and notify.
3. **Unwrap.** Ask the broker to unwrap `keys/store.json` (it calls `kms:Decrypt`; only the daemon's unit may ask). Hold the result in memory only.
4. **Decrypt.** Decrypt and merge as today (`age -d -i /dev/fd/N`). Encrypt local changes to the store key's recipient.
5. **Push.** Sign a new manifest and push.
6. **Drop.** Drop the store key.

The one-hour credential lifetime is the longest a copied set could be used. It is not how long anything stays unlocked: the store key lives for one cycle, and revocation voids credentials at once.

### Revoking a machine (admin session)
`claude-identity revoke <id> [--print]`:
1. **AWS access.** Removes the CN from the role's trust policy and attaches the deny on older sessions, so the credentials it already holds stop at once.
2. **Product hooks.** Runs each product's revoke hook. claude-sync's hook:
   - deletes the machine's deploy key from the store repo;
   - commits `revoked/<name>.json`, holding the signing key, deploy key fingerprint, role ARN and certificate serial, so every machine stops accepting its signatures at its next sync and never re-trusts them;
   - prints the secrets checklist.

   `claude-sync revoke <name>` is a shortcut that runs the same thing.

No blob is re-encrypted, and no key is disabled.

**After revocation, on the revoked machine:**
- **Next cycle:** it can't fetch, unwrap or push. If its daemon is still the real one, as on a stolen laptop rather than a hostile one, it sees `AccessDenied`, runs `claude-identity lock` and stops.
- **Next boot:** the unlock fails, and `~/.claude` and every login folder stay locked for good.
- **Before either:** whatever is already unlocked stays readable.

### Rotation (suspected compromise)
`claude-sync revoke <name> --rotate` also does the following:
- **New store key.** Starts a new epoch: a new store key, a new salt, and every blob re-encrypted.
- **History.** Squashes the `data` branch and force-pushes it. Every machine treats a last-synced commit that no longer exists as a first sync and merges against an empty base.
- **Secrets list.** Lists what to rotate by hand: anything in `auth-recipes/`, and credentials named in memory or `reference/`.

The revoked machine's session-text data key is only ever unwrapped by that machine, so it needs nothing more.

### Monthly re-key (machine layer)
The boot unit moves `~/.claude` and the login folders to a new data key before unlocking: a new directory, the files copied across, the old one deleted, then renamed into place. Nothing is running yet at that point. A machine overdue for a reboot is reported by `claude-identity status`, and by claude-sync's `status`.

## Recovery without AWS (offline recovery key)
*Added 2026-12-17.* Losing the AWS account, or a KMS key, is the worst case: every KMS-wrapped key becomes unreadable. A recovery key keeps the claude-sync store and claude-impersonator's encrypted S3 data decryptable without AWS, by the owner, by hand. Where copies of the encrypted files are kept is the owner's concern, not this design's.

- **The key pair.** One age X25519 key pair. The owner generates it with `age-keygen` on a computer that is never enrolled. The private half never touches an enrolled machine or AWS. The public half (the recipient) is given to `claude-identity bootstrap` and written into every machine's machine-layer config.
- **Wrapped twice.** The shared wrap function writes every data key twice, side by side in the same record: once under KMS as now, and once to the recovery recipient, as `{"wrapper": "age-recovery", "recipient": <public key>, "wrapped": <age ciphertext>}`. Machines only ever unwrap the KMS copy. The unwrap function refuses an `age-recovery` entry, and the broker has no operation for it.
- **What gets the second copy:** data keys whose data leaves the machine.
  - claude-sync: the store key of every epoch, in `keys/store.json`.
  - claude-impersonator: each record segment's data key (transcripts, drafts, the decision log), the pipeline state's backups in S3, and the builds in S3.
  - Not session text on the machine's own disk: it never leaves the machine, except as claude-impersonator's records.
- **Recovery by hand.** On any computer, with the private half and a copy of the files: `age -d -i <recovery key>` on the `age-recovery` copy gives the data key, which decrypts the data. A small script that does this for the store and for records may ship with `claude-identity`. It needs no AWS and is never installed as part of a machine.
- **Revocation still holds.** Machines hold only the public half, which can wrap but never unwrap, so a revoked or stolen machine gains nothing from the second copies. Records keep their property that a machine can add but never read back.
- **The risk.** The private half is a master key. Anyone holding it and a copy of the files can read everything, including history from before a revocation, and neither revocation nor `--rotate` changes that. If it may have leaked: make a new key pair, give its public half to every machine, then run `--rotate` (a new store epoch, history squashed). Copies already made, and claude-impersonator's records already in S3, stay readable with the old key.
- **No disk passphrase (decision 6).** This key is for losing AWS; nothing unlocks a machine's own disk without KMS.

## Migration from the age-key mode
1. **Bootstrap.** Run both bootstraps, without creating a store.
2. **Enrol.** Enrol each existing machine. Its request comes from `claude-identity request` plus `claude-sync join --existing`. `claude-identity finish` replaces the current fscrypt protector on `~/.claude` with the session-text one, after checking that the new one unlocks.
3. **Re-key the store.** On one machine, `claude-sync migrate`: create epoch 1, re-encrypt every blob, delete `recipients/`, write the first signed manifest, squash history, and force-push.
4. **Each machine.** Run `claude-sync migrate --finish`: check that it can unwrap, switch to its deploy key, and delete `key.txt`.
5. **Remove the old remote credential.** Remove the store repo's access from the credential every machine shared until now (your GitHub account's SSH key or `gh` token).

## macOS (later)
The design is built for Linux only. macOS can be added later without changing what is built first.

**Already platform-neutral**, so a Mac uses them unchanged:
- enrolment, certificates, machine roles and credentials;
- the KMS keys and the wrapped-key format;
- the store key, deploy keys, signed writes, `revoked/` and rotation.

Linux machines enrolled before macOS arrives are unaffected.

**What a Mac needs:**
- **Disk:** an encrypted APFS disk image mounted at `~/.claude` in place of fscrypt. Its passphrase is the session-text data key, given to `hdiutil attach` on stdin. Lock is unmount. The login folders live inside the image. The fscrypt calls in `claude-identity` move behind a small interface at that point; nothing outside `claude-identity` changes.
- **Machine key:** a Mac has no TPM, so it uses a file if it has a static IP; otherwise it needs the deferred YubiKey kind (decision 3). A Secure Enclave key would be a further kind the doc doesn't rank yet. Check first that `aws_signing_helper` can use one.
- **Locked check:** in claude-sync and the `claude-<name>` launchers, refuse when `~/.claude` is an unmounted mount point. Otherwise an empty folder reads as every file deleted. This goes beside the existing fscrypt check.
- **Boot job:** a launchd job for the unlock, through the installer's existing systemd/launchd branch.
- **Tests:** CI runs on a macOS runner.

**Not on a Mac:**
- the TPM binding (a Mac counts as a machine without a TPM);
- the per-folder locked handling, since the image is mounted or not as a whole.

## Dependencies added
AWS CLI v2, `aws_signing_helper`, `fscrypt`, `tpm2-tools` on TPM machines, and `ssh-keygen` from OpenSSH 8.1 or later. The tests use fake `aws`, `aws_signing_helper`, `fscrypt` and `tpm2` commands on `PATH`. The existing root-only loop-mounted ext4 run also covers a real `fscrypt` unlock with a raw key.

## Open decisions
*Where this stands (2026-12-17):* 1 to 7 are decided or settled; the YubiKey kind under 3 is deferred. All eight are now decided or settled. Also decided along the way: the offline recovery key ("Recovery without AWS") and re-enrolment (`enrol --reenrol`).

1. **Where `claude-identity` lives.** *Decided 2026-12-14:* its own repo from the start, which claude-sync and later claude-impersonator depend on. Not built inside claude-sync. *Named 2026-12-18:* `claude-identity`, for the repo and the command (it holds each machine's identity and keys; the broker is one part of it). Earlier drafts called it `claude-machine`.
2. **Build order and ownership.** *Decided 2026-12-14:* the machine layer is built now, to PLAN.md §5, before claude-sync's revoke work and without waiting for claude-impersonator. The shared doc's owner lines and KMS keys table say so.
3. **Machines without a fixed IP.** *Settled by the shared doc's key ranking (2026-12-14):*
   - a laptop uses its TPM with no IP lock, or a YubiKey with its PIN at boot;
   - a file key needs a static IP;
   - a file without one is refused at enrolment.

   *YubiKey deferred, 2026-12-18:* not planned for now, since the owner has no YubiKey. The machine layer plans for two key kinds: the TPM, and a root-only file on a static-IP machine. A machine with neither can't be enrolled. A YubiKey can be added later as a third kind without changing the other two; the check below is kept for then.

   *YubiKey check, 2026-12-17 (source: rolesanywhere-credential-helper v1.8.7; nothing tested on hardware):*
   - **Supported on paper.** PKCS#11 since v1.1.0 (2023-09-20): `--certificate 'pkcs11:...'`, `--private-key 'pkcs11:...'`, `--pkcs11-lib` (README l.320-345). The README covers YubiKey PIV slots 9a and 9c (l.538-551); its examples use OpenSC's module. Yubico's own `ykcs11` isn't mentioned. RSA and EC keys.
   - **A long-running process can hold the PIN.** `serve` and `update` build the signer once and keep the PIN in memory for every later signature (serve.go:325, update.go:29). Slot 9c asks for the PIN on every signature, which `--reuse-pin` covers.
   - **Open: how the broker passes the PIN.** The helper takes it only as `pin-value=` in the `pkcs11:` URI, or from a prompt on a terminal (pkcs11_signer.go l.560-590). A root service has no terminal. A URI on the command line is readable by every local user in `/proc/<pid>/cmdline`, unless `/proc` is mounted with `hidepid`. Reading it from a file (`pin-source`) is an open pull request (#205, issue #204). Options: the broker does the Roles Anywhere signing itself through PKCS#11; `/proc` with `hidepid=2`; or wait for #205.
   - Touch policy is ignored by the helper; a YubiKey key needs touch policy "never".
4. **Credentials for the user-level daemon.** *Decided 2026-12-14 and 2026-12-17.* No key kind is usable by the user's processes directly (a root-only file, a TPM key, a YubiKey whose PIN is held by one long-running process), so:
   - **A broker.** One credential broker per machine, run by the system as root, is the only thing that uses the machine key. It does the hourly exchange and serves **named operations only**, such as "decrypt the claude-sync store key for epoch N". It never hands out AWS credentials. This changes claude-impersonator's PLAN.md §5, which has a user-owned mode-600 key used by hooks through the credential helper (l.1236-1251); nothing there is built, so the change costs nothing.
   - **Keeping Claude sessions out.** Claude Code's sandbox, with its settings in a root-owned managed-settings drop-in that `claude-identity` installs (`/etc/claude-code/managed-settings.d/`), which user, project and session settings can't override:
     - the sandbox on;
     - `allowUnsandboxedCommands: false`;
     - the broker's socket and the machine key in `denyRead`. That matters where `allowAllUnixSockets` is on (the WorkSpace). Elsewhere, sandboxed commands can't create Unix sockets at all: a seccomp filter on x64 and arm64 (`@anthropic-ai/sandbox-runtime` 0.0.83 README).

     aws-workspace already does the same (REQUIREMENTS.md C19.4, and its managed-settings drop-in around l.473).
   - **Allowed callers per operation.** Each operation has a list of allowed callers, taken from what each product already lets sessions see. The broker checks the caller through the kernel:
     - the process id from the socket (`SO_PEERCRED`), then that process's systemd unit (its cgroup). A sandboxed session can't move itself into another cgroup, because outside its write paths everything is a read-only mount.
     - a path check: the program at `/proc/<pid>/exe` must be root-owned, at a fixed path, and not writable by the user. For a script, `exe` is the interpreter (claude-sync is bash; claude-impersonator's packages are Python), so the broker also checks the script's path in the command line and refuses inline code (`-c`). That is weaker, since the caller shapes its command line.
   - **Install-time check.** `claude-identity` refuses to install if any operation is reachable by a caller not on its list.
   - **Three kinds of operation:** those that return a secret, those that vouch for something (signing), and harmless ones.

     | Operation | Kind | Allowed callers |
     |---|---|---|
     | Decrypt the claude-sync store key | secret | claude-sync daemon's unit |
     | Unwrap the session-text key; monthly re-key | secret | the boot unit. A re-key run by hand starts it through `systemctl`. |
     | Renew the certificate | harmless | the renewal timer |
     | Encrypt and push records | harmless | the `SessionEnd` hook, the push timer, `builds-sync push` |
     | Unwrap pipeline state | secret | named pipeline commands, on the build machine only |
     | Sign an upload (build machine's key) | vouches | `voice publish`, on the build machine only |
     | Read a build through the service | secret | `voice-runtime` only |

   - **Rejected:**
     - whole credentials from the broker: anything holding them can use the whole role for an hour, from anywhere on a machine without an IP lock;
     - claude-impersonator's current plan, with no broker: a session past the sandbox could copy the key;
     - a broker serving no process that runs as the user: it needs a root sync loop and a spool for hooks; judged over-built;
     - Claude Code under its own user account: over-built;
     - an AppArmor profile or Landlock on Claude Code: over-built;
     - a YubiKey touch per operation: a new dependency;
     - sessions in a container or VM: over-built.
5. **Short-lived certificates in this design.** Adopt the doc's 7-day certificates, daily renewal and renewal Lambda, with `claude-identity enrol` issuing only the first certificate. That also means deciding:
   - what happens to a machine left off for longer than a certificate lasts;
   - how a YubiKey gets the new private key that daily renewal calls for: generating one on the device needs its PIV management key on the machine. The alternatives are keeping the YubiKey's key and renewing only the certificate, or a longer interval for YubiKey machines. claude-impersonator's PLAN.md now takes the first: a TPM or hardware key is renewed with the same key and its certificate lasts longer, with the lifetime still open (§5, §8.6).

   *Decided 2026-12-17:*
   - **Key files, as PLAN.md §5** (l.1266-1278): 7 days, renewed daily with a new key.
   - **A key that can't be copied off its hardware (TPM, YubiKey): 30 days,** renewed with the same key by the renewal timer while the certificate is valid. Nothing on the chip expires; the lifetime only sets how long a machine can be off before re-enrolling, and how long a revoked serial stays on the revocation list. Revocation doesn't depend on it.
   - Both lifetimes are settings of `claude-identity enrol` and the renewal Lambda, which sign every certificate; a change applies at each machine's next renewal.
   - **A machine off past its certificate's expiry is re-enrolled by hand:** `claude-identity request` on the machine, `claude-identity enrol <request> --reenrol` on a trusted machine or in CloudShell under the admin login with MFA, then `claude-identity finish`. Re-enrolling issues a new certificate for the existing enrolment id; the role, its policies and the product entries (claude-sync's deploy and signing keys) are kept, not recreated.
6. **Recovery passphrase.** *Decided 2026-12-17: none.* `~/.claude` unlocks only through KMS, so a revoked machine's session text stays unreadable. A passphrase protector would stay on the disk and work without AWS, so revocation would no longer close it. claude-impersonator's PLAN.md §8.6 rejects it for session text for the same reason. Consequence: a machine that boots without network access can't unlock `~/.claude`, and Claude Code waits until KMS can be reached. Losing AWS altogether is covered by the offline recovery key ("Recovery without AWS"), not by a disk passphrase.
7. **Disk scope on the WorkSpace.** *Settled 2026-12-18:* all of `~/.claude`, plus every `~/.claude-<name>` login folder, on every machine, the WorkSpace included, as the compatibility contract already says ("Session-text scope"). A folder inside an fscrypt directory always takes its parent's key, so the four session-text paths in claude-impersonator's §5 (l.1433-1435) sit inside it; its §8.6 records this as settled with claude-sync (l.1887-1889). The shared doc's WorkSpace line now says the same.
8. **Shared doc updates.** The seventh key is in the doc's "KMS keys" section (2026-12-14). The deny on sessions issued before a revocation is in the doc under "Revoking by hand" (2026-12-18), as in claude-impersonator's PLAN.md §5 ("Revoking a machine"). *Decided 2026-12-18:* alerts on the `claude-sync-store` key ignore timing and fire only on a decrypt from an IP other than a static-IP machine's own, or with an encryption context that doesn't fit (an epoch that isn't current); only the claude-sync daemon can ask the broker for that decrypt. Now in the doc under "Alerts". Rejected: a rate-based timing alert, whose threshold would have to sit above the busiest working hour.

## Findings for claude-impersonator
Found 2026-12-17 while settling decision 4, from PLAN.md at commit dda0ece:
1. **Key ownership.** §5 changes from a user-owned key used through the credential helper to the broker (decision 4).
2. **Signing.** `voice publish` signs uploads with the build machine's TPM key (l.1342-1346). That becomes a broker operation limited to `voice publish` on the build machine. It vouches for a build without returning a secret, so a session that can trigger it could get a tampered build signed. Today only `voice publish`'s own checks stand in the way (l.1191).
3. **Re-key by hand** ("asks first", l.1454) starts the boot unit's re-key through `systemctl`. It doesn't call the broker.
4. **Prompt injection in `voice-runtime`.**
   - **The issue:** one Opus call gets the raw conversation being replied to as well as the guide and exemplars (l.450-451, 465, 1362-1372). The draft returns into the session's transcript, which claude-sync syncs. An injection in that conversation could get exemplars copied into a draft.
   - **Whose it is:** this is corpus data leaking after a legitimate read, not a credential leak, so it's claude-impersonator's to solve, not the broker's (decided 2026-12-17).
   - **Ruled out:** taking the raw conversation away from Opus, which costs draft quality and needs another validation round.
   - **Candidate:** an output check in `voice-runtime` that refuses a draft with long word-for-word overlap with an exemplar, over a length cap, or not shaped like ordinary prose. It won't catch a reworded leak.
5. **Recovery key.** Record segments, pipeline-state backups and builds in S3 get a second copy of their data key, wrapped to the owner's offline recovery key ("Recovery without AWS"). Machines and the build machine never unwrap it; the shared wrap function writes it, and the unwrap function refuses it.
6. **TPM version.** PLAN.md l.1683 says the credential helper signs with a TPM from version 1.4.0. The helper's source shows TPM support from v1.3.0 (2024-11-11, `tpm_signer.go`).
