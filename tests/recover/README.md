# The recover gate

`.github/workflows/recover.yml`, by hand or on a push to `ci/recover*`. It proves two promises of the platform's
own backup: the first upgrade of a server installed before the backup existed makes the recovery key and the first
backup without anything else changing, and a lost server comes back from the bucket and the key alone, also where it
has another address or gets a domain.

## What runs

Two machines on one runner (`tests/one-server/vm.sh`, the second with `MACHINE=2`), the bucket on the runner as
well: Garage, the build that `oxarium-install --local-s3` uses (`bucket.sh`), reached by both machines as
`http://10.0.2.2:3900`. This build is a release of the dry runs (`tests/one-server/parts.sh`, the newest of the
pushed branch where a repository has one, else main), versioned `<from_version>-recover` or `release_version`. With `to_version` a published
release takes its place everywhere, from GitHub and GHCR as for everybody, and the upgrade is the line of its release
notes, typed at a terminal.

On the first machine there is always the same: the admin with a second factor, a project with a secret variable, a
database with 5000 rows, the app (`app/`: it answers the sha256 of its secret, the row count and a checksum over all
rows), an end user with a password, an unused refresh token and a console session kept, a backup of both databases in
the bucket. Once the machine has this build, the Data API is switched on, a table made that anybody may use, and a row
written and read over it with the project's public key. Every restore is timed from its start until the app has
answered, has answered with all its rows and its secret, and the end user has signed in. Checked after it: rows (count
and checksum), the secret, the end user signs in and the old refresh token refreshes, the admin signs in, the old
console session is refused, the app has its project's issuer under the names that the server has now, and the Data API
answers with its row, without being switched on again.

**A server at a domain**

1. The first machine gets the published release (`from_version`, from GitHub and GHCR as for everybody).
2. `sh install.sh upgrade --yes` to this build, while the runner asks, as often as each may: the console's health,
   the signed-in console session, end-user sign-ins, admin sign-ins (one per second-factor step) and the app; and a
   signed-in end user asks without a pause, so that a request is under way whenever a part is replaced.
   Checked: the recovery key exists (root, 0600); coming from 0.1.0-rc.2, which had none, the upgrade names the command
   that prints it (at a terminal it shows the key, once), and coming from a later release, or on a server without a bucket
   elsewhere, it says nothing about it;
   the first platform backup is in the bucket, the dump made before the upgrade is gone, the timer runs, the app,
   the console and every sign-in answered all through (one request of the signed-in end user is let through when it
   comes from an old release's HTTP router: a `502` of 0.1.0-rc.2, which can lose one GET while the control plane is
   replaced, or a connection that 0.1.0-rc.3 closed at once, before it had read the request), and nothing else
   changed (the console's view of the project, the names and a hash of the settings in
   `backend.env` and `node.env`, the units, what listens). What the Data API needs is new to a release from before it
   and checked by itself: its image, `DATA_ADDR`, and the two listeners on the overlay address. So are the three
   variables that tell an app its environment's addresses since 0.1.0-rc.4: a project from before gets them.
   So is the database router's port that has TLS, since 0.3.0: it is on the overlay address, and nowhere else.
   An app that started before 0.2.0 still has the address of the sign-in pages as its issuer: the console shows it as
   behind, and a restart gives it its project's.
3. The key is read as somebody writes it down, a last backup is made, the machine is killed (no shutdown) and its
   disk is taken away.
4. The second machine has a provider's private network in 10.90.0.0/16, where the first one's platform had its own:
   the restored server has to take other ranges than the backup's. On it `sh install.sh restore --yes` is refused,
   leaving nothing, with a wrong key and with one changed byte in the newest object. Then the restore, asked with the
   CA that the first machine's clients trust, which has to be in its place for new clients too.
5. The first machine starts again from its disk beside the second: within 10 minutes it finds that it is
   superseded, and it writes no backup after that.

**A server at its address, without a domain**

1. The first machine is 203.0.113.5 and gets this build with its address as the answer to how people reach it: the
   console is there, the app below `203-0-113-5.nip.io`. It is lost in the same way.
2. The second machine is 203.0.113.9. The restore is given no names: the console and the app have to be at the new
   address and below its nip.io name, and nobody at the old ones.
3. Then this server moves to a domain: a last backup, `uninstall --purge`, and the same restore with
   `-- --domain moved.test`.

**The same two, with the backups on the server itself**

The first machine is installed with `OXARIUM_S3=local`: at a domain that is the published release, before 0.1.0-rc.4 with
a Garage, which the upgrade has to leave as it is; at its address this build with its own storage. `oxarium-install status` has to say
what the backups take, and the console where they are and for how many days. Then the bucket is stored as an operator
does it (`PUT /v1/instance/settings/storage`) and nobody does anything else: both databases have to have a backup there.
Eight days later, as far as the backups tell, everything has to be gone from the storage on the server, and the
databases to go on in the bucket. In Garage, where the test cannot make the objects older, nothing may be gone.
From there on the server is lost and comes back like the two above.

**A server at a domain without a bucket**

Nothing is lost here. The published release is installed by somebody who skips the backups. 0.1.0-rc.2 leaves the
databases, the apps' sign-in and billing off for it, and `sh install.sh upgrade --yes` to this build has to bring them
without a question; with a later release, which has them, there is a project with a database already, without backups.
After the upgrade the server keeps its backups itself, and the upgrade says so when it brought that: with nothing done both databases have a
first backup, are healthy and go back 3 days, a line that the app prints is in the logs, the database comes back in a
preview as it was at a moment, and `oxarium-install status` says what the backups take (`tests/one-server/later.py here`).
Coming from a later release than 0.1.0-rc.2, the server then goes back to it with `oxarium-install rollback`: it has to
start with the storage's lines in `backend.env`, the app to answer, and no changes of the databases to pile up. Forward
again, the databases have to begin with a new backup by themselves if that release kept none, and to go on with theirs
if it did. Last it goes back once more and is upgraded by the
installer it has (`oxarium-install upgrade`, that of the release before), which leaves out what that one does not know: the
line of the release's notes has to add it, with the way back kept.

`WORKDIR/recover/summary.md` has the checks and the times; the run's artifact keeps the logs, also what the services
wrote on each machine (`server-*.log`), which must hold no password, key or token. Secrets (the recovery key, the
bucket's key, the end user's password, tokens) stay in the work directory, never in the artifact or the log.
