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
- **Databases are private.** Every database has its own roles with SCRAM passwords and is reached
  through the Postgres router. It has no port on the internet: apps reach it inside the server, and
  you reach it with `oxa db tunnel`, which signs in at the console.
- **Secrets at rest.** Environment variables and credentials are stored encrypted
  (XChaCha20-Poly1305, with key ids for rotation) in the control-plane database.
- **Sign-in protection.** The console throttles sign-in attempts per address and per account, asks
  for TOTP, checks CSRF, and keeps an audit log.
- **One client cannot use up the server's memory.** Both routers count what a client makes them hold, together and per address, and
  refuse the rest before memory runs out. Their public checks attack them in 27 ways inside a 128 MiB limit while a normal
  client has to keep getting its answers.
- **Memory-safe code.** The control plane, the node agent and both routers are written in Rust, with `unsafe` refused by the
  compiler in our own code. Dependencies are pinned and checked for known vulnerabilities on every change.

## What it does not protect against

- **The loss of a server that has no bucket.** With one, the bucket and your recovery key bring the platform and its databases
  back, and nothing else does. [What to keep somewhere else](usage.md#if-the-server-is-lost)
- **Whoever is root on the server, or an owner of the workspace.** Both can read the data by design; the audit log shows what
  a person or an agent did through the console, the API or the CLI.
- **A flood of traffic larger than the server's network connection.** Put a CDN or a DDoS filter in front if you expect one.
- **Bugs in your own app.** The sandbox keeps them away from the server and from other apps, not from the app's own data.

Nobody outside the project has audited the code yet.

## Reporting a vulnerability

Please report security issues privately through GitHub's "Report a vulnerability" on this
repository, not in a public issue.
