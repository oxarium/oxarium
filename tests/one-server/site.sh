#!/usr/bin/env bash
# After the install: the small site that is measured (drive.py setup), checked once. measure.sh and
# speed.sh go on from here.
#
#   tests/one-server/site.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, MAIL_DIR, EDGE (the machine's address as the runner reaches its names; unless
#        set, the forwarded ports of PUBLIC_ADDRESS or else of 127.0.0.1). Always one address: QEMU makes
#        connections to either come from one address in the machine, and two at a time with the same source
#        port are one connection there.
set -euo pipefail
work=${1:?usage: site.sh WORKDIR REPO_ROOT}
repo=${2:?usage: site.sh WORKDIR REPO_ROOT}
here="$repo/tests/one-server"
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

# The site's web app, built here and pulled by the machine from the run's registry by digest.
docker build -q -t 127.0.0.1:5000/one-server/site:run "$here/site" >/dev/null
docker push -q 127.0.0.1:5000/one-server/site:run >/dev/null
digest=$(docker inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' 127.0.0.1:5000/one-server/site:run |
  sed -n 's|^127.0.0.1:5000/one-server/site@||p')
digest=${digest%%$'\n'*}
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "no digest for the site's image" >&2; exit 1; }
export APP_IMAGE="10.0.2.2:5000/one-server/site@$digest"
echo "site $APP_IMAGE" >> images.txt

edge=${EDGE:-${PUBLIC_ADDRESS:-127.0.0.1}}
echo "$edge console.$DOMAIN" | sudo tee -a /etc/hosts >/dev/null   # a console at an address needs none
export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password"
CONTAINERD_IDLE_STOP=$(cat idle-stop.txt)   # what the machine is set to (gate.sh)
export CONTAINERD_IDLE_STOP
python3 -I -B "$here/drive.py" setup state.json
ref=$(jq -r .ref state.json)
printf '%s web-%s.apps.%s\n%s %s.apps.%s\n' "$edge" "$ref" "$DOMAIN" "$edge" "$ref" "$DOMAIN" | sudo tee -a /etc/hosts >/dev/null

# A site that does not work measures nothing: the run ends here, with what the machine says about it.
if ! python3 -I -B "$here/drive.py" check state.json; then
  vm 'sudo sh -c "tail -n 40 /var/log/oxarium-node/*.log; journalctl --no-pager -n 120 -u oxarium-node;
    journalctl --no-pager -n 80 -u oxarium-backend; nft list ruleset"' > services.log 2>&1 || true
  exit 1
fi
