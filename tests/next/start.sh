#!/usr/bin/env bash
# Starts every gate for the parts that the line of `parts` names, on a branch that has this file. What matters most comes
# first, because GitHub gives the machines in the order in which they were asked for.
#
#   tests/next/start.sh BRANCH [GATE…]    all of them unless named, in this order:
#     fresh-1gb   a fresh server with 1 GB: memory, waking up, a deploy, open ports (one-server)
#     upgrade     from the newest release in `from`, back with apps on the server, and forward again (next)
#     recover     a server from that release is lost and comes back, five times (recover)
#     store       the store, its apps and their backups (apps)
#     fresh-2gb   as fresh-1gb
#     older       from the other releases in `from` (next, and recover for those before 0.1.0-rc.4)
#     new-version a newer release is out: one click in the console, and one that does not work (next)
#     person      the install as a person does it, the sign-in pages and the console in Chrome (one-server)
#     commands    commands in containers, and alerts (next)
#     numbers     how fast it answers beside the newest release in `from` (next)
#     rest        memory and CPU before anybody uses it, three times, on the machine of docs/benchmarks.md: 4 GB (compare)
# When the version is out, the line names it in place of the runs, and only upgrade, older, recover and person go on, from GitHub
# and GHCR as everybody's: PARTS="published=0.1.1 from=0.1.0,0.1.0-rc.4.4"
#   env: PARTS (a line in place of the one in the file), GH_TOKEN or a signed-in gh
set -euo pipefail
branch=${1:?usage: start.sh BRANCH [GATE…]}
shift
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=oxarium/oxarium
line=${PARTS:-$(grep -v -e '^#' -e '^$' "$here/parts")}
read_line=$(python3 -I -B "$here/parts.py" "$line")
ids=$(sed -n 's/^ids=//p' <<<"$read_line")
of() { jq -r --arg k "$1" '.[$k] // ""' <<<"$ids"; }
if [ -n "$(of published)" ]; then
  [ $# -gt 0 ] || set -- upgrade recover older person
  for gate in "$@"; do
    [[ "$gate" =~ ^(upgrade|recover|older|person)$ ]] || { echo "$gate needs the parts of a release that is not out" >&2; exit 1; }
  done
fi
[ $# -gt 0 ] || set -- fresh-1gb upgrade recover store fresh-2gb older new-version person commands numbers rest
read -r newest older <<<"$(sed -n 's/^recover=//p' <<<"$read_line")"
going_up=$(sed -n 's/^machines=//p' <<<"$read_line" | jq -r '[.[] | select(.way == "up") | .name] | join(",")')
runs=(-f "backend_run=$(of backend)" -f "node_run=$(of node)" -f "router_run=$(of router)" -f "http_router_run=$(of http_router)"
  -f "dashboard_run=$(of dashboard)")
version=(-f "release_version=$(of version)")
# The form of `one-server` is full: its input for a published version says it.
one_server=(one-server.yml "${runs[@]}" -f "cli_run=$(of cli)" -f "published=$(of version)")
[ -z "$(of published)" ] || version=(-f "to_version=$(of version)")
go() { # workflow, inputs…
  local workflow=$1
  shift
  echo "$gate $(gh workflow run "$workflow" -R "$repo" --ref "$branch" "$@")"
}
next() { go next.yml -f "parts=$line only=$1"; }
for gate in "$@"; do
  case "$gate" in
    fresh-1gb) go "${one_server[@]}" -f memory_mb=1024 ;;
    fresh-2gb) go "${one_server[@]}" -f memory_mb=2048 ;;
    upgrade) next "upgrade-$newest" ;;
    older)
      [ -z "$going_up" ] || next "$going_up"
      for from in $older; do go recover.yml "${runs[@]}" "${version[@]}" -f "from_version=$from"; done
      ;;
    recover) go recover.yml "${runs[@]}" "${version[@]}" -f "from_version=$newest" ;;
    store) go apps.yml "${runs[@]}" "${version[@]}" -f "catalogue=$(of catalogue)" -f apps=- -f together=true -f backups=both ;;
    person) go "${one_server[@]}" -f real=true ;;
    new-version | commands | numbers) next "$gate" ;;
    rest) go compare.yml "${runs[@]}" -f 'platforms=["oxarium"]' -f 'rounds=[1,2,3]' -f memory_mb=4096 ;;
    *) echo "no gate is called $gate" >&2; exit 1 ;;
  esac
done
