#!/usr/bin/env bash
# How fast this build answers beside the published release that a server comes from: on one machine and in turns, and
# the installer itself goes from the one to the other (speed.py, `release`).
#
#   tests/next/numbers.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR, FROM_VERSION (the published release), ROUNDS (5)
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
jq -nc --arg from "$FROM_VERSION" --arg to "$version" --argjson rounds "${ROUNDS:-5}" \
  '{rounds: $rounds, seconds: 12, clients: [10, 60, 600], workloads: ["database", "api", "user"],
    variants: [$from, $to | {name: ., release: .}]}' > next/compare.json
check "both releases are measured in turns" python3 -I -B "$gate/speed.py" run state.json next/compare.json next/speed.jsonl
python3 -I -B "$gate/speed.py" report next/compare.json next/speed.jsonl > next/speed.md
check "no request is refused, and none is without its answer" jq -se 'map(select(.workload) | .refused + .broken) | add == 0' next/speed.jsonl
