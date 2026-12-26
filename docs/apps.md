# Apps

**Apps** in the console is a list of open-source apps that install with one click: WordPress, Nextcloud, n8n, Ghost, Grafana
and others. Pick one, press **Install**, and open it when it runs. Oxarium loads the images, makes the passwords, gives the app
its address with HTTPS and shows how to sign in the first time.

Every app is a project of its own, with its logs, its variables and its own domain if you give it one.

## The database

Many apps need Postgres. They share one: the first app that needs it brings it, and each app gets a database and a login of its
own in it, which no other app can open. So ten apps take the memory of one Postgres, and all of them are in your backups. It is
apart from the databases of your own projects.

**More settings** has the choice **Its own Postgres**, which starts the one from the app's file instead. Redis, MySQL and
everything else always belongs to its app alone.

## Your own docker-compose.yml

**Your own docker-compose.yml** takes the file you have. Paste it or drop it: you see what it will create, and what is different
here, before you install anything.

- The service that publishes a port gets the web address. No other port of the server is opened.
- Named volumes become disks. A folder beside the file (`./data:/data`) becomes one too, and starts empty.
- `${NAME}` without a value is asked for. Passwords and keys that only the app's own services share are made when you leave them empty.
- A plain `postgres` is replaced by the shared one, unless you say otherwise.

Not possible: `build` (use a finished image), folders of the server, the Docker socket, `privileged` and the server's own network. The page says
which line it is.

An optional `oxarium.json` beside it says the rest: which service has the address, which passwords to make, what to ask. Its
rules are those of the [catalogue](https://github.com/oxarium/apps/blob/main/CONTRIBUTING.md).

## Updates

A newer version in the catalogue changes nothing by itself. The app's page then shows **Update**. A service with a disk stops before its new version
starts, so the app is away for that moment. If the new version does not come up, the one before it is started again.

## Backups

The shared Postgres is backed up like every database. **The disks of the apps are not in the backups yet**: keep a copy of what is
only there, or make a snapshot of the server.

## Add an app

The list is the public repository [oxarium/apps](https://github.com/oxarium/apps): a `docker-compose.yml`, an `oxarium.json` and a logo for each app. A pull
request is started and opened by a machine before a person looks at it. Your server asks for the newest list once a day.
