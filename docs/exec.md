# A terminal in a running service

Sometimes the quickest way is to look inside: a migration, a forgotten password in WordPress or Nextcloud, a file that should be there.

In the console it is **Compute**, **Terminal**. From your own machine:

```sh
oxa exec web                                  # a terminal
oxa exec web -- php artisan migrate --force   # one command; oxa ends with its exit code
oxa exec -i web -- psql < dump.sql            # with input
oxa exec -e PASSWORD web -- ./reset.sh        # with the value that PASSWORD has on your machine
```

A command runs as the container's own user, with its variables, its limits and its network. It cannot ask for more. What it writes is gone with the
container, unless it lies on [a disk](disks.md) of the service.

## Who may

Developers may, on production only admins. An API token needs the scope `services:exec`. No preset has it, because whoever runs a command can read every
variable of the service.

On production a token gets no terminal, and each of its commands waits until an admin has read and approved it. The approval is good for that one call.

**The audit log keeps every command**, but never its input and never the values you pass with `-e`. So a password belongs there, and not into the command.

## For agents

The MCP tool `services_exec` runs one command. The agent gets the exit code and the last 64 KiB of what was printed. A command never runs twice by
itself, also when the server restarts in between: then the answer says that nobody knows how it ended.

## Good to know

- No shell reads the command. Write `sh -c "ls | wc -l"` when you need one.
- An image without a shell has no terminal. Name one of its programs instead.
- A sleeping service is woken first. A paused one, one with 0 instances and a cron job have nothing that a command could run in.
- A command that takes more memory than the service has left takes the service down with it. It starts again by itself.
- A terminal closes after 30 minutes in which nothing happened, and when a deployment replaces its container.
- On Windows `oxa exec` runs commands, but opens no terminal.
