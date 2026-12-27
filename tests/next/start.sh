#!/usr/bin/env bash
# Starts every gate for the parts that the line of `parts` names, on a branch that has this file: the machines of
# `next`, fresh servers with 1 and 2 GB, the install as a person does it, the loss of a server, the store.
#
#   tests/next/start.sh BRANCH [GATE…]    GATE: next one-server real recover apps (all of them unless named)
#   env: PARTS (a line in place of the one in the file), GH_TOKEN or a signed-in gh
set -euo pipefail
branch=${1:?usage: start.sh BRANCH [GATE…]}
shift
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=oxarium/oxarium
[ $# -gt 0 ] || set -- next one-server real recover apps
line=${PARTS:-$(grep -v -e '^#' -e '^$' "$here/parts")}
read_line=$(python3 -I -B "$here/parts.py" "$line")
ids=$(sed -n 's/^ids=//p' <<<"$read_line")
of() { jq -r --arg k "$1" '.[$k] // ""' <<<"$ids"; }
runs=(-f "backend_run=$(of backend)" -f "node_run=$(of node)" -f "router_run=$(of router)" -f "http_router_run=$(of http_router)"
  -f "dashboard_run=$(of dashboard)")
version=(-f "release_version=$(of version)")
# The form of `one-server` is full: its input for a published version says it.
one_server=(one-server.yml "${runs[@]}" -f "cli_run=$(of cli)" -f "published=$(of version)")
go() { # workflow, inputs…
  local workflow=$1
  shift
  echo "$workflow $(gh workflow run "$workflow" -R "$repo" --ref "$branch" "$@") ${*: -2}"
}
for gate in "$@"; do
  case "$gate" in
    next) go next.yml -f "parts=$line" ;;
    one-server) for mb in 1024 2048; do go "${one_server[@]}" -f "memory_mb=$mb"; done ;;
    real) go "${one_server[@]}" -f real=true ;;
    # The newest of the releases that a server may come from, and those that `next` does not take.
    recover) for from in $(sed -n 's/^recover=//p' <<<"$read_line"); do go recover.yml "${runs[@]}" "${version[@]}" -f "from_version=$from"; done ;;
    apps) go apps.yml "${runs[@]}" "${version[@]}" -f "catalogue=$(of catalogue)" -f apps=- -f together=true -f backups=true ;;
    *) echo "no gate is called $gate" >&2; exit 1 ;;
  esac
done
