#!/usr/bin/env bash
# The recover gate (tests/recover/README.md): a server with an app, a database and signed-in people on it is lost,
# and a second machine comes back from the bucket and the recovery key alone. Two machines on this runner
# (tests/one-server/vm.sh, MACHINE=2), the bucket on the runner too (bucket.sh). Which server:
#
#   at a domain   (CONSOLE is a name) installed from the published release and upgraded to this build first; the
#                 second machine takes its place under the same names, and the first one starts again beside it
#   at its address (CONSOLE is PUBLIC_ADDRESS) installed with this build; the second machine has another address,
#                 so its names are others too, and then it moves to a domain
#   that keeps its backups itself (HERE=1, at either) the first machine has them on its own disk: in the Garage of
#                 a published release before 0.1.0-rc.4, which the upgrade leaves as it is, or in the own storage. Then the bucket
#                 is stored as in the console, the old backups go, and the server is lost like the others
#   without a bucket (SKIPPED=1) no server is lost: the published release, installed by an owner who skips the backups, is
#                 upgraded to this build, and keeps its backups itself from then on. 0.1.0-rc.2 left the databases, sign-in
#                 and billing off for it: they have to come. A later release is gone back to once, and left again
#
#   tests/recover/recover.sh WORKDIR REPO_ROOT
#   env: DOMAIN, CONSOLE, ADMIN_EMAIL, MAIL_DIR, FROM_VERSION (the published release the first machine starts with), SKIPPED, HERE,
#        TO_VERSION (a published release in place of this build, everywhere)
# WORKDIR holds the first machine (vm.sh) and this build's release (tests/one-server/parts.sh); the second machine
# goes to WORKDIR/b. Writes WORKDIR/recover/ (results.jsonl, summary.md and the logs).
set -euo pipefail
work=${1:?usage: recover.sh WORKDIR REPO_ROOT}
repo=${2:?usage: recover.sh WORKDIR REPO_ROOT}
here="$repo/tests/recover"
cd "$work"
umask 077
# shellcheck source=../one-server/common.sh
. "$repo/tests/one-server/common.sh"
export DOMAIN CONSOLE
mkdir -p recover
out="$work/recover"
: > "$out/results.jsonl"
ssh_b=(-i b/key -p 2223 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=10)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
other() { ssh "${ssh_b[@]}" debian@127.0.0.1 "$@"; }
# common.sh's functions for the second machine.
on_b() { (cd b && SSH_PORT=2223 && . "$repo/tests/one-server/common.sh" && "$@"); }
failed=0
kept=""
times=()
upgrade_s=""
skipped() { [ -n "${SKIPPED:-}" ]; }
here() { [ -n "${HERE:-}" ]; }
# 0.1.0-rc.2 had no backup of the platform and no recovery key, and nothing that needs a database without a
# bucket: its upgrade brings all of it. Releases after it have it from their install on.
from_rc2() { [ "$FROM_VERSION" = 0.1.0-rc.2 ]; }
# 0.1.0-rc.4 brought the storage of its own on the server: for a server without a bucket at once, and in place of the
# Garage where somebody chose to have the backups there.
before_rc4() { [[ "$FROM_VERSION" =~ ^0\.1\.0-rc\.[23](\..*)?$ ]]; }
own_storage() { at_address || ! before_rc4; } # on the first machine, HERE
keep_log() { # a, b, or again (the first machine, started again): what its services wrote goes into the artifact,
  # without a secret in it
  [[ " $kept " != *" $1 "* ]] || return 0
  kept+=" $1"
  if [ "$1" = b ]; then on_b server_log "$out/server-b.log"; else server_log "$out/server-$1.log"; fi
  python3 -I -B "$repo/tests/one-server/check.py" secrets "$out/server-$1.log" "$out/results.jsonl" || failed=1
}
ended() { # a run that stopped early keeps them too
  keep_log a
  [ ! -d b ] || keep_log b
}
trap ended EXIT
result() { # test ok(true/false) [json of more]
  local more=${3:-}
  [ -n "$more" ] || more='{}'
  jq -nc --arg t "$1" --argjson ok "$2" --argjson more "$more" '{test: $t, ok: $ok} + $more' >> "$out/results.jsonl"
  if [ "$2" = true ]; then echo "ok: $1"; else echo "::error::$1"; failed=1; fi
}
check() { # test command...
  local what=$1
  shift
  if "$@"; then result "$what" true; else result "$what" false; fi
}
now() { date +%s.%N; }
since() { python3 -c "import sys; print(round(float(sys.argv[2]) - float(sys.argv[1]), 1))" "$1" "$(now)"; }
# The console's and the app's names, on the runner, at one machine at a time.
names() { # address
  local n
  sudo sed -i '/# the recover gate$/d' /etc/hosts
  at_address || echo "$1 $CONSOLE # the recover gate" | sudo tee -a /etc/hosts >/dev/null
  for n in ${APP_NAMES:-}; do echo "$1 $n # the recover gate" | sudo tee -a /etc/hosts >/dev/null; done
}
py() { python3 -I -B "$here/recover.py" "$@"; }
# What a machine is upgraded to, or installed and restored with: this build, or a published release.
this_build() { if [ -n "${TO_VERSION:-}" ]; then published "$TO_VERSION"; else serve_release "$repo"; fi; }
# This build is upgraded to with --yes; a published release by the line of its notes, at a terminal.
upgrade_machine() {
  if [ -n "${TO_VERSION:-}" ]; then
    # shellcheck disable=SC2029
    ssh -tt "${ssh_opts[@]}" debian@127.0.0.1 \
      "curl -fsSL $site/releases/download/v$version/install.sh | sudo sh -s -- upgrade --version $version"
  else
    vm "sudo env OXARIUM_RELEASES_URL=$url sh /root/one-server/install.sh upgrade --yes"
  fi
}
export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password" SSH_PORT=2222

# --- the bucket, the app's image ---------------------------------------------------------------
s3_env=""
if ! skipped; then
  # The release on the runner as well: its installer names the bucket's Garage, its backend makes the wrong key.
  package=$(cd dist && ls oxarium-*-linux-amd64.tar.gz)
  mkdir release
  tar -xzf "dist/$package" -C release --strip-components=1
  "$here/bucket.sh" "$work" release/selfhost/oxarium-install
  set -a
  # shellcheck disable=SC1091
  . ./bucket.env
  set +a
  AWS_ACCESS_KEY_ID=$OXARIUM_S3_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY=$(cat bucket.secret) AWS_DEFAULT_REGION=garage
  export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION
  s3_env="OXARIUM_S3_ENDPOINT=$OXARIUM_S3_ENDPOINT OXARIUM_S3_REGION=$OXARIUM_S3_REGION OXARIUM_S3_BUCKET=$OXARIUM_S3_BUCKET \
OXARIUM_S3_ACCESS_KEY_ID=$OXARIUM_S3_ACCESS_KEY_ID OXARIUM_S3_SECRET_ACCESS_KEY_FILE=/root/one-server/s3-secret OXARIUM_S3_PATH_STYLE=true"
fi
s3() { aws --endpoint-url http://127.0.0.1:3900 s3api "$@"; }
platform_objects() { s3 list-objects-v2 --bucket recover --prefix platform/ --query 'Contents[].Key' --output text 2>/dev/null |
  tr '\t' '\n' | grep '\.oxp$' | sort || true; }

docker build -q -t 127.0.0.1:5000/one-server/recover:run "$here/app" >/dev/null
docker push -q 127.0.0.1:5000/one-server/recover:run >/dev/null
digest=$(docker inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' 127.0.0.1:5000/one-server/recover:run |
  sed -n 's|^127.0.0.1:5000/one-server/recover@||p' | head -n 1)
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "no digest for the app" >&2; exit 1; }
export APP_IMAGE="10.0.2.2:5000/one-server/recover@$digest"

# --- the first machine -------------------------------------------------------------------------
new_password
# shellcheck disable=SC2034  # set by published and serve_release (common.sh)
version="" site="" url=""
if at_address; then this_build; else published "$FROM_VERSION"; fi
if ! skipped; then
  scp -q -i key -P 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
    bucket.secret debian@127.0.0.1:/tmp/s3-secret
  vm 'sudo install -m 0600 /tmp/s3-secret /root/one-server/s3-secret && rm -f /tmp/s3-secret'
fi
reached=$DOMAIN
! at_address || reached=$CONSOLE
first_s3=$s3_env
! here || first_s3="OXARIUM_S3=local"
start=$(now)
vm "curl -fsSL $site/releases/download/v$version/install.sh | sudo env ${url:+OXARIUM_RELEASES_URL=$url} OXARIUM_DOMAIN=$reached \
  OXARIUM_TLS=self-signed $first_s3 OXARIUM_ADMIN_EMAIL=$ADMIN_EMAIL OXARIUM_ADMIN_NAME='Site Owner' OXARIUM_WORKSPACE_NAME=Site \
  OXARIUM_ADMIN_PASSWORD_FILE=/root/one-server/admin-password \
  sh -s -- --version $version --yes -- --insecure-registry 10.0.2.2:5000" > "$out/install-a.log" 2>&1 ||
  { tail -n 40 "$out/install-a.log"; exit 1; }
echo "$version installed on the first machine, at $reached, in $(since "$start") s"
vm 'sudo cat /etc/oxarium/tls/ca.pem' > ca.pem
mail_to_files
# A server installed from 0.1.0-rc.3 on has its private ranges among its settings. These are the ones every
# server without such a network takes: they are in the backup, and must not come back onto the second machine.
vm "sudo sh -c 'grep -q ^FLEET_OVERLAY_CIDR= /etc/oxarium/backend.env ||
  printf \"FLEET_OVERLAY_CIDR=10.90.0.0/16\nFLEET_INSTANCE_CIDR=10.96.0.0/12\n\" >> /etc/oxarium/backend.env'"
vm 'sudo systemctl restart oxarium-backend'
edge=127.0.0.1
! at_address || edge=$PUBLIC_ADDRESS
names "$edge"
for _ in $(seq 1 60); do curl -fsS --cacert ca.pem "https://$CONSOLE/healthz" >/dev/null 2>&1 && break; sleep 2; done
if at_address; then
  :
elif from_rc2; then
  check "the published release has no recovery key yet" vm 'sudo test ! -e /etc/oxarium/recovery.key'
else
  check "the published release has its recovery key" vm 'sudo test -s /etc/oxarium/recovery.key'
fi

summary() { # title
  echo "### $1"
  jq -r '"- \(if .ok then "ok" else "**FAIL**" end): \(.test)"' "$out/results.jsonl"
  echo
  echo "| | seconds |"
  echo "|---|---|"
  local t
  for t in "${times[@]}"; do echo "| ${t%|*} | ${t##*|} |"; done
}

# The upgrade that made the recovery key: at a terminal it shows it, once, and with --yes only the command that
# does. The upgrade of a server that had one says nothing about it. The log is kept without the key.
key_shown() {
  local shown ok=false what="the key that the server had already"
  shown=$(grep -c 'OXR1-' "$out/upgrade.log" || true)
  # Beside the backups that it opens a key protects nothing: it is a matter for whoever sets a bucket.
  ! skipped && ! here || what="the recovery key of a server that keeps its backups itself"
  if ! from_rc2 || skipped || here; then
    sed -i 's/OXR1-[A-Z0-9-]*/OXR1-…/g' "$out/upgrade.log"
    [ "$shown" = 0 ] && ! grep -q 'recovery-key' "$out/upgrade.log" && ok=true
    result "the upgrade says nothing about $what" "$ok"
    return
  fi
  if [ -n "${TO_VERSION:-}" ]; then
    vm 'sudo oxarium-install recovery-key 2>/dev/null' > shown.key || true
    [ "$shown" = 1 ] && [ -s shown.key ] && grep -qF -- "$(grep -o 'OXR1-[A-Z0-9-]*' shown.key | head -n 1)" "$out/upgrade.log" && ok=true
    sed -i 's/OXR1-[A-Z0-9-]*/OXR1-…/g' "$out/upgrade.log"
    result "at a terminal the upgrade shows the recovery key once" "$ok"
  else
    [ "$shown" = 0 ] && ok=true
    result "with --yes the upgrade never prints the recovery key" "$ok"
  fi
  check "the upgrade names the key's command" grep -q 'oxarium-install recovery-key' "$out/upgrade.log"
}

# The Data API: every server of this build can switch it on, also one that an older release was installed on. Its
# parts are the image's name, the address of the control plane's listener among the settings (once), and that
# listener and the DB router's on the overlay address. A published release may be from before it (TO_VERSION).
data_api_parts() {
  vm 'sudo sh -s' <<'PARTS'
grep -q '^DATA_IMAGE=..*@sha256:' /etc/oxarium/release.env || exit 1
[ "$(grep -c '^DATA_ADDR=' /etc/oxarium/backend.env)" = 1 ] || exit 1
listens=$(ss -Hltn | awk '{print $4}')
overlay=$(echo "$listens" | sed -n 's/:8444$//p')
[ -n "$overlay" ] && echo "$listens" | grep -qxF "$overlay:7433"
PARTS
}
# Whether the machine runs what 0.1.0-rc.4 brought.
since_rc4() { [ -z "${TO_VERSION:-}" ] || vm 'sudo grep -q ^DATA_IMAGE= /etc/oxarium/release.env'; }
data_api() {
  if ! since_rc4; then
    echo "$TO_VERSION has no Data API"
    return
  fi
  check "the server has the parts of the Data API" data_api_parts
  check "the Data API: switched on, a row written and read with the project's public key" py data-api state.json
}

# --- the published release without a bucket, upgraded ------------------------------------------------
switched_on() { # of what needs a database, and of the logs
  curl -fsS --cacert ca.pem "https://$CONSOLE/v1/meta" |
    jq -c '[.features[] | select(IN("databases", "auth", "billing", "logs"))] | sort'
}
# The first project with a database on this server, its app, and somebody who signs in to it.
first_project() {
  local start
  start=$(now)
  APP_NAMES=$(py site state.json)
  names "$edge"
  py site-rest state.json
  start=$(since "$start")
  result "a project gets a database, its app runs, and an end user signs in" true "{\"seconds\": $start}"
  times+=("a project with a database, its app and an end user's sign-in|$start")
}
# later.py: what a server that keeps its backups itself has, with nothing done for it.
keeps_them() { # epoch seconds of the machine since when a backup counts, what is said behind each check
  python3 -I -B "$repo/tests/one-server/later.py" here state.json "$out/results.jsonl" "$1" "$2" || failed=1
}
app_answers() { curl -fsS --max-time 20 --cacert ca.pem "https://${APP_NAMES%% *}/" | jq -e '.rows == 5000' >/dev/null; }
# The release before knows nothing of the storage, whose lines stay in backend.env: it has to start with them, and
# the server to go on as it did with that release. Then forward again.
back_and_forward() { # what it had, as switched_on says it
  local ok waiting since had=$1
  vm 'sudo oxarium-install rollback' > "$out/rollback.log" 2>&1 && ok=true || ok=false
  tail -n 5 "$out/rollback.log"
  result "back to $FROM_VERSION, which gets along with the settings of this build" "$ok"
  $ok || return 0
  ! before_rc4 || check "it says that there are no backups until the next upgrade" \
    grep -q 'does not know the storage on this server' "$out/rollback.log"
  check "$FROM_VERSION has what it had: databases, sign-in and billing" [ "$(switched_on)" = "$had" ]
  sleep 60   # the agent has the databases' settings from it by now
  check "the app answers with its rows" app_answers
  waiting=$(vm "sudo find /var/lib/oxarium-node -path '*archive_status*' -name '*.ready' | wc -l" || echo '?')
  check "no changes of the databases pile up on the disk ($waiting files wait)" [ "$waiting" -lt 5 ]
  since=$(vm 'date +%s')
  vm 'sudo oxarium-install rollback' > "$out/forward.log" 2>&1 && ok=true || ok=false
  tail -n 5 "$out/forward.log"
  result "forward to this build again" "$ok"
  $ok || return 0
  # A release from before the storage had no backups: the databases begin there again, with a new one. A release that
  # has it goes on with the backups that are there; the restore below shows that their archive has no gap.
  before_rc4 || since=0
  keeps_them "$since" "after a rollback and forward again"
}
# Who types `oxarium-install upgrade` in place of the line of the release's notes upgrades with the installer of the
# release before, which brings no more than that one knew. The line has to add the rest. The installers of 0.1.0-rc.3
# and rc.3.1 know nothing of what 0.1.0-rc.4 brought.
line_after_the_older_installer() {
  local ok since releases=/opt/oxarium/releases
  if [[ "$FROM_VERSION" != 0.1.0-rc.3* ]] || ! since_rc4; then return 0; fi
  link() { vm "basename \"\$(readlink /opt/oxarium/$1)\""; }
  vm 'sudo oxarium-install rollback' > "$out/rollback-2.log" 2>&1 &&
    vm "sudo bash $releases/$FROM_VERSION/selfhost/oxarium-install upgrade --yes --from $releases/$(link previous)" \
      > "$out/older-installer.log" 2>&1 && ok=true || ok=false
  tail -n 5 "$out/older-installer.log"
  result "$FROM_VERSION's own installer upgrades to this build" "$ok"
  $ok || return 0
  check "which has no part of the Data API then" [ "$(vm 'sudo grep -c ^DATA_IMAGE= /etc/oxarium/release.env' || true)" = 0 ]
  since=$(vm 'date +%s')
  upgrade_machine > "$out/line-again.log" 2>&1 && ok=true || ok=false
  tail -n 5 "$out/line-again.log"
  result "the line of the release's notes afterwards goes through" "$ok"
  $ok || return 0
  check "the server has the parts of the Data API" data_api_parts
  check "the way back is still $FROM_VERSION" [ "$(link previous)" = "$FROM_VERSION" ]
  check "the app answers with its rows after it" app_answers
  check "and the Data API with its row" py data-api-row state.json
  keeps_them "$since" "after the line that adds the rest"
}
skipped_gate() {
  local start status=0 before='["auth","billing","databases"]'
  before_rc4 || before='["auth","billing","databases","logs"]'
  if from_rc2; then
    check "the published release without a bucket has no databases, no sign-in and no billing" [ "$(switched_on)" = '[]' ]
  else
    check "the published release without a bucket has databases, sign-in and billing" [ "$(switched_on)" = "$before" ]
    first_project
  fi
  this_build
  start=$(now)
  upgrade_machine > "$out/upgrade.log" 2>&1 || status=$?
  upgrade_s=$(since "$start")
  key_shown
  tail -n 20 "$out/upgrade.log"
  if [ "$status" -ne 0 ]; then
    result "upgrade $FROM_VERSION -> this build without a bucket" false "{\"seconds\": $upgrade_s}"
    exit 1
  fi
  result "upgrade $FROM_VERSION -> this build without a bucket" true "{\"seconds\": $upgrade_s}"
  times+=("upgrade (install.sh upgrade, whole)|$upgrade_s")
  ! before_rc4 || check "the upgrade says where the backups are now" \
    grep -q '^Backups are now kept on this server, for 3 days' "$out/upgrade.log"
  check "after the upgrade the server has databases, sign-in, billing and logs" [ "$(switched_on)" = '["auth","billing","databases","logs"]' ]
  ! from_rc2 || first_project
  keeps_them 0 "after the upgrade"
  vm 'sudo oxarium-install status' > "$out/status-a.txt" 2>&1 || true
  status_says_what_is_held oxarium-storage
  data_api
  from_rc2 || { back_and_forward "$before"; line_after_the_older_installer; }
}
status_says_what_is_held() { # unit
  grep "$1" "$out/status-a.txt" || true
  check "status says what the backups on the server take" grep -Eq "^ +$1 +.*[0-9][KMG] on this disk\$" "$out/status-a.txt"
}
if skipped; then
  skipped_gate
  keep_log a
  summary "Upgrade of a server without a bucket" | tee "$out/summary.md"
  exit "$failed"
fi

APP_NAMES=$(py site state.json)
names "$edge"
py site-rest state.json
! at_address || data_api
py backup state.json "$(date +%s)" | tee "$out/database-backups.json"

# What must not change: the console's view of the project, the configuration, the units, what listens. The parts
# of the Data API are new to a release from before it, and checked by themselves (data_api_parts).
machine_view() {
  vm 'sudo sh -s' <<'VIEW'
for f in /etc/oxarium/backend.env /etc/oxarium/node.env; do
  settings() { grep '^[A-Z]' "$f" | grep -v '^DATA_ADDR='; }
  # The names of the settings and a hash of all their lines: never a value.
  settings | awk -F= -v f="$f" '{print f ": " $1}'
  settings | sha256sum | sed 's/ .*//; s/^/  sha256 /'
done
systemctl list-unit-files --no-legend 'oxarium*' | awk '{print "unit " $1 " " $2}' | grep -v 'oxarium-platform-backup'
ss -Hltn | awk '$4 !~ /:(8444|7433)$/ {print "listens " $4}' | sort -u
VIEW
}
# A step of the installer that does not work, and that the rest can do without, is a warning: the command ends well.
no_warning() { ! grep -F WARNING "$out/$1.log"; }
# As it is after the upgrade, without what is new to an older release: the units that wait for a click in the console, since
# 0.1.1 (tests/next/new-version.sh looks at those), and the database router's port that has TLS, since 0.3.0 (tls_port).
machine_after() {
  local new='^$'
  grep -q '^unit oxarium-upgrade\.' "$out/machine-before.txt" || new="$new|^unit oxarium-upgrade\."
  grep -q '^listens .*:5433$' "$out/machine-before.txt" || new="$new|^listens .*:5433\$"
  grep -vE "$new" "$out/machine-after.txt"
}
# It is there for the apps of this server: on the overlay address, and nowhere else.
tls_port() {
  vm 'sudo sh -s' <<'PORT'
listens=$(ss -Hltn | awk '{print $4}')
overlay=$(echo "$listens" | sed -n 's/:8444$//p')
[ -n "$overlay" ] && [ "$(echo "$listens" | grep ':5433$')" = "$overlay:5433" ]
PORT
}

# --- the upgrade to this build -----------------------------------------------------------------
# One run at a time: the second waits for its turn and is no less of a backup.
two_at_once() {
  vm 'sudo sh -eu' <<'TWO'
oxarium-install backup --to /root/one.oxp & one=$!
oxarium-install backup --to /root/two.oxp
wait "$one"
test -s /root/one.oxp && test -s /root/two.oxp
rm /root/one.oxp /root/two.oxp
TWO
}
upgrade() {
  local probe start status key objects left_dump timer ok forgiven='[]'
  py view state.json "$out/view-before.json" >/dev/null
  machine_view > "$out/machine-before.txt"
  this_build
  rm -f "$out/probe.json.started" "$out/stop-probe"
  py probe state.json "$out/probe.json" "$out/stop-probe" > "$out/probe.log" 2>&1 &
  probe=$!
  for _ in $(seq 1 120); do [ -e "$out/probe.json.started" ] && break; sleep 1; done
  sleep 5
  start=$(now)
  set +e
  upgrade_machine > "$out/upgrade.log" 2>&1
  status=$?
  set -e
  upgrade_s=$(since "$start")
  key_shown
  sleep 20   # what comes back after the upgrade's end is counted too
  touch "$out/stop-probe"
  wait "$probe" || true
  if [ "$status" -ne 0 ]; then
    tail -n 40 "$out/upgrade.log"
    vm 'sudo journalctl --no-pager -n 100 -u "oxarium-*"' || true
    result "upgrade $FROM_VERSION -> this build" false "{\"seconds\": $upgrade_s}"
    exit 1
  fi
  result "upgrade $FROM_VERSION -> this build" true "$(jq -c --argjson s "$upgrade_s" '{seconds: $s, probes: .}' "$out/probe.json")"
  tail -n 15 "$out/upgrade.log"
  check "the installer warns of nothing: the upgrade" no_warning upgrade

  key=$(vm 'sudo stat -c "%a %U:%G" /etc/oxarium/recovery.key 2>/dev/null' || true)
  check "the server has its recovery key (root, 0600)" [ "$key" = "600 root:root" ]
  if here; then
    # The timer makes it, at the latest six minutes after the machine's start (oxarium-platform-backup.timer).
    check "the platform's backup is on the server" vm 'for _ in $(seq 1 66); do
      ! sudo oxarium-install status | grep "  last good" | grep -qv none || exit 0
      sleep 5
    done
    exit 1'
  else
    objects=$(platform_objects)
    check "the first platform backup is in the bucket" [ -n "$objects" ]
  fi
  left_dump=$(vm 'sudo ls /var/lib/oxarium/platform-backups/ 2>/dev/null | grep -c "^before-.*\.dump$" || true')
  check "the dump from before the upgrade is gone after the first backup" [ "${left_dump:-0}" = 0 ]
  timer=$(vm 'systemctl is-active oxarium-platform-backup.timer' || true)
  check "the backup timer runs" [ "$timer" = active ]
  ! since_rc4 || check "two backups asked for at the same moment are both made" two_at_once
  jq -e '.app.failed == 0 and .app.tries > 0' "$out/probe.json" >/dev/null && ok=true || ok=false
  result "the app answered all through the upgrade" "$ok" "$(jq -c '{app: .app}' "$out/probe.json")"
  # Until it is replaced itself, the HTTP router of the release before is still in front. The one of 0.1.0-rc.2
  # retries a GET once and may take another connection that is ending at the same moment: one such 502 is let
  # through. That one and the one of 0.1.0-rc.3 close, when they stop, a connection that is open but whose request
  # they have not read yet: one without any answer, at once, is let through. Releases after them have to answer
  # everything.
  [[ "$FROM_VERSION" != 0.1.0-rc.3* ]] || forgiven='[0]'
  ! from_rc2 || forgiven='[0, 502]'
  jq -e --argjson forgiven "$forgiven" --arg session "end user's session" 'del(.app) | length > 0 and (to_entries
    | all(.value.tries > 0 and (.value.failed == 0 or (.key == $session
        and .value.failed == (.value.failures | length)
        and (.value.failures | length == (map(.[1]) | unique | length)
          and all(.[]; .[1] as $status | any($forgiven[]; . == $status) and ($status == 502 or .[2] < 0.1)))))))' \
    "$out/probe.json" >/dev/null && ok=true || ok=false
  result "so did the console, every sign-in and every request of a signed-in user" "$ok" "$(jq -c 'with_entries(select(.value.failed > 0))' "$out/probe.json")"
  py view state.json "$out/view-after.json" >/dev/null
  machine_view > "$out/machine-after.txt"
  if since_rc4; then
    jq -e '.addresses | length == 3' "$out/view-after.json" >/dev/null && ok=true || ok=false
    result "the project's apps are told their addresses from now on" "$ok" "$(jq -c '{addresses}' "$out/view-after.json")"
  fi
  if [ -z "${TO_VERSION:-}" ] || grep -q ':5433$' "$out/machine-after.txt"; then
    check "the database router's port that has TLS is on the overlay address, and nowhere else" tls_port
  fi
  if jq -ne --slurpfile a "$out/view-before.json" --slurpfile b "$out/view-after.json" \
    '$a[0].project.id and ($a[0] | del(.addresses)) == ($b[0] | del(.addresses))' >/dev/null &&
    cmp -s "$out/machine-before.txt" <(machine_after); then
    result "nothing else changed (the project, the settings, the units, what listens)" true
  else
    diff "$out/view-before.json" "$out/view-after.json" || true
    diff "$out/machine-before.txt" <(machine_after) || true
    result "nothing else changed (the project, the settings, the units, what listens)" false
  fi
}
if ! at_address; then
  upgrade
  data_api
  check "an app from before the upgrade is shown as behind, and has its project's issuer once it is restarted" py issuer state.json
  # The row has to be in the bucket too.
  py backup state.json "$(date +%s)" | tee "$out/database-backups-after.json"
fi
vm 'sudo oxarium-install status' > "$out/status-a.txt" 2>&1 || true
grep platform-backup "$out/status-a.txt" || true

# --- a bucket takes over from the backups on the server ------------------------------------------
# As far as the control plane can tell: the times of the databases' backups and, in the platform's own storage,
# those in the first 256 bytes of each file (the last four of them are a CRC-32 of the others). Without the
# agent, which reports the true times as soon as the control plane is back, before that one looks at them.
eight_days_later() {
  vm 'sudo sh -eus' <<'OLDER'
systemctl stop oxarium-node
if [ -d /var/lib/oxarium/storage/objects ]; then
  python3 -I -B -c '
import pathlib, struct, time, zlib
for path in pathlib.Path("/var/lib/oxarium/storage/objects").rglob("*"):
    if path.is_file():
        with open(path, "r+b") as file:
            head = bytearray(file.read(256))
            head[64:72] = struct.pack("<q", int(time.time()) - 8 * 86400)
            head[252:] = struct.pack("<I", zlib.crc32(bytes(head[:252])))
            file.seek(0)
            file.write(head)
'
fi
runuser -u postgres -- psql -Xq -d oxarium <<'SQL'
UPDATE database_backups SET started_at = started_at - interval '8 days', finished_at = finished_at - interval '8 days';
UPDATE databases SET backup_since = backup_since - interval '8 days';
SQL
systemctl restart oxarium-backend
OLDER
}
takes_over() {
  local start ok days=7 unit=oxarium-garage gone=0 left=null
  ! own_storage || days=3 unit=oxarium-storage
  status_says_what_is_held "$unit"
  start=$(now)
  py bucket state.json "$days" > "$out/bucket.json" && ok=true || ok=false
  result "backups on the server, for $days days: a bucket is stored, and both databases begin there by themselves" "$ok" \
    "$(jq -c . "$out/bucket.json" 2>/dev/null || echo '{}')"
  times+=("a bucket stored until both databases had a backup in it|$(since "$start")")
  $ok || return 0
  check "each database's backup is in the bucket" [ "$(s3 list-objects-v2 --bucket recover --prefix databases/ --query 'Contents[].Key' \
    --output text | tr '\t' '\n' | grep _backup_stop_sentinel.json | cut -d/ -f2 | sort -u | wc -l)" = 2 ]
  vm 'sudo oxarium-install status' > "$out/status-bucket.txt" 2>&1 || true
  check "status says that a bucket took over" grep -Eq "^ +$unit +.*a bucket took over" "$out/status-bucket.txt"
  # The control plane looks as it starts. Garage's files keep their true age.
  eight_days_later
  for _ in 1 2 3 4 5 6; do
    sleep 5
    gone=$(vm "sudo journalctl -u oxarium-backend -o cat --no-pager | grep -c 'deleted what a bucket replaced on this server'" || true)
    [ "${gone:-0}" = 0 ] || break
  done
  ok=false
  if own_storage; then
    left=$(vm 'sudo find /var/lib/oxarium/storage/objects /var/lib/oxarium/storage/parts -type f | wc -l')
    [ "${gone:-0} $left" != "1 0" ] || ok=true
    result "a week after the last database's first backup in the bucket nothing is left on the server" "$ok" \
      "{\"deleted\": ${gone:-0}, \"files_left\": ${left:-null}}"
  else
    [ "${gone:-0}" != 0 ] || ok=true
    result "nothing on the server is deleted before it is seven days old" "$ok"
  fi
  vm 'sudo systemctl start oxarium-node'
  py backup state.json "$(date +%s)" > "$out/database-backups-bucket.json" && ok=true || ok=false
  result "both databases go on in the bucket" "$ok"
}
! here || takes_over

# --- the first machine is lost -----------------------------------------------------------------
# The key as somebody wrote it down; then a backup that holds all of the above, as the timer would make.
vm 'sudo oxarium-install recovery-key 2>/dev/null' > recovery.key
grep -q '^OXR1-' recovery.key || { echo "no recovery key from the first machine" >&2; exit 1; }
backup_now() { vm 'sudo oxarium-install backup --now' > "$out/backup-now.log" 2>&1; }
# A backup is named by its second. One that the server began by itself in this second is the one we want, but the call says no.
backup_now || { grep -q 'exists already' "$out/backup-now.log" && sleep 2 && backup_now; } || { cat "$out/backup-now.log"; exit 1; }
keep_log a
kill -9 "$(cat qemu.pid)"
# Out of reach of everything here; it comes back only to start again beside the second one.
mkdir -p lost && mv disk.qcow2 lost/disk.qcow2
echo "the first machine is gone (killed, its disk taken away)"

# --- the second machine ------------------------------------------------------------------------
mkdir -p b && cp admin-password b/
second_address="" speed_net=1
! at_address || second_address=203.0.113.9 speed_net=""
MACHINE=2 SPEED_NET=$speed_net PUBLIC_ADDRESS=$second_address "$repo/tests/one-server/vm.sh" "$work/b" > "$out/vm-b.log" 2>&1 ||
  { tail -n 30 "$out/vm-b.log"; exit 1; }
if at_address; then edge=$second_address; else edge=$(MACHINE=2 "$repo/tests/one-server/card.sh" "$work/b"); fi
if [ -n "${TO_VERSION:-}" ]; then on_b published "$TO_VERSION"; else on_b trust_releases ..; fi
release/oxarium-backend recovery-key --new wrong.key >/dev/null
scp -q -i b/key -P 2223 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
  recovery.key wrong.key bucket.secret debian@127.0.0.1:/tmp/
other 'sudo install -m 0600 /tmp/recovery.key /tmp/wrong.key /root/one-server/ &&
  sudo install -m 0600 /tmp/bucket.secret /root/one-server/s3-secret && rm -f /tmp/recovery.key /tmp/wrong.key /tmp/bucket.secret'
on_b private_net
restore_cmd() { # key file on the machine, oxarium-install's arguments
  local key=$1
  shift
  echo "sudo env ${url:+OXARIUM_RELEASES_URL=$url} OXARIUM_RECOVERY_KEY_FILE=/root/one-server/$key $s3_env \
    sh /root/one-server/install.sh restore ${TO_VERSION:+--version $TO_VERSION} --yes -- --insecure-registry 10.0.2.2:5000 $*"
}
refused() { # what, what the output must say, key file
  local said
  said=$(other "$(restore_cmd "$3")" 2>&1) && { echo "$said" | tail -n 20; result "$1" false; return; }
  if grep -q "$2" <<<"$said" && [ -z "$(on_b left)" ]; then
    result "$1" true
  else
    echo "$said" | tail -n 20
    on_b left
    result "$1" false
  fi
}

# The restore, timed until the app has answered with all of its rows and its secret and an end user has signed
# in; then what else has to be as it was. The names are $DOMAIN's and $CONSOLE's by now. Under new names the
# server has a new certificate, whose CA its clients get as soon as it is there; under the same ones they go on
# with the CA they have.
restore() { # what, name of its files, new names (true/false), oxarium-install's arguments
  local what=$1 name=$2 new=$3 start status first fetching="" ok restore_s
  shift 3
  names "$edge"
  start=$(now)
  if [ "$new" = true ]; then
    (until other 'sudo cat /etc/oxarium/tls/ca.pem' > b/ca.new 2>/dev/null && [ -s b/ca.new ]; do sleep 1; done
      mv b/ca.new ca.pem) &
    fetching=$!
  fi
  SSH_KEY="$work/b/key" SSH_PORT=2223 py first state.json "$start" "$out/first-$name.json" > "$out/first-$name.log" 2>&1 &
  first=$!
  set +e
  other "$(restore_cmd recovery.key "$@")" > "$out/restore-$name.log" 2>&1
  status=$?
  set -e
  restore_s=$(since "$start")
  if [ "$status" -ne 0 ]; then
    tail -n 40 "$out/restore-$name.log"
    other 'sudo journalctl --no-pager -n 100 -u "oxarium-*"' || true
    kill "$first" ${fetching:+"$fetching"} 2>/dev/null || true
    result "$what" false "{\"restore_s\": $restore_s}"
    exit 1
  fi
  tail -n 15 "$out/restore-$name.log"
  check "the installer warns of nothing: $what" no_warning "restore-$name"
  wait "$first" && ok=true || ok=false
  result "$what" "$ok" "$(jq -c --argjson s "$restore_s" '{restore_s: $s} + .' "$out/first-$name.json" 2>/dev/null || echo '{}')"
  SSH_KEY="$work/b/key" SSH_PORT=2223 py restored state.json "$out/restored-$name.json" && ok=true || ok=false
  result "$what: rows, end user, old refresh token, admin, old console session refused, secret" "$ok" \
    "$(jq -c . "$out/restored-$name.json" 2>/dev/null || echo '{}')"
}
nobody_at() { # url: a host that the server does not have gets no handshake
  ! curl -ksS --max-time 10 -o /dev/null --connect-to "::$edge:" "$1" 2>/dev/null
}

domain_gate() {
  local newest ranges again superseded="" written deadline after_again
  refused "a wrong key is refused before anything changes" "cannot be opened" wrong.key
  newest=$(platform_objects | tail -n 1)
  s3 get-object --bucket recover --key "$newest" good.oxp >/dev/null
  cp good.oxp flipped.oxp
  python3 -I -B -c 'import sys; f = open(sys.argv[1], "r+b"); f.seek(f.seek(0, 2) // 2); b = f.read(1); f.seek(-1, 1); f.write(bytes([b[0] ^ 1]))' flipped.oxp
  s3 put-object --bucket recover --key "$newest" --body flipped.oxp >/dev/null
  refused "one changed byte in the newest object is refused before anything changes" "cannot be opened" recovery.key
  s3 put-object --bucket recover --key "$newest" --body good.oxp >/dev/null

  restore "restore from the bucket and the key" same false
  check "the restored server has the CA of its certificate for new clients too" \
    cmp -s ca.pem <(other 'sudo cat /etc/oxarium/tls/ca.pem' 2>/dev/null)
  ranges=$(other "sudo sed -n 's/^FLEET_[A-Z]*_CIDR=//p' /etc/oxarium/backend.env | tr '\n' ' '" || true)
  other 'ping -c 1 -W 5 10.90.0.1 >/dev/null' || ranges+="10.90.0.1 does not answer"
  [ "$ranges" = "10.190.0.0/16 10.208.0.0/12 " ] && ok=true || ok=false
  result "the restored server keeps clear of its own provider's private network" "$ok" "$(jq -nc --arg r "$ranges" '{ranges: $r}')"

  # The old server starts again beside the new one.
  mv lost/disk.qcow2 disk.qcow2
  again=$(now)
  AGAIN=1 "$repo/tests/one-server/vm.sh" "$work" > "$out/vm-a-again.log" 2>&1 || { tail -n 30 "$out/vm-a-again.log"; exit 1; }
  deadline=$((SECONDS + 720))
  while [ $SECONDS -lt $deadline ]; do
    superseded=$(vm "sudo runuser -u postgres -- psql -XAtq -d oxarium -c \"SELECT superseded_at IS NOT NULL FROM platform_installation\"" 2>/dev/null || true)
    [ "$superseded" = t ] && break
    sleep 15
  done
  after_again=$(since "$again")
  written=$(vm "sudo runuser -u postgres -- psql -XAtq -d oxarium -c \"SELECT count(*) FROM platform_backups b, platform_installation i
    WHERE b.started_at >= i.superseded_at AND b.object_key IS NOT NULL\"" 2>/dev/null || echo '?')
  if [ "$superseded" = t ] && [ "$written" = 0 ] && python3 -c "import sys; sys.exit(float(sys.argv[1]) > 660)" "$after_again"; then
    result "the old server, started again, stops its backups within 10 minutes" true "{\"seconds_after_start\": $after_again}"
  else
    result "the old server, started again, stops its backups within 10 minutes" false \
      "{\"seconds_after_start\": $after_again, \"superseded\": \"$superseded\", \"written_after\": \"$written\"}"
  fi
  times+=("old server started again until it stopped its backups|$after_again")
  keep_log again
}

address_gate() {
  local old_names=$APP_NAMES old_console=$CONSOLE n ok
  # Another address: nobody gives a name, and the names are made of it.
  DOMAIN=${second_address//./-}.nip.io CONSOLE=$second_address
  APP_NAMES=$(py names state.json)
  restore "restore on a server with another address" moved true
  check "the restore says where the console was" grep -q "the console was at $old_console" "$out/restore-moved.log"
  ok=true
  for n in $old_names; do nobody_at "https://$n/" || ok=false; done
  result "the names of the old address are gone" "$ok"

  # To a domain: the last backup, everything removed, the same restore under the domain's names.
  py backup state.json "$(date +%s)" | tee "$out/database-backups-b.json"
  other 'sudo oxarium-install backup --now' > "$out/backup-now-b.log" 2>&1
  other 'sudo sh /root/one-server/install.sh uninstall --purge --yes' > "$out/uninstall-b.log" 2>&1
  old_names=$APP_NAMES old_console=$CONSOLE
  DOMAIN=moved.test CONSOLE=console.moved.test
  APP_NAMES=$(py names state.json)
  restore "restore under a domain" domain true --domain "$DOMAIN"
  check "the restore says where the console was" grep -q "the console was at $old_console" "$out/restore-domain.log"
  ok=true
  for n in $old_names $old_console; do nobody_at "https://$n/" || ok=false; done
  result "the names and the address from before the domain are gone" "$ok"
}

[ -z "$upgrade_s" ] || times+=("upgrade (install.sh upgrade, whole)|$upgrade_s")
if at_address; then address_gate; else domain_gate; fi
keep_log b

{
  summary "Recover: a lost server at $reached"
  [ ! -f "$out/probe.json" ] ||
    jq -r 'to_entries[] | "| upgrade: \(.key) without an answer, longest | \(.value.longest_s) (\(.value.failed) of \(.value.tries) tries failed) |"' "$out/probe.json"
  jq -r 'select(.restore_s and .app_whole_s) | "| \(.test), whole | \(.restore_s) |\n| … to the app'"'"'s first answer | \(.app_first_answer_s) |\n| … to the app with all its rows and its secret | \(.app_whole_s) |\n| … to an end user'"'"'s first sign-in | \(.signin_s) |"' "$out/results.jsonl"
} > "$out/summary.md"
cat "$out/summary.md"
exit "$failed"
