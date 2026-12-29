#!/usr/bin/env bash
# A published release becomes this build, goes back to where it came from, and comes forward again, on a server that
# somebody visits all the time (README.md says what is looked at).
#
#   tests/next/upgrade.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR, FROM_VERSION (the published release),
#        PUBLISHED (a published release in place of this build),
#        WAY (whole: all of it, with the apps of the store there from the beginning if the first release has it; up: only to
#        this build, and then the apps),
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

no_sandbox() { vm 'sudo grep -qx "populated 0" /sys/fs/cgroup/oxarium/sandboxes/cgroup.events'; } # root's alone

takes_all() { # since when, by the server's clock
  local said
  said=$(vm "sudo journalctl --no-pager -o cat -u oxarium-node --since @$1") && [ -n "$said" ] &&
    ! grep -E 'instance (spec )?rejected' <<< "$said"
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

# One app keeps connections to the shared Postgres open: it notices when the router in between is cut off.
with="" usual=before
if [ "${WAY:-whole}" = whole ] && has_store "$FROM_VERSION"; then
  with=", with the apps"
  py apps state.json "$results"
fi
measured "$FROM_VERSION$with"
walk before
# Since 0.2.0 the settings of a project ask for its repository, and these projects have none.
new="404 /v1/projects/:id/repository"
export NO_STORE=false KNOWN="$new"
py data state.json next/data.json

# --- to this build --------------------------------------------------------------------------------
this_build
while_visited upgrade upgrade
healthy || { result "the console answers after the upgrade" false; exit 1; }
py data state.json next/data.json "$results" "after the upgrade"
py open state.json "$results" "after the upgrade"
walk upgraded before
measured "$version$with"

# --- an app from the store, and back ----------------------------------------------------------------
if [ -z "$with" ]; then
  py apps state.json "$results"
  if [ "${WAY:-whole}" = up ]; then
    check "the machine restarts, and the site is back" restarted
    py open state.json "$results" "after the restart"
    exit 0
  fi
  usual="with-apps"
  walk "$usual" before
fi
# A release from before the app store starts none of the store's containers and gives them no visitors, and its list of
# all databases is an error. The installer says the first before it goes there; both are over with the way forward.
has_store "$FROM_VERSION" || NO_STORE=true KNOWN="$new,500 /v1/admin/databases"
# An agent refuses settings that hold a word it does not know, and what the new release makes has such words.
py newer state.json "$results"
since=$(vm 'date +%s')
while_visited rollback vm 'sudo oxarium-install rollback'
check "the console answers after the way back" healthy
check "the older agent refuses no settings" takes_all "$since"
# An agent from before the sandboxes would let them run on, without the rules for their network.
vm "sudo grep -qs sandbox.command /opt/oxarium/releases/$FROM_VERSION/oxarium-node" || check "no sandbox runs on" no_sandbox
vm "sudo grep -qs addon_of /opt/oxarium/releases/$FROM_VERSION/oxarium-backend" ||
  check "the installer has said what becomes of the add-ons" grep -q "has no add-ons: the code that uses one (1 here)" next/rollback.log
py older state.json "$results"
if $NO_STORE && vm "sudo grep -qs 'has no app store' /opt/oxarium/releases/$version/selfhost/oxarium-install"; then
  check "the installer has said what becomes of the store's apps" grep -q "has no app store: apps from it (2 here)" next/rollback.log
fi
py data state.json next/data.json "$results" "after the way back"
py open state.json "$results" "after the way back"
walk back before
measured "$FROM_VERSION, with the apps${with:+, again}"

# --- forward again ------------------------------------------------------------------------------------
while_visited forward vm 'sudo oxarium-install rollback'
NO_STORE=false KNOWN="$new"
check "the console answers after the way forward" healthy
py finds state.json "$results"
py data state.json next/data.json "$results" "after the way forward"
py open state.json "$results" "after the way forward"
py work state.json "$results"
walk forward "$usual"
measured "$version, with the apps${with:+, again}"
