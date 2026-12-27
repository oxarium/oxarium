# Oxarium and other self-hosted platforms

What each platform documents about itself, with the page that says it. Read on 24 December 2026 for Coolify 4.7.13, Dokploy
0.31.13, CapRover 1.17.0 and Supabase's self-hosted setup 0.8.7. A dash means that we found nothing about it in the
project's documentation (and, for the three panels, in the source of that version). It does not mean that it cannot be done.

These are not the same kind of product. Coolify, Dokploy and CapRover are deployment panels: they run your apps, and sign-in,
payments and analytics are further apps that you add. Supabase is a backend, and your app runs somewhere else. Oxarium does
both parts, for one server.

Something wrong or out of date? Please [open an issue](https://github.com/oxarium/oxarium/issues).

## Running apps

| | Oxarium | Coolify | Dokploy | CapRover | Supabase, self-hosted |
| --- | --- | --- | --- | --- | --- |
| Your own apps | [Git](git.md), Dockerfile, images | [Git, Dockerfile, Nixpacks, Compose, images](https://coolify.io/docs/applications/builds/overview) | [Git, Dockerfile, buildpacks, Compose, images](https://docs.dokploy.com/docs/core/features) | [Git](https://caprover.com/docs/deployments/git), [Dockerfile and images](https://caprover.com/docs/reference/captain-definition) | [Edge Functions](https://supabase.com/docs/guides/self-hosting/self-hosted-functions) |
| Docker Compose | [yes, with finished images](apps.md#your-own-docker-compose) | yes | yes | [a subset, experimental](https://caprover.com/docs/deployments/other/docker-compose) | – |
| Ready-made apps | [136](https://github.com/oxarium/apps) | [376](https://github.com/coollabsio/coolify/blob/v4.7.13/templates/service-templates.json) | [853](https://templates.dokploy.com/meta.json) | [371](https://oneclickapps.caprover.com/v5/list) | – |
| Preview environments | yes, each with its own database | [yes](https://coolify.io/docs/applications/deployments/preview-deployments) | [with GitHub](https://docs.dokploy.com/docs/core/applications/preview-deployments) | – | [no](https://supabase.com/features/branching) |
| New version without downtime | takes traffic once its health check answers | [rolling updates, no guarantee](https://coolify.io/docs/applications/deployments/rolling-updates) | [with a health check, to be set up](https://docs.dokploy.com/docs/core/applications/zero-downtime) | [start-first; apps with data stop first](https://caprover.com/docs/scaling) | – |
| Idle apps sleep and wake on a request | yes | – | – | – | [functions only](https://supabase.com/docs/guides/self-hosting/self-hosted-functions) |
| What separates an app from the server | gVisor sandbox | [Docker container](https://coolify.io/docs/concepts) | Docker container ([sandboxes](https://docs.dokploy.com/docs/core/sandboxes) are a separate feature) | [Docker container](https://caprover.com/docs/fundamentals/how-caprover-works) | Docker container |
| More than one server | no | [yes](https://coolify.io/docs/core/infrastructure/scaling/multi-server-deployments) | [yes](https://docs.dokploy.com/docs/core/cluster) | [yes](https://caprover.com/docs/scaling/multi-node) | [up to you](https://supabase.com/docs/guides/self-hosting) |

## Data

| | Oxarium | Coolify | Dokploy | CapRover | Supabase, self-hosted |
| --- | --- | --- | --- | --- | --- |
| Databases | Postgres 18, and [nine kinds as add-ons](add-ons.md) | [nine kinds](https://coolify.io/docs/databases) | [six kinds](https://docs.dokploy.com/docs/core/databases) | [as ready-made apps](https://caprover.com/docs/data-persistence/deploy-databases) | Postgres 17 |
| Connection pooler for Postgres | yes | – | – | – | [yes](https://supabase.com/docs/guides/self-hosting/accessing-postgres) |
| Scheduled backups to S3 | daily, and the WAL every few minutes | [yes](https://coolify.io/docs/databases/backups) | [yes, not for Redis](https://docs.dokploy.com/docs/core/databases/backups) | [settings only](https://caprover.com/docs/data-persistence/backup-data) | [up to you](https://supabase.com/docs/guides/self-hosting) |
| Restore to a point in time | any moment of the last 7 days, 3 without a bucket | [no](https://coolify.io/docs/databases) | – | – | [with WAL-G, set up by you](https://supabase.com/features/database-backups) |
| Backup of the platform itself, for the day the server is lost | [to S3 every 10 minutes when something changed, encrypted](install.md#the-platforms-own-backup-and-a-lost-server) | [daily, with a copy on S3](https://coolify.io/docs/core/backup-and-recovery/instance-backup) | [scheduled, to S3](https://docs.dokploy.com/docs/core/backups) | [a file to download](https://caprover.com/docs/server/backup) | [up to you](https://supabase.com/docs/guides/self-hosting) |
| REST API over your tables, guarded by row level security | [yes](usage.md#your-tables-from-the-browser) | [Supabase as a ready-made app](https://github.com/coollabsio/coolify/blob/v4.7.13/templates/compose/supabase.yaml) | [Supabase as a ready-made app](https://github.com/Dokploy/templates/tree/canary/blueprints/supabase) | – | [yes](https://supabase.com/docs/guides/api) |
| File storage, realtime | not yet | as ready-made apps | as ready-made apps | as ready-made apps | [yes](https://supabase.com/docs/guides/self-hosting/docker) |

## For the users of your app

| | Oxarium | Coolify | Dokploy | CapRover | Supabase, self-hosted |
| --- | --- | --- | --- | --- | --- |
| Sign-in | yes | as a ready-made app | as a ready-made app; [a login gate in the paid edition](https://docs.dokploy.com/docs/core/enterprise/sso/application-authentication) | as a ready-made app | [yes, with phone and SAML too](https://supabase.com/features/social-sign-in) |
| Payments, balances, subscriptions | yes | as a ready-made app | as a ready-made app | as a ready-made app | – |
| Visitor analytics | yes | [from the proxy's log, off by default](https://coolify.io/docs/core/observability/monitoring/traffic-analytics) | [a list of requests](https://docs.dokploy.com/docs/core/interface-overview) | [reports from the web server's log](https://caprover.com/docs/server/netdata) | – |

## Running the platform

| | Oxarium | Coolify | Dokploy | CapRover | Supabase, self-hosted |
| --- | --- | --- | --- | --- | --- |
| Smallest server it asks for | 1 GB of memory | [2 GB, 2 cores, 10 GB of disk](https://coolify.io/docs/start-with-self-hosted) | [2 GB, 30 GB of disk](https://docs.dokploy.com/docs/core/installation) | [1 GB, 5 GB of disk](https://caprover.com/docs/get-started) | [4 GB, 2 cores, 40 GB of disk](https://supabase.com/docs/guides/self-hosting/docker) |
| ARM servers | no | yes | yes | yes | yes |
| MCP server for AI agents | yes | [yes](https://coolify.io/docs/mcp/overview) | [a separate package](https://docs.dokploy.com/docs/core/mcp) | – | [yes](https://supabase.com/docs/guides/self-hosting/enable-mcp) |
| An agent's change to production waits for a person | on the server | [if the agent's program asks](https://coolify.io/docs/mcp/security) | [if the agent's program asks](https://docs.dokploy.com/docs/core/mcp) | – | [if the agent's program asks](https://supabase.com/docs/guides/self-hosting/enable-mcp) |
| Two-factor sign-in to the console | yes | [yes](https://coolify.io/docs/core/security/authentication/2fa) | [yes](https://docs.dokploy.com/docs/core/account-security) | [paid edition](https://caprover.com/docs/server) | [one password for the dashboard](https://supabase.com/docs/guides/self-hosting/docker) |
| Audit log | yes | [yes](https://coolify.io/docs/core/team/audit-log) | [paid edition](https://docs.dokploy.com/docs/core/enterprise/audit-logs) | – | – |
| Teams and roles | yes | [yes](https://coolify.io/docs/core/team/roles-and-permissions) | [yes](https://docs.dokploy.com/docs/core/differences) | [no](https://caprover.com/compare/coolify/) | [no, a single project](https://supabase.com/docs/guides/self-hosting) |
| Licence | AGPL-3.0; CLI, SDK and installer Apache-2.0 | [Apache-2.0](https://github.com/coollabsio/coolify/blob/v4.7.13/LICENSE) | [Apache-2.0](https://github.com/Dokploy/dokploy/blob/v0.31.13/LICENSE.MD) and [a source-available part](https://github.com/Dokploy/dokploy/blob/v0.31.13/LICENSE_PROPRIETARY.md) | [Apache-2.0](https://github.com/caprover/caprover/blob/v1.17.0/LICENSE) | [Apache-2.0](https://github.com/supabase/supabase/blob/master/LICENSE) |
| First release | [December 2026](https://github.com/oxarium/oxarium/releases/tag/v0.1.0) | [2021](https://github.com/coollabsio/coolify/releases/tag/v1.0.0) | [2024](https://github.com/Dokploy/dokploy/releases/tag/v0.0.1) | [2017](https://github.com/caprover/caprover/releases/tag/v0.1.2) | [2020](https://github.com/supabase/supabase/releases/tag/0.0.4) |

How much memory and CPU time each of them takes is measured, not quoted: [benchmarks](benchmarks.md#next-to-other-platforms).

Names and trademarks belong to their owners. None of these projects is affiliated with Oxarium.
