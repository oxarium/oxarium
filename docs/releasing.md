# Releasing

A self-host release is one archive, `oxarium-<version>-linux-amd64.tar.gz`, published here with
`SHA256SUMS` and `install.sh`. `install.sh` and `oxarium-install upgrade` download it and check it
against `SHA256SUMS`.

## Order

1. Tag every component with the same `v<version>`: `oxarium/backend`, `oxarium/node`,
   `oxarium/router`, `oxarium/http-router` and `oxarium/dashboard`. Each repository's own
   release workflow publishes its binaries (with their `SHA256SUMS`) and pushes its images to
   `ghcr.io/oxarium/*`.
2. The images must be **public** on GHCR: a server pulls them without credentials. A new
   package starts private; an organization owner makes it public once, in its package settings.
3. Tag this repository with `v<version>`. [`.github/workflows/release.yml`](../.github/workflows/release.yml):
   - downloads each component's release and checks every file against that release's
     `SHA256SUMS`;
   - reads the image digests (node's `IMAGES`, the routers' release notes) and checks that
     each image can be pulled anonymously;
   - builds the archive with `oxarium/node`'s `dist/selfhost/make-release.sh` at the same tag
     (entries owned by root, licences and third-party notices included);
   - publishes the archive, `SHA256SUMS` and `install.sh`.

A version with a suffix (`v0.1.0-rc.1`) is published as a pre-release and doesn't become
`latest`. Install it with `sh install.sh --version 0.1.0-rc.1`. A plain version is marked `latest`,
which is what the one-line install follows.

## Dry run

Run the workflow by hand (`workflow_dispatch`) with a version whose component tags exist. It
assembles and checks the archive the same way, and keeps it as a workflow artifact for seven
days. It publishes nothing.
