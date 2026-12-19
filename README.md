# Oxarium

[![ci](https://github.com/oxarium/oxarium/actions/workflows/ci.yml/badge.svg)](https://github.com/oxarium/oxarium/actions/workflows/ci.yml)

Run your apps, their Postgres databases, sign-in, billing and analytics on one server you own.

**Status:** early development, version 0.1, with no release yet. APIs, configuration and the
self-host layout may still change before 1.0.

Oxarium is an open-source platform for people who build and sell software: deploy a service from an
image or from source, give it a private Postgres database with backups and point-in-time restore,
add sign-in and payments for your users, and see who visits. Everything lives in one workspace you
can run from the web console, the `oxa` command line, or an AI agent.

```sh
curl -fsSL https://github.com/oxarium/oxarium/releases/latest/download/install.sh | sudo sh
```

## Why Oxarium

- **Small.** The whole platform runs on a server with 1 GB of memory. Its own services
  (control plane, its database, the node agent, the routers and the container runtime) take about
  140 MiB together; the rest is for your apps and databases ([benchmarks](docs/benchmarks.md)).
- **Databases that are private by default.** Every database sits behind a router with its own
  credentials; nothing is exposed to the internet unless you open it. There are no row-level
  policies to forget.
- **Deploys without downtime.** New versions start next to the old ones and take traffic only when
  healthy; sleeping apps wake on the first request instead of answering errors.
- **Batteries you would otherwise wire up yourself.** Sign-in for your apps (passwords, email codes and
  magic links, Google), a shared user base across your projects, billing with balances, web analytics,
  alerts, an audit log.
- **Made to be operated by agents.** A complete API, scoped tokens, approvals for production changes,
  and an MCP server in the CLI.
- **Yours.** Open source, on your hardware, with backups going to the S3-compatible bucket you choose.

## Quick start

You need:

- a Linux server with Debian 13 (tested; other Debian and Ubuntu releases with systemd should
  work), x86_64, 1 GB of memory or more;
- a domain with three DNS records pointing at the server: `console.<domain>`, `*.apps.<domain>`
  and `*.auth.<domain>`;
- ports 80 and 443 free and reachable (for Let's Encrypt certificates).

Run the installer as root and answer its questions:

```sh
curl -fsSL https://github.com/oxarium/oxarium/releases/latest/download/install.sh | sudo sh
```

It asks for the domain and the admin account (required), then for mail (SMTP), object storage for
backups, sign-in with GitHub or Google, Telegram alerts and the analytics mode. Every optional item
can be skipped and set later on the server. When it finishes, sign in at `https://console.<domain>`.

Unattended installs, every question and its environment variable: [docs/install.md](docs/install.md).

## Usage

- **Console:** `https://console.<domain>`: projects, environments, deployments, databases,
  sign-in, billing, analytics and settings.
- **CLI:** `oxa` deploys from your machine or CI, manages variables and databases, and serves MCP
  for agents.
- **Server:** `sh install.sh status`, `sh install.sh upgrade`, `sh install.sh uninstall`.

More in [docs/usage.md](docs/usage.md). Security notes: [docs/security.md](docs/security.md).

## Components

| Repository | What it is |
| --- | --- |
| [oxarium/oxarium](https://github.com/oxarium/oxarium) | This repository: installer, documentation, releases, issues |
| [oxarium/backend](https://github.com/oxarium/backend) | Control plane and API (Rust) |
| [oxarium/node](https://github.com/oxarium/node) | Node agent: containers, databases, network (Rust) |
| [oxarium/router](https://github.com/oxarium/router) | Postgres router (Rust) |
| [oxarium/http-router](https://github.com/oxarium/http-router) | HTTP and TLS router, wakes sleeping apps (Rust) |
| [oxarium/dashboard](https://github.com/oxarium/dashboard) | Web console (SvelteKit) |
| [oxarium/cli](https://github.com/oxarium/cli) | `oxa` command line and MCP server (Rust) |
| [oxarium/sdk](https://github.com/oxarium/sdk) | SDK for apps running on Oxarium |
| [oxarium/contract](https://github.com/oxarium/contract) | API contract and node protocol |

## License

This repository (installer and documentation) is licensed under the
[Apache License 2.0](LICENSE). The platform components are licensed under the GNU Affero General
Public License v3.0; see each repository.
