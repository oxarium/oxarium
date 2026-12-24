# The recover gate

`.github/workflows/recover.yml`, by hand or on a push to `ci/recover*`. It proves two promises of the platform's
own backup: the first upgrade of a server installed before the backup existed makes the recovery key and the first
backup without anything else changing, and a lost server comes back from the bucket and the key alone.

## What runs

Two machines on one runner (`tests/one-server/vm.sh`, the second with `MACHINE=2`), the bucket on the runner as
well: Garage, the build that `oxarium-install --local-s3` uses (`bucket.sh`), reached by both machines as
`http://10.0.2.2:3900`. This build is a release of the dry runs (`tests/one-server/parts.sh`, the newest of the
pushed branch where a repository has one, else main), versioned `<from_version>-recover`.

1. The first machine gets the published release (`from_version`, from GitHub and GHCR as for everybody) with the
   bucket. On it: the admin with a second factor, a project with a secret variable, a database with 5000 rows,
   the app (`app/`: it answers the sha256 of its secret, the row count and a checksum over all rows), an end user
   with a password, an unused refresh token and a console session kept. A backup of the database is in the bucket.
2. `sh install.sh upgrade --yes` to this build, while the runner asks, as often as each may: the console's health,
   the signed-in console session, end-user sign-ins, admin sign-ins (one per second-factor step) and the app.
   Checked: the recovery key exists (root, 0600), with `--yes` the key is never printed but its command is named,
   the first platform backup is in the bucket, the dump made before the upgrade is gone, the timer runs, the app,
   the console and every sign-in answered all through, and nothing else changed (the console's view of the project, the names and hashes of
   `backend.env` and `node.env`, the units, what listens).
3. The key is read as somebody writes it down, a last backup is made, the machine is killed (no shutdown) and its
   disk is taken away.
4. The second machine has a provider's private network in 10.90.0.0/16, where the first one's platform had its own:
   the restored server has to take other ranges than the backup's. On it `sh install.sh restore --yes` is refused,
   leaving nothing, with a wrong key and with one changed byte in the newest object. Then the restore, timed from
   its start to the app's first answer and to its first answer with all its rows and its secret, asked with the CA
   that the first machine's clients trust. Checked after it: the CA is in its place for new clients, rows (count and checksum), the end user signs in and the old refresh token refreshes, the admin signs in, the
   old console session is refused, the secret.
5. The first machine starts again from its disk beside the second: within 10 minutes it finds that it is
   superseded, and it writes no backup after that.

`WORKDIR/recover/summary.md` has the checks and the times; the run's artifact keeps the logs. Secrets (the
recovery key, the bucket's key, the end user's password, tokens) stay in the work directory, never in the
artifact or the log.
