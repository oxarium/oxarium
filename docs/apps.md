# Apps

**Apps** in the console is a list of open-source apps that install with one click: WordPress, Nextcloud, n8n, Ghost, Grafana
and others. Pick one, press **Install**, and open it when it runs. Oxarium loads the images, makes the passwords, gives the app
its address with HTTPS and shows how to sign in the first time.

Every app is a project of its own, with its logs, its variables and its own domain if you give it one. A file that somebody uploads into an app may
have up to 10 GiB.

## The database

Many apps need Postgres. Most of them share one: the first app that needs it brings it, and each app gets a database and a login of its
own in it, which no other app can open. So ten apps take the memory of one Postgres, and all of them are in your backups. It is
apart from the databases of your own projects. A few apps bring their own Postgres, because they need an extension or make their
database themselves.

**More settings** has the choice **Its own Postgres**, which starts the one from the app's file instead. Redis, MySQL and
everything else always belongs to its app alone.

Beside the memory of the app itself, Oxarium takes about 35 MiB more while an app runs whose file has a `healthcheck`, once for all of them.

## Your own docker-compose

**Your own docker-compose** takes the file you have. Paste it or drop it: you see what it will create, and what is different
here, before you install anything.

- The service that publishes a port gets the web address. No other port of the server is opened.
- Named volumes become disks. A folder beside the file (`./data:/data`) becomes one too, and starts empty.
- `${NAME}` without a value is asked for. Passwords and keys that only the app's own services share are made when you leave them empty.
- A plain `postgres` is replaced by the shared one, unless you say otherwise.
- A service that is only there to set something up runs once and then stands there as **Done**. It runs again at the next deployment.
  Put `sleep 1` behind a command that is done at once, such as a `chown`: a service that is gone within a moment counts as failed.

Not possible: `build` (use a finished image), folders of the server, the Docker socket, `privileged` and the server's own network. The page says
which line it is.

Every app runs in a sandbox ([gVisor](https://gvisor.dev)), and two images have to be told so. A new ClickHouse (seen with 26.3) needs
`<skip_binary_checksum_checks>1</skip_binary_checksum_checks>` in its configuration, and Immich's own Postgres needs
`IGNORE_DATABASE_FSTYPE=true`. The apps of the catalogue have it set.

An optional `oxarium.json` beside it says the rest: which service has the address, which passwords to make, what to ask. Its
rules are those of the [catalogue](https://github.com/oxarium/apps/blob/main/CONTRIBUTING.md).

## Updates

A newer version in the catalogue changes nothing by itself. The app's page then shows **Update**. The app is backed up first. A service with a disk
stops before its new version starts, so the app is away for that moment. If the new version does not come up, the one before it is started again.

## Backups

Every app is backed up each night and before each update: its disks, and its database in the shared Postgres, both of the same moment.
There is nothing to turn on. The backups go where those of your databases go. A bucket keeps 7 days, and then one a week for 4 weeks. The
server's own disk keeps 3 days, and is lost with the server.

The app's page has them under **Backups**. **Restore** starts the app with the data of that time and the version that ran then; you can choose
the current version instead. What the app has now is kept for 24 hours, so you can go back.

An app goes on while it is backed up. It stands still for a moment in between: about a second, and up to three with a database or with very
many files. Whoever opens a page then waits that long and gets no error. When a file is too large for that, the page says so and offers
**Stop the app for each backup**.

From a terminal: `oxa apps backups`, `oxa apps backup`, `oxa apps restore`.

## Add an app

The list is the public repository [oxarium/apps](https://github.com/oxarium/apps): a `docker-compose.yml`, an `oxarium.json` and a logo for each app. A pull
request is started and opened by a machine before a person looks at it. Your server asks for the newest list once a day.
