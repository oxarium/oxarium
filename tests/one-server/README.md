# One server with 1 GiB

The workflow `one-server` (`.github/workflows/one-server.yml`, run by hand) installs Oxarium on a
fresh virtual machine with 1 GiB of memory and measures how much of it every platform service
uses while a small site runs on it. It is also the fresh-install gate of a release: if
`install.sh` fails, the run fails and prints the installer's output.

## The machine

- A real virtual machine, not a container: QEMU with KVM on the GitHub runner, 1024 MiB, 2 vCPU,
  a 20 GB disk, no swap (`vm.sh`). The inputs `memory_mb` and `cpus` change the size; the target
  is a server with 1024 MiB.
- The official Debian 13 cloud image from a dated folder of `cloud.debian.org`, checked against
  its SHA-512 before it boots. The input `os` takes instead Debian 12 (the same way), or Ubuntu
  24.04 or 22.04 (a dated release folder of `cloud-images.ubuntu.com`, its SHA-256). Debian 13
  is the one measured; the others are there to show that the install and the checks pass.
- A NoCloud seed adds a throwaway SSH key for this run and nothing else.
- The machine reaches the runner's loopback as `10.0.2.2` (QEMU user networking). The runner
  reaches the machine's SSH, and its HTTPS edge on ports 443 and 80, through forwarded ports on
  `127.0.0.1`.
- The site's traffic takes another way: a second network card, a tap device of the runner (`card.sh`), that
  leads to the machine's own address. The forwarded ports go through QEMU's own TCP, which repeats a lost SYN
  only after 6 s; from kernel to kernel, a request that is slow, cut or lost says something about the server.
- Every part of a run reaches the machine's names at one address (`site.sh`). QEMU makes connections to
  `127.0.0.1` and to a public address come from one sender in the machine: two at a time with the same source
  port are one connection there, and one of them is cut or gets no answer.
- How people reach it: a domain of its own (`one-server.test`), or with words in the input `trouble`
  `address` (no domain, the console at the machine's address) or `nip` (a nip.io name of that address).
  Then the machine has a public address on its network card, as on most providers; with `nat` it has only
  a private one behind it, as on AWS. The public address is one for documentation (203.0.113.0/24) that
  the runner holds for the machine.

## The parts

The parts come from the `release` workflows of the component repositories, run by hand on their
`main` branch (`parts.sh`). Those dry runs publish nothing and keep their files as workflow
artifacts. By default the newest successful dry run of each repository is used; the inputs of
the workflow take run ids instead, also of a dry run on a `ci/` branch to try a change before it
is on `main` (the report then names the branch). Every file is checked against its `SHA256SUMS`.

| Part | From |
| --- | --- |
| Control plane, self-host build, and the Data API's service (`oxa-data`) | `oxarium/backend` |
| Node agent and containerd | `oxarium/node` |
| Postgres router | `oxarium/router` |
| HTTP router | `oxarium/http-router` |
| Console | `oxarium/dashboard` |
| `oxa`, the CLI (Linux, x86-64) | `oxarium/cli` |

A real server pulls its images from GHCR. Here they are built in the run from the same bytes
and pulled by the machine from a registry that listens only on the runner's loopback:

- the routers: the last stage of each repository's own `Dockerfile` at the dry run's commit,
  with the dry run's binary in place of the build stage;
- `oxa-data`: the same from the backend's `data/Dockerfile` (a dry run from before it has none, and
  then the server has no Data API to switch on);
- Postgres: `images/postgres` of `oxarium/node` at the node dry run's commit;
- what builds projects from Git, and what serves those that are files only: the images that the node's dry run
  has kept (one from before 0.2 has none, and then the server builds nothing itself).

The summary prints the digest of each image. The release is assembled with node's
`dist/selfhost/make-release.sh`, as a tag does.

## The install (the gate)

The machine installs as a user does, timed with the download (`gate.sh`):

```sh
curl -fsSL "$URL/releases/latest/download/install.sh" | sudo env OXARIUM_RELEASES_URL="$URL" … sh -s -- --yes
```

The release is packed by the release workflow's own script (`release/package.sh`) and served by the
runner as GitHub serves a release (`release_server.py`: `/releases/latest` redirects to the tag,
`/releases/download/v<version>/…`), over HTTPS with a certificate of a throwaway CA that the machine
trusts in `/usr/local/share/ca-certificates`. `--yes` cannot default two answers, and one it does:

| Answer | Here | Why |
| --- | --- | --- |
| Domain | `one-server.test` | The machine has no public name. |
| Certificates | the installer's own self-signed CA | Let's Encrypt needs a name it can reach. The runner checks every certificate against that CA. |
| Backups | none given: the server's own storage | What a server has whose owner only presses Enter. It is listed apart, not in the total. |

The admin account comes from `OXARIUM_ADMIN_*`, with a random password kept only in the run.
The registry is passed with `--insecure-registry 10.0.2.2:5000`, so only those pulls use plain
HTTP.

Before the real install, four installs must be refused and leave nothing behind (no unit, user or
directory): a package with one changed byte, a `SHA256SUMS` that does not list the package, an
`install.sh` cut off in the middle, and the real one on a machine with a `docker.service`.

During the install the machine writes its available memory and what all its tmpfs hold once a
second: the report has the lowest available memory and the most tmpfs held, and the run fails when
tmpfs grew by more than 10 MB (the release belongs on the disk, `/var/tmp`).

After the site is deployed and before the phases, the machine restarts (`measure.sh`): the console,
the site and its database must come back by themselves within 90 s, and transparent huge pages must
still be `[madvise]`. Then, as a user would see it, the owner asks the console for a backup of the
site's database: it must be listed with an end after the boot within 120 s (the server's own
storage is back too), or the run is red with the storage's journal. Every memory number is from after
that restart, a server's everyday state. The measurement is judged whenever it was reported, and
the uninstall runs whenever the install went through, whatever the steps between said.

At the very end `install.sh uninstall --purge` runs (`uninstall.sh`), while containerd rests. No
process, unit, file, mount, network link, firewall table or user of Oxarium may be left, nor a
working directory of the installers (`/var/tmp/oxarium-install.*`, `/run/oxarium-setup.*`).

**One setting differs from an install by hand:** mail is written to files on the machine
(`MAIL_DIR`, the control plane's own option for tests) instead of being sent. The sign-in phase
reads its codes from there over SSH. Nothing else is switched off or loosened for the
measurement.

## The site

The admin account signs in with a second factor (TOTP), as the API requires before it creates
anything (`drive.py setup`). It then creates one project with:

- a database;
- a web app (`site/`) that reads the database on every page and loads the analytics script;
- analytics on;
- end-user sign-in on (an emailed code, open sign-up);
- an API token for the token calls.

All traffic comes from the runner, through the machine's HTTPS edge only.

Before anything is measured, each page of the site is opened once (`drive.py check`), and the site's
server side calls its own project's API by its public name, which leads back to the same machine
(`/own-api`). When one does not answer within half a minute, the run ends there: it prints the site's own reason, and
`services.log` in the artifact holds the newest log lines of the node agent, the routers and the
control plane.

## The phases

The sampler (`pss.py`) runs on the machine as root. Every 5 seconds it adds up the `Pss:` of
`/proc/<pid>/smaps_rollup` for all processes of each service.

| Phase | Length | Traffic |
| --- | --- | --- |
| quiet | 10 min | none |
| normal | 15 min | 35 requests a minute at random moments: page views that read the database and send their analytics event, an end-user sign-in every 2 minutes (four visitors in turn, as the control plane sends at most five codes an hour to one address; the first visit of each is a sign-up), an API call with the token about every 90 seconds |
| load | 3 min | four clients in a loop, each waiting for its answer: the console's `/v1/meta`, an API call with the token, a page of the app, and a page that opens a new database connection for each request through the Postgres router |
| after | 5 min | none |
| wake | 10 first visits, about 2 min each | the app and its database sleep after a minute without use. Each visit comes when both are asleep, in turn to a page that needs the app only and to one that reads the database |

The Postgres router is never published outside the machine, so the load reaches it through the
app. All traffic comes from one address, so in `load` the edge keeps only the first 60 analytics
events a minute and drops the rest, as it does for any visitor.

**No request may fail**, in any phase: one of a hundred thousand is somebody's page that did not come. Each
that does is in the summary with its times and its error, and the run ends red. While a request waits longer
than 5 s, how the connections stand on the machine and on the runner is written to `stuck/`: it shows which
leg of the way it hangs on.

Before and after each phase the machine is asked what it has counted about connections (`pss.py --net`): the
kernel's TCP counters, as `nstat` has them, the firewall's table of connections and what its rules dropped, the
sockets on 443 by state, packets dropped at network cards, and the HTTP router's `/healthz`. The summary has what
grew in each phase. An app's answer that the table does not know as one is dropped by the rule "instances may not
open connections to the node": the visitor waits, and that row says why.

## The result

The job summary has a table of the mean and highest PSS per service and phase, with the
platform total and the targets beside them. It also gives the number of control-plane Postgres
processes per phase. The targets fail nothing:

- all platform services together: under 100 MB;
- the control plane: under 10 MB;
- every other Rust service: under 10 MB.

A second table splits each service's PSS in `normal` into its parts from `smaps_rollup`:

- `Pss_Anon`: heap and stacks, which stay;
- `Pss_File`: program code and other mapped files, which the kernel can drop and read again;
- `Pss_Shmem`: shared memory, such as Postgres' shared buffers.

Another one splits the control-plane Postgres by what its processes do: its own (checkpointer,
walwriter, ...) and the connections of the control plane. After the phases each connection also
writes to Postgres' log what its memory is for (`pg_log_backend_memory_contexts`); `pg_memory.py`
adds that up by kind: the catalog cache, prepared statements, the session's own.

A third table times the first visits of `wake`, from the runner's request to the whole answer.
With the idle stop of containerd on, a visit waits until containerd is stopped too, so its time
includes the start of containerd; the node agent's own time for that start is listed below.

**When the run is red after the install:** a phase in which a request failed is no measurement. The
run ends red, after the report and the upload, when:

- any request failed, in `normal`, `load` or `wake`, or was still without its answer at the end of its phase;
- something did not fall asleep in `wake`;
- the kernel killed a process for memory at any time;
- or a service fell over and came back, even if no request failed: the control plane, its Postgres, the node
  agent and both routers have to be the same processes from the first sample to the last, and systemd must not
  have started any other service of the platform again by itself.

**Counted** (the platform): the control plane, its Postgres (all its processes), containerd, the
node agent, and both routers.

**Listed apart:** the backups' storage, the user's app, the databases (the app's, and the Workspace DB of
sign-in), the runtime shims, the system (systemd, journald, sshd, ...) and the sampler itself.

The artifact `one-server-<run id>` holds:

- `result.json`: every number, the commit and run of every part, and the image digests;
- the raw samples (`pss.jsonl`), and the phases with their request counts, the requests that failed and
  what the machine had counted before and after (`phases.jsonl`);
- how the connections stood while a request waited longer than 5 s (`stuck/`, only when one did);
- the node agent's log lines about sleeping and waking (`wakes.log`);
- what the control-plane Postgres' connections hold (`pg-memory.json`);
- the installer's output.

## The registry on the server

After the measurement, so that it measures nothing of it (`registry.sh`, `registry.py`), as
`self-host.md` "The registry on the server" asks:

- `oxa deploy` from the runner, with no flag, as a user does: it builds the app of `registry-app/`
  (a layer of `layer_mb` MiB of random bytes, 300 by default) and pushes it through the server's own
  edge, with `OXA_CA_FILE` and Docker's `certs.d` trusting the server's CA. The page must answer.
- Pushes by whoever may not: nobody, a read-only token, a token pinned to another project and a token
  of another workspace, each through the token service, the registry and `docker push`; and the
  registry token of another workspace's own project, used on this project's repository. All refused;
  the project's deploy token, the control, may push.
- The registry's memory: nothing of it runs from 120 s after the last request.
- The first request after a rest: `GET /v2/` cold and warm three times each, and a small push cold and
  warm. The difference is what the first push after a rest waits.
- A collection: two deployments that differ in one layer, retention set to one deployment for the
  test, then the night's collection: the layer only the first used is gone, the second's are not.
- A short disk (87 % of the volumes' file system): the token service answers a push with `507`,
  `oxa deploy` says so before it builds, and the app keeps answering.
- The deploy action (`oxarium/cli`'s `deploy-action/deploy.sh` of the commit the CLI was built from),
  with the variables GitHub gives it, the built `oxa` and a token as `docs/usage.md` describes: a push
  to production is held (`status=held`, exit 0) until the owner approves, then the page answers; a
  push to `staging` is `ready` without approval at its own address; a pull request gets a preview
  at the address in the outputs, and when it is closed the preview is deleted and its host answers
  `404`.

Results: `registry.json` and `registry/`. The tokens stay in `registry-secrets.json` on the runner.

## What listens where

Then, with an app, its database and the registry in use (`ports.sh`, `ports.py`):

- the machine's listening sockets (`ss -Hltnup`), and those not on loopback as a table that says
  which the machine brings itself (ssh, the DHCP client, a time client) and which are Oxarium's, and
  what the scans saw of each;
- from outside, every TCP port of the machine's own address and of its second network card, and of
  its IPv6 addresses there: only 22, 80 and 443 may be open. The runner reaches the machine through
  that card (vm.sh, `SCAN_NET`) as another machine on its network would; the user network only
  forwards three ports and would show nothing;
- from outside, the UDP ports that `ss` lists on wide addresses (`open`, `open|filtered` or `closed`):
  none of Oxarium's may be `open`. WireGuard's 51820 looks `open|filtered`: it answers no stranger;
- from inside the app's sandbox, every listening TCP port of the machine on its address and on the
  sandbox's gateway, the services the gate names (8080, 8081, 5432, 5050, 3903, 8443) and
  169.254.169.254: none may answer, except the database's router, `web.internal` (the app itself,
  through the internal listener) and 80 and 443 on the machine's address (a project's API, the
  sign-in hosts and the console, as from outside), which must.

Results: `ports/`. A wrong answer ends the run red.

## Many projects

With the input `projects` the run measures no memory phases. It makes that many projects one after
the other, each with a database and the site's app at their default size and default sleep, visits
each one as soon as it is live, and then all of them in turn three times (`many.py`, `many.sh`).
Most of them do not fit into the memory at the same time: the node agent puts the one to sleep that
has been idle longest. The run is red when a project is refused, when a first visit fails, or when
the kernel ended something for memory. The summary has the time of the first visits, asleep and
awake, and the lowest memory available.

## The install as a person does it

With the input `real` the run does not use `gate.sh` and measures no memory phases (`real.sh`,
`real.py`; what both install scripts need is in `common.sh`). It installs as somebody does on a fresh
server:

- **Let's Encrypt**, played by Pebble on the runner (the digest `oxarium/backend` pins for its
  tests) with pebble-challtestsrv as its DNS: every name resolves to the runner's loopback, where
  the machine's port 80 is forwarded, so Pebble's HTTP-01 reaches the machine's edge. The installer
  gets Pebble's directory and the CA of Pebble's own HTTPS (`--acme-directory`, `--acme-ca-file`).
- **A locale that does not exist**: `LANG=de_DE.UTF-8` in `/etc/default/locale`, not generated,
  and `LC_CTYPE=UTF-8` in the installer's environment, as ssh passes a laptop's.
- **A firewall on**: ufw with SSH allowed (or iptables, or nftables: `trouble` below). The first try
  must be refused for it before any question, leaving nothing behind; then the commands that it printed
  are run as printed (the indented lines after `Let Oxarium through`).
- **apt busy**: a process holds dpkg's and apt's locks (fcntl, as apt does) for 45 s from the start
  of the install; the installer has to wait and say so.
- **Typed answers**: `curl … | sudo sh` over `ssh -tt`, the questions answered in a terminal. With
  `address` an e-mail address and a password are typed, and everything else is Enter; otherwise the way
  in, the account, and yes to what is optional, with the first answer to each. Both keep the backups on the server.

Then the first hour (`first-hour.mjs`, through `console.sh`): somebody with an app on their laptop
(`first-hour-app/`) who has never seen the console signs in, sets the second factor, makes a project,
deploys the app with the line the project page shows, approves it and opens it at its address, gives it
a database that it uses, turns on sign-in for its users, adds a domain of their own (a nip.io name of
the server's address) and looks for where the backups are; and on a server without mail, invites somebody.
The browser does only what the page offers; the laptop's shell runs exactly the lines the console
copies. What the console does not say is a dead end, and where somebody would look elsewhere the step
goes on with help from outside, named as such; a step that cannot be done fails the run. Each step's
page, what stands out on it, its clicks, the lines and their answers, and what it says about mail and
backups that are not set up are in `console/first-hour/steps.md` (and `real/first-hour.md`), with a
picture at 1440 and at 390 px. The laptop (`laptop/`, its stored token) is never uploaded.

Then, as the dashboard's own browser tests run against made-up data, the console in a browser, the
runner's Chrome (`console.sh`, `console.mjs`): with the site running, every page that the console
links to. An uncaught error, an error in the browser's console, an answer
of 500 or more, a page without its heading, one that the server does not have or one that keeps loading
is wrong. Results and pictures, light and dark, in `console/`; the lines `layout:` name what stands on
the page's paper instead of a card, or against a card's edge.

The installer's last lines must say that the console has its certificate; the console, the
site's app (`site.sh`) and the workspace's sign-in host must each serve a certificate for exactly
their name that verifies against Pebble's root, the app's and the sign-in host's within 5 minutes;
the app reaches the internet (`/internet` of the site's app), its database and its own project's API
(`/own-api`: at the server's address, and by the name alone) with the firewall on, a line that it prints
is in the console's logs within four minutes (`check.py`, while a browser looks at the Logs page as somebody who waits
for it, `console.mjs first-line`), its network has the
packet size of the server's way out (the input `mtu`, e.g. 1450, else 1500); the platform's database is
`UTF8` with `C.UTF-8`; the firewall still refuses the rest. After a restart of the machine all of it
again. With `address` the console's certificate is one for the address, which lives for six days: the next
one has to be due at half of that, and asked for early it has to reach the edge without a refused visit.
Results in `real/` with the installer's output and what the services wrote (`server.log`), which must hold no
password, key or token; the summary has how long each certificate took.

After an install with only Enter the server keeps its backups itself, and a bucket comes later (`later.py`).
Before it, with nothing done: the settings say that the backups are on this server and go back 3 days, both
databases have a first backup and are healthy, a line that the app prints is in the console's logs, the database
comes back in a preview as it was at a moment (what was written before it is there, what came after is not; once
deleted it is gone within 20 s, the row it got last in its archive), and
the platform backs itself up there too. Nobody outside reaches that storage, so the links to files lead through the
console: a backup as a file and each file of the workspace's export are opened from the runner. Then
`oxa settings storage`, typed in a terminal on the runner, stores a bucket (Garage on the runner, as in
`tests/recover`), and nobody does anything else: both databases have to have a first backup there, be healthy and go
back 7 days, a line that the app prints has to show in the console's logs, a row written now has to be in a preview
restored from a full backup, the platform has to back itself up, and a link from before the bucket came still opens
its file. At the end the disk is almost full for a while: the site's database takes no writes then, and has to take them
again as soon as there is room, from a site that is asked all the time. The summary has the seconds of each.

With the input `published`, a version, the machine installs that release from GitHub by the line of its page, and pulls its
images from GHCR without a login, as everybody does. Only the certificates still come from Pebble.

The input `trouble` also names what is not right on the server, one word or more:

- `dns-late`: the names lead nowhere until the install is over, as a DNS record that is not right yet. The install has to
  finish all the same and say that there is no certificate and why; then the names are put right, and
  `oxarium-install certificates --retry`, as its last lines say, has to bring the console's within 90 s.
- `private-net`: the server is also in a private network of its provider, 10.90.0.0/16, the range that the platform's own
  network takes when it is free. The platform has to take other ranges, and the other machine there still answers.
- `iptables`: instead of ufw, iptables with the rules of Oracle Cloud's Ubuntu images: SSH, and the rest refused.
- `nftables`: instead of ufw, an `/etc/nftables.conf` whose chains drop what they do not name. After the install it is
  reloaded, which begins with `flush ruleset` and deletes the platform's rules too: they have to be back at once.

- `sandboxes`: no trouble, but what a server without a certificate for all names does for ports of sandboxes
  (`sandbox_names.py`; 2048 MB): the first one waits for a certificate with fifty names, each of which the CA asks for on port
  80; the next fifty are ordered when ten are left; a certificate goes with the last sandbox that has a name out of it.

And one word for what comes later on every server that was installed without a domain:

- `move`: after all of the above `oxarium-install domain` gives the server a domain, in place, and then the names
  back that it had (`move.py`; `names.py` is the DNS meanwhile). Names that lead nowhere or to another server are refused
  before anything changes; when the control plane does not take the new ones, the names before come back by themselves.
  Then for real, typed in a terminal, with people at the old names all the while: the console, every sign-in, a
  signed-in user and the app may not miss one answer. Afterwards the certificates of the new names, sessions and
  tokens from before, an app from the server's own registry and one with a database have to work at the new names;
  a page opened at an old name leads to the new one, and what programs call there is answered as before.

## Comparing by speed

With the input `compare` the run measures no memory phases. It compares variants of the installed
server by speed (`speed.sh`, `speed.py`): other builds of the control plane, other settings of it and
of its Postgres. The variants take turns on the same machine, round after round, so a slow minute of
the runner meets all of them. For each kind of request and 10, 60 and 600 clients the report has:

- answers per second, with the range of the rounds;
- the median, 95th and 99th percentile of the latency;
- the CPU time that one answer costs in each service, which says the most on a shared runner;
- what stood in the way: threads that a used-up CPU cap held back, TCP timeouts, dropped connections;
- what is slower than the first variant: by more than 3 % in the median of the rounds (10 % for the
  99th percentile), and worse than the first variant's own worst round.

The requests come over a second network card between the runner and the machine: the forwarded ports
above go through QEMU's own TCP, and with 600 connections that is what would be measured. The
Postgres router is measured with `pgbench` on the machine itself, as the app's own login.

For example, the installed control plane against another dry run of it, and ten connections to its
Postgres instead of five:

```json
{"rounds": 3, "seconds": 12, "clients": [10, 60, 600], "workloads": ["api", "user"],
 "variants": [{"name": "as installed"},
              {"name": "another build", "backend_run": "<run id>"},
              {"name": "ten connections", "env": {"DB_MAX_CONNECTIONS": "10"}}]}
```

`"cpu_caps": false` takes the CPU caps off both routers, the databases and the app, and
`"track_edge": false` keeps connections to the edge out of the firewall's table of connections, and
`"sysctl": {…}` sets the machine's kernel. `"db_memory_mb"` is the user databases' memory limit; with
`"database_scale": 45` beside `rounds` their tables are larger than what a small one may keep in memory.

## Repeating it

Run the workflow from the Actions tab. It needs no secrets: the parts are downloaded with the
run's own read-only token.

- To compare two builds, pass their dry-run ids as inputs.
- The installer lets the node agent stop an idle containerd after 60 s. To measure another time,
  set `containerd_idle_stop` to a number of seconds, or to 0 for never.
- To see how much of its program code each service needs in memory, set `drop_code` to 1: after the
  phases the code is dropped once (`pss.py --page-out`) and the normal traffic runs again. With 2 the
  kernel then maps only the pages that run, not the 64 KiB around them: the code that is really used,
  which a better order of the functions could come near to.
- To see what the prepared statements of the control plane's connections cost, set
  `statement_cache` to the number that each may keep (the default is the backend's own). What the
  connections themselves cost shows with `db_connections`, the most that it may open.
- Two settings of the control-plane Postgres can be tried: `pg_shared_buffers_mb`, and `pg_malloc_kib`,
  the size from which freed memory goes back to the kernel at once.
- To try a change of the workflow, shorten the phases with `phase_seconds`, for example
  `60 180 30 60`, and set `wake_visits` to 2 (or 0 for none). A short run is no measurement.
