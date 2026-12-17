# Benchmarks

Real measurements, with how to repeat them. Numbers are from December 2026 builds.

## Memory: the platform's own services on a 1 GB server

A fresh install (default answers: embedded analytics, self-signed certificates) on Debian 13 with
systemd, in a machine limited to 1 GiB of memory with no swap. Measured five minutes after the
install finished, idle, as **PSS**: shared pages are split between the processes that share them,
so the numbers add up. All processes of each service are counted.

| Service | PSS (MiB) |
| --- | --- |
| Control plane (`oxarium-backend`: API, console, sign-in runtime, embedded analytics) | 20.2 |
| Control-plane Postgres 18 (all its processes) | 44.0–48.5 |
| Node agent (`oxarium-node`) | 6.2 |
| HTTP router (TLS, wakes sleeping apps) | 4.5 |
| Postgres router | 3.6 |
| containerd (container runtime) | 33.2 |
| **Total** | **112–116** |

With **full analytics** (`--analytics full`), its service adds 43.6–45.5 MiB.

Not counted above: the operating system itself (systemd, journald, logind: about 22 MiB on
this machine), and your apps and databases.

Why it is small:
- The routers run directly on runc, without a containerd shim each (about 10 MiB saved per
  router).
- containerd is built without the plugins Oxarium doesn't use (about 6 MiB less).
- Postgres is tuned for a small machine, and analytics keeps hourly rollups inside the control
  plane by default instead of running a separate event store.

To measure on your own server: `sh install.sh status` shows the resident memory per service. For
PSS, sum the `Pss:` line of `/proc/<pid>/smaps_rollup` over each service's processes (as root).

## Installing

| | Time |
| --- | --- |
| Fresh server, default answers, from the start of the download to a healthy console through HTTPS | 164–248 s |

Most of the time goes to package downloads (Postgres, the container runtime), so it depends on
the network.

## Changes without downtime

A client requested the console's health endpoint through the server's own HTTPS edge every
100 ms while the platform changed:

| Change | Requests | Failed |
| --- | --- | --- |
| `sh install.sh upgrade` (control plane, node agent and analytics replaced) | 93 | 0 |
| `oxarium-install rollback` | 77 | 0 |

The control plane's listening sockets belong to systemd: during a restart, new connections wait
in the kernel's queue instead of being refused. The node agent restarts without touching the
running routers, apps or databases.

## Apps and databases

On a test cluster (one edge server, two compute servers, a database server):

| | Result |
| --- | --- |
| Postgres router replaced (new version beside the old one), a new connection every 100 ms | 0 of 573 connections failed; the new router took over after 1.2 s |
| Sleeping app woken by its first HTTPS request (6 wakes) | p50 653 ms, p95 2.4 s (the machine was under heavy load from other work) |
| Requests that arrive while an app is waking (48) | all answered 200, none 503 |
