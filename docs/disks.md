# Disks: files that stay

Each deployment starts your code in a new container, and the files that it wrote in the old one are not there. Most data belongs in
[the database](usage.md#first-steps). SQLite, uploads and the like need a folder that stays: a disk.

## SQLite works by itself

When Oxarium builds your code, it looks whether the code keeps its data in a file. If it does, the first deployment of the service makes a disk for it
and sets the variables that say where the file lies. The deployment lists both under **Set up**. Where the code names the file itself, such as
`app.db` beside it, the build leaves a link to the disk there.

A service that has run before gets none by itself. Its data lies in the container that runs now, and a new disk would begin without it. The deployment
then says so and offers **Keep on a disk**. What the service has saved since its last deployment does not come along, so save first what you need.

A file that your code only reads needs no disk. It comes with the repository, and its next version would not arrive on one.

## Give a service a disk

Choose **Add disk** in the settings of the service, or write it into `oxarium.toml`:

```toml
[services.web]
disks = { data = "/data", uploads = "/app/uploads" }
```

That is a name and a folder, up to 8 for a service, and it counts from the next deployment on. What your image has in that folder goes onto the new disk
once. After that no deployment changes anything on it.

The folder is one of its own: not `/`, not `/app` itself, where your code lies, and none of the system's such as `/etc` or `/tmp`. `disks = {}` says that
the service shall have none, and then Oxarium makes none.

## One instance

A service with a disk runs as one instance, and a deployment stops the old version before it starts the new one. Two at once would write to the same
files. Requests wait meanwhile.

Each disk belongs to one service in one environment. What several services share belongs in the database: a SQLite file that two of them write to gets
damaged. A preview begins with new disks, and they are gone with it.

The `[release]` command runs beside the old version and does not see the disks. Let your code bring a SQLite file up to date when it starts.

## Backups

The disks of production are backed up each night, with nothing to turn on, and whenever you choose **Back up now** under **Backups**. They go where
[the backups of your apps](apps.md#backups) go, and are kept as long. Previews have none.

**There is no backup before a deployment**, because people deploy many times a day. When a new version is going to change your files, make one first.

**Restore** brings all disks of the environment back, and the version that ran at that time; you can keep the current version instead. The database stays
as it is. What the disks have now is kept for 24 hours, so you can go back.

## After a lost server

First [bring the server back](install.md#the-platforms-own-backup-and-a-lost-server). What it had built is gone with it, so your services then wait for a
new deployment. That deployment fetches the newest backup of the disks, and starts your code when they are there.

Without a backup it fails and says why. It begins with empty disks only when you choose **Start empty**, or `oxa deploy --empty-disks`. A preview always
does, because it has no backups.

## Disks that nothing uses any more

Take a disk out of the settings or delete its service, and the disk stays, with what is on it, also in the backups. Under **Compute** it is listed as
**no longer used**. A service of the same name that gets it again finds everything there.

An admin deletes it by typing its name. The data is gone 24 hours later.

## From a terminal

```sh
oxa disks                             # what the services keep, and what nothing uses any more
oxa disks backup                      # now; `backups` lists them
oxa disks restore <backup>            # --keep-version: only the files. --undo takes the last one back
oxa deploy --empty-disks              # after a lost server, when there is no backup
oxa exec web -- ls -l /data           # what is on it
```

## For agents

Each deployment tells an agent which disk it has made, and which file still has none. The MCP tool `disks_list` shows the disks, `apps_backups` their
backups. `apps_restore` waits for a person's yes. No tool deletes a disk.

## Good to know

- All disks of an environment are on one server, and the services that have some run there.
- A static site has none, because it runs no code of its own. An [app](apps.md) has the disks of its compose file.
- A cron job with a disk runs once at a time: a new version stops a run that is still under way.
