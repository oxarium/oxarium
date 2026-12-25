# Benchmarks

Measurements, not estimates, each with the way to repeat it. Everything here was measured in December 2026 on builds of the `main`
branches, on virtual machines that a [GitHub workflow](../tests/one-server/README.md) starts, fills and throws away. A
GitHub runner is not a fast machine, and two of them can differ by half: compare numbers only within one table.

Sizes are MiB (1 MiB = 1.049 MB).

## Memory: a 1 GB server in use

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/server-1gb-dark.svg">
  <img src="images/server-1gb-light.svg" alt="A 1 GB server in use: Oxarium 94 MiB, the website and its databases 206 MiB, Linux, sandboxes and the backup store 118 MiB, free 549 MiB">
</picture>

Debian 13 with 1 GB of memory, 2 vCPUs and no swap, installed with the default answers. On it runs one website that reads Postgres
on every page and sends an analytics event, with sign-in for its visitors. *Normal* is 35 requests a minute at random moments for 15 minutes.
*Load* is four clients that ask as fast as they get answers, for three minutes. *After* is the five minutes that follow.

| Oxarium's own services | Normal | Load | After |
| --- | ---: | ---: | ---: |
| Control plane: API, console, sign-in, payments, analytics | 20.3 | 20.4 | 20.6 |
| Its Postgres 18, all processes | 57.2 | 63.5 | 57.5 |
| Node agent | 7.0 | 7.0 | 7.0 |
| HTTP router | 4.9 | 5.4 | 5.5 |
| Postgres router | 4.3 | 4.3 | 4.4 |
| containerd: stops when nobody deploys | 0 | 0 | 0 |
| **Together** | **93.8** | **100.7** | **94.9** |

At its highest the platform took 106 MiB under load, and 127 MiB for the moments in which containerd ran right after the deployment.
Beside it on the same machine: the website in its sandbox 144, the databases (the site's and the one that holds the sign-in accounts) 62,
the runtime's helper processes 38, Debian itself 53, and Garage, which held the backups in this test, 33. The kernel never had less than
532 MiB to give away, and it killed nothing.

During the load the server answered 82,920 requests, all of them:

| Request | Answered | p50 | p95 |
| --- | ---: | ---: | ---: |
| API call with a token | 32,929 | 4 ms | 6 ms |
| Public settings of the console | 31,399 | 4 ms | 7 ms |
| Page of the website, reads Postgres | 10,918 | 13 ms | 20 ms |
| Page that opens a new database connection | 7,674 | 21 ms | 28 ms |

Memory is **PSS**, read from `/proc/<pid>/smaps_rollup` every five seconds: a page that several processes share is divided between them, so the
numbers add up. All processes of a service are counted.

The optional full analytics service adds about 45 MiB, Garage as the backup store on the same server about 33 MiB.

## Waking up

An app and its database that nobody uses are stopped. The first visitor after that waits until they run again, here measured over HTTPS from the
click to the whole page:

| What sleeps | Median | Slowest |
| --- | ---: | ---: |
| The app | 0.60 s | 0.68 s |
| The app and its database | 0.71 s | 0.76 s |

## Speed

A server with 2 GB of memory and 2 vCPUs. The clients are outside it, and each asks again as soon as it has its answer. Every cell is the median of five
rounds of 12 seconds: answers per second, then the median and the 99th percentile of the latency in milliseconds. No request was refused and
none failed. The CPU time is what the whole server spent on one answer with 60 clients, kernel included.

| | 10 clients | 60 clients | 600 clients | CPU per answer |
| --- | ---: | ---: | ---: | ---: |
| Query for one row through the Postgres router | 28,717 · 0.3 / 1.0 | 25,937 · 2.2 / 4.4 | 21,000 · 28 / 36 | 0.08 ms |
| API call with a token | 9,929 · 1.0 / 2.2 | 10,000 · 6.1 / 9.8 | 7,744 · 77 / 98 | 0.19 ms |
| Who is this user? (`getUser` of `supabase-js`) | 3,977 · 2.4 / 4.7 | 3,873 · 15 / 19 | 3,423 · 173 / 184 | 0.50 ms |
| A new HTTPS connection for every request | 2,612 · 2.0 / 4.8 | 3,494 · 11 / 21 | 2,938 · 118 / 227 | 0.56 ms |
| Renew a session | 1,135 · 8.2 / 17 | 1,101 · 51 / 78 | 1,098 · 535 / 585 | 1.6 ms |

Signing in with a password is slow on purpose: checking one costs about 15 ms of a core (Argon2id, 7 MiB, five passes). One client at a time gets
59 sign-ins per second, ten get 114. With more than that at once, the server answers `503` with a time to come back rather than let them pile up.

The 600 clients of the database share 20 connections to Postgres (`pgbench`, its built-in select, as the app's own login). `pgbench` runs on the
same two vCPUs as the database, so it takes part of them for itself, and its CPU time is in the 0.08 ms. Everything else goes through the HTTPS router, over connections that stay open except
where the table says otherwise.

## Next to other platforms

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/memory-platforms-dark.svg">
  <img src="images/memory-platforms-light.svg" alt="Memory a platform takes before anybody uses it, in MiB: Oxarium 69, CapRover 356, Dokploy 545, Coolify 937, Supabase (self-hosted) 1,730">
</picture>

Five self-hosted platforms before anybody uses them. Each was installed with its defaults, as its own documentation says, on a fresh Debian 13 machine
with 4 GB of memory and 2 vCPUs, three times on three machines. Then the machine was restarted, because a server runs for months after a restart and
not after an install, left alone for ten minutes and measured for ten more. The numbers are what the platform added to the fresh machine: the median, with
the lowest and the highest in brackets.

| | Memory after a restart, MiB | Right after the install, MiB | CPU at rest, % of one core | Disk, MiB | Processes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Oxarium | 69 (69–71) | 75 (74–76) | 0.3 | 1,011 (1,011–1,014) | 12 |
| Coolify | 937 (926–939) | 1,017 (1,011–1,032) | 10.1 (10.1–11.2) | 3,287 (3,286–3,289) | 65 |
| Dokploy | 545 (542–546) | 578 (571–578) | 0.7 (0.6–2.8) | 3,002 | 25 (25–26) |
| CapRover | 356 (349–360) | 390 (389–390) | 0.4 | 1,776 (1,775–1,776) | 18 |
| Supabase (self-hosted) | 1,730 (1,726–1,741) | 1,737 (1,728–1,750) | 15.4 (13.7–17.3) | 9,551 (9,500–9,581) | 71 (71–72) |

They are not the same kind of product. Coolify, Dokploy and CapRover run your apps, and sign-in, payments and analytics are apps that you add to them.
Supabase is a backend without a place for your app. Each line is what that project installs by default, and every one of them grows with what
you run on it.

Measured on 24 December 2026: Coolify 4.7.13, Dokploy 0.31.13, CapRover 1.17.0, Supabase's self-hosted setup of that day, and Oxarium as built that
day, a few commits before v0.1.0-rc.2. [How it is measured](../tests/compare/README.md), [the run](https://github.com/oxarium/oxarium/actions/runs/51516090311) with every image and
its version, and [the one of Oxarium](https://github.com/oxarium/oxarium/actions/runs/51550340777). Is something unfair? Please open an issue.

### Sign-in calls, next to Supabase

The same requests, as `supabase-js` sends them, to Oxarium and to self-hosted Supabase on two equal machines: Debian 13, 4 GB of memory, 2 vCPUs. They
take turns on one runner, and the processors of the one that waits are stopped. What a machine flushes reaches the runner's disk, so a commit costs what it
costs. Each cell is the median of three rounds of 10 seconds: answers per second, then the median and the 99th percentile of the latency in milliseconds.
None was refused.

| | Clients | Oxarium | Supabase | Supabase without its gateway |
| --- | ---: | ---: | ---: | ---: |
| Who is this user? (`getUser`) | 10 | 2,391 · 4.1 / 7.1 | 925 · 10 / 29 | 1,372 · 7.0 / 17 |
| | 60 | 2,351 · 25 / 31 | 928 · 61 / 149 | 1,366 · 42 / 92 |
| | 600 | 2,173 · 269 / 301 | 882 · 618 / 1,483 | 1,312 · 419 / 1,017 |
| Renew a session | 10 | 618 · 15 / 31 | 233 · 39 / 109 | 287 · 32 / 80 |
| | 60 | 619 · 92 / 179 | 233 · 242 / 498 | 286 · 199 / 404 |
| | 600 | 588 · 957 / 1,211 | 225 · 2,177 / 4,963 | 282 · 1,815 / 3,968 |
| Sign in with a password | 1 | 51 · 19 / 25 | 13 · 77 / 104 | 13 · 75 / 85 |
| | 10 | 101 · 97 / 132 | 23 · 399 / 828 | 25 · 378 / 702 |

Oxarium answers over HTTPS here. Supabase's setup has no TLS of its own, so its numbers leave that cost out. The last column goes straight to its
sign-in service, with everything but the database paused. A password sign-in is mostly the check of one hash, Argon2id (7 MiB, five passes) here and bcrypt
(cost 10) there: that line compares two choices more than two programs.

### Data calls, next to Supabase

The calls that `supabase-js` makes to a project's tables, from the same run: as one signed-in person, under row level security, on the same rows on both
machines (100,000 orders, 1,000 of them that person's). Before anything is measured, both have to give the same answers.

| | Clients | Oxarium | Supabase | Supabase without its gateway |
| --- | ---: | ---: | ---: | ---: |
| One order by its id | 10 | 3,450 · 2.8 / 5.2 | 1,463 · 6.4 / 16 | 2,382 · 4.0 / 8.9 |
| | 60 | 3,365 · 17 / 24 | 1,355 · 41 / 113 | 2,062 · 28 / 49 |
| | 600 | 2,877 · 204 / 229 | 1,322 · 436 / 839 | 1,961 · 299 / 490 |
| The 100 newest orders | 10 | 2,347 · 4.0 / 7.9 | 1,066 · 8.9 / 21 | 1,522 · 6.4 / 13 |
| | 60 | 2,280 · 26 / 33 | 981 · 57 / 253 | 1,353 · 43 / 139 |
| | 600 | 2,104 · 277 / 297 | 937 · 611 / 1,203 | 1,313 · 443 / 1,003 |
| The 20 newest, each with its customer | 10 | 2,636 · 3.6 / 6.9 | 993 · 9.6 / 22 | 1,422 · 6.8 / 14 |
| | 60 | 2,532 · 23 / 29 | 926 · 60 / 307 | 1,277 · 46 / 190 |
| | 600 | 2,372 · 246 / 267 | 843 · 637 / 1,750 | 1,219 · 479 / 846 |
| Insert a row | 10 | 1,780 · 5.4 / 11 | 1,282 · 7.4 / 17 | 1,969 · 4.9 / 11 |
| | 60 | 1,746 · 34 / 51 | 1,166 · 47 / 198 | 1,830 · 31 / 137 |
| | 600 | 1,663 · 348 / 392 | 1,099 · 519 / 1,041 | 1,660 · 348 / 587 |
| Insert 100 rows at once | 10 | 544 · 18 / 108 | 700 · 13 / 100 | 970 · 9.9 / 93 |
| | 60 | 531 · 106 / 274 | 654 · 80 / 420 | 875 · 60 / 334 |
| | 600 | 509 · 1,112 / 1,296 | 596 · 760 / 4,871 | 757 · 618 / 3,927 |
| Change a row by its id | 10 | 1,739 · 5.6 / 9.6 | 1,176 · 8.1 / 20 | 1,876 · 5.1 / 11 |
| | 60 | 1,679 · 35 / 91 | 1,070 · 51 / 278 | 1,648 · 34 / 367 |
| | 600 | 1,559 · 364 / 474 | 1,044 · 532 / 1,294 | 1,573 · 366 / 749 |
| Call a function | 10 | 3,358 · 2.9 / 5.3 | 1,368 · 6.9 / 17 | 2,117 · 4.5 / 9.6 |
| | 60 | 3,359 · 17 / 24 | 1,278 · 43 / 190 | 1,953 · 29 / 88 |
| | 600 | 3,119 · 185 / 214 | 1,193 · 461 / 1,109 | 1,824 · 322 / 439 |

Oxarium's numbers are those of the whole way: HTTPS at its edge, its Data API, its Postgres router, the project's database. The last column goes straight to
PostgREST, with everything but the database paused. With 60 clients, one order by its id takes 0.55 ms of the whole server's processor time here and 1.40 ms
there, 0.86 ms without the gateway.

Supabase is ahead where 100 rows are inserted at once, and the cause is the backup. Oxarium archives every change of a project's database, compressed and
encrypted, in this test to a store on the same server; Supabase's setup keeps no archive. Packing and storing it takes between half as much and as much
of the processor as the insert itself. With the archive off, in [another run](https://github.com/oxarium/oxarium/actions/runs/51718673245), the same call was
answered 1,698, 1,423 and 1,505 times per second with 10, 60 and 600 clients, and by Supabase 1,090, 1,013 and 838 times.

Both tables were measured on 25 December 2026 with Supabase Auth 2.200.0, PostgREST 14.18 and Postgres 17.6 there, and Oxarium as built that day on the way to
v0.1.0-rc.4, with Postgres 18.7. [How it is measured](../tests/compare/README.md#by-speed-against-self-hosted-supabase), [the
run](https://github.com/oxarium/oxarium/actions/runs/51714802795).

## Installing

The published v0.1.0-rc.2, installed by the line of its release page on a fresh machine with 1 GB of memory and 2 vCPU, everything from the
internet:

| System | From the first question to the last line |
| --- | ---: |
| [Debian 13](https://github.com/oxarium/oxarium/actions/runs/51579820442) | 88 s |
| [Ubuntu 24.04](https://github.com/oxarium/oxarium/actions/runs/51579830258) | 94 s |
| [Ubuntu 22.04](https://github.com/oxarium/oxarium/actions/runs/51579850259) | 102 s |
| [Debian 12](https://github.com/oxarium/oxarium/actions/runs/51579840449) | 156 s |

Another `apt` held the package lock for the first 45 seconds, as on a server that has just been created. At the last line the console answers
with its certificate, here from a test CA instead of Let's Encrypt.

## Changes without interruption

A client asked for the console's health page through the server's HTTPS address every 100 ms while the platform changed:

| Change | Requests | Failed |
| --- | ---: | ---: |
| `sh install.sh upgrade` (control plane, node agent and analytics replaced) | 93 | 0 |
| `oxarium-install rollback` | 77 | 0 |
| Postgres router replaced, a new database connection every 100 ms | 573 | 0 |

The control plane's listening sockets belong to systemd: during a restart, new connections wait in the kernel's queue. The node agent restarts
without touching running apps, databases or routers. A new version of a router starts beside the old one, on the same port.

## Backups and restore

A database with 1,000 rows, then more rows after its backup:

| | Result |
| --- | --- |
| Backup on request | listed after 10 s, 4.5 MB in the bucket |
| Restore of that backup into a new database | ready after 94 s, with exactly the 1,000 rows of the backup |
| Restore to a point in time | ready after 43 to 61 s, with exactly the rows written before that moment |
| How far behind the write-ahead log may be | five minutes: it is sent when a segment is full, and at the latest every 300 s |

## Repeat it

- **On your own server:** `sh install.sh status` shows the memory of each service. For PSS, add up the `Pss:` lines of `/proc/<pid>/smaps_rollup`
  over the processes of a service, as root.
- **Everything else:** fork this repository and run the [one-server](../.github/workflows/one-server.yml) or the [compare](../.github/workflows/compare.yml)
  workflow. [tests/one-server](../tests/one-server/README.md) and [tests/compare](../tests/compare/README.md) explain them.
