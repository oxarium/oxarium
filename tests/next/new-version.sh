#!/usr/bin/env bash
# A server with a published release becomes this build by its command. From then on its operator upgrades it in the
# console: to a release that works, and to one that never answers. Somebody visits its pages all the time. In between, the
# button "That was not me" of the mails to an app's users (not_me.py), and an app that is awake while it has visitors
# (visited.py). README.md says what is looked at.
#
#   tests/next/new-version.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR, FROM_VERSION (the published release)
# WORKDIR holds the machine (vm.sh, with SPEED_NET) and this build's release (parts.sh). Writes WORKDIR/next/.
set -euo pipefail
work=${1:?usage: new-version.sh WORKDIR REPO_ROOT}
repo=${2:?usage: new-version.sh WORKDIR REPO_ROOT}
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

runs() { # version: the program that answers is that release's
  [ "$(vm 'sudo readlink "/proc/$(systemctl show -P MainPID oxarium-backend)/exe"')" = "/opt/oxarium/releases/$1/oxarium-backend" ] && answers
}

# This build once more under another number, as a release that lies on the server. Only root says where.
lies_there() { # version
  vm "sudo sh -s $1" <<'THERE'
set -e
at=/root/one-server/$1
cp -a "$(readlink -f /opt/oxarium/current)" "$at"
jq --arg v "$1" '.version = $v' "$at/manifest.json" > "$at/manifest.new"
mv "$at/manifest.new" "$at/manifest.json"
printf 'UPGRADE_FROM=%s\n' "$at" > /etc/oxarium/upgrade.env
THERE
}

# The console of it runs on this machine, as the installer asks first, and never answers.
never_answers() { # version
  vm "sudo tee /root/one-server/$1/oxarium-backend >/dev/null" <<'NEVER'
#!/bin/sh
[ "$1" != version ] || { echo "oxarium-backend, made to fail"; exit 0; }
echo "this release was made to fail" >&2
exec sleep infinity
NEVER
}

click() { # version, works|fails, the release that runs
  local ok=true
  BROWSER_DIR="$work/browser" node "$here/new-version.mjs" state.json "next/click-$1.json" "next/click-$1" "$@" || ok=false
  # The page knows the new release as soon as it answers; the installer has a few things to do after that.
  vm 'for _ in $(seq 1 300); do [ "$(systemctl show -P ActiveState oxarium-upgrade.service)" = activating ] || exit 0; sleep 1; done; exit 1' || ok=false
  $ok
}
unit_says() { # words of the installer
  vm 'sudo journalctl --no-pager -o cat -u oxarium-upgrade.service' > next/oxarium-upgrade.txt
  grep -qF "$1" next/oxarium-upgrade.txt
}
warned_of_nothing() { ! grep -F WARNING next/oxarium-upgrade.txt; }   # since unit_says
seen() { # what, version
  local facts='{"wrong": "the browser wrote nothing down"}'
  [ ! -s "next/click-$2.json" ] || facts=$(cat "next/click-$2.json")
  result "$1" "$(jq 'has("wrong") | not' <<<"$facts")" "$facts"
}

# shellcheck disable=SC2034  # lib.sh reads `failed` at the end
not_me() { python3 -I -B "$here/not_me.py" "$1" state.json "$results" || failed=1; }

version=""   # set by published and serve_release (common.sh)
release_with_site
npm install --prefix browser --no-save --no-audit --no-fund --ignore-scripts --loglevel=error playwright-core@1.66.0 >/dev/null
run session state.json
result "$FROM_VERSION is installed, with a site and its database" true
not_me before

# --- this build, by its command -------------------------------------------------------------------
serve_release "$repo"
IFS=. read -r major minor patch <<<"${version%%-*}"
good="$major.$minor.$((patch + 1))" bad="$major.$minor.$((patch + 2))"
echo "$good" > next/latest
: > next/asked.jsonl
python3 -I -B "$here/latest.py" 4480 next/latest next/asked.jsonl > next/latest.log 2>&1 &
# A release from before it does not know the first line, and nobody has allowed the second one on a real server.
vm "printf 'RELEASES_URL=http://10.0.2.2:4480/releases\nOUTBOUND_ALLOW_HOSTS=10.0.2.2:4480\n' | sudo tee -a /etc/oxarium/backend.env >/dev/null"
while_visited upgrade upgrade
healthy || { result "the console answers after the upgrade" false; exit 1; }
check "the upgrade has brought the unit that waits for an operator" \
  vm 'systemctl is-enabled -q oxarium-upgrade.path && systemctl is-active -q oxarium-upgrade.path && [ ! -e /run/oxarium-upgrade/state ]'

# --- "That was not me" in the mails about changes, and beside it an app that closes after each answer --------
visited=""
if python3 -I -B "$here/visited.py" there state.json "$results"; then
  python3 -I -B "$here/visited.py" visits state.json "$results" > next/visited.log 2>&1 &
  visited=$!
else
  failed=1
fi
not_me after
# A console asks once a day, and the release from before may have done it today, at the real address. By now this one has asked by itself, or it
# would tomorrow.
[ -s next/asked.jsonl ] || vm "cd / && sudo -u postgres psql -XAtq oxarium -c 'UPDATE platform_installation SET release_ask_at = now()'"
not_me restored
if [ -n "$visited" ]; then
  # shellcheck disable=SC2034  # as above
  wait "$visited" || failed=1
  cat next/visited.log
fi

# --- one click --------------------------------------------------------------------------------------
py apps state.json "$results"   # from now on the visitor asks for their pages too
lies_there "$good"
while_visited click click "$good" works "$version"
seen "one click in the console, and its page shows $good by itself" "$good"
check "$good runs" runs "$good"
py open state.json "$results" "after the click"
check "the unit's journal has the installer's words" unit_says "release $good is running ($version kept for rollback)"
check "and no warning among them" warned_of_nothing
check "nothing of the question is left, and the unit has ended well" \
  vm 'sudo sh -c "[ ! -e /run/oxarium-backend/upgrade ] && [ ! -e /run/oxarium-upgrade/state ]" && [ "$(systemctl show -P Result oxarium-upgrade.service)" = success ]'
check "the audit log has who asked for it" \
  vm "cd / && [ \"\$(sudo -u postgres psql -XAtq oxarium -c \"SELECT count(*) FROM audit_events WHERE action = 'platform.upgrade_requested' AND metadata->>'version' = '$good'\")\" = 1 ]"
check "the console has asked for the newest release once, and told nothing of the server" \
  python3 -I -B "$here/latest.py" said next/asked.jsonl 1 "$version" "$good" "$DOMAIN"

# --- a release that never becomes healthy -----------------------------------------------------------
lies_there "$bad"
never_answers "$bad"
echo "$bad" > next/latest
vm "cd / && sudo -u postgres psql -XAtq oxarium -c 'UPDATE platform_installation SET release_ask_at = now()'"
restart_backend || result "the console answers after a restart" false
while_visited click-in-vain click "$bad" fails "$good"
seen "a release that never answers: the server goes back, and the page says why" "$bad"
check "$good runs again" runs "$good"
py open state.json "$results" "after the click in vain"
check "the unit's journal has why" unit_says "upgrade to $bad failed; $good runs again"
check "the unit waits for the next click" vm 'systemctl is-active -q oxarium-upgrade.path'

# --- and all of it goes ------------------------------------------------------------------------------
check "uninstall takes the platform away, and these units with it" "$gate/uninstall.sh" "$work"
