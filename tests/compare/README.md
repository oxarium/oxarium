# What a platform costs before anybody uses it

The [compare](../../.github/workflows/compare.yml) workflow installs Oxarium and four other self-hosted platforms,
each on a fresh machine of its own, and measures what the install added. The table in
[docs/benchmarks.md](../../docs/benchmarks.md) comes from it.

## How

1. A virtual machine with 4 GiB of memory, 2 vCPUs, 40 GB of disk and no swap, from the pinned Debian 13 cloud image
   (`tests/one-server/vm.sh`). 4 GiB is the most that one of the platforms asks for.
2. A look at the fresh machine: the memory of every process, the CPU time used so far, the disk (`footprint.py`).
3. The install, as the platform's own documentation says, with its defaults (`measure.sh` has the commands and the links).
4. Ten minutes of rest after the console answers. Nothing is clicked, set up or deployed. The system's own timers for apt
   are off: their work at the full hour would fall into one platform's window and not into another's.
5. A look, ten more minutes, a last look.
6. The machine is restarted, and once the console answers again, steps 4 and 5 are repeated. What the install
   itself left in memory is gone then: this is the number to compare, the first one stands beside it.

Memory is the sum of **PSS** over all processes of the machine: a page that several processes share is split between
them, so the numbers add up, for one process as for thirty containers. The fresh machine's own use is taken off. Page
cache that no process maps is not counted, because the kernel gives it back when somebody needs it.

`footprint.py` does not know any platform: it is the same look for all of them. Each look also has the CPU time of every
unit and container, and `units.txt` names what started and ended by itself after the restart: where the CPU at rest went.

## What to keep in mind

- **They are not the same product.** Coolify, Dokploy and CapRover are deployment panels: sign-in for your users,
  billing and analytics are apps you add yourself. Supabase is a backend without a place to run your app. Each line
  is what that project ships as its default.
- **It is the state after the install,** the lowest that each of them has. Every one of them grows with what you
  run on it; Oxarium's own services take about 95 MiB with an app, a database and sign-in in use
  ([docs/benchmarks.md](../../docs/benchmarks.md)).
- **Install times are not compared yet.** Here Oxarium's parts come from this repository's release dry runs and lie
  next to the machine, while the others download theirs from the internet.
- The versions are the newest on the day of the run; the run's report names every image.

## The charts

`charts.py` draws the two charts of the front page from the result files, never from typed numbers:

```sh
python3 tests/compare/charts.py platforms docs/images compare-*/result.json
python3 tests/compare/charts.py server docs/images one-server-*/result.json
```

## By speed, against self-hosted Supabase

The [compare-speed](../../.github/workflows/compare-speed.yml) workflow asks Oxarium and self-hosted Supabase the same
questions, with the requests that supabase-js sends (`speed.sh`, `speed.py`):

1. Two virtual machines of the same size (4 GiB, 2 vCPUs) on one runner. Oxarium is installed on one, Supabase on
   the other as its documentation says, both with their defaults. What a machine flushes reaches the runner's disk, so a
   commit costs what it costs.
2. The calls are the sign-in service's (`getUser`, a refresh, a sign-in) and the Data API's: a row by its key, a page of
   100, orders with their customers, an insert of one row and of 100, an update by key, a function. The tables hold the
   same rows on both, under row level security, and before anything is measured both have to answer every one of these
   calls alike, and to refuse another user's row alike.
3. They take turns: while one is measured, the other's processors are stopped. A slow minute of the runner meets both.
4. Each call runs in a loop with 10, 60 and 600 clients (sign-in with 1 and 10), three rounds, 10 seconds each. Before every
   measurement of inserts the table is emptied and the database writes a checkpoint. The
   report has answers per second, p50, p95, p99 and the processor time that the whole machine used for each answer,
   also by service and container.

Read it with two things in mind. Oxarium answers over HTTPS and Supabase's setup has no TLS of its own, so its lines leave
that cost out. And Supabase is measured twice: through the gateway that its users call, and straight at its sign-in
service and at PostgREST, with everything else but the database paused. Oxarium's numbers are always those of the whole
way: its edge, its Data API, its Postgres router and the project's database.

## Repeat it

With write access to a fork: *Actions → compare → Run workflow*. `platforms` and `rounds` are JSON lists, for example
`["oxarium","coolify"]` and `[1,2,3]`; every pair gets a machine of its own.

Something unfair or out of date? Open an issue: a better way to measure is welcome, also when Oxarium looks worse in it.
