<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.webp">
    <img src="docs/images/hero-light.webp" width="100%" alt="Oxarium. Own the whole stack. Rent one small server. Apps, Postgres, sign-in, payments and analytics on a server you own.">
  </picture>
</h1>

**An open-source alternative to Vercel and Supabase that runs on 1 GB of memory.** One command installs it on a server you own.

[![ci](https://github.com/oxarium/oxarium/actions/workflows/ci.yml/badge.svg)](https://github.com/oxarium/oxarium/actions/workflows/ci.yml)
[![licence: AGPL-3.0 and Apache-2.0](https://img.shields.io/badge/licence-AGPL--3.0%20%2F%20Apache--2.0-c65129)](#licence)
![written in Rust](https://img.shields.io/badge/written%20in-Rust-59636e)

[What you get](#what-you-get) · [Quick start](#quick-start) · [What it costs to run](#what-it-costs-to-run) · [Comparison](#next-to-other-platforms) ·
[Ready for production?](#is-it-ready-for-production) · [Docs](docs/usage.md)

> [!NOTE]
> **There is no release yet.** The code is public and is tested in the open, but the install command below works only from the
> first release on. *Watch → Custom → Releases* tells you when it is there.

A new product usually needs a host, a database, sign-in, payments and analytics: five accounts and five bills before the first
customer. Oxarium does all five on one Linux server, and its own services take about **100 MiB** of the server's memory.
The rest is for your app.

<table>
  <tr>
    <td align="center"><b>~100 MiB</b><br><sub>memory of the whole platform<br>on a 1 GB server in use</sub></td>
    <td align="center"><b>0.75 s</b><br><sub>until a sleeping app<br>answers its first visitor</sub></td>
    <td align="center"><b>74,520, none failed</b><br><sub>requests in three minutes of load<br>on a 1 GB server</sub></td>
    <td align="center"><b>7 days</b><br><sub>restore a database<br>to any moment of them</sub></td>
  </tr>
</table>

## What you get

<table>
  <tr>
    <td width="50%" valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/compute-dark.webp"><img src="docs/images/compute-light.webp" alt="The services of a project: state, memory, last deployment"></picture>
      <p><b>Apps.</b> Any container image. A new version takes traffic once its health check answers, and until then the old one stays. Previews have a database of their own. Apps that nobody visits sleep and take no memory; the next visitor wakes them. Workers, cron jobs, custom domains and certificates are included. Every app runs in a gVisor sandbox.</p>
    </td>
    <td width="50%" valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/database-dark.webp"><img src="docs/images/database-light.webp" alt="The tables of a project's Postgres database and the rows of one of them"></picture>
      <p><b>Postgres.</b> Postgres 18, one for each environment, behind a router that pools connections: 600 clients work with 20 server connections. Backups and the write-ahead log go to your S3 bucket, encrypted. There is no database port on the internet, and your app's login cannot change the schema.</p>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/auth-dark.webp"><img src="docs/images/auth-light.webp" alt="The users of an app and how they sign in"></picture>
      <p><b>Sign-in for your users.</b> Passwords, mailed codes and links, Google. The sign-in calls of <code>supabase-js</code> work with it: change the URL and the key. Each project has accounts of its own, and a person can still use one sign-in for all your products.</p>
    </td>
    <td valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/billing-dark.webp"><img src="docs/images/billing-light.webp" alt="Payments and balances of a project"></picture>
      <p><b>Payments.</b> Products, checkout, subscriptions that are renewed by a link, and prepaid balances if you switch them on. With your own Stripe, Midtrans or Xendit account, or by bank transfer: the money goes to you directly. A payment and what it unlocks are saved in one database transaction.</p>
    </td>
  </tr>
  <tr>
    <td valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/analytics-dark.webp"><img src="docs/images/analytics-light.webp" alt="Visitors, pages and referrers of a site"></picture>
      <p><b>Analytics.</b> Visitors, pages, referrers and campaigns, without cookies and without a third party. New users and revenue are counted from sign-in and payments. Funnels, retention and SQL over raw events come with the full analytics service, which you can leave out.</p>
    </td>
    <td valign="top">
      <picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/today-dark.webp"><img src="docs/images/today-light.webp" alt="An AI agent's change waits for a person's approval"></picture>
      <p><b>Made for AI agents, with a person in charge.</b> An MCP server with 50 tools, and tokens that can do only what you allow. A deployment to production that an agent starts is built and planned, then waits for your yes. The audit log says who did what, and why.</p>
    </td>
  </tr>
</table>

Moving in: `oxa import` reads a Supabase or Vercel project, builds a copy of it in a preview, and switches over only when you approve.

## Quick start

You need a fresh server with Debian 13 (x86_64, 1 GB of memory or more), a domain, and ports 80 and 443. Point
`console.<domain>`, `*.apps.<domain>` and `*.auth.<domain>` at the server, then:

```sh
curl -fsSL https://github.com/oxarium/oxarium/releases/latest/download/install.sh | sudo sh
```

It asks for your domain and the admin account. Mail, the backup bucket, sign-in with GitHub or Google, Telegram and analytics
can wait: skip them now, set them later. In our test runs the console answers about a minute and a half after the start.

Then deploy from your own machine:

```sh
export OXA_API_URL=https://console.example.com
oxa login                                            # an API token from the console
oxa link                                             # this directory belongs to that project
oxa deploy --image web=ghcr.io/you/web@sha256:…
```

[All questions and unattended installs](docs/install.md) · [Using it: CLI, backups, upgrades](docs/usage.md)

## What it costs to run

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/server-1gb-dark.svg">
  <img src="docs/images/server-1gb-light.svg" alt="A 1 GB server in use: Oxarium 100 MiB, the website and its databases 206 MiB, Linux, sandboxes and the backup store 157 MiB, free 505 MiB">
</picture>

On a server with 2 GB of memory and 2 vCPUs, answers per second and the 99th percentile of their latency. No request was refused, none failed:

| | 10 clients | 60 clients | 600 clients |
| --- | ---: | ---: | ---: |
| Query through the Postgres router | 28,717 · 1.0 ms | 25,937 · 4.4 ms | 21,000 · 36 ms |
| API call with a token | 9,929 · 2.2 ms | 10,000 · 9.8 ms | 7,744 · 98 ms |
| Who is this user? (`getUser` of `supabase-js`) | 3,977 · 4.7 ms | 3,873 · 19 ms | 3,423 · 184 ms |
| A new HTTPS connection for every request | 2,612 · 4.8 ms | 3,494 · 21 ms | 2,938 · 227 ms |

Every service on its own, how each number was measured and how to repeat it: [docs/benchmarks.md](docs/benchmarks.md).

## Next to other platforms

Coolify, Dokploy and CapRover run your apps; Supabase is the backend behind them. Oxarium does both, for one server.

| | Oxarium | Coolify | Dokploy | CapRover | Supabase, self-hosted |
| --- | --- | --- | --- | --- | --- |
| Runs your apps | yes | yes | yes | yes | functions |
| Idle apps sleep and wake on a request | yes | – | – | – | functions |
| What separates an app from the server | gVisor sandbox | container | container | container | container |
| Postgres connection pooler | yes | – | – | – | yes |
| Restore a database to a point in time | last 7 days | no | – | – | with WAL-G, set up by you |
| Backup of the platform itself, for a lost server | not yet | to S3 | to S3 | a file to download | up to you |
| Sign-in for your app's users | yes | as an extra app | as an extra app | as an extra app | yes, more methods |
| Payments for your app's users | yes | as an extra app | as an extra app | as an extra app | – |
| Visitor analytics | yes | from the proxy's log | request list | from the web server's log | – |
| An agent's change to production waits for you | on the server | if its program asks | if its program asks | – | if its program asks |
| Ready-made apps, one click | no | 376 | 853 | 371 | – |
| Docker Compose | no | yes | yes | a subset | – |
| More than one server, ARM | no | yes | yes | yes | ARM |
| File storage and realtime | not yet | as an extra app | as an extra app | as an extra app | yes |
| Released since | not yet | 2021 | 2024 | 2017 | 2020 |

A dash: we found nothing about it in the project's documentation. The longer table, with a source for every cell:
[docs/comparison.md](docs/comparison.md).

**Take one of the others** if you want hundreds of ready-made apps, Docker Compose, several servers or ARM, or something with years
of use behind it. Take Supabase if you need file storage, realtime or phone sign-in today.

## Is it ready for production?

Not before the first release. What it has to pass on the way there runs in public, and you can read every log:

| What we want to be sure of | How it is tested |
| --- | --- |
| It installs and runs on a small server | [A workflow](https://github.com/oxarium/oxarium/actions/workflows/one-server.yml) installs it on a fresh 1 GB Debian machine, runs a site with a database and sign-in under load, lets it sleep and wake, and uninstalls it. A process killed for lack of memory fails the run. |
| One bad client cannot take the server down | 27 attacks on the two routers, each limited to 128 MiB, in the public runs of [http-router](https://github.com/oxarium/http-router/actions/workflows/ci.yml) and [router](https://github.com/oxarium/router/actions/workflows/ci.yml): requests that never end, readers that never read, floods of idle connections, HTTP/2 windows, endless prepared statements. The run fails unless a normal client beside the attacker gets every answer. |
| No change makes it slower | Both routers are measured against their last version with 10, 60 and 600 clients before a change is merged: answers per second, median and 99th percentile. |
| Updates do not interrupt your apps | A client asked every 100 ms during an upgrade and a rollback: 0 of 93 and 0 of 77 requests failed. |
| A backup can be restored | A database restored to a point in time was ready after 43 to 61 seconds, with exactly the rows written before that moment. |
| Sign-in with `supabase-js` works | The same script runs against Supabase's own sign-in server and against ours on every change. [What differs](https://github.com/oxarium/backend/blob/main/tests/conformance/known-differences.json) is a public list. |
| Memory bugs stay out of what faces the internet | The control plane, the node agent and both routers are written in Rust, and the compiler refuses `unsafe` in our own code. |

Secrets are encrypted in the database, the console asks for a second factor, and every change is in the audit log:
[docs/security.md](docs/security.md).

**Not there yet:** a release; bringing everything back after the server itself is lost, not only a database
([what to keep until then](docs/usage.md#if-the-server-is-lost)); more than one server; ARM; file storage (planned for 1.1); a REST API
over your tables with row-level security (being built); a security audit by somebody else.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/how-it-works-dark.svg">
  <img src="docs/images/how-it-works-light.svg" alt="Visitors, you, your CI and AI agents reach the HTTP router. It passes requests to your apps, each in a gVisor sandbox, and to the control plane, which has a Postgres of its own. Both reach your databases, one for each environment, through the Postgres router. Backups go to your S3 bucket. The node agent starts, stops and limits apps, databases and routers.">
</picture>

There is no Docker daemon and no Kubernetes. The control plane is one program that systemd runs; the node agent starts apps, databases and
both routers through containerd, which itself stops while nobody deploys. If the control plane is down, apps, databases and routers keep
working.

## Repositories

| Repository | What is in it |
| --- | --- |
| [oxarium](https://github.com/oxarium/oxarium) | installer, documentation, releases, benchmarks: start here, also for issues |
| [backend](https://github.com/oxarium/backend) | control plane: console API, sign-in, payments, analytics (Rust) |
| [node](https://github.com/oxarium/node) | node agent: containers, databases, backups, network (Rust) |
| [http-router](https://github.com/oxarium/http-router) | HTTP and TLS router (Rust) |
| [router](https://github.com/oxarium/router) | Postgres router and pooler (Rust) |
| [dashboard](https://github.com/oxarium/dashboard) | web console (SvelteKit) |
| [cli](https://github.com/oxarium/cli) | `oxa`: command line, MCP server, GitHub Action (Rust) |
| [sdk](https://github.com/oxarium/sdk) | SDK for apps on Oxarium (TypeScript) |

## Contributing

Try it, break it, and tell us: [issues](https://github.com/oxarium/oxarium/issues) are open for bugs, questions and ideas.
[CONTRIBUTING.md](CONTRIBUTING.md) says how a change gets in. Security problems go [here, privately](SECURITY.md).

## Licence

The platform is [AGPL-3.0](https://github.com/oxarium/backend/blob/main/LICENSE): use it for anything, and if you offer a changed version as a service, publish your
changes. The CLI, the SDK and this repository are [Apache-2.0](LICENSE).
