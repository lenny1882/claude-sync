# Revoking access to synced memory (design note)

Status: not implemented. This note records the options discussed so the work can be picked up later.

## Goal
Make per-project memory, and transcripts, revocable. These are the files most likely to hold records of the rules a Claude setup follows. "Revocable" means a machine whose access is withdrawn can no longer read them.

## What fscrypt alone gives (current state)
- Memory and transcript dirs can be fscrypt-encrypted. claude-sync detects locked dirs and skips them. It never treats a locked dir's files as deleted, and remote changes wait until the dir is unlocked (see README, "Missing and locked files").
- **That is not revocation.** Locking one machine's memory dir leaves two other ways to read it:
  - Memory is synced as plaintext into every approved machine's `~/.claude`.
  - Each machine's `~/.config/claude-sync/key.txt` is outside the encrypted dirs, and it decrypts every memory blob in the store's git history, old versions included.

## Options without a KMS
1. **Stop syncing memory.** Simplest: one flag, and memory never leaves the machine.
2. **Put claude-sync's key and store under the same fscrypt protector.** Locking then also covers the synced copy. Other machines' plaintext copies and the history they already hold stay readable to them.
3. **Treat revocation as removing a machine.** Remove its recipient, re-encrypt the store for the remaining machines, rewrite the `data` branch history, and rotate anything it could already read.

## Option: KMS wrapper (AWS KMS / GCP KMS / Vault Transit)
### What gets wrapped
1. **Each machine's age key.** Only the KMS-encrypted form of `key.txt` is stored on disk. Each sync asks the KMS to decrypt it, keeps the plaintext in memory only, passes it to `age`, and drops it after the cycle.
   - Once a machine's KMS permission is revoked, it can't decrypt anything in the store, history included. No history rewrite or re-encryption is needed. Removing its recipient is still good hygiene for future writes.
   - This removes the "`key.txt` bypasses the fscrypt lock" problem.
2. **The fscrypt key for memory and transcripts.** Use a raw-key protector, keep that key wrapped by the KMS, and unwrap it at unlock time from a small unlock step or PAM hook. After revocation, the next lock is permanent.

Give each machine its own KMS identity, or its own grant on a shared key, so one machine can be revoked without touching the others. The KMS audit log also records every unwrap.

### What it does not fix
- **Data already read.** Anything a machine decrypted before revocation could have been copied.
- **The window until the next lock or sync.** While a dir is unlocked, its fscrypt key sits in the kernel, and the age key sits in the daemon during a cycle. Something has to actually lock the dirs: logout, a timer, or a "revoked" signal.
- **Plaintext copies on other machines.** These are only covered if every machine uses the same KMS-wrapped fscrypt setup.
- **The KMS credential.** Revocation is only as good as the credential each machine uses to reach the KMS. Prefer an instance role or short-lived tokens over static keys.
- **Root on an unlocked machine.** Anyone with root while a dir is unlocked can read everything.

### Trade-offs
- **Offline machines.** A machine with no KMS access can't sync or unlock. Caching the unwrapped key for a set period helps, but that period is also the delay before a revocation takes effect.
- **New dependency.** A cloud or Vault dependency, plus a credential on every machine.

### Effort
- **Age key wrapping:** about 40 lines in claude-sync plus a `wrap`/`unwrap` command per provider. `age -i` needs a file, so pass the unwrapped key through a pipe or `/dev/fd`, never a temp file.
- **fscrypt unlock helper:** a separate small tool. It's the piece that actually protects memory.

## Open decisions
- Which KMS: AWS, GCP, or Vault.
- How long a machine may work offline (the unwrapped-key cache period).
- Whether memory should sync at all on machines that may need revoking.
