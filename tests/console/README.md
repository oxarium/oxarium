# The console against a real control plane

The dashboard's own browser tests run on made-up data, and the control plane's tests know no browser. Here both parts of
a release dry run meet: the program of `oxarium/backend` with a Postgres beside it, the build of `oxarium/dashboard`
served by it, and Chrome. There is no server behind it, so nothing that needs one: that is
[one-server](../one-server/README.md) and [apps](../apps/README.md).

`.github/workflows/console.yml` runs it, by hand, with the ids of two dry runs. A run takes about two minutes.

| Part | What it does |
|---|---|
| `alerts.mjs` | Adds a webhook, a Discord and a Slack channel, reads what a receiver on the same machine gets, checks the signatures with the key that the console shows, lets an address disappear and gives it a new one, and lets an agent ask for something |

An address in the console begins with `https://`. The receiver has no certificate, so the test puts its address into the
request between the browser and the control plane, which is told to let this one through (`OUTBOUND_ALLOW_HOSTS`).
Everything else is sent as the console sends it.

Pictures of each step, light and dark, wide and narrow, are kept with the run.
