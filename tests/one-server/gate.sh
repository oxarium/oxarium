#!/usr/bin/env bash
# The fresh-install gate: `curl … | sh` of install.sh with --yes and the default answers, timed, on
# the fresh machine, from a release served as GitHub serves it. A failed install fails the run and prints the installer's output and the services'
# journals.
#
#   tests/one-server/gate.sh WORKDIR REPO_ROOT
#
# The answers --yes cannot default: the domain (this machine has no public name, so the
# certificates are the installer's own self-signed ones; Let's Encrypt needs a reachable name),
# the admin (instead of a one-time setup link), and storage for backups. With no secrets in this
# run, backups go to Garage on the same machine (--local-s3), which is counted apart. The images
# come from this run's registry (--insecure-registry: plain HTTP for those pulls only).
set -euo pipefail
work=${1:?usage: gate.sh WORKDIR REPO_ROOT}
repo=${2:?usage: gate.sh WORKDIR REPO_ROOT}
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

# The admin's password exists only on the runner and in the machine.
umask 077
head -c 24 /dev/urandom | base64 | tr -d '/+=' > admin-password

# The release is served as GitHub serves one (release_server.py), over HTTPS with a certificate of
# a throwaway CA that the machine trusts as it trusts GitHub's. The machine installs exactly as a
# user does: curl | sh, the release downloaded by install.sh itself.
package=$(cd dist && ls oxarium-*-linux-amd64.tar.gz)
version=${package#oxarium-}; version=${version%-linux-amd64.tar.gz}
mkdir -p "releases/$version"
cp "dist/$package" dist/install.sh dist/SHA256SUMS "releases/$version/"
# Three releases that must be refused, each leaving nothing behind: one changed byte in the package,
# a SHA256SUMS that does not list the package, an install.sh cut off in the middle.
mkdir -p "releases/$version-flip" "releases/$version-unlisted" "releases/$version-cut"
cp dist/install.sh "releases/$version-flip/" && cp dist/install.sh "releases/$version-unlisted/"
flip="releases/$version-flip/oxarium-$version-flip-linux-amd64.tar.gz"
cp "dist/$package" "$flip"
python3 -I -B -c 'import sys; f = open(sys.argv[1], "r+b"); f.seek(f.seek(0, 2) // 2); b = f.read(1); f.seek(-1, 1); f.write(bytes([b[0] ^ 1]))' "$flip"
echo "$(sha256sum "dist/$package" | cut -d' ' -f1)  oxarium-$version-flip-linux-amd64.tar.gz" > "releases/$version-flip/SHA256SUMS"
cp "dist/$package" "releases/$version-unlisted/oxarium-$version-unlisted-linux-amd64.tar.gz"
grep ' install.sh$' dist/SHA256SUMS > "releases/$version-unlisted/SHA256SUMS"
head -c "$(( $(stat -c %s dist/install.sh) / 2 ))" dist/install.sh > "releases/$version-cut/install.sh"
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 -subj /CN=one-server-releases \
  -keyout releases-ca.key -out releases-ca.pem 2>/dev/null
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj /CN=10.0.2.2 \
  -keyout releases.key -out releases.csr 2>/dev/null
openssl x509 -req -in releases.csr -CA releases-ca.pem -CAkey releases-ca.key -CAcreateserial -days 1 \
  -extfile <(printf 'subjectAltName=IP:10.0.2.2\nextendedKeyUsage=serverAuth\n') -out releases.pem 2>/dev/null
python3 -I -B "$repo/tests/one-server/release_server.py" releases "$version" releases.pem releases.key 4443 \
  > release-server.log 2>&1 &
site=https://10.0.2.2:4443   # as https://github.com/oxarium/oxarium
url=$site/releases
scp -q -i key -P 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
  releases-ca.pem admin-password debian@127.0.0.1:/tmp/
vm "sudo install -m 0644 /tmp/releases-ca.pem /usr/local/share/ca-certificates/one-server-releases.crt &&
    sudo update-ca-certificates >/dev/null && sudo install -d -m 0700 /root/one-server &&
    sudo install -m 0600 /tmp/admin-password /root/one-server/admin-password && rm -f /tmp/admin-password /tmp/releases-ca.pem"
for _ in $(seq 1 20); do vm "curl -fsSL -o /dev/null $url/latest" && break; sleep 1; done
# For the uninstall at the end, as a user would keep it.
vm "curl -fsSL -o /tmp/install.sh $site/releases/latest/download/install.sh &&
    sudo install -m 0755 /tmp/install.sh /root/one-server/install.sh && rm -f /tmp/install.sh"

# GATE_S3= (set and empty) skips the storage question, as somebody who only presses Enter does.
s3=${GATE_S3-local}
run_install() { # install.sh's URL, its options before --
  local script=$1
  shift
  vm "curl -fsSL '$script' | sudo env OXARIUM_RELEASES_URL=$url OXARIUM_DOMAIN=$DOMAIN OXARIUM_TLS=self-signed \
    ${s3:+OXARIUM_S3=$s3} OXARIUM_ADMIN_EMAIL=$ADMIN_EMAIL OXARIUM_ADMIN_NAME='Site Owner' OXARIUM_WORKSPACE_NAME='Site' \
    OXARIUM_ADMIN_PASSWORD_FILE=/root/one-server/admin-password \
    sh -s -- --yes $* -- --insecure-registry 10.0.2.2:5000" 2>&1
}
# Nothing of Oxarium on the machine: no unit, no user, no directory. Each line printed is one thing.
left() {
  vm 'sudo sh -s' <<'LEFT'
systemctl list-unit-files --no-legend "oxarium*" | sed "s/^/unit: /"
getent passwd oxarium oxarium-registry oxarium-garage oxarium-analytics | sed "s/^/user: /"
for d in /opt/oxarium /etc/oxarium /etc/oxarium-node /var/lib/oxarium /var/lib/oxarium-node /usr/local/sbin/oxarium-install \
  /var/tmp/oxarium-install.* /run/oxarium-setup.* /run/oxarium-install.* /tmp/oxarium-setup.*; do
  [ ! -e "$d" ] || echo "path: $d"
done
true
LEFT
}
refuse() { # what, what install.sh must say, install.sh's URL, its options
  local what=$1 says=$2 out
  shift 2
  if out=$(run_install "$@") || ! grep -q "$says" <<<"$out" || [ -n "$(left)" ]; then
    echo "::error::$what: not refused, or something was left"
    echo "$out" | tail -n 20
    left
    exit 1
  fi
  echo "refused, nothing left: $what"
}
latest="$site/releases/latest/download/install.sh"
refuse "one changed byte in the package" "checksum mismatch" "$latest" --version "$version-flip"
refuse "a SHA256SUMS that does not list the package" "does not list" "$latest" --version "$version-unlisted"
refuse "install.sh cut off in the middle" "" "$site/releases/download/v$version-cut/install.sh"

# A server that runs containers already is refused before anything changes: a unit named like
# Docker's is enough. Then without it, the real install.
vm "printf '[Service]\nExecStart=/bin/true\n' | sudo tee /etc/systemd/system/docker.service >/dev/null &&
    sudo systemctl daemon-reload"
if refused=$(run_install "$latest") || ! grep -q 'already runs containers (docker.service)' <<<"$refused" ||
  ! vm 'test ! -e /opt/oxarium && test ! -e /etc/oxarium'; then
  echo "::error::a server with Docker was not refused, or not before something changed"
  echo "$refused"
  exit 1
fi
echo "a server with Docker is refused"
vm 'sudo rm /etc/systemd/system/docker.service && sudo systemctl daemon-reload'

# During the install, once a second: the memory available and what all tmpfs hold (KiB).
vm 'sudo sh -s' <<'MEM'
cat > /root/one-server/install-mem.sh <<'S'
#!/bin/sh
while :; do
  echo "$(date +%s) $(awk '/^MemAvailable:/ {print $2}' /proc/meminfo) $(df -k --output=used -t tmpfs | awk 'NR > 1 {s += $1} END {print s + 0}')"
  sleep 1
done
S
chmod 0755 /root/one-server/install-mem.sh
systemd-run --quiet --unit one-server-install-mem sh -c 'exec /root/one-server/install-mem.sh > /root/one-server/install-mem.txt'
MEM

start=$(date +%s)
set +e
run_install "$latest" > install.log
status=$?
set -e
seconds=$(( $(date +%s) - start ))
echo "$seconds" > install-seconds.txt
vm 'sudo systemctl stop one-server-install-mem; sudo cat /root/one-server/install-mem.txt' > install-mem.txt || true
if [ "$status" -ne 0 ]; then
  echo "::error::the install failed after ${seconds} s (exit $status)"
  cat install.log
  vm 'sudo journalctl --no-pager -n 200 -u "oxarium-*" -u containerd -u "postgresql@*"' || true
  exit 1
fi
# The lowest memory available and the most that tmpfs held during the install; tmpfs may not grow by
# more than 10 MB (the release belongs on the disk).
python3 -I -B - install-mem.txt > install-memory.json <<'PY'
import json, sys
rows = [tuple(map(int, l.split())) for l in open(sys.argv[1]) if len(l.split()) == 3]
first = rows[0][2]
print(json.dumps({
    "samples": len(rows),
    "lowest_available_mib": round(min(r[1] for r in rows) / 1024, 1),
    "highest_tmpfs_mib": round(max(r[2] for r in rows) / 1024, 1),
    "tmpfs_growth_mib": round((max(r[2] for r in rows) - first) / 1024, 1),
}))
PY
jq -r '"during the install: \(.lowest_available_mib) MiB available at the lowest, tmpfs \(.highest_tmpfs_mib) MiB at the most (+\(.tmpfs_growth_mib))"' install-memory.json
jq -e '.tmpfs_growth_mib <= 10' install-memory.json >/dev/null ||
  { echo "::error::tmpfs grew by more than 10 MB during the install"; exit 1; }
tail -20 install.log
echo "installed in ${seconds} s"
# The console through HTTPS, with the installer's own CA.
vm 'sudo cat /etc/oxarium/tls/ca.pem' > ca.pem
curl -fsS --cacert ca.pem --resolve "console.$DOMAIN:443:127.0.0.1" "https://console.$DOMAIN/healthz" >/dev/null
echo "the console answers through the edge"

# Experiments with the control-plane Postgres: settings that the installer does not choose.
if [ -n "${PG_SHARED_BUFFERS_MB:-}${PG_MALLOC_KIB:-}" ]; then
  vm "sudo env SHARED_BUFFERS_MB=${PG_SHARED_BUFFERS_MB:-} MALLOC_KIB=${PG_MALLOC_KIB:-} sh -eus" <<'PG'
cluster=$(ls -d /etc/postgresql/*/main)
if [ -n "$SHARED_BUFFERS_MB" ]; then
  # Read after oxarium.conf, which has the installer's value.
  echo "shared_buffers = ${SHARED_BUFFERS_MB}MB" > "$cluster/conf.d/zz-one-server.conf"
  chmod 0644 "$cluster/conf.d/zz-one-server.conf"
fi
if [ -n "$MALLOC_KIB" ]; then
  # Blocks of this size or more are mapped on their own and go back to the kernel as they are
  # freed, and so does what is free at the end of the heap (glibc's own thresholds grow).
  bytes=$((MALLOC_KIB * 1024))
  printf "MALLOC_MMAP_THRESHOLD_ = '%s'\nMALLOC_TRIM_THRESHOLD_ = '%s'\n" "$bytes" "$bytes" >> "$cluster/environment"
fi
systemctl restart "postgresql@$(basename "$(dirname "$cluster")")-main" </dev/null
ask() { runuser -u postgres -- psql -XqAt -c "$1" </dev/null; }
if [ -n "$SHARED_BUFFERS_MB" ]; then [ "$(ask 'SHOW shared_buffers')" = "${SHARED_BUFFERS_MB}MB" ]; fi
if [ -n "$MALLOC_KIB" ]; then
  tr '\0' '\n' < "/proc/$(head -n 1 "$(ask 'SHOW data_directory')/postmaster.pid")/environ" |
    grep -qx "MALLOC_TRIM_THRESHOLD_=$bytes"
fi
PG
  echo "the control-plane Postgres runs with shared_buffers ${PG_SHARED_BUFFERS_MB:-as installed} (MB) and malloc thresholds ${PG_MALLOC_KIB:-as installed} (KiB)"
fi

# The one setting that differs from an install by hand: mail is written to files on the machine
# (MAIL_DIR, the backend's own option for tests) instead of sent, so the sign-in phase can read
# its codes without a mail server. The backend's sandbox lets it write only its runtime
# directory, so the files go there; it makes the directory itself (mode 0700).
vm "sudo sh -c 'grep -q ^MAIL_DIR= /etc/oxarium/backend.env ||
  printf \"MAIL_DIR=%s\nMAIL_FROM=no-reply@%s\n\" \"$MAIL_DIR\" \"$DOMAIN\" >> /etc/oxarium/backend.env' &&
  if [ -n '${STATEMENT_CACHE:-}' ]; then
    sudo sed -i -E '/^DATABASE_URL=/s/\$/\&statement-cache-capacity=${STATEMENT_CACHE:-}/' /etc/oxarium/backend.env &&
      sudo grep -c '^DATABASE_URL=.*[?].*&statement-cache-capacity=' /etc/oxarium/backend.env >/dev/null
  fi &&
  if [ -n '${DB_CONNECTIONS:-}' ]; then
    sudo sed -i -E 's/^DB_MAX_CONNECTIONS=.*/DB_MAX_CONNECTIONS=${DB_CONNECTIONS:-}/' /etc/oxarium/backend.env &&
      sudo grep -cx 'DB_MAX_CONNECTIONS=${DB_CONNECTIONS:-}' /etc/oxarium/backend.env >/dev/null
  fi &&
  sudo systemctl restart oxarium-backend"
for _ in $(seq 1 60); do
  curl -fsS --cacert ca.pem --resolve "console.$DOMAIN:443:127.0.0.1" "https://console.$DOMAIN/healthz" >/dev/null 2>&1 && break
  sleep 2
done
curl -fsS --cacert ca.pem --resolve "console.$DOMAIN:443:127.0.0.1" "https://console.$DOMAIN/healthz" >/dev/null
echo "mail goes to files on the machine"
[ -z "${STATEMENT_CACHE:-}" ] || echo "a control-plane connection keeps $STATEMENT_CACHE prepared statements"
[ -z "${DB_CONNECTIONS:-}" ] || echo "the control plane opens $DB_CONNECTIONS database connections at most"

# When the node agent stops an idle containerd: the installer's choice unless this run asks for
# another number. What counts from here on is what the machine says.
vm 'sudo touch /etc/oxarium-node/config.toml'   # an agent from before the installer wrote it
if [ -n "${CONTAINERD_IDLE_STOP:-}" ]; then
  vm "sudo sed -i '/^containerd_idle_stop_seconds/d' /etc/oxarium-node/config.toml &&
    echo 'containerd_idle_stop_seconds = $CONTAINERD_IDLE_STOP' | sudo tee -a /etc/oxarium-node/config.toml >/dev/null &&
    sudo systemctl restart oxarium-node"
fi
vm "sed -n 's/^containerd_idle_stop_seconds *= *\([0-9]*\)\$/\1/p' /etc/oxarium-node/config.toml" > idle-stop.txt
[ -s idle-stop.txt ] || echo 0 > idle-stop.txt
echo "containerd stops after $(cat idle-stop.txt) s idle (0 = never)"
