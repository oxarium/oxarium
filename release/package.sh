#!/usr/bin/env bash
# Packs a release as the release workflow publishes it, for that workflow and for the one-server gate
# (tests/one-server), so that the gate installs exactly what a user downloads:
#
#   release/package.sh --version V --out DIR --make-release NODE/dist/selfhost/make-release.sh \
#     [--license FILE] [--notice NAME=FILE]... -- <make-release.sh options>
#
# Writes DIR/oxarium-V-linux-amd64/ (the content, from node's make-release.sh), its package
# DIR/oxarium-V-linux-amd64.tar.gz (entries owned by root), DIR/install.sh (this repository's) and
# DIR/SHA256SUMS of the two.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
usage() { echo "usage: release/package.sh --version V --out DIR --make-release FILE [--license FILE] [--notice NAME=FILE]... -- <make-release.sh options>" >&2; exit 2; }
version="" out="" make="" license=""
notices=()
while [ $# -gt 0 ]; do
  case "$1" in
    --version) version=${2:?}; shift 2 ;;
    --out) out=${2:?}; shift 2 ;;
    --make-release) make=${2:?}; shift 2 ;;
    --license) license=${2:?}; shift 2 ;;
    --notice) notices+=("${2:?}"); shift 2 ;;
    --) shift; break ;;
    *) usage ;;
  esac
done
[ -n "$version" ] && [ -n "$out" ] && [ -x "$make" ] || usage
name="oxarium-$version-linux-amd64"
mkdir -p "$out"
"$make" --version "$version" --out "$out/$name" "$@"
# Licences and notices of what the package ships (AGPL-3.0 components, third-party code).
if [ -n "$license" ]; then install -m 0644 "$license" "$out/$name/LICENSE"; fi
for n in "${notices[@]}"; do
  install -m 0644 "${n#*=}" "$out/$name/THIRD-PARTY-NOTICES-${n%%=*}.md"
done
# Owned by root in the package: a root that unpacks it keeps no build user as owner.
tar -C "$out" --owner=0 --group=0 --numeric-owner -czf "$out/$name.tar.gz" "$name"
install -m 0755 "$here/../install.sh" "$out/install.sh"
(cd "$out" && sha256sum "$name.tar.gz" install.sh > SHA256SUMS)
