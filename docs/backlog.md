# Backlog

In build order. Design: [revocation.md](revocation.md).

Everything uses AWS KMS from the start. The machine layer (`claude-identity`: identity, CA, session-text key, unlock at boot, machine revocation) is built in its own repo, `claude-identity`, to claude-impersonator's PLAN.md §5, before the claude-sync items, so claude-impersonator can adopt it rather than build its own. Items tagged **[machine]** belong to that repo; they are tracked here until it exists, and must not depend on claude-sync. The current age-key mode is kept only until stores are migrated (item 9), then removed.

**Until item 10 ships, revocation does not work.** The manual process the README describes leaves the revoked key trusted on every machine. A machine that can still push can then put its key back in `recipients/`, and everyone encrypts to it again. Anyone who can push can also forge blobs, including `settings.json` permissions and plugin marketplaces.

## 0. Decisions
The open decisions in [revocation.md](revocation.md). The shared doc "Machine keys: KMS as a TPM replacement", reviewed there, raised most of them.
- ~~**Where `claude-identity` lives**~~ Decided 2026-12-14: its own repo from the start. Named 2026-12-18: `claude-identity` (repo and command; formerly `claude-machine`).
- ~~**Build order and ownership**~~ Decided 2026-12-14: the machine layer is built now, to PLAN.md §5, without waiting for claude-impersonator.
- **Machines without a fixed IP:** settled by the shared doc's key ranking: TPM, or a file on a static-IP machine. The YubiKey kind is deferred (2026-12-18; no YubiKey yet), item 15.
- ~~**Daemon credentials**~~ Decided 2026-12-14 and 2026-12-17: a per-machine broker run as root, serving named operations only, each to its own list of callers; Claude sessions are kept out by the sandbox, configured in managed settings. See item 2a and decision 4 in [revocation.md](revocation.md).
- ~~**Short-lived certificates**~~ Decided 2026-12-17: key files 7 days, renewed daily with a new key; TPM and YubiKey 30 days, renewed with the same key; a machine off past expiry is re-enrolled by hand (`enrol --reenrol`, item 2).
- ~~**Recovery passphrase**~~ Decided 2026-12-17: none; `~/.claude` unlocks only through KMS, and an offline boot waits for it. Losing AWS is item 3a.
- ~~**WorkSpace disk scope**~~ Settled 2026-12-18: all of `~/.claude` on every machine, the WorkSpace included.
- ~~**Shared doc updates**~~ Done 2026-12-18: the seventh key, the deny on older sessions, and alerts on the claude-sync key that fire on IP and encryption context, not timing.

The design targets Linux. macOS is item 14.

## Foundations

### 1. [machine] Bootstrap
`claude-identity bootstrap [--print]` runs under a 1-hour IAM Identity Center admin session with MFA and signs out when it's done. It creates:
- the CA key (KMS asymmetric) and its self-signed certificate, built by a stdlib DER encoder and signed with `kms:Sign`;
- the Roles Anywhere trust anchor and profile;
- the session-text KMS key.

Key policies refuse deletion except by the admin role.

Tests, with a fake `aws`:
- the DER output parses with `openssl x509`, run in the tests only;
- `--print` matches what a real run calls.

### 2. [machine] Enrolment
- `claude-identity request` creates the machine key, in the shared doc's order: TPM (via `tpm2-tools`); else a root-only file, on a machine with a static IP only. It refuses a file key without a static IP, so a machine with neither isn't enrolled. (A YubiKey is item 15, deferred.) It also creates the enrolment id and a certificate request.
- `claude-identity enrol <request>` (admin) signs the certificate (CN = enrolment id) and creates the role named by the id, whose trust policy accepts only that CN and which grants nothing itself. It then runs the product enrol hooks named in the request.
- `claude-identity finish <enrolment>` writes the broker's AWS profile (`credential_process` = `aws_signing_helper`), readable by root only.
- `claude-identity status` shows whether credentials can be had.
- `claude-identity enrol --reenrol <request>` (admin) issues a new certificate for an existing enrolment id, for a machine left off past its certificate's expiry. It keeps the role, its policies and the product entries, and runs no product enrol hooks. Certificate lifetimes: 7 days for a key file, 30 days for a TPM or YubiKey key.

Product hooks are an interface: a product adds fields to the request, and registers enrol and revoke steps.

### 2a. [machine] Credential broker
The broker, as in decision 4 of [revocation.md](revocation.md):
- **The service.** A root system service, the only user of the machine key. It does the hourly exchange and serves named operations over a Unix socket, never credentials.
- **Callers.** Each operation has its own list of allowed callers. The broker checks the caller's systemd unit (`SO_PEERCRED`, then its cgroup) and its program (`/proc/<pid>/exe`: root-owned, at a fixed path, not writable by the user; for a script, the script path in its command line, refusing `-c`).
- **Managed settings.** `claude-identity` installs a root-owned drop-in in `/etc/claude-code/managed-settings.d/` with:
  - the sandbox on;
  - `allowUnsandboxedCommands: false`;
  - the socket and the machine key in `denyRead`.
- **Install-time check.** Installing refuses if an operation is reachable by a caller not on its list.

Tests:
- a caller from an unlisted unit or program is refused;
- an inline-code script caller is refused;
- install refuses an operation open to the wrong caller;
- a sandboxed session can't connect to the socket.

### 3. Store key in KMS
- `claude-sync aws bootstrap` creates the `claude-sync-store` key, the `claude-sync` role policy (`kms:Decrypt` on that key) and `keys/store.json` (epoch 1).
- claude-sync's enrol hook attaches the `claude-sync` policy to the new machine's role.
- Each cycle asks the broker to unwrap the store key (an operation only the claude-sync daemon's unit may call), only when there is work to do, and passes it to `age` through `/dev/fd`. Nothing is written to disk. `recipients/` and `key.txt` go away.

Tests:
- an unwrap failure aborts the cycle without changing anything;
- the key is never written to a file.

### 3a. [machine] Offline recovery key
See "Recovery without AWS" in the design.
- `claude-identity bootstrap` takes the recovery public key (generated by the owner with `age-keygen` on a computer that is never enrolled) and writes it into every machine's machine-layer config.
- The shared wrap function writes every data key twice: KMS, and an `age-recovery` copy to that key. The unwrap function refuses an `age-recovery` entry; the broker has no operation for it.
- claude-sync: `keys/store.json` holds both copies for every epoch, from `aws bootstrap`, `migrate` and `--rotate`.
- A recovery script, run by hand on any computer with the private half and a copy of the files, decrypts the store without AWS. It is never installed on a machine.

Tests:
- a store written by the wrap function decrypts with the recovery private key alone and no `aws` on `PATH`;
- no code path on a machine unwraps an `age-recovery` copy;
- a new store epoch writes a new recovery copy.

### 4. Per-machine remote access
- `claude-sync join` adds a deploy key to the request.
- The enrol hook adds it to the store repo.
- Fetch and push use it (`GIT_SSH_COMMAND`, SSH remote).
- `status` warns if the store repo can also be reached through another credential on the machine.

### 5. Signed writes
- `join` adds a signing key to the request, and the enrol hook commits `signers/<name>.pub`.
- Each push carries `manifest.json` (blob names, hashes, `seq`, parent) and `manifest.sig` (`ssh-keygen -Y sign -n claude-sync`).
- Sync applies only manifests signed by a trusted signer not in `revoked/`, with matching blobs and a higher `seq`.
- A new signer needs one local confirmation per machine, showing its fingerprint and who enrolled it. There is no `--yes`.

Tests: a forged blob, a forged deletion, a replayed older manifest and an unknown signer are each refused.

### 6. [machine] Session-text directory and boot unlock
- `claude-identity finish` creates the data key (context `purpose=session-text, machine=<id>`) and puts `~/.claude` and every `~/.claude-<name>` under an fscrypt directory with that key. On a machine already encrypted, it replaces the protector after checking that the new one unlocks.
- The `claude-identity-unlock` system unit unwraps the key at boot and unlocks, retrying while AWS can't be reached.
- The claude-sync service and the `claude-<name>` launchers wait for it.
- `claude-identity lock` locks the folders.

Tests: fake `fscrypt`, plus a real one in the root ext4 run.

### 7. [machine] TPM binding
On a TPM machine that isn't rebuildable, the fscrypt key is HKDF-SHA256 of the data key and a 32-byte secret sealed in the TPM, as §5 specifies. A KMS response read by breaking TLS then opens nothing without that machine's TPM. It can come after item 6, because item 8's re-key moves a machine onto it.

### 8. [machine] Monthly re-key
At boot, before unlocking, the unit moves the folders to a new data key: a new directory, the files copied across, the old one deleted, then renamed into place. `claude-identity status`, and claude-sync's `status`, report a machine overdue for a reboot.

### 9. Migration from the age-key mode
- `claude-sync join --existing` adds claude-sync's part to a request from an already-joined machine.
- `claude-sync migrate` (one machine) moves the store to epoch 1, writes the first signed manifest, squashes history and force-pushes.
- `claude-sync migrate --finish` (each machine) switches to its deploy key and deletes `key.txt`.

Sync must treat a last-synced commit that no longer exists as a first sync (this is also needed by item 11). Once every store is migrated, delete the age-key mode: `approve`, `trust`, `recipients/`, `key.txt`. That removes the only mode a Mac can run, so don't delete it while a Mac still uses claude-sync, unless item 14 has shipped.

## Revoke

### 10. Revocation: `claude-identity revoke` and claude-sync's hook
- **[machine]** `claude-identity revoke <id> [--print]` (admin) removes the CN from the role's trust policy, denies credentials issued before now, and runs the product revoke hooks.
- **claude-sync hook:**
  - delete the deploy key;
  - commit `revoked/<name>.json` (signing key, deploy key fingerprint, role ARN, certificate serial), which every machine honours on its next sync and shows in `status`;
  - print the secrets checklist.
- `claude-sync revoke <name>` is a shortcut that runs the same thing.
- A claude-sync daemon refused with `AccessDenied` runs `claude-identity lock` and stops.

No blob is re-encrypted, and no key is disabled.

Tests, with fake `aws` and `fscrypt`:
- the revoked machine can't unwrap, fetch or unlock;
- its pushes are refused by the others;
- the others carry on unchanged.

### 11. `claude-sync revoke --rotate`
For a suspected compromise:
- a new store key epoch and a new salt, with every blob re-encrypted;
- history squashed and force-pushed;
- a list of the secrets to rotate by hand.

Tests: a machine holding the old store key can decrypt nothing pushed after the rotation.

## Later

### 12. [machine] `claude-identity audit`
Lists KMS calls per machine role from CloudTrail, with each machine's last unwrap. Shows whether a revoked machine tried to unwrap anything after revocation.

### 13. claude-impersonator adoption notes
When claude-impersonator reaches §5:
- it uses `claude-identity` and adds its own keys and role policy;
- it registers its hooks: enrol fields, and revoke (removing the build machine's signing key from its workflow branch);
- its PLAN is updated so the session-text directory is all of `~/.claude`;
- its PLAN takes the findings in [revocation.md](revocation.md), "Findings for claude-impersonator":
  - its key moves to the broker;
  - `voice publish`'s signing becomes a broker operation;
  - a re-key run by hand goes through `systemctl`;
  - the `voice-runtime` prompt-injection leak is still to solve.

This is tracked here so the machine layer's interface is checked against it before it is frozen.

### 14. macOS
Design: "macOS (later)" in [revocation.md](revocation.md). Nothing built before this needs to change. Work:
- **[machine]** an encrypted APFS disk image backend for `~/.claude` and the login folders, with the fscrypt calls moved behind a shared interface;
- **[machine]** a Keychain machine key, ideally in the Secure Enclave;
- **[machine]** a launchd unlock job;
- **claude-sync:** refuse a `~/.claude` that is an unmounted mount point, in sync and in the launchers;
- macOS CI.

No TPM binding on a Mac.

### 15. [machine] YubiKey machine key (deferred)
Deferred 2026-12-18: there is no YubiKey yet. Adds the shared doc's third key kind, for a laptop with no TPM and no static IP: a PIV key with touch policy "never", PIN entered once per boot and held by the broker. The Roles Anywhere signing helper supports it over PKCS#11 on paper (design, decision 3). Open first: how the broker passes the PIN without exposing it on a command line.
