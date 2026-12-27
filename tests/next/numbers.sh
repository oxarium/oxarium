#!/usr/bin/env bash
# How fast this build answers beside the published release that a server comes from: on one machine and in turns, and
# the installer itself goes from the one to the other (speed.py, `release`).
#
#   tests/next/numbers.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR, FROM_VERSION (the published release), ROUNDS (5), MEMORY_MB (the machine's, 1024)
# WORKDIR holds the machine (vm.sh, with SPEED_NET) and this build's release (parts.sh). Writes WORKDIR/next/.
set -euo pipefail
work=${1:?usage: numbers.sh WORKDIR REPO_ROOT}
repo=${2:?usage: numbers.sh WORKDIR REPO_ROOT}
here="$repo/tests/next" gate="$repo/tests/one-server"
cd "$work"
umask 077
# shellcheck source=../one-server/common.sh
. "$gate/common.sh"
# shellcheck source=lib.sh
. "$here/lib.sh"
export DOMAIN CONSOLE
trap ended EXIT

version=""   # set by published and serve_release (common.sh)
release_with_site
result "$FROM_VERSION is installed, with a site and its database" true
serve_release "$repo"
upgrade > next/upgrade.log 2>&1 || { tail -n 40 next/upgrade.log; result "the installer ends well" false; exit 1; }
check "the console answers after the upgrade" healthy
# The kernel of a server with 1 GB has room for a little fewer than 600 connections to databases, in every release.
# With 2 GB it is every row of the table in docs/benchmarks.md, from one run. The page is the console's, a file as it lies there.
few='{"database": [10, 60]}' workloads='["database", "api", "user", "page"]'
if [ "${MEMORY_MB:-1024}" -ge 2048 ]; then few='{}' workloads='["database", "api", "user", "page", "connect", "refresh"]'; fi
jq -nc --arg from "$FROM_VERSION" --arg to "$version" --argjson rounds "${ROUNDS:-5}" --argjson few "$few" --argjson workloads "$workloads" \
  '{rounds: $rounds, seconds: 12, clients: [10, 60, 600], clients_of: $few, workloads: $workloads,
    variants: [$from, $to | {name: ., release: .}]}' > next/compare.json
check "both releases are measured in turns" python3 -I -B "$gate/speed.py" run state.json next/compare.json next/speed.jsonl
python3 -I -B "$gate/speed.py" report next/compare.json next/speed.jsonl > next/speed.md
check "no request is refused, and none is without its answer" \
  jq -se 'map(select(.workload | IN("database", "api", "user", "page")) | .refused + .broken) | add == 0' next/speed.jsonl
# These two ask for as many new connections and sessions as the machine can give: none that fails is hidden, and this
# build may not fail more of them than the release before.
unanswered() { jq -s --arg v "$1" '[.[] | select(.variant == $v and (.workload | IN("connect", "refresh"))) | .refused + .broken] | add // 0' next/speed.jsonl; }
if [ "${MEMORY_MB:-1024}" -ge 2048 ]; then
  had=$(unanswered "$FROM_VERSION") has=$(unanswered "$version")
  [ "$has" -le "$had" ] && fine=true || fine=false
  result "new connections and renewed sessions: no more of them fail than before" "$fine" "{\"failed_before\": $had, \"failed\": $has}"
fi
