# Benchmarks

Measurements, not estimates, each with the way to repeat it. Everything here was measured in December 2026 on builds of the `main`
branches, on virtual machines that a [GitHub workflow](../tests/one-server/README.md) starts, fills and throws away. A
GitHub runner is not a fast machine, and two of them can differ by half: compare numbers only within one table.

Sizes are MiB (1 MiB = 1.049 MB).

## Memory: a 1 GB server in use

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/server-1gb-dark.svg">
  <img src="images/server-1gb-light.svg" alt="A 1 GB server in use: Oxarium 104 MiB, the website and its databases 226 MiB, Linux and sandboxes 91 MiB, free 546 MiB">
</picture>

Debian 13 with 1 GB of memory, 2 vCPUs and no swap, installed with the default answers. On it runs one website that reads Postgres
on every page and sends an analytics event, with sign-in for its visitors. *Normal* is 35 requests a minute at random moments for 15 minutes.
*Load* is four clients that ask as fast as they get answers, for three minutes. *After* is the five minutes that follow.

| Oxarium's own services | Normal | Load | After |
| --- | ---: | ---: | ---: |
| Control plane: API, console, sign-in, payments, analytics | 25.8 | 24.8 | 25.9 |
| Its Postgres 18, all processes | 59.8 | 68.0 | 62.5 |
| Node agent | 8.3 | 8.4 | 8.4 |
| HTTP router | 4.9 | 5.5 | 5.6 |
| Postgres router | 4.5 | 4.5 | 4.5 |
| Backup storage: stops when nothing is written | 0.9 | 2.6 | 1.2 |
| containerd: stops when nobody deploys | 0 | 0 | 0 |
| **Together** | **104.2** | **113.8** | **108.0** |

At its highest the platform took 116 MiB in these phases, and 144 MiB for the moments in which containerd ran right after the deployment.
Beside it on the same machine: the website in its sandbox 162, the databases (the site's and the one that holds the sign-in accounts) 63,
the runtime's helper processes 38 and Debian itself 53. The kernel never had less than 540 MiB to give away, and it killed nothing.
[The run](https://github.com/oxarium/oxarium/actions/runs/52054740651)

During the load the server answered 85,182 requests, all of them:

| Request | Answered | p50 | p95 |
| --- | ---: | ---: | ---: |
| API call with a token | 33,609 | 5 ms | 8 ms |
| Public settings of the console | 33,820 | 5 ms | 8 ms |
| Page of the website, reads Postgres | 10,827 | 16 ms | 22 ms |
| Page that opens a new database connection | 6,926 | 26 ms | 34 ms |

Memory is **PSS**, read from `/proc/<pid>/smaps_rollup` every five seconds: a page that several processes share is divided between them, so the
numbers add up. All processes of a service are counted.

The optional full analytics service adds about 45 MiB. While an app runs whose compose file has a `healthcheck`, containerd does not stop: about
35 MiB more, once for all such apps ([the run](https://github.com/oxarium/oxarium/actions/runs/52044915956)).

## Waking up

An app and its database that nobody uses are stopped. The first visitor after that waits until they run again, here measured over HTTPS from the
click to the whole page:

| What sleeps | Median | Slowest |
| --- | ---: | ---: |
| The app | 0.76 s | 0.80 s |
| The app and its database | 0.89 s | 0.97 s |

## Speed

A server with 2 GB of memory and 2 vCPUs. The clients are outside it, and each asks again as soon as it has its answer. Every cell is the median of five
rounds of 12 seconds: answers per second, then the median and the 99th percentile of the latency in milliseconds. No request was refused and
none failed. The CPU time is what the whole server spent on one answer with 60 clients, kernel included.

| | 10 clients | 60 clients | 600 clients | CPU per answer |
| --- | ---: | ---: | ---: | ---: |
| Query for one row through the Postgres router | 28,166 · 0.3 / 1.1 | 25,364 · 2.2 / 4.9 | 18,963 · 32 / 47 | 0.08 ms |
| API call with a token | 9,206 · 1.0 / 2.4 | 9,288 · 6.5 / 11 | 7,056 · 84 / 126 | 0.20 ms |
| Who is this user? (`getUser` of `supabase-js`) | 4,303 · 2.2 / 4.8 | 4,212 · 14 / 24 | 3,780 · 156 / 184 | 0.43 ms |
| A new HTTPS connection for every request | 2,583 · 2.0 / 4.9 | 3,430 · 11 / 22 | 3,129 · 115 / 204 | 0.57 ms |
| Renew a session | 1,258 · 7.5 / 15 | 1,370 · 42 / 69 | 1,388 · 424 / 532 | 1.2 ms |

Signing in with a password is slow on purpose: checking one costs about 15 ms of a core (Argon2id, 7 MiB, five passes). One client at a time gets
64 sign-ins per second, ten get 123. With more than that at once, the server answers `503` with a time to come back rather than let them pile up.

The 600 clients of the database share 20 connections to Postgres (`pgbench`, its built-in select, as the app's own login). `pgbench` runs on the
same two vCPUs as the database, so it takes part of them for itself, and its CPU time is in the 0.08 ms. Everything else goes through the HTTPS router, over connections that stay open except
where the table says otherwise.

## Next to other platforms

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/memory-platforms-dark.svg">
  <img src="images/memory-platforms-light.svg" alt="Memory a platform takes before anybody uses it, in MiB: Oxarium 91, CapRover 356, Dokploy 545, Coolify 937, Supabase (self-hosted) 1,730">
</picture>

Five self-hosted platforms before anybody uses them. Each was installed with its defaults, as its own documentation says, on a fresh Debian 13 machine
with 4 GB of memory and 2 vCPUs, three times on three machines. Then the machine was restarted, because a server runs for months after a restart and
not after an install, left alone for ten minutes and measured for ten more. The numbers are what the platform added to the fresh machine: the median, with
the lowest and the highest in brackets.

| | Memory after a restart, MiB | Right after the install, MiB | CPU at rest, % of one core | Disk, MiB | Processes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Oxarium | 91 (90–93) | 94 (93–97) | 0.5 (0.5–0.6) | 1,036 | 13 |
| Coolify | 937 (926–939) | 1,017 (1,011–1,032) | 10.1 (10.1–11.2) | 3,287 (3,286–3,289) | 65 |
| Dokploy | 545 (542–546) | 578 (571–578) | 0.7 (0.6–2.8) | 3,002 | 25 (25–26) |
| CapRover | 356 (349–360) | 390 (389–390) | 0.4 | 1,776 (1,775–1,776) | 18 |
| Supabase (self-hosted) | 1,730 (1,726–1,741) | 1,737 (1,728–1,750) | 15.4 (13.7–17.3) | 9,551 (9,500–9,581) | 71 (71–72) |

They are not the same kind of product. Coolify, Dokploy and CapRover run your apps, and sign-in, payments and analytics are apps that you add to them.
Supabase is a backend without a place for your app. Each line is what that project installs by default, and every one of them grows with what
you run on it.

Shortly before v0.1.0-rc.2 Oxarium took 69 MiB: an install without a bucket had no databases and no sign-in for apps then.

Measured on 24 December 2026: Coolify 4.7.13, Dokploy 0.31.13, CapRover 1.17.0 and Supabase's self-hosted setup of that day; on 27 December:
Oxarium v0.1.0. [How it is measured](../tests/compare/README.md), [the run](https://github.com/oxarium/oxarium/actions/runs/51516090311) with every image and
its version, and [the one of Oxarium](https://github.com/oxarium/oxarium/actions/runs/52044947641). Is something unfair? Please open an issue.

### Sign-in calls, next to Supabase

The same requests, as `supabase-js` sends them, to Oxarium and to self-hosted Supabase on two equal machines: Debian 13, 4 GB of memory, 2 vCPUs. They
take turns on one runner, and the processors of the one that waits are stopped. What a machine flushes reaches the runner's disk, so a commit costs what it
costs. Each cell is the median of three rounds of 10 seconds: answers per second, then the median and the 99th percentile of the latency in milliseconds.
None was refused.

| | Clients | Oxarium | Supabase | Supabase without its gateway |
| --- | ---: | ---: | ---: | ---: |
| Who is this user? (`getUser`) | 10 | 2,585 · 3.8 / 6.9 | 775 · 12 / 33 | 1,156 · 8.4 / 19 |
| | 60 | 2,623 · 23 / 29 | 791 · 71 / 175 | 1,135 · 50 / 111 |
| | 600 | 2,280 · 251 / 315 | 753 · 714 / 1,795 | 1,100 · 498 / 1,213 |
| Renew a session | 10 | 813 · 12 / 21 | 200 · 46 / 119 | 243 · 39 / 93 |
| | 60 | 792 · 73 / 104 | 195 · 291 / 617 | 233 · 244 / 484 |
| | 600 | 760 · 762 / 834 | 189 · 2,517 / 5,653 | 232 · 2,161 / 4,810 |
| Sign in with a password | 1 | 54 · 18 / 22 | 13 · 72 / 116 | 14 · 71 / 82 |
| | 10 | 102 · 96 / 123 | 24 · 393 / 709 | 26 · 359 / 648 |

Oxarium answers over HTTPS here. Supabase's setup has no TLS of its own, so its numbers leave that cost out. The last column goes straight to its
sign-in service, with everything but the database paused. A password sign-in is mostly the check of one hash, Argon2id (7 MiB, five passes) here and bcrypt
(cost 10) there: that line compares two choices more than two programs.

### Data calls, next to Supabase

The calls that `supabase-js` makes to a project's tables, from the same run: as one signed-in person, under row level security, on the same rows on both
machines (100,000 orders, 1,000 of them that person's). Before anything is measured, both have to give the same answers.

| | Clients | Oxarium | Supabase | Supabase without its gateway |
| --- | ---: | ---: | ---: | ---: |
| One order by its id | 10 | 2,815 · 3.5 / 5.7 | 1,341 · 7.0 / 18 | 1,954 · 4.9 / 11 |
| | 60 | 2,733 · 21 / 27 | 1,167 · 48 / 101 | 1,736 · 33 / 57 |
| | 600 | 2,393 · 242 / 290 | 1,159 · 501 / 729 | 1,651 · 354 / 605 |
| The 100 newest orders | 10 | 1,900 · 5.1 / 8.9 | 980 · 9.7 / 22 | 1,343 · 7.2 / 15 |
| | 60 | 1,859 · 32 / 37 | 893 · 62 / 247 | 1,176 · 50 / 131 |
| | 600 | 1,724 · 335 / 366 | 838 · 670 / 1,225 | 1,152 · 505 / 973 |
| The 20 newest, each with its customer | 10 | 2,209 · 4.4 / 7.7 | 943 · 10 / 23 | 1,287 · 7.5 / 15 |
| | 60 | 2,171 · 27 / 32 | 854 · 65 / 266 | 1,134 · 51 / 181 |
| | 600 | 2,051 · 282 / 299 | 804 · 693 / 1,712 | 1,098 · 526 / 946 |
| Insert a row | 10 | 1,775 · 5.5 / 9.3 | 1,201 · 7.9 / 19 | 1,738 · 5.6 / 12 |
| | 60 | 1,730 · 34 / 44 | 1,062 · 51 / 226 | 1,562 · 36 / 151 |
| | 600 | 1,651 · 351 / 383 | 990 · 567 / 1,270 | 1,399 · 416 / 864 |
| Insert 100 rows at once | 10 | 1,018 · 9.3 / 18 | 656 · 14 / 37 | 838 · 12 / 24 |
| | 60 | 1,000 · 59 / 82 | 608 · 86 / 464 | 763 · 69 / 370 |
| | 600 | 952 · 604 / 664 | 543 · 811 / 4,893 | 671 · 702 / 4,302 |
| Change a row by its id | 10 | 1,706 · 5.7 / 9.2 | 1,141 · 8.2 / 20 | 1,650 · 5.8 / 12 |
| | 60 | 1,660 · 35 / 53 | 1,037 · 53 / 238 | 1,463 · 39 / 171 |
| | 600 | 1,620 · 354 / 398 | 945 · 600 / 1,308 | 1,341 · 429 / 752 |
| Call a function | 10 | 2,690 · 3.6 / 6.1 | 1,300 · 7.2 / 18 | 1,936 · 5.0 / 10 |
| | 60 | 2,658 · 22 / 27 | 1,193 · 46 / 181 | 1,761 · 33 / 79 |
| | 600 | 2,493 · 232 / 254 | 1,117 · 503 / 795 | 1,607 · 363 / 514 |

Oxarium's numbers are those of the whole way: HTTPS at its edge, its Data API, its Postgres router, the project's database. The last column goes straight to
PostgREST, with everything but the database paused. With 60 clients, one order by its id takes 0.70 ms of the whole server's processor time here and 1.62 ms
there, 1.04 ms without the gateway.

Oxarium's numbers include its backup: every change of a project's database is archived, compressed and encrypted, in this test to a store on the same
server, in pieces of 4 MB of its log. Supabase's setup keeps no archive. Before each run of inserts the table was emptied and a checkpoint was taken on both.

Oxarium is not ahead everywhere. One inserted or changed row with 10 clients is a draw with PostgREST alone: that was 2 to 3% slower here, 14% slower in
[a second run](https://github.com/oxarium/oxarium/actions/runs/51775842256) on a faster machine, and 8 to 11% faster in
[an earlier one](https://github.com/oxarium/oxarium/actions/runs/51714802795) of an earlier build. On a slow disk Oxarium falls behind with 100 rows at
once: in [another run](https://github.com/oxarium/oxarium/actions/runs/51773985146), whose machine answered with long pauses, 10 clients made 452 such
inserts per second on Oxarium, 681 on Supabase and 913 on PostgREST alone. The archive goes to the same disk as the database, which is probably why.

Both tables were measured on 25 December 2026 with Supabase Auth 2.200.0, PostgREST 14.18 and Postgres 17.6 there, and Oxarium as built that day on the way to
v0.1.0-rc.4 (backend [`49a4fc4`](https://github.com/oxarium/backend/commit/49a4fc4d1f69e2937f0c862bbd68b59e2884e2e0)), with Postgres 18.7. [How it is
measured](../tests/compare/README.md#by-speed-against-self-hosted-supabase), [the run](https://github.com/oxarium/oxarium/actions/runs/51774113650).

## Installing

The published v0.1.0-rc.4, installed by the line of its release page on a fresh machine with 1 GB of memory and 2 vCPU, everything from the
internet:

| System | From the first question to the last line |
| --- | ---: |
| [Debian 13](https://github.com/oxarium/oxarium/actions/runs/51800179130) | 86 s |
| [Ubuntu 24.04](https://github.com/oxarium/oxarium/actions/runs/51798539738) | 89 s |
| [Ubuntu 22.04](https://github.com/oxarium/oxarium/actions/runs/51798547632) | 100 s |
| [Debian 12](https://github.com/oxarium/oxarium/actions/runs/51798543824) | 87 s |

Another `apt` held the package lock for the first 45 seconds, as on a server that has just been created. At the last line the console answers
with its certificate, here from a test CA instead of Let's Encrypt.

## Changes without interruption

To v0.1.0, on one server with 2 GB. All the while, an app on it was opened eight times a second, every other time on a new
connection:

| Change | Requests | Failed |
| --- | ---: | ---: |
| [`sh install.sh upgrade` from v0.1.0-rc.4.4](https://github.com/oxarium/oxarium/actions/runs/52044915956) | 354 | 0 |
| [`oxarium-install rollback` to v0.1.0-rc.4.4](https://github.com/oxarium/oxarium/actions/runs/52044915956) | 370 | 0 |
| [and forward again](https://github.com/oxarium/oxarium/actions/runs/52044915956) | 364 | 0 |
| [`sh install.sh upgrade` from v0.1.0-rc.4.3](https://github.com/oxarium/oxarium/actions/runs/52044934362) | 356 | 0 |
| [`sh install.sh upgrade` from v0.1.0-rc.4.2](https://github.com/oxarium/oxarium/actions/runs/52044934362) | 352 | 0 |
| [`sh install.sh upgrade` from v0.1.0-rc.4.1](https://github.com/oxarium/oxarium/actions/runs/52044934362) | 364 | 0 |

The slowest of these answers took 60 ms.

Measured with v0.1.0-rc.4:

| Change | Requests | Failed |
| --- | ---: | ---: |
| [`oxarium-install domain`](https://github.com/oxarium/oxarium/actions/runs/51790996315): from the server's address to a domain | 5,591 | 0 |
| Postgres router replaced, a new database connection every 100 ms | 573 | 0 |

The control plane's listening sockets belong to systemd: during a restart, new connections wait in the kernel's queue. The node agent restarts
without touching running apps, databases or routers. A new version of a router starts beside the old one, on the same port.

## Backups and restore

A small database, restored into a preview beside it, in [this run](https://github.com/oxarium/oxarium/actions/runs/51786747551). The time ends when
the restored database answers a query:

| | Result |
| --- | --- |
| Backup on request | listed after 3 s |
| Restore of that backup | answers after 3 s, with the row written just before the backup |
| Restore to a point in time | answers after 3 s, with what was written before that moment and nothing after it |
| How far behind the write-ahead log may be | five minutes: it is sent when a segment is full, and at the latest every 300 s |

The backups were on the server itself, then in a bucket next to it. A large database takes as long as its backup needs to arrive.

## Repeat it

- **On your own server:** `sh install.sh status` shows the memory of each service. For PSS, add up the `Pss:` lines of `/proc/<pid>/smaps_rollup`
  over the processes of a service, as root.
- **Everything else:** fork this repository and run the [one-server](../.github/workflows/one-server.yml) or the [compare](../.github/workflows/compare.yml)
  workflow. [tests/one-server](../tests/one-server/README.md) and [tests/compare](../tests/compare/README.md) explain them.
