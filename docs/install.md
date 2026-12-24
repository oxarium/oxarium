# Installing Oxarium

```sh
curl -fsSL https://github.com/oxarium/oxarium/releases/latest/download/install.sh | sudo sh
```

> [!NOTE]
> This line works from 0.1.0 on. The trial release has its own on
> [its page](https://github.com/oxarium/oxarium/releases/tag/v0.1.0-rc.3).

The script is attached to every release next to the release archive and its `SHA256SUMS`. To read
it before running it:

```sh
curl -fsSLO https://github.com/oxarium/oxarium/releases/latest/download/install.sh
less install.sh
sudo sh install.sh
```

## Before you start

- **A server of its own:** Debian 13 or 12, or Ubuntu 24.04 or 22.04, on x86_64, with at least 1 GB of
  memory and no Docker on it. A virtual machine (KVM) or hardware: a container-based one (LXC, OpenVZ)
  has no kernel of its own.
- **A domain is optional**: see [how people reach the server](#how-people-reach-the-server).
- **Ports 80 and 443 open** from the internet, in your provider's firewall too. Let's Encrypt asks on
  port 80. When the server has a firewall of its own (`ufw`, or iptables or nftables that refuse the
  rest, as in Oracle Cloud's images), the installer stops before its questions and prints the commands
  that let Oxarium through.
- **`curl`**, which a minimal Debian lacks: `apt-get install curl`. Signed in as root, leave out `sudo`.

## How people reach the server

The installer's first question. It fills in the server's address, so Enter is an answer.

| | Console | Apps and sign-in pages | To set up |
| --- | --- | --- | --- |
| **Its address** (default) | `https://203.0.113.5` | `web.apps.203-0-113-5.nip.io` | nothing |
| **A free nip.io name** | `https://console.203-0-113-5.nip.io` | `web.apps.203-0-113-5.nip.io` | nothing |
| **Your own domain** | `https://console.example.com` | `web.apps.example.com` | three DNS records |

- **Its address:** Let's Encrypt gives the console a certificate for the address itself. It lasts six days and
  is renewed halfway. Google has no sign-in for a console at an address; GitHub does.
- **nip.io** answers every name in front of `203-0-113-5.nip.io` with 203.0.113.5. An address has no names below
  it, so the first way uses it for apps too. It is somebody else's free service: whoever runs it decides where these
  names lead, some networks do not answer them, and all its users share one
  [certificate limit](https://letsencrypt.org/docs/rate-limits/). When that is used up, browsers warn about an app until
  its certificate comes; a console at the address is not affected. For something that lasts, use a domain.
- **Your own domain:** A records for `console.<domain>`, `*.apps.<domain>` and `*.auth.<domain>` that lead to the
  server's IPv4 address. No AAAA records: Oxarium does not listen on IPv6 yet. At Cloudflare set them to
  **DNS only** (the grey cloud): its free certificate
  [covers one level of names](https://developers.cloudflare.com/ssl/edge-certificates/universal-ssl/limitations/),
  so `web.apps.<domain>` would have none behind its proxy.
- **A server that knows only a private address** (AWS, Oracle Cloud, Google Cloud, a home network): the installer
  asks Cloudflare's 1.1.1.1 which address others see and offers that. For use inside one network alone, type the
  server's own; it then has a self-signed certificate, because Let's Encrypt cannot look in.

### A domain later

Start with the address, and give the server a domain when you have one. Set the three A records first, then on the server:

```sh
sudo oxarium-install domain example.com
```

It checks that the names lead to this server, shows the old and the new ones, and asks once. Projects, databases, users and
apps stay as they are; the apps start again one after another, new beside old. If the server cannot take the new names, it goes
back to its old ones by itself.

- **The old names go on for 90 days.** A page opened there leads to its new address; webhooks, API calls and `oxa` are answered
  as before. At the end the command lists what you have to change elsewhere, for example the callback address at Google.
- **You sign in to the console once more.** Your apps' users stay signed in.
- The same command moves the server to another domain, or back: `sudo oxarium-install domain 203.0.113.5`.

## What it does

1. **Downloads the release** for your choice of version (`--version`, default the latest). It
   checks the archive against the release's `SHA256SUMS` and goes no further on a mismatch.
2. **Checks the server:**
   - root, Linux on x86_64 with a kernel of its own (no LXC, no OpenVZ), systemd, Debian or Ubuntu (apt);
   - at least 900 MiB of memory (a container's memory limit counts);
   - no Docker, containerd or Kubernetes on it: Oxarium brings its own containerd, which would
     break their containers, so it needs a server of its own;
   - nobody on the ports it answers on (80 and 443, and some on the server's own address);
   - no firewall that would cut the apps off;
   - a private range for the apps that touches none of the server's own networks;
   - Oxarium not already installed.
3. **Asks the questions below**, then shows a summary and asks once more before changing anything.
4. **Runs the release's `oxarium-install`:**
   - installs Postgres 18 from the PostgreSQL apt repository (its signing key is checked against a
     pinned fingerprint), nftables and wireguard-tools;
   - installs containerd, runc and the CNI plugins from pinned downloads with checksums;
   - creates the control-plane database with fresh random secrets;
   - installs the image registry that `oxa deploy` pushes to ([below](#the-image-registry-on-this-server));
   - turns off LLMNR and mDNS in systemd-resolved, where it runs
     (`/etc/systemd/resolved.conf.d/oxarium.conf`): they answer name queries from the whole network
     on every address, and a server has no use for them; a file of yours that sorts after it wins;
   - starts the control plane and the node agent, and waits until the console answers through the
     server's own HTTPS edge;
   - with Let's Encrypt, waits for the console's certificate. When there is none, it prints what
     Let's Encrypt said, and the install is complete all the same.
5. **Creates your admin account and prints a health summary.**

On a 1 GB server with a fast connection the whole run takes about a minute and a half (see
[benchmarks](benchmarks.md#installing)). A server that has just been created updates itself first; the
installer waits for that and says so.

### No certificate yet

The self-signed one serves until Let's Encrypt has issued one, and browsers warn. The control plane
asks again after 15 minutes, then less and less often, once a day at last. After you have fixed the DNS
record or the firewall, ask at once:

```sh
sudo oxarium-install certificates          # every name, its certificate, and what went wrong
sudo oxarium-install certificates --retry
```

## The questions

How the server is reached, and your account. One more question covers everything optional below: Enter leaves
it for later (`oxa settings`, [usage](usage.md#settings-you-skipped-at-install)). A workspace can also
use its own SMTP server for its sign-in mail, set in the console.

| Question | Notes | `--yes` variable |
| --- | --- | --- |
| Address | [The three ways](#how-people-reach-the-server). For a domain the installer looks its names up and tells you where they lead. | `OXARIUM_DOMAIN` = `203.0.113.5`, `203-0-113-5.nip.io` or `example.com` |
| Your account | Email, name, password (at least 10 characters, typed twice, never shown) and the first workspace's name. This account owns the first workspace and runs the server. It sets up a second factor (TOTP) at first sign-in. | `OXARIUM_ADMIN_EMAIL`, `OXARIUM_ADMIN_NAME`, `OXARIUM_ADMIN_PASSWORD_FILE`, `OXARIUM_WORKSPACE_NAME` |
| Certificates (with a domain) | 1. Let's Encrypt for the console, app and sign-in hosts (ports 80 and 443 reachable), with your email address as the contact; a self-signed certificate serves until they are issued. 2. Your own wildcard certificate. 3. Self-signed only. Without a domain it is 1, in a private network 3. | `OXARIUM_TLS` = `letsencrypt`, `files` or `self-signed`; `OXARIUM_ACME_EMAIL` for another contact; `OXARIUM_TLS_CERT`, `OXARIUM_TLS_KEY` |
| Mail (optional) | SMTP host, port (465 TLS or 587 STARTTLS), user, password, from address. Without it, sign-in codes and invitations are not sent, and the admin signs in by password. | `OXARIUM_SMTP_URL_FILE` (a file holding `smtp://user:pass@host:587` or `smtps://…:465`), `OXARIUM_MAIL_FROM` |
| Object storage (optional) | 1. Any S3-compatible bucket: Cloudflare R2, AWS S3, Backblaze B2, Wasabi, or your own S3 server. 2. Garage on this server ([below](#object-storage-on-this-server)). 3. Nowhere yet: databases run **without backups**, and the console shows no app logs. `oxa settings storage` adds a bucket any time; backups and logs then start by themselves. | `OXARIUM_S3=local` for Garage, or `OXARIUM_S3_ENDPOINT`, `OXARIUM_S3_REGION` (default `auto`), `OXARIUM_S3_BUCKET`, `OXARIUM_S3_ACCESS_KEY_ID`, `OXARIUM_S3_SECRET_ACCESS_KEY_FILE`, `OXARIUM_S3_PREFIX`, `OXARIUM_S3_PATH_STYLE` |
| Console sign-in with GitHub or Google (optional) | Create an OAuth app with the callback URL the installer shows (`https://<console>/v1/auth/oauth/github/callback` or `…/google/callback`). | `OXARIUM_GITHUB_OAUTH_CLIENT_ID`, `OXARIUM_GITHUB_OAUTH_CLIENT_SECRET_FILE`, `OXARIUM_GOOGLE_OAUTH_CLIENT_ID`, `OXARIUM_GOOGLE_OAUTH_CLIENT_SECRET_FILE` |
| Telegram alerts (optional) | A bot made with @BotFather: its token and username. | `OXARIUM_TELEGRAM_BOT_TOKEN_FILE`, `OXARIUM_TELEGRAM_BOT_USERNAME` |
| Web analytics | **Embedded** (default): visitors, pages and referrers from hourly rollups inside the control plane, no raw events kept, a few MiB. **Full**: also the event explorer, funnels, retention, countries and devices, as one more service (about 50 MiB). **Off**. | `OXARIUM_ANALYTICS` = `embedded`, `full` or `off` |

## Unattended installs

`--yes` takes every answer from the environment and asks nothing. Secrets are passed as **files**
(the `…_FILE` variables), never as values:

```sh
install -m 0600 /dev/null /root/admin-password && printf '%s' 'a long password' > /root/admin-password
OXARIUM_DOMAIN=203.0.113.5 OXARIUM_ADMIN_EMAIL=me@example.com \
OXARIUM_ADMIN_PASSWORD_FILE=/root/admin-password \
  sh install.sh --yes
```

Without `OXARIUM_ADMIN_EMAIL`, the installer prints a one-time link to create the admin account
in the browser instead. That link works once and is refused after the first account exists.

Without `OXARIUM_DOMAIN` it stops and names this server's address.

Options after `--` go to the release's `oxarium-install` unchanged. For example,
`--advertise-address <ip>` sets the address the node is reached on when the server has several,
and `--sandbox runc` runs apps without the gVisor sandbox (gVisor is the default).

## Offline

`sh install.sh --from <directory>` installs from an unpacked release archive instead of
downloading one.

## Upgrade, status, uninstall

```sh
sh install.sh upgrade [--version <v>]   # zero-downtime: sockets stay open, rolls back if unhealthy
                                        # (a platform backup first; --no-backup upgrades without one)
sh install.sh status                    # services, health, memory per service
sh install.sh uninstall                 # removes the platform; keeps the database, settings and data
sh install.sh uninstall --purge         # also removes them (asks you to type 'delete everything')
```

`oxarium-install rollback` goes back one release.

## The platform's own backup, and a lost server

With a bucket, the server backs itself up every 10 minutes when something changed (and at least
once a day): the control-plane database and `/etc/oxarium/backend.env`, encrypted with the
**recovery key** before they leave the server. The bucket and that key bring everything back;
keep the key away from the server. The install shows the key once at its end (with `--yes` it
names the command instead).

Every upgrade makes a backup first: a migration cannot be undone. A server installed with
0.1.0-rc.2 gets its recovery key and its first backup with its first upgrade through
`sh install.sh upgrade`; before that upgrade changes anything, a plain dump of the control-plane
database goes to `/var/lib/oxarium/platform-backups/`, deleted after the first good backup. A
server that an older `oxarium-install upgrade` brought to a newer release makes its key with
`sudo oxarium-install recovery-key --new`.

```sh
sudo oxarium-install recovery-key           # prints the key (OXR1-...)
sudo oxarium-install recovery-key --new     # a new key; older backups are deleted after a backup with it
sudo oxarium-install backup --now           # a backup now (also made before every upgrade)
sudo oxarium-install backup --to <file>     # the same backup to a file (without a bucket)
```

On a fresh server, `sh install.sh restore` checks the server, asks for the bucket and the key, opens the
newest backup before it changes anything, shows what is in it and installs from it. `--at <time>` takes
an older backup, `--file <path>` one from a disk. Names made of the old server's address are made of the new
one's; a domain's records have to be pointed at it. Unattended: `--yes` with
`OXARIUM_RECOVERY_KEY_FILE` and the `OXARIUM_S3_*` variables of the bucket. Stop the old server
if it still runs: its apps keep using its old databases. What they wrote in their last five minutes
may be missing on the new one, since databases send their changes to the bucket every five minutes.

## The image registry on this server

`oxa deploy` builds your app with Docker on your own computer, or in GitHub Actions
([usage](usage.md#deploy-from-github-actions)), and pushes the images to a registry on this server,
at the console's address (`console.<domain>/v2/`, or `203.0.113.5/v2/`). The server itself builds nothing.

- [CNCF Distribution](https://distribution.github.io/distribution/) 3.1.5, its static build, checked
  against a pinned SHA-256 before it is installed. It runs as its own user `oxarium-registry` in a
  sandboxed systemd unit, with the images in `/var/lib/oxarium/registry`.
- **It runs only while it is used.** A socket on `127.0.0.1:5050` starts it with the first push or
  pull and stops it 60 seconds after the last one, so at rest it uses no memory. The first push after
  a rest waits while it starts.
- Nobody pushes or pulls without a token, not even to list it. A push needs an API token with
  `deployments:write` for the project; `oxa deploy` asks for it with the token you logged in with.
- The images of the 10 most recent successful deployments of each environment are kept: they are
  what a rollback returns to. Older ones are deleted, and their space is freed at night.
- When the disk is 85 % full the server takes no new images, and `oxa deploy` says so before it
  builds. Running apps keep going. `oxarium-install status` shows the disk.
- **Images are not in the backups.** They can be built again: after the loss of the server, deploy
  each app once more.
- With a self-signed certificate (`--tls self-signed`), `oxa` trusts the server's CA with
  `OXA_CA_FILE=ca.pem`, and Docker with the same file as
  `/etc/docker/certs.d/<console>/ca.crt`. The CA is `/etc/oxarium/tls/ca.pem` on the server.
- `--registry off` (`OXARIUM_REGISTRY=off`) leaves the registry out. Deploy images from a registry of
  your own then, by digest: `oxa deploy --image web=registry.example.com/you/web@sha256:…`.

## Object storage on this server

The second storage choice (`--local-s3` to `oxarium-install`) installs [Garage](https://garagehq.deuxfleurs.fr)
next to the platform, so backups and point-in-time restore work without an account anywhere:

- Garage 2.6.0, its static build, checked against a pinned SHA-256 before it is installed.
- It runs as its own user `oxarium-garage` in a sandboxed systemd unit (`oxarium-garage.service`,
  256 MiB memory limit), with its data in `/var/lib/oxarium/garage` and its configuration and
  secrets in `/etc/oxarium-garage` (0600 files, apart from the platform's).
- Its RPC and admin API listen on loopback only. Its S3 API listens on port 3900 of the internal
  bridge the databases run on, never on the server's public address. The node agent's firewall
  lets only database containers (and the server itself) reach it, and it accepts only the key
  the installer creates for the platform. That key goes straight into
  `/etc/oxarium/backend.env` and is never shown.
- `oxarium-install garage-dry-run --address <bridge ip> --dir <dir>` downloads and checks Garage and
  writes its configuration and unit into `<dir>` without starting anything, so you can read them
  first.

**A backup on the server it protects is lost together with it.** Copy the bucket somewhere else
regularly, or move to a bucket at a provider later.

## Your own S3 server (optional)

Backups belong off the server. A bucket at a provider is the simplest way to get that. If you run
your own S3-compatible server elsewhere, any of them works through the first storage choice (with
path style). Over the internet it needs an `https://` endpoint; `http://` is taken for one in your own
network.

Choosing a self-hosted S3 server in 2026:

| | MinIO (community edition) | Garage |
| --- | --- | --- |
| License | AGPL-3.0 | AGPL-3.0 |
| State | No official binaries or images since October 2025. Maintenance mode from December 2025, archived in 2026: no more fixes, security ones included. Further releases are commercial (AIStor). | Actively maintained (v2.x), from a non-profit, single static binary |
| Memory | hundreds of MiB | tens of MiB idle on a small single node; the project budgets 1 GB per node for real workloads |
| S3 coverage | very broad | the common API: what backups, the WAL archive and logs use; no object versioning or object lock |

We recommend **Garage** for a self-hosted bucket. Don't run it on the same disk as the platform if
it holds your only backups: a backup on the server it protects is lost together with it.
