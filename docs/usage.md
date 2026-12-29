# Using Oxarium

## First steps

1. Sign in at the console's address, `https://203.0.113.5` or `https://console.<domain>`, with the
   account you gave the installer. Set up the second factor (any TOTP app) when asked.
2. Create a project. Each project has environments (for example `production` and `preview`), each
   with its own variables, services and database.
3. Add a database: a Postgres of its own for the environment. Apps reach it through the variables
   Oxarium injects (`DATABASE_URL`). It has no port on the internet; from your own machine you
   reach it with `oxa db tunnel`. Redis, MySQL, MongoDB and others come as [add-ons](add-ons.md).
4. Deploy your app: paste the address of its [Git repository](git.md), or run `oxa deploy` on your
   own machine (below). Each service gets
   `https://<service>-<project>.apps.<domain>`, or your own domain with a Let's Encrypt certificate.
   On a server without a domain, `<domain>` is a name made of its address: `203-0-113-5.nip.io`.
   Files that a service writes are gone with its next deployment, unless they lie on [a disk](disks.md).

## The `oxa` command line

On your own machine, Linux or macOS (for Windows take the `.exe` from the
[releases](https://github.com/oxarium/cli/releases)):

```sh
curl -fsSL https://github.com/oxarium/cli/releases/latest/download/install.sh | sh
```

It goes into `~/.local/bin` and needs no root. Create an API token in the
console, then:

```sh
export OXA_API_URL=https://203.0.113.5   # the console's address
oxa login                           # stores the token (read without echo)
oxa link                            # links the current directory to a project and environment
oxa deploy                          # builds here with Docker, pushes to the server, deploys
oxa deploy --image web=ghcr.io/you/web@sha256:…   # or: the service `web` runs this image
oxa vars set KEY                    # the value is read from stdin or a hidden prompt
oxa db info                         # status, size, connection details, backup window
oxa db backups                      # retained backups and the restore window
oxa db tunnel                       # psql or a migration tool on your machine, through the console
oxa exec web                        # a terminal in the running service `web`, or one command after --
oxa apps install uptime-kuma        # an app of the catalogue, or your own compose file with -f
oxa addons add redis                # Redis beside your own services, which get REDIS_URL
oxa alerts list                     # what needs you
oxa mcp                             # MCP server for AI agents
```

More about them: [Git](git.md), [`oxarium.toml`](oxarium-toml.md), [apps](apps.md), [add-ons](add-ons.md), [disks](disks.md), [a terminal in a running service](exec.md), [alerts](alerts.md).

Tokens have the scopes you give them. Production changes made with a token can be held for an
owner's approval.

`oxa deploy` builds with Docker on your machine, and the server keeps the images
[in its own registry](install.md#the-image-registry-on-this-server). No Docker there? The server can build
[from a Git repository](git.md) itself.

## Deploy from GitHub Actions

Every push to `main` deploys to production, and every pull request to a preview environment of its
own. Store an API token with the scopes `projects:read`, `deployments:read` and `deployments:write`
as the repository secret `OXARIUM_TOKEN`, then add `.github/workflows/deploy.yml`:

```yaml
name: deploy
on:
  push:
    branches: [main]
  pull_request:
permissions:
  contents: read
jobs:
  deploy:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
      - uses: oxarium/cli/deploy-action@v0.1.0
        with:
          api-url: https://console.example.com
          token: ${{ secrets.OXARIUM_TOKEN }}
          project: shop
```

**A deployment to production waits for a person.** An API token cannot change production on its own,
so a push to `main` builds and pushes the images, and the deployment then waits until an admin
approves it in the console (the workspace overview shows what waits). The step ends successfully
with the output `status: held`. Previews and other environments deploy without waiting: set
`environment: staging` (an environment of the project) to have pushes go there instead.

A console with a self-signed certificate needs the server's CA on the runner first, for Docker
(`/etc/docker/certs.d/<console>/ca.crt`) and for `oxa` (`OXA_CA_FILE`). Let's Encrypt needs
nothing.

## Settings you skipped at install

Everything the installer asked as optional can be set later:

- **From your terminal:** `oxa settings` signs in as the admin (password, then the code from your
  authenticator app), changes one group, and signs out again. Each change is checked live before
  it is stored: a test mail to you, a test object written and deleted, the OAuth app or bot
  token checked with GitHub, Google or Telegram. Secrets come from a file or a hidden prompt and
  are never shown again; they are stored encrypted. The server restarts itself in a few seconds
  to apply the change.

  ```sh
  oxa settings                                   # each group: unset, set here, or from backend.env
  oxa settings smtp --from 'Oxarium <login@example.com>' --url-file smtp-url.txt
  oxa settings storage --endpoint https://<account>.r2.cloudflarestorage.com --bucket backups \
                       --access-key-id <id>        # asks for the secret key
  oxa settings oauth --github-client-id <id>     # asks for the client secret
  oxa settings telegram --bot-username my_alerts_bot
  oxa settings analytics --mode off
  oxa settings test smtp                         # check what the server runs with now
  oxa settings show storage
  oxa settings forget telegram
  ```

- **On the server:** in `/etc/oxarium/backend.env` (owner root, mode 0600). The file lists the
  optional settings commented out. After editing, run `systemctl restart oxarium-backend`;
  requests wait during the restart instead of failing. A group set there is read-only for
  `oxa settings` until you remove its lines.

## Your tables from the browser

`supabase-js` reads and writes your tables over HTTP, with `from()` and `rpc()`. An admin of the workspace switches it
on for the whole project: **Database → Settings → Data API**. The card shows each environment's address and the public
key; a deployed app has them as `OXARIUM_API_URL` and `OXARIUM_PUBLISHABLE_KEY`.

```js
import { createClient } from '@supabase/supabase-js'

const oxarium = createClient('https://<project>.apps.example.com', '<public key>')
await oxarium.auth.signInWithPassword({ email, password })
await oxarium.from('tasks').insert({ title: 'Write to the table' })
const { data, error } = await oxarium.from('tasks').select('id, title').order('id')
```

Everybody can read the public key, so the database decides who sees which rows, with
[row level security](https://www.postgresql.org/docs/18/ddl-rowsecurity.html) (RLS):

```sql
CREATE TABLE tasks (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  owner uuid NOT NULL DEFAULT auth.uid(),
  title text NOT NULL
);
ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;
CREATE POLICY own_rows ON tasks TO authenticated
  USING (owner = (SELECT auth.uid())) WITH CHECK (owner = (SELECT auth.uid()));
```

- A table without RLS answers as if it did not exist, and one without a policy has no rows. RLS is switched on for new
  tables by itself.
- A function answers `rpc()` once you allow it: `GRANT EXECUTE ON FUNCTION open_tasks() TO authenticated`.
- The secret key (`OXARIUM_SECRET_KEY`) skips RLS. Keep it on your server: a browser that sends it is refused.
- Your app's server goes on reading every row through `DATABASE_URL`. If your tables have RLS already, the console asks.
- **Advice** beside the switch names policies that let too much through or are slow, with the SQL that repairs them.
- **Limits per request** are yours to set there: 1,000 rows at first, and 3 seconds for visitors, 8 for signed-in users and for your server. A function
  can have a time of its own: `ALTER FUNCTION report() SET statement_timeout = '30s'`.
- The database's overview shows the requests, the errors and how long the answers take.
- Not there: realtime, file storage, GraphQL, and computed columns.

Your tables are at Supabase now? [Moving from Supabase](import.md)

## Sign-in, payments and analytics in your app

The [SDK](https://github.com/oxarium/sdk) has a short guide for each ([Bahasa Indonesia](https://github.com/oxarium/sdk/tree/main/docs/id)):

- [Add sign-in in 5 minutes](https://github.com/oxarium/sdk/blob/main/docs/en/auth.md)
- [Sell a plan and gate a feature on it](https://github.com/oxarium/sdk/blob/main/docs/en/billing.md)
- [Charge credits per use](https://github.com/oxarium/sdk/blob/main/docs/en/ledger.md)
- [Count page views and events without cookies](https://github.com/oxarium/sdk/blob/main/docs/en/analytics.md)
- [React to payments and user changes](https://github.com/oxarium/sdk/blob/main/docs/en/webhooks.md)

`oxa init` starts a small app that has sign-in and a checkout already. An app made for Supabase Auth keeps its `supabase-js` calls;
[Moving from Supabase](import.md) says what stays behind.

## Connection pools

An upgrade can replace the Postgres router. Connections that rest in your app's pool are closed then, and
your driver opens new ones. Two drivers want a line for that:

```js
// node-postgres: without a listener the error of a resting connection ends the process
pool.on('error', (err) => console.error('idle connection ended:', err.code, err.message));
```

```python
# psycopg_pool: looks at a connection before your code gets it
pool = ConnectionPool(conninfo, check=ConnectionPool.check_connection)
```

`LISTEN` and a session's `pg_advisory_lock` work through `DATABASE_URL` since 0.1.3. Whoever uses one keeps a connection to Postgres until it
gives it back, so let one process listen for the others.

## Backups and restore

Every database is backed up daily and its WAL is archived every few minutes. You can restore it to any
time in the last 7 days, or to a retained backup, into a new database or in place. Writes from the last
few minutes before that time may not be archived yet. Restores run from the console or with `oxa db restore`.

Without a bucket the backups stay [on this server](install.md#backups-on-this-server): they go back 3 days
instead of 7, and are lost together with it. Set a bucket before you keep data you can't lose
(`oxa settings storage`): within minutes every database has its first backup there.

### If the server is lost

With a bucket the platform backs itself up too: accounts, projects, settings and the keys of the database backups, encrypted with
your **recovery key**. The install shows that key once. Keep it away from the server: the bucket and the key bring everything back
on a new one, and nothing else does.

```sh
sudo oxarium-install recovery-key      # prints it again
sudo sh install.sh restore             # on the new server
```

Images in the server's own registry are not in the backup: deploy those apps once more. [How it works](install.md#the-platforms-own-backup-and-a-lost-server)

## Upgrades

```sh
sh install.sh upgrade
```

The new release starts next to the old one. The control plane's sockets stay open across the
restart, so no request is refused. If the new release doesn't become healthy, the old one is
started again. Apps and databases keep running throughout.

## Status and logs

```sh
sh install.sh status                 # services, health and memory per service
journalctl -u oxarium-backend        # control plane
journalctl -u oxarium-node           # node agent
```

App logs are in the console, a minute or two after your app wrote them.

## Uninstall

```sh
sh install.sh uninstall              # keeps the control-plane database, settings and data
sh install.sh uninstall --purge      # removes everything on the server, its backups too; a bucket is untouched
```
