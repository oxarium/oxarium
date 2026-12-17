# Using Oxarium

## First steps

1. Sign in at `https://console.<domain>` with the admin account. Set up the second factor (any
   TOTP app) when asked.
2. Create a project. Each project has environments (for example `production` and `preview`), each
   with its own variables, services and database.
3. Add a database: a private Postgres for the environment. Apps reach it through the variables
   Oxarium injects (`DATABASE_URL`); nothing is published to the internet unless you open it.
4. Deploy a service from an image or from source. It gets `https://<name>.apps.<domain>`, or your
   own domain with a Let's Encrypt certificate.

## The `oxa` command line

Create an API token in the console, then:

```sh
export OXA_API_URL=https://console.<domain>
oxa login                           # stores the token (read without echo)
oxa link                            # links the current directory to a project and environment
oxa deploy                          # build and deploy the current directory
oxa vars set KEY                    # the value is read from stdin or a hidden prompt
oxa db info                         # status, size, connection details, backup window
oxa db backups                      # retained backups and the restore window
oxa mcp                             # MCP server for AI agents
```

Tokens have the scopes you give them. Production changes made with a token can be held for an
owner's approval.

## Settings you skipped at install

Everything the installer asked as optional can be set later:

- **On the server:** in `/etc/oxarium/backend.env` (owner root, mode 0600). The file lists the
  optional settings commented out. After editing, run `systemctl restart oxarium-backend`;
  requests wait during the restart instead of failing.

## Backups and restore

With object storage configured, every database is backed up daily and its WAL is archived
continuously, so you can restore to any point in time within the retention window. Restores run
from the console or with `oxa db restore`. Without object storage there are no backups: add a bucket
before you keep data you can't lose.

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

App and database logs are in the console.

## Uninstall

```sh
sh install.sh uninstall              # keeps the control-plane database, settings and data
sh install.sh uninstall --purge      # removes everything on the server; object storage is untouched
```
