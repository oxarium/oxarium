# Security

## What the installer does

- **Downloads are checked.**
  - The release archive is verified against its `SHA256SUMS` and installs nothing on a mismatch.
  - containerd, runc, the CNI plugins and gVisor come from pinned URLs with pinned checksums.
  - The PostgreSQL apt key is checked against a pinned fingerprint.
  - Every download is HTTPS only (TLS 1.2 or newer).
- **Secrets stay secret.**
  - Passwords and keys are read without echo; echo is turned off before the prompt appears, so an
    early paste doesn't show either.
  - They are kept in 0600 files in a private 0700 directory under `/run` (memory, not disk) only
    while the install runs, and never put on a command line, where other users could see them.
  - The settings file `/etc/oxarium/backend.env` is 0600 and owned by root.
  - The one-time setup token is removed once the admin account exists.
- **Fresh random secrets for every server:** the encryption key for stored secrets, the database
  role passwords and the setup token.
- **Nothing half-run.** The script runs only once it has been downloaded completely, and it asks
  for confirmation before it changes anything.

## How the platform runs

- **Least privilege for services.** The control plane runs as its own user, with no
  capabilities, a read-only system, a system-call filter and no new privileges. The full analytics
  service runs as another user, which only the control plane can reach, over a Unix socket.
- **Apps are isolated.** Each app runs in the gVisor sandbox by default, with:
  - its own namespaces and cgroup limits for memory, CPU and processes;
  - a seccomp profile and no new privileges;
  - a reduced capability set.
- **Databases are private.** Every database has its own roles with SCRAM passwords, is reached
  through the Postgres router, and is not published to the internet unless you open it.
- **Secrets at rest.** Environment variables and credentials are stored encrypted
  (XChaCha20-Poly1305, with key ids for rotation) in the control-plane database.
- **Sign-in protection.** The console throttles sign-in attempts per address and per account, asks
  for TOTP, checks CSRF, and keeps an audit log.

## Reporting a vulnerability

Please report security issues privately through GitHub's "Report a vulnerability" on this
repository, not in a public issue.
