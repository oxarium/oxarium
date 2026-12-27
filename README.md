<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.webp">
    <img src="docs/images/hero-light.webp" width="100%" alt="Oxarium. Your entire infra on one tiny server. Apps, Postgres, auth and payments. Your agents deploy, you approve.">
  </picture>
</h1>

**The open-source Vercel and Supabase alternative for your own server, built with Rust.** [Battle-tested](#battle-tested) in public.

[![ci](https://github.com/oxarium/oxarium/actions/workflows/ci.yml/badge.svg)](https://github.com/oxarium/oxarium/actions/workflows/ci.yml)
[![release](https://img.shields.io/github/v/release/oxarium/oxarium?color=c65129)](https://github.com/oxarium/oxarium/releases/latest)
[![licence: AGPL-3.0 and Apache-2.0](https://img.shields.io/badge/licence-AGPL--3.0%20%2F%20Apache--2.0-c65129)](#licence)
![written in Rust](https://img.shields.io/badge/written%20in-Rust-59636e)

[Quick start](#quick-start) · [Performance](#performance) · [Comparison](#comparison) · [Docs](docs/usage.md)

<table>
  <tr>
    <td align="center"><b>86 MiB</b><br><sub>RAM at rest,<br>the whole platform</sub></td>
    <td align="center"><b>28,166 / s</b><br><sub>database queries<br>on 2 vCPUs</sub></td>
    <td align="center"><b>0.20 ms</b><br><sub>of CPU<br>per API call</sub></td>
    <td align="center"><b>0.8 s</b><br><sub>until a sleeping app<br>answers</sub></td>
  </tr>
</table>

## What you get

<table>
  <tr>
    <td width="50%" valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/today-dark.webp"><img src="docs/images/today-light.webp" alt="An AI agent's change waits for a person's approval"></picture>
      <p><b>AI agents.</b> 67 MCP tools. What an agent ships to production waits for your yes.</p>
    </td>
    <td width="50%" valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/compute-dark.webp"><img src="docs/images/compute-light.webp" alt="The services of a project: state, memory, last deployment"></picture>
      <p><b>Apps.</b> Paste the address of a Git repository: your server builds it and runs it in a gVisor sandbox. Previews, cron, custom domains. <a href="docs/git.md">From Git</a></p>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/database-dark.webp"><img src="docs/images/database-light.webp" alt="The tables of a project's Postgres database and the rows of one of them"></picture>
      <p><b>Postgres 18.</b> Pooling built in, encrypted backups, restore to a moment you choose. Read and write it from the browser with <code>supabase-js</code>, guarded by row level security.</p>
    </td>
    <td valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/auth-dark.webp"><img src="docs/images/auth-light.webp" alt="The users of an app and how they sign in"></picture>
      <p><b>Auth.</b> Passwords, passkeys, mailed codes, Google and seven more providers. The sign-in calls of <code>supabase-js</code> work: change the URL and the key.</p>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/billing-dark.webp"><img src="docs/images/billing-light.webp" alt="Payments and balances of a project"></picture>
      <p><b>Payments.</b> Checkout and subscriptions through your own Stripe, Midtrans or Xendit account.</p>
    </td>
    <td valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/analytics-dark.webp"><img src="docs/images/analytics-light.webp" alt="Visitors, pages and referrers of a site"></picture>
      <p><b>Analytics.</b> Visitors, sources and revenue, without cookies or a third party.</p>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/apps-dark.webp"><img src="docs/images/apps-light.webp" alt="The list of apps that install with one click"></picture>
      <p><b>App store.</b> 136 open-source apps in one click, or your own <code>docker-compose.yml</code>. <a href="docs/apps.md">Apps</a></p>
    </td>
    <td valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/backups-dark.webp"><img src="docs/images/backups-light.webp" alt="The backups of an app, one for each night, with a button to restore"></picture>
      <p><b>Backups.</b> Each night and before each update, an app's disks and its database together. One click restores them, another takes that back.</p>
    </td>
  </tr>
</table>

Already on Supabase or Vercel? [`oxa import`](docs/import.md) copies the project into a preview, and you approve the switch.

## Quick start

On a fresh Debian or Ubuntu server (x86_64, 1 GB of RAM or more), no domain needed:

```sh
curl -fsSL https://github.com/oxarium/oxarium/releases/latest/download/install.sh | sudo sh
```

It asks for your account and how people reach the server: its address (Enter), a free nip.io name or your domain. New versions install from the console, with one click.

Then press **Create project** and paste the address of a [Git repository](docs/git.md), or deploy from your own machine:

```sh
curl -fsSL https://github.com/oxarium/cli/releases/latest/download/install.sh | sh
export OXA_API_URL=https://203.0.113.5
oxa login && oxa link
oxa deploy --image web=ghcr.io/you/web@sha256:…
```

[Installing](docs/install.md) · [Using it](docs/usage.md)

## Performance

One server with 2 vCPUs and 2 GB. Requests per second and p99 latency; none refused, none failed.

| | 10 clients | 60 clients | 600 clients | CPU per request |
| --- | ---: | ---: | ---: | ---: |
| Database query | 28,166 · 1.1 ms | 25,364 · 4.9 ms | 18,963 · 47 ms | 0.08 ms |
| API call | 9,206 · 2.4 ms | 9,288 · 11 ms | 7,056 · 126 ms | 0.20 ms |
| Auth check (`getUser`) | 4,303 · 4.8 ms | 4,212 · 24 ms | 3,780 · 184 ms | 0.43 ms |
| New HTTPS connection | 2,583 · 4.9 ms | 3,430 · 22 ms | 3,129 · 204 ms | 0.57 ms |

The CPU time is the whole server's: TLS, routing, database and kernel. [How it was measured](docs/benchmarks.md)

## Comparison

<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/memory-platforms-dark.svg">
  <img src="docs/images/memory-platforms-light.svg" alt="Memory a platform takes before anybody uses it: Oxarium 86 MiB, CapRover 356, Dokploy 545, Coolify 937, Supabase (self-hosted) 1,730">
</picture>
</p>

| | Oxarium | Coolify | Dokploy | CapRover | Supabase, self-hosted |
| --- | --- | --- | --- | --- | --- |
| CPU at rest, of one core | 0.5 % | 10 % | 0.7 % | 0.4 % | 15 % |
| Runs your apps | yes | yes | yes | yes | functions |
| Idle apps sleep | yes | – | – | – | functions |
| Around each app | gVisor sandbox | container | container | container | container |
| Postgres pooler | yes | – | – | – | yes |
| Restore to a point in time | last 7 days, 3 without a bucket | no | – | – | set up by you |
| Auth for your users | yes | extra app | extra app | extra app | yes, more methods |
| Payments | yes | extra app | extra app | extra app | – |
| Docker Compose | yes, with finished images | yes | yes | a subset | – |
| One-click apps | [136](https://github.com/oxarium/apps) | 376 | 853 | 371 | – |
| Several servers | no | yes | yes | yes | up to you |
| File storage, realtime | not yet | extra app | extra app | extra app | yes |

Against self-hosted Supabase on an equal machine, Oxarium answers [3 times as many sign-in calls and twice as many table reads](docs/benchmarks.md#sign-in-calls-next-to-supabase) per second.

Memory and CPU are [measured](docs/benchmarks.md#next-to-other-platforms), three times each. A dash: we found nothing about it in their docs. [More rows, with a source for each cell](docs/comparison.md)

## Battle-tested

- **34 attacks** on the two routers in every build, while a normal client must still get every answer ([HTTP](https://github.com/oxarium/http-router/actions/workflows/ci.yml), [Postgres](https://github.com/oxarium/router/actions/workflows/ci.yml))
- **85,182 requests** in three minutes on a 1 GB server, none failed ([runs](https://github.com/oxarium/oxarium/actions/workflows/one-server.yml))
- **No downtime** during an upgrade or a rollback ([measured](docs/benchmarks.md#changes-without-interruption))
- **3 seconds** to bring a small database back to a chosen moment
- **No `unsafe`** in our Rust code: the compiler refuses it

**Not there yet:** several servers, ARM, file storage, realtime, a security audit by somebody else.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/how-it-works-dark.svg">
  <img src="docs/images/how-it-works-light.svg" alt="Visitors, you, your CI and AI agents reach the HTTP router. It passes requests to your apps, each in a gVisor sandbox, and to the control plane, which has a Postgres of its own. Both reach your databases, one for each environment, through the Postgres router. Backups go to your S3 bucket, or stay on the server until you set one. The node agent starts, stops and limits apps, databases and routers.">
</picture>

No Docker, no Kubernetes. Your apps keep running when the control plane is down.

Code: [backend](https://github.com/oxarium/backend) · [node](https://github.com/oxarium/node) · [http-router](https://github.com/oxarium/http-router) ·
[router](https://github.com/oxarium/router) · [dashboard](https://github.com/oxarium/dashboard) · [cli](https://github.com/oxarium/cli) ·
[sdk](https://github.com/oxarium/sdk)

## Contributing

Bugs, questions and ideas go to the [issues](https://github.com/oxarium/oxarium/issues), changes start with [CONTRIBUTING.md](CONTRIBUTING.md),
security problems go [here, privately](SECURITY.md).

## Licence

The platform is [AGPL-3.0](https://github.com/oxarium/backend/blob/main/LICENSE). The CLI, the SDK and this repository are [Apache-2.0](LICENSE).
