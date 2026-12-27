# `oxarium.toml`

Most projects need no such file: your server reads the code and finds out how it is built and started. Write one, at the top of the repository, when a
project has several services, or when it has to be built or started in another way.

The file says **what** runs. **How much** of it runs, its memory, its copies and its domains, stays in the console.

## A site with an API, a worker and a nightly job

```toml
[services.web]
kind = "web"
root = "apps/web"

[services.api]
kind = "api"
root = "apps/api"
mount = { service = "web", path = "/api" }   # example.com/api

[services.jobs]
kind = "worker"
root = "apps/api"
start = "node dist/worker.js"

[services.nightly]
kind = "cron"
root = "apps/api"
start = "node dist/nightly.js"
schedule = "0 18 * * *"                      # UTC

[release]
command = "npx prisma migrate deploy"
service = "api"
```

A project has at most 10 services. A name begins with a lowercase letter; lowercase letters, digits and dashes follow, 20 characters in all. The services reach each
other at `http://<name>.internal`.

## `[services.<name>]`

| Key | What it says | Without it |
| --- | --- | --- |
| `kind` | `web`: pages for visitors. `api`: with an address, unless `public = false`. `worker`: always on, no address. `cron`: runs on a schedule. Stays as it was on the first deployment | required |
| `root` | the service's folder | the top of the repository |
| `builder` | `dockerfile`, `nextjs`, `vite`, `static`, `node`, `bun`, `go`, `rust`, `python` or `php` | found out from the files |
| `dockerfile` | the name of the Dockerfile, for `builder = "dockerfile"` | `Dockerfile` |
| `build` | the command that builds it | the framework's |
| `start` | the command that starts it | the framework's. A `worker` and a `cron` in a folder of a web app need one |
| `output` | the folder with the finished pages, for `vite` and `static` | the framework's |
| `port` | the port the app listens on. It is in `$PORT` too | the one that the start command, the image or the code names, else 8080 |
| `build_env` | variables that the build sees too: `["SENTRY_AUTH_TOKEN"]` | only those that end up in the browser, such as `VITE_…` and `NEXT_PUBLIC_…` |
| `health` | `{ path = "/healthz", interval_s = 10, timeout_s = 2, start_timeout_s = 60 }`: ready once this path answers with 2xx or 3xx | ready once the port answers |
| `public` | `false`: an `api` without an address | `true` |
| `mount` | served under a path of another service: `{ service = "web", path = "/api" }`. The app sees the whole path | |
| `schedule` | five fields, UTC, for `cron` | |
| `timeout_s` | how long a run of a `cron` may take, 10 to 3600 | 900 |
| `stop_grace_s` | how long it may take to end after `SIGTERM`, 0 to 120 | 10 |
| `deploy_strategy` | `recreate`: the old one ends before the new one starts | `rolling`: the new one answers first |
| `disks` | folders that stay after a deployment, each with a name: `{ data = "/data" }`, at most 8. The service runs as one instance, and the old one ends before the new one starts. See [Disks](disks.md) | none |

## `[database]` and `[release]`

| Key | What it says |
| --- | --- |
| `database.migrations` | a folder with `.sql` files. Each is applied once, in the order of the names, before the release |
| `database.seed` | an `.sql` file for the databases of previews |
| `release.command` | runs once before each release, with the app's variables, for at most 15 minutes. When it fails the old version stays |
| `release.service` | whose image it runs in |

Migrations of your framework need neither: see [From a Git repository](git.md#what-it-needs-beside-its-code).

A key that is not in these tables stops the deployment and is named. The file may have 64 KiB.
