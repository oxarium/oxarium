# Every app of the catalogue, on a server

The workflow `apps` (`.github/workflows/apps.yml`, run by hand) installs Oxarium on fresh virtual machines, as the gate
`one-server` does (`tests/one-server/README.md`), and then the apps of [oxarium/apps](https://github.com/oxarium/apps) on
them, through the console's own API. It needs release dry runs of the components with the app store in them.

For each app of the newest published catalogue, one after the other on a machine with 4 GB:

1. The check of the install has no error, and only the questions that have no default are answered.
2. The click. The seconds count until the app's page answers through the server's HTTPS edge, the images loaded from
   their registries included. A page that asks for a password is a page that answers.
3. The app is installed over itself: new containers on the same disks and the same database. Its page answers again.
4. The project is deleted, and the next app waits until the memory is there.

On one more machine, with 2 GB, first the store in Chrome (`store.mjs`):

- It shows every app of the catalogue, with its logo.
- WordPress answers within 90 seconds of the click on "Install", with nothing typed.
- A `docker-compose.yml` with two services is pasted, installed, and changed where it runs.
- Both are deleted.

Then, all at the same time (`together`):

- An update to an image that takes more than half a minute to load: the page answers until the new version starts, and is
  away no longer than with an image that is there at once.
- WordPress's first page is filled in as a person does it, and what was written is there after an update.
- Five apps share one Postgres.
- The `docker-compose.yml` of WordPress's page on Docker Hub runs as it is pasted.
- After a restart of the machine all of them are back, with their content.

The last job puts all machines into one table. A failed app fails the run, and its machine keeps what the services wrote.
