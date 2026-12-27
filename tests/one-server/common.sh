# shellcheck shell=bash
# What the installing scripts share (gate.sh, real.sh); sourced, from the work directory.
#
#   . "$repo/tests/one-server/common.sh"
#   new_password        admin-password: the admin's password, only on the runner and in the machine
#   serve_release REPO  the release of dist/ served as GitHub serves one; sets version, site, url
#   published VERSION   that release on GitHub instead; sets the same (url empty)
#   trust_releases DIR  the machine trusts the release server that serve_release in DIR started, and keeps
#                       install.sh and the admin's password as serve_release does (a second machine)
#   mail_to_files       the control plane writes mail to files on the machine instead of sending it
#   private_net         the machine gets a provider's private network where the platform's would be
#   left                what of Oxarium is on the machine, one line each (nothing after a refused install)
#   server_log FILE     what Oxarium's services wrote, for whoever reads a red run; `check.py secrets FILE …`
#                       looks through it before it goes into an artifact
#
# env: DOMAIN, MAIL_DIR (mail_to_files); SSH_PORT (2222; 2223 for the second machine of vm.sh); CONSOLE, the
#      console's host: a name (console.$DOMAIN unless set) or the machine's address

CONSOLE=${CONSOLE:-console.$DOMAIN}
at_address() { [[ "$CONSOLE" =~ ^[0-9.]+$ ]]; }
ssh_port=${SSH_PORT:-2222}
ssh_opts=(-i key -p "$ssh_port" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }

new_password() {
  (umask 077 && head -c 24 /dev/urandom | base64 | tr -d '/+=' > admin-password)
}

# The release is served as GitHub serves one (release_server.py), over HTTPS with a certificate of a
# throwaway CA that the machine trusts as it trusts GitHub's. The machine installs exactly as a user
# does: curl | sh, the release downloaded by install.sh itself. Other versions may be added to
# releases/ afterwards (gate.sh's refused ones). The admin's password goes to /root/one-server, and
# install.sh too, for the uninstall at the end, as a user would keep it.
serve_release() { # repo
  local package
  package=$(cd dist && ls oxarium-*-linux-amd64.tar.gz)
  version=${package#oxarium-}
  version=${version%-linux-amd64.tar.gz}
  mkdir -p "releases/$version"
  cp "dist/$package" dist/install.sh dist/SHA256SUMS "releases/$version/"
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 -subj /CN=one-server-releases \
    -keyout releases-ca.key -out releases-ca.pem 2>/dev/null
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj /CN=10.0.2.2 \
    -keyout releases.key -out releases.csr 2>/dev/null
  openssl x509 -req -in releases.csr -CA releases-ca.pem -CAkey releases-ca.key -CAcreateserial -days 1 \
    -extfile <(printf 'subjectAltName=IP:10.0.2.2\nextendedKeyUsage=serverAuth\n') -out releases.pem 2>/dev/null
  python3 -I -B "$1/tests/one-server/release_server.py" releases "$version" releases.pem releases.key 4443 \
    > release-server.log 2>&1 &
  trust_releases .
}


trust_releases() { # dir of serve_release
  site=https://10.0.2.2:4443   # as https://github.com/oxarium/oxarium
  url=$site/releases
  scp -q -i key -P "$ssh_port" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
    "$1/releases-ca.pem" admin-password debian@127.0.0.1:/tmp/
  vm "sudo install -m 0644 /tmp/releases-ca.pem /usr/local/share/ca-certificates/one-server-releases.crt &&
      sudo update-ca-certificates >/dev/null && sudo install -d -m 0700 /root/one-server &&
      sudo install -m 0600 /tmp/admin-password /root/one-server/admin-password && rm -f /tmp/admin-password /tmp/releases-ca.pem"
  for _ in $(seq 1 20); do vm "curl -fsSL -o /dev/null $url/latest" && break; sleep 1; done
  vm "curl -fsSL -o /tmp/install.sh $site/releases/latest/download/install.sh &&
      sudo install -m 0755 /tmp/install.sh /root/one-server/install.sh && rm -f /tmp/install.sh"
}

# A published release: install.sh, the archive and the images come from GitHub, as for everybody.
published() { # version
  version=$1 site=https://github.com/oxarium/oxarium url=""
  scp -q -i key -P "$ssh_port" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
    admin-password debian@127.0.0.1:/tmp/
  vm "sudo install -d -m 0700 /root/one-server && sudo install -m 0600 /tmp/admin-password /root/one-server/admin-password &&
      rm -f /tmp/admin-password && curl -fsSL -o /tmp/install.sh $site/releases/download/v$version/install.sh &&
      sudo install -m 0755 /tmp/install.sh /root/one-server/install.sh && rm -f /tmp/install.sh"
}

# The one setting that differs from an install by hand: mail is written to files on the machine
# (MAIL_DIR, the backend's own option for tests) instead of sent, so the sign-in phase can read its
# codes without a mail server. The backend's sandbox lets it write only its runtime directory, so the
# files go there; it makes the directory itself (mode 0700). Takes effect with the backend's next start.
mail_to_files() {
  vm "sudo sh -c 'grep -q ^MAIL_DIR= /etc/oxarium/backend.env ||
    printf \"MAIL_DIR=%s\nMAIL_FROM=no-reply@%s\n\" \"$MAIL_DIR\" \"$DOMAIN\" >> /etc/oxarium/backend.env'"
}

# This server is 10.90.0.9 there and another machine 10.90.0.1 (a network namespace), the address that
# the platform's own network takes first. The network comes back with every start of the machine.
private_net() {
  vm 'sudo sh -s' <<'NET'
set -e
cat > /root/one-server/private-net.sh <<'SH'
#!/bin/sh
set -e
ip netns add neighbour
ip link add priv0 type veth peer name eth0 netns neighbour
ip addr add 10.90.0.9/16 dev priv0
ip link set priv0 up
ip -n neighbour addr add 10.90.0.1/16 dev eth0
ip -n neighbour link set eth0 up
SH
chmod 0755 /root/one-server/private-net.sh
cat > /etc/systemd/system/one-server-private-net.service <<'UNIT'
[Unit]
Description=The provider's private network of this test
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/root/one-server/private-net.sh
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --quiet --now one-server-private-net.service
sleep 1
ping -c 1 -W 5 10.90.0.1 >/dev/null && echo "a private network 10.90.0.0/16, its other machine answers"
NET
}

# Nothing of Oxarium on the machine: no unit, no user, no directory. Each line printed is one thing.
left() {
  vm 'sudo sh -s' <<'LEFT'
systemctl list-unit-files --no-legend "oxarium*" | sed "s/^/unit: /"
getent passwd oxarium oxarium-registry oxarium-storage oxarium-garage oxarium-analytics | sed "s/^/user: /"
for d in /opt/oxarium /etc/oxarium /etc/oxarium-node /var/lib/oxarium /var/lib/oxarium-node /usr/local/sbin/oxarium-install \
  /var/tmp/oxarium-install.* /run/oxarium-setup.* /run/oxarium-install.* /tmp/oxarium-setup.*; do
  # The lock that lets one installer work at a time is an empty file, and gone with the machine's next start.
  [ ! -e "$d" ] || { [ "$d" = /run/oxarium-install.lock ] && [ ! -s "$d" ]; } || echo "path: $d"
done
true
LEFT
}

server_log() { # file
  ssh "${ssh_opts[@]}" -o ConnectTimeout=10 debian@127.0.0.1 'sudo sh -s' > "$1" 2>&1 <<'LOG' || true
# Each start on its own: behind a journal that a cut-off machine left damaged, one question for all stops there.
now=$(tr -d - < /proc/sys/kernel/random/boot_id)
for boot in $(journalctl --no-pager --list-boots | awk -v now="$now" '$2 ~ /^[0-9a-f]+$/ && $2 != now { print $2 }') "$now"; do
  echo "==> start $boot"
  journalctl --no-pager -o short-iso-precise -b "$boot" -u 'oxarium-*' -u 'postgresql@*' -u containerd
done
for f in /var/log/oxarium-node/*.log; do
  [ ! -f "$f" ] || { echo "==> $f"; tail -n 5000 "$f"; }
done
LOG
}
