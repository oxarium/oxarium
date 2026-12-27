#!/usr/bin/env bash
# A published release becomes this build, goes back to where it came from, and comes forward again, on a server that
# somebody visits all the time (README.md says what is looked at).
#
#   tests/next/upgrade.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR, FROM_VERSION (the published release),
#        WAY (whole: all of it; up: only to this build, and the apps),
#        QUIET_SECONDS (how long the memory is looked at in each round, 240; 0: neither memory nor speed)
# WORKDIR holds the machine (vm.sh, with SPEED_NET) and this build's release (parts.sh). Writes WORKDIR/next/.
set -euo pipefail
work=${1:?usage: upgrade.sh WORKDIR REPO_ROOT}
repo=${2:?usage: upgrade.sh WORKDIR REPO_ROOT}
here="$repo/tests/next" gate="$repo/tests/one-server"
cd "$work"
umask 077
# shellcheck source=../one-server/common.sh
. "$gate/common.sh"
# shellcheck source=lib.sh
. "$here/lib.sh"
export DOMAIN CONSOLE
trap ended EXIT
results=next/results.jsonl
run() { python3 -I -B "$here/upgrade.py" "$@"; }
py() { run "$@" || failed=1; }   # it has written down what was wrong: the next step comes

restarted() {
  local boot start=$SECONDS
  boot=$(vm 'cat /proc/sys/kernel/random/boot_id')
  vm 'sudo systemctl reboot' || true
  until [ -n "$(vm 'cat /proc/sys/kernel/random/boot_id' 2>/dev/null | grep -vx "$boot")" ]; do
    [ $((SECONDS - start)) -lt 300 ] || return 1
    sleep 2
  done
  vm 'sudo swapoff -a'
  "$gate/card.sh" "$work" >/dev/null
  healthy && python3 -I -B "$gate/drive.py" check state.json
}

# Memory at rest and the speed of a page. The machine starts anew each time: that is a server's everyday state.
measured() { # what runs
  [ "${QUIET_SECONDS:-240}" != 0 ] || return 0
  check "$1: the machine restarts, and the site is back" restarted
  py open state.json "$results" "$1, after the restart"
  run measure state.json next/rounds.jsonl "$1" "${QUIET_SECONDS:-240}" || result "$1: memory and speed are measured, no request is refused" false
}

# Somebody looks at the pages from before the command until the agent has replaced what it replaces, and a while more.
while_visited() { # name, command…
  local name=$1 visitor ok=true
  shift
  python3 -I -B "$here/upgrade.py" visitor state.json "$results" "$name" &   # not by `run`: the signal is for this one
  visitor=$!
  sleep 5
  py processes > "next/processes-$name.json"
  "$@" > "next/$name.log" 2>&1 || ok=false
  tail -n 15 "next/$name.log"
  result "the installer ends well: $name" "$ok" "$(jq -nc --rawfile log "next/$name.log" '{said: ($log | split("\n") | map(select(. != "")) | .[-3:])}')"
  py settled "$results" "$name" "next/processes-$name.json"
  sleep 15
  kill -TERM "$visitor"
  # shellcheck disable=SC2034  # lib.sh reads it at the end
  wait "$visitor" || failed=1
  grep -qF "nobody who visits gets an error: $name" "$results" || result "the visitor writes down what they saw: $name" false
}

walk() { # when, and the walk that it is compared with
  BROWSER_DIR="$work/browser" node "$here/pages.mjs" state.json "next/pages-$1.json" "next/pages-$1" ||
    result "a walk through the console, $1" false
  py pages "$results" "next/pages-$1.json" "${2:+next/pages-$2.json}"
}

version=""   # set by published and serve_release (common.sh)
release_with_site
npm install --prefix browser --no-save --no-audit --no-fund --ignore-scripts --loglevel=error playwright-core@1.66.0 >/dev/null
run session state.json
result "$FROM_VERSION is installed, with a site and its database" true

measured "$FROM_VERSION"
walk before
py data state.json next/data.json

# --- to this build --------------------------------------------------------------------------------
serve_release "$repo"
while_visited upgrade upgrade
healthy || { result "the console answers after the upgrade" false; exit 1; }
py data state.json next/data.json "$results" "after the upgrade"
py open state.json "$results" "after the upgrade"
walk upgraded before
measured "$version"

# --- an app from the store, and back ----------------------------------------------------------------
py apps state.json "$results"
if [ "${WAY:-whole}" = up ]; then
  check "the machine restarts, and the site is back" restarted
  py open state.json "$results" "after the restart"
  exit 0
fi
walk with-apps before
# A release from before the app store starts none of the store's containers and gives them no visitors, and its list of
# all databases is an error. The installer says the first before it goes there; both are over with the way forward.
NO_STORE=false KNOWN=""
vm "sudo grep -qs project_apps /opt/oxarium/releases/$FROM_VERSION/oxarium-backend" ||
  NO_STORE=true KNOWN="500 /v1/admin/databases"
export NO_STORE KNOWN
while_visited rollback vm 'sudo oxarium-install rollback'
check "the console answers after the way back" healthy
if $NO_STORE && vm "sudo grep -qs 'has no app store' /opt/oxarium/releases/$version/selfhost/oxarium-install"; then
  check "the installer has said what becomes of the store's apps" grep -q "has no app store: apps from it (2 here)" next/rollback.log
fi
py data state.json next/data.json "$results" "after the way back"
py open state.json "$results" "after the way back"
walk back before
measured "$FROM_VERSION, with the apps"

# --- forward again ------------------------------------------------------------------------------------
while_visited forward vm 'sudo oxarium-install rollback'
NO_STORE=false KNOWN=""
check "the console answers after the way forward" healthy
py data state.json next/data.json "$results" "after the way forward"
py open state.json "$results" "after the way forward"
py work state.json "$results"
walk forward with-apps
measured "$version, with the apps"
