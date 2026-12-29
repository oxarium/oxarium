#!/usr/bin/env bash
# The install as a person does it on a fresh server, instead of gate.sh and the memory phases (input
# `real`): Let's Encrypt through Pebble on the runner, a firewall on, apt busy, a locale that does not exist,
# and the answers typed into install.sh's questions through a terminal.
#
#   tests/one-server/real.sh WORKDIR REPO_ROOT
#   env: DOMAIN, CONSOLE (its host: console.DOMAIN, or the machine's address), PUBLIC_ADDRESS and NAT (as
#        for vm.sh), ADMIN_EMAIL, MAIL_DIR, NET_MTU (the machine's packet size, empty = 1500),
#        TROUBLE (words. dns-late: the names lead nowhere until the install is over; private-net: the
#        provider's private network is where the platform's own networks would be; iptables or
#        nftables: the server's firewall is that instead of ufw; sandboxes: ports of sandboxes get their
#        names; move: at the end the installed server gets a domain, and goes back to its names),
#        PUBLISHED (a version: that release from GitHub, by the line of its page, its images from GHCR
#        without a login; empty: the parts of dry runs, served by the runner)
#
# - How people reach the server is DOMAIN, CONSOLE and NAT together: a domain of one's own, a nip.io name
#   made of its address, or the address itself; the last as somebody does it who types an e-mail address
#   and a password and presses Enter for the rest (real.py).
# - The CA: Pebble and pebble-challtestsrv on the runner (host network). challtestsrv answers DNS on
#   127.0.0.1:8053 with 127.0.0.1 for every name, which is where the machine's port 80 is forwarded, so
#   Pebble's HTTP-01 reaches the machine's edge. With dns-late it first says 127.0.0.2, where nobody
#   listens, as a DNS record that is not right yet: the installer has to say that there is no
#   certificate and why, and `oxarium-install certificates --retry` has to bring it once the name is right. Pebble's own HTTPS has a certificate of a throwaway CA
#   of this run, which the installer gets with --acme-ca-file; the machine reaches Pebble as 10.0.2.2.
# - The machine before the install: LANG=de_DE.UTF-8 in /etc/default/locale (not generated), the
#   installer started with LC_CTYPE=UTF-8; a firewall that lets SSH in and refuses the rest: ufw, or
#   iptables with the rules of Oracle Cloud's Ubuntu images, or Debian's nftables.conf with "drop".
# - First try: refused because of the firewall before any question, nothing left behind; then the
#   commands it printed, as printed.
# - The install, typed (real.py), while a process holds apt's and dpkg's locks for 45 s from its start.
# - With only Enter the server keeps the backups and the logs itself: both databases have a first backup
#   without being asked, one comes back as it was at a moment, the app's lines are in the logs (later.py).
#   Then a bucket is set with `oxa settings storage`, and all of that follows it.
# - Then: the certificates of the console, an app (site.sh) and the workspace's sign-in host verify
#   against Pebble's root and name exactly their host; the app reaches the internet and its database with
#   the firewall on; a line that the app prints is found in the console's logs (check.py); the platform's
#   database is UTF8 with C.UTF-8; all of it again after a restart of the machine. With nftables also after
#   a reload of its rules, which deletes everybody's first.
# - What the disk holds, in MiB, before the install, after it, and with the site and its backups (real/disk.txt).
# - With `sandboxes`: names for ports of sandboxes, fifty in one certificate (sandbox_names.py). The CA asks for all of
#   them at once, three times each. QEMU's own network lets one connection wait and drops the others, which come again
#   after 1, 3, 7 and 15 s, and that is the end of the CA's patience: so for that it takes the second network card.
# - With `move`: `oxarium-install domain` as somebody uses it who installed without a domain and has one now
#   (move.py): refused while the names do not lead here, and with people at the old names meanwhile.
# - At the end, also of a red run: what the services wrote (real/server.log), without a password, key or token, and the
#   last of what the CA wrote (real/ca.log).
# Results in real/ (real.json, summary.md, the installer's output; no secrets).
set -euo pipefail
work=${1:?usage: real.sh WORKDIR REPO_ROOT}
repo=${2:?usage: real.sh WORKDIR REPO_ROOT}
here="$repo/tests/one-server"
cd "$work"
# shellcheck source=common.sh
. "$here/common.sh"
umask 077
mkdir -p real
results=real/results.jsonl
: > "$results"
note() { jq -cn "$@" >> "$results"; }   # one result per line, for real.json
only_enter() { at_address && [ -z "${NAT:-}" ]; }   # as short as it gets (real.py)
kept=false
keep_log() { # once: what the services wrote goes into the artifact, without a secret in it
  if $kept; then return 0; fi
  kept=true
  server_log real/server.log
  docker logs --tail 3000 one-server-pebble > real/ca.log 2>&1 || true
  python3 -I -B "$here/check.py" secrets real/server.log "$results" || true
}
own_resolver() { # with `move`: the runner asks its own DNS again. names.py ends with the job, and GitHub never hears how a job
  # ended whose runner finds no names any more.
  if [ -L /etc/resolv.conf.own ] || [ -e /etc/resolv.conf.own ]; then sudo mv -f /etc/resolv.conf.own /etc/resolv.conf; fi
}
trap 'own_resolver || true; keep_log' EXIT
new_password
version="" site="" url=""   # set by serve_release or published
if [ -n "${PUBLISHED:-}" ]; then published "$PUBLISHED"; else serve_release "$repo"; fi
export EDGE=${PUBLIC_ADDRESS:-127.0.0.1}   # the one address at which the runner reaches the machine's names (site.sh)
export ADMIN_PASSWORD_FILE="$work/admin-password" SSH_KEY="$work/key"

echo "== the CA on the runner (Pebble)"
PEBBLE=ghcr.io/letsencrypt/pebble@sha256:0c81f05db371f436c97fb894bd6d2ab8fc9c8e2ce40f8bef8a8e15941bcd75ef
CHALLTESTSRV=ghcr.io/letsencrypt/pebble-challtestsrv@sha256:df85447c39114cd2b3da971e751682ad2db19a996034b47d5392cd4a0f43406a
mkdir -p pebble && chmod 0755 pebble
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 -subj /CN=one-server-acme-https \
  -keyout pebble/ca.key -out pebble/ca.pem 2>/dev/null
openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj /CN=pebble -keyout pebble/key.pem -out pebble/csr 2>/dev/null
openssl x509 -req -in pebble/csr -CA pebble/ca.pem -CAkey pebble/ca.key -CAcreateserial -days 1 \
  -extfile <(printf 'subjectAltName=IP:10.0.2.2,IP:127.0.0.1,DNS:localhost\nextendedKeyUsage=serverAuth\n') \
  -out pebble/cert.pem 2>/dev/null
cat > pebble/config.json <<'JSON'
{"pebble": {"listenAddress": "0.0.0.0:14000", "managementListenAddress": "127.0.0.1:15000",
  "certificate": "/pebble/cert.pem", "privateKey": "/pebble/key.pem", "httpPort": 80, "tlsPort": 443,
  "ocspResponderURL": "", "externalAccountBindingRequired": false,
  "profiles": {"default": {"description": "as the CA's own", "validityPeriod": 7776000},
    "shortlived": {"description": "six days, the only one for an address", "validityPeriod": 518400}}}}
JSON
chmod 0644 pebble/cert.pem pebble/key.pem pebble/config.json   # read by the container's user; a throwaway key
leads_to=127.0.0.1
has() { [[ " ${TROUBLE:-} " == *" $1 "* ]]; }
if has dns-late; then leads_to=127.0.0.2; fi
wall=ufw
for w in iptables nftables; do if has "$w"; then wall=$w; fi; done
docker run -d --name one-server-challtestsrv --network host "$CHALLTESTSRV" \
  -dnsserver 127.0.0.1:8053 -defaultIPv4 "$leads_to" -defaultIPv6 "" -management 127.0.0.1:8055 \
  -http01 "" -https01 "" -tlsalpn01 "" -doh "" >/dev/null
# Pebble's nonce rejections stay on: a client has to retry them.
docker run -d --name one-server-pebble --network host -e PEBBLE_VA_NOSLEEP=1 -v "$work/pebble:/pebble:ro" \
  "$PEBBLE" -config /pebble/config.json -dnsserver 127.0.0.1:8053 >/dev/null
for _ in $(seq 1 30); do curl -fsS -o /dev/null --cacert pebble/ca.pem https://127.0.0.1:14000/dir 2>/dev/null && break; sleep 1; done
if ! curl -fsS -o /dev/null --cacert pebble/ca.pem https://127.0.0.1:14000/dir; then
  docker logs one-server-challtestsrv 2>&1 | tail -n 20
  docker logs one-server-pebble 2>&1 | tail -n 20
  echo "::error::Pebble does not answer"
  exit 1
fi
echo "Pebble answers at https://10.0.2.2:14000/dir for the machine"
says=""
for _ in $(seq 1 15); do says=$(python3 -I -B "$here/real.py" dns "console.$DOMAIN" 2>/dev/null) && break; sleep 1; done
if [ "$says" != "$leads_to" ]; then
  docker logs one-server-challtestsrv 2>&1 | tail -n 20
  echo "::error::the run's DNS server says '$says' for console.$DOMAIN, not $leads_to"
  exit 1
fi
echo "console.$DOMAIN leads to $says"

echo "== the machine before the install"
scp -q -i key -P 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
  pebble/ca.pem debian@127.0.0.1:/tmp/acme-ca.pem
vm 'sudo sh -s' <<'PREP'
set -e
install -m 0644 /tmp/acme-ca.pem /root/one-server/acme-ca.pem && rm -f /tmp/acme-ca.pem
echo 'LANG=de_DE.UTF-8' > /etc/default/locale
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq --no-install-recommends iputils-ping >/dev/null
locale -a 2>/dev/null | grep -qi '^de_DE' && echo "de_DE is generated (it should not be)" || echo "LANG=de_DE.UTF-8, not generated"
# Like apt: fcntl locks on dpkg's frontend lock and apt's lists lock, for 45 s.
cat > /root/one-server/apt-lock.py <<'PY'
import fcntl
import time

held = [open(p, "a") for p in ("/var/lib/dpkg/lock-frontend", "/var/lib/apt/lists/lock")]
for f in held:
    fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
time.sleep(45)
PY
PREP
case "$wall" in
  ufw)
    vm 'sudo sh -s' <<'WALL'
set -e
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends ufw >/dev/null
ufw allow 22/tcp >/dev/null
ufw --force enable >/dev/null
ufw status | head -n 1
WALL
    ;;
  iptables)
    vm 'sudo sh -s' <<'WALL'
set -e
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends iptables iptables-persistent netfilter-persistent >/dev/null
cat > /etc/iptables/rules.v4 <<'RULES'
*filter
:INPUT ACCEPT [0:0]
:FORWARD ACCEPT [0:0]
:OUTPUT ACCEPT [0:0]
-A INPUT -m state --state RELATED,ESTABLISHED -j ACCEPT
-A INPUT -p icmp -j ACCEPT
-A INPUT -i lo -j ACCEPT
-A INPUT -p tcp -m state --state NEW -m tcp --dport 22 -j ACCEPT
-A INPUT -j REJECT --reject-with icmp-host-prohibited
-A FORWARD -j REJECT --reject-with icmp-host-prohibited
COMMIT
RULES
systemctl enable --quiet netfilter-persistent
systemctl restart netfilter-persistent
iptables -S INPUT | tail -n 1
WALL
    ;;
  nftables)
    vm 'sudo sh -s' <<'WALL'
set -e
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends nftables >/dev/null
cat > /etc/nftables.conf <<'RULES'
#!/usr/sbin/nft -f
flush ruleset
table inet filter {
  chain input {
    type filter hook input priority filter; policy drop;
    ct state established,related accept
    iifname "lo" accept
    meta l4proto { icmp, ipv6-icmp } accept
    tcp dport 22 accept
  }
  chain forward {
    type filter hook forward priority filter; policy drop;
  }
}
RULES
systemctl enable --quiet nftables
systemctl restart nftables
nft list chain inet filter input | grep policy
WALL
    ;;
esac
wall_stands() { # the owner's firewall is on and still refuses what it does not name
  case "$wall" in
    ufw) vm 'sudo ufw status' | grep -x 'Status: active' ;;
    iptables) vm 'sudo iptables -S' | grep -x -- '-A INPUT -j REJECT --reject-with icmp-host-prohibited' ;;
    nftables) vm 'sudo nft list chain inet filter input' | grep -o 'policy drop' ;;
  esac
}
if has private-net; then private_net; fi
on_disk() { # when: how much of the disk is used and free, and in which folders, in MiB
  {
    echo "== $1"
    vm 'df -BM --output=used,avail / | tail -n 1
      sudo du -xm --max-depth=1 /usr /opt/oxarium /var/lib/containerd /var/lib/oxarium /var/lib/oxarium-node /var/lib/postgresql 2>/dev/null |
        awk "\$1 >= 5"' || true
  } | tee -a real/disk.txt
}
on_disk "before the install"

# What a person runs, over ssh with a terminal. OXARIUM_RELEASES_URL points install.sh at this run's
# release; a published one is installed by the line of its page. The options after the second `--` go
# to oxarium-install: this run's CA, and the registry of the test's own app.
if [ -n "${PUBLISHED:-}" ]; then
  remote="curl -fsSL $site/releases/download/v$version/install.sh | sudo env LC_CTYPE=UTF-8 sh -s -- --version $version --"
else
  remote="curl -fsSL '$site/releases/latest/download/install.sh' | sudo env LC_CTYPE=UTF-8 OXARIUM_RELEASES_URL=$url sh -s -- --"
fi
remote+=" --acme-directory https://10.0.2.2:14000/dir --acme-ca-file /root/one-server/acme-ca.pem --insecure-registry 10.0.2.2:5000"
typed() { # name: the typed install; its output in real/NAME.txt
  # shellcheck disable=SC2154 # ssh_opts: common.sh
  python3 -I -B "$here/real.py" install "real/$1.txt" -- \
    ssh -tt "${ssh_opts[@]}" debian@127.0.0.1 "export LC_CTYPE=UTF-8; $remote"
}

echo "== first try: $wall is on"
ok=false
if typed first-try; then
  echo "::error::installed with $wall refusing the rest"
elif ! grep -q "^oxarium-install: $wall .* Let Oxarium through" real/first-try.txt; then
  echo "::error::refused, but not because of $wall:"
  tail -n 20 real/first-try.txt
elif grep -q -- '^-- Address --' real/first-try.txt; then
  echo "::error::refused, but only after the questions"
elif [ -n "$(left)" ]; then
  echo "::error::refused, but something was left:"
  left
else
  ok=true
fi
# The commands it printed: the indented lines after the one that says so, up to an empty line. A terminal ends its
# lines with a carriage return.
mapfile -t commands < <(tr -d '\r' < real/first-try.txt | awk '/Let Oxarium through/ {on = 1; next} on && /^[[:space:]]*$/ {if (n) exit; next}
  on && /^[[:space:]]+/ {sub(/^[[:space:]]+(\$ )?(sudo )?/, ""); print; n++; next} on && n {exit}')
[ "${#commands[@]}" -gt 0 ] || { echo "::error::the refusal printed no commands"; ok=false; }
note --arg w "$wall" --argjson ok "$ok" --argjson n "${#commands[@]}" \
  '{test: ("refused while " + $w + " is on, before any question, nothing left, with the commands to run"), ok: $ok, commands: $n}'
$ok || { tail -n 30 real/first-try.txt; exit 1; }
for c in "${commands[@]}"; do
  echo "\$ sudo $c"
  vm "sudo sh -c $(printf '%q' "$c")"
done
if [ "$wall" = nftables ]; then   # as it says: the rules have to be there after a restart too
  vm 'sudo sh -c "{ echo \"#!/usr/sbin/nft -f\"; echo flush ruleset; nft list ruleset; } > /etc/nftables.new && mv /etc/nftables.new /etc/nftables.conf"'
fi

echo "== the install, typed, while apt is busy"
vm 'sudo systemd-run --quiet --unit one-server-apt-lock python3 /root/one-server/apt-lock.py'
start=$(date +%s)
set +e
typed install
status=$?
set -e
seconds=$(( $(date +%s) - start ))
if [ "$status" -ne 0 ]; then
  echo "::error::the typed install failed after $seconds s (exit $status)"
  tail -n 60 real/install.txt
  vm 'sudo journalctl --no-pager -n 150 -u "oxarium-*" -u "postgresql@*"' || true
  exit 1
fi
on_disk "after the install"
echo "installed in $seconds s; its last lines:"
grep -v '^[[:space:]]*$' real/install.txt | tail -n 12
grep -q "waiting for another apt to finish" real/install.txt && waited=true || waited=false
note --argjson ok "$waited" '{test: "it waits for another apt and says so", ok: $ok}'
if [ "$leads_to" = 127.0.0.1 ]; then
  grep -qF "$CONSOLE has its certificate" real/install.txt && named=true || named=false
  note --argjson ok "$named" --argjson s "$seconds" '{test: "the installer says the console has its certificate", ok: $ok, install_seconds: $s}'
else
  grep -q "no certificate yet for $CONSOLE: .*connection refused" real/install.txt && named=true || named=false
  note --argjson ok "$named" --argjson s "$seconds" \
    '{test: "the names lead nowhere: installed all the same, the installer says that there is no certificate yet and why", ok: $ok, install_seconds: $s}'
fi

# The certificates are checked against Pebble's root, the edge's other names against the installer's CA.
curl -fsS --cacert pebble/ca.pem https://127.0.0.1:15000/roots/0 > pebble-root.pem
vm 'sudo cat /etc/oxarium/tls/ca.pem' > installer-ca.pem
cat installer-ca.pem pebble-root.pem > ca.pem
export CA="$work/ca.pem"
asked() { # host, openssl's options: what the edge shows for it; nobody names an address in a handshake
  local host=$1 ask=(-servername "$1" -verify_hostname "$1")
  shift
  if [[ "$host" =~ ^[0-9.]+$ ]]; then ask=(-noservername -verify_ip "$host"); fi
  openssl s_client -connect "$EDGE:443" "${ask[@]}" "$@" </dev/null 2>/dev/null
}
certified() { # host: its certificate, with the intermediate that the edge sends, verifies against Pebble's root and names exactly it
  local shown san
  shown=$(asked "$1" -verify_return_error -CAfile pebble-root.pem) || return 1
  san=$(openssl x509 -noout -ext subjectAltName <<<"$shown" 2>/dev/null | tail -n +2 | tr -d ' ')
  [ "$san" = "DNS:$1" ] || [ "$san" = "IPAddress:$1" ]
}
until_certified() { # name seconds since: prints the seconds since `since` when certified, or fails
  local end=$((SECONDS + $2))
  while [ $SECONDS -lt $end ]; do
    certified "$1" && { echo $(( $(date +%s) - $3 )); return 0; }
    sleep 3
  done
  return 1
}
check_cert() { # what name seconds since
  local took ok=true
  took=$(until_certified "$2" "$3" "$4") || { ok=false; took=null; }
  echo "$1 ($2): $([ "$ok" = true ] && echo "certified, $took s" || echo "no certificate from Pebble within $3 s")"
  note --arg what "$1" --arg name "$2" --argjson ok "$ok" --argjson s "$took" \
    '{test: ("the certificate of " + $what + " verifies against Pebble'"'"'s root and names exactly it"), ok: $ok, name: $name, seconds: $s}'
}
if [ "$leads_to" = 127.0.0.1 ]; then
  check_cert "the console" "$CONSOLE" 30 "$start"
else
  echo "== the DNS record is right now"
  curl -fsS -d '{"ip":"127.0.0.1"}' http://127.0.0.1:8055/set-default-ipv4
  start=$(date +%s)
  vm 'sudo oxarium-install certificates --retry' 2>&1 | tee real/retry.txt
  check_cert "the console after certificates --retry" "$CONSOLE" 90 "$start"
fi

# The site (site.sh), with mail to files as in the gate.
mail_to_files
vm 'sudo systemctl restart oxarium-backend'
for _ in $(seq 1 60); do
  curl -fsS --cacert ca.pem --resolve "$CONSOLE:443:$EDGE" "https://$CONSOLE/healthz" >/dev/null 2>&1 && break
  sleep 2
done
vm "sed -n 's/^containerd_idle_stop_seconds *= *\([0-9]*\)\$/\1/p' /etc/oxarium-node/config.toml" > idle-stop.txt
[ -s idle-stop.txt ] || echo 0 > idle-stop.txt

browser() { # part, test: the console in Chrome (console.sh); the run goes on when something is wrong
  local ok=true said
  "$here/console.sh" "$work" "$repo" "$1" 2>&1 | tee "real/console-$1.txt" || ok=false
  said=$(grep -A 3 '^FAIL' "real/console-$1.txt" | head -n 12 | tr '\n' ' ' || true)
  note --arg t "$2" --argjson ok "$ok" --arg said "$said" '{test: $t, ok: $ok, said: $said}'
}
echo "== the first hour, in a browser and on a laptop's shell (first-hour.mjs)"
# The laptop finds the console by DNS. A domain made up for the test is in none.
at_address || echo "$EDGE $CONSOLE" | sudo tee -a /etc/hosts >/dev/null
# The laptop trusts the run's CA as it would Let's Encrypt; Docker too, for the registry at the console.
sudo install -d "/etc/docker/certs.d/$CONSOLE"
sudo install -m 0644 ca.pem "/etc/docker/certs.d/$CONSOLE/ca.crt"
browser first-hour "the first hour with what the console shows: second factor, a project, the app deployed and approved, its database, sign-in, a domain, where the backups are"
cp console/first-hour/steps.md real/first-hour.md 2>/dev/null || true

"$here/site.sh" "$work" "$repo"
site_ready=$(date +%s)
app="web-$(jq -r .ref state.json).apps.$DOMAIN"
api="$(jq -r .ref state.json).apps.$DOMAIN"
edge=$(vm 'ip -4 route get 10.0.2.2' | sed -n 's/.* src \([0-9.]*\).*/\1/p')
signin=$(python3 -I -B "$here/real.py" signin-host state.json)
check_cert "an app" "$app" 300 "$site_ready"
check_cert "the workspace's sign-in host" "$signin" 300 "$site_ready"
if has sandboxes; then
  echo "== ports of sandboxes, whose names have to stand in a certificate"
  way=$("$here/card.sh" "$work")
  curl -fsS -d "{\"ip\":\"$way\"}" http://127.0.0.1:8055/set-default-ipv4
  python3 -I -B "$here/sandbox_names.py" state.json "$results" pebble-root.pem 2>&1 | tee real/sandbox-names.txt
  curl -fsS -d '{"ip":"127.0.0.1"}' http://127.0.0.1:8055/set-default-ipv4
fi

checks() { # when: the app (internet, database, its own project's API), the platform's database, the firewall
  local said encoding stands
  said=$(curl -sS --max-time 60 --cacert ca.pem "https://$app/internet" 2>&1 || true)
  note --arg w "$1" --arg f "$wall" --arg said "$said" '{test: ("the app reaches the internet with " + $f + " on, " + $w), ok: ($said == "internet 200"), said: $said}'
  said=$(curl -sS --max-time 60 -o /dev/null -w '%{http_code}' --cacert ca.pem "https://$app/new" 2>&1 || true)
  note --arg w "$1" --arg f "$wall" --arg said "$said" '{test: ("the app reaches its database with " + $f + " on, " + $w), ok: ($said == "200"), said: $said}'
  # As the server side of an app calls it: by the public name, which leads back to this server.
  said=$(curl -sS --max-time 60 --cacert ca.pem "https://$app/own-api?host=$api&address=$edge" 2>&1 || true)
  note --arg w "$1" --arg f "$wall" --arg said "$said" '{test: ("the app reaches its own project'"'"'s API with " + $f + " on, " + $w), ok: ($said | startswith("own api 200 ")), said: $said}'
  # By the name alone. On a server behind address translation the name's address is not the server's own,
  # so the app's hosts file has it (here the test's names are in no DNS that the app could ask).
  said=$(curl -sS --max-time 60 --cacert ca.pem "https://$app/own-api?host=$api" 2>&1 || true)
  note --arg w "$1" --arg said "$said" '{test: ("the app reaches its own project'"'"'s API by its name alone, " + $w), ok: ($said | startswith("own api 200 ")), said: $said}'
  if has private-net; then
    said=$(vm "sudo sed -n 's/^FLEET_[A-Z]*_CIDR=//p' /etc/oxarium/backend.env | tr '\n' ' '" || true)
    vm 'ping -c 1 -W 5 10.90.0.1 >/dev/null' || said+="10.90.0.1 does not answer"
    note --arg w "$1" --arg said "$said" '{test: ("the platform keeps clear of the provider'"'"'s private network, whose other machine still answers, " + $w), ok: ($said == "10.190.0.0/16 10.208.0.0/12 "), said: $said}'
    echo "$1: the platform's ranges beside a private 10.90.0.0/16: $said"
  fi
  encoding=$(vm 'cd / && sudo -u postgres psql -XAt -F " " -d postgres' 2>/dev/null <<'SQL' || true
SELECT pg_encoding_to_char(encoding), datcollate, datctype FROM pg_database WHERE datname = 'oxarium'
SQL
)
  note --arg w "$1" --arg e "$encoding" '{test: ("the platform'"'"'s database is UTF8 with C.UTF-8, " + $w), ok: ($e == "UTF8 C.UTF-8 C.UTF-8"), said: $e}'
  # The apps' network takes the packet size of the server's way out (veths on the instances' bridge).
  mtus=$(vm "ip -o link show type veth master oxarium-br0 | sed -n 's/.* mtu \([0-9]*\) .*/\1/p' | sort -u | tr '\n' ' '" || true)
  note --arg w "$1" --arg m "${mtus% }" --arg want "${NET_MTU:-1500}" \
    '{test: ("the apps'"'"' network has the packet size of the server'"'"'s (" + $want + "), " + $w), ok: ($m == $want), said: $m}'
  stands=$(wall_stands || true)
  note --arg w "$1" --arg f "$wall" --arg said "$stands" '{test: ($f + " still refuses the rest, " + $w), ok: ($said != ""), said: $said}'
  echo "$1: internet, database, encoding ($encoding), packet size of the apps' network ${mtus% }, $wall: $stands"
}
app_logs() { # when: what the app prints is in the console's logs, wherever the storage is
  python3 -I -B "$here/check.py" logs state.json "$results" "$1" || true
}
checks "after the install"
# Meanwhile the site's Logs page in a browser, as somebody waits for the first line.
browser first-line "the Logs page of a server that was just installed: what it says until the first line" &
watching=$!
app_logs "after the install"
wait "$watching" || true
echo "== supabase-js in a page of the app"
browser supabase "supabase-js in a page of the app: sign up, sign in, change the user, sign out; the Data API switched on, read and written, asleep, switched off"
echo "== the workspace's own sign-in pages"
browser hosted "the hosted pages in a browser: signed in with a mailed code, the account, a password, an authenticator app, out, and in again with both; a passkey added, used and removed; and what the button in the mail about a change does"
if [ "$wall" = nftables ]; then
  # A reload begins with `flush ruleset`, which deletes the platform's rules too: they have to be back.
  vm 'sudo systemctl reload nftables'
  back=false
  for _ in $(seq 1 20); do
    vm 'sudo nft list table inet oxarium_node >/dev/null && sudo nft list table bridge oxarium_node >/dev/null' 2>/dev/null && { back=true; break; }
    sleep 0.5
  done
  note --argjson ok "$back" '{test: "a reload of nftables deletes everybody'"'"'s rules: the platform'"'"'s are back within 10 s", ok: $ok}'
  checks "after a reload of nftables"
fi
if at_address; then
  echo "== the address's certificate lives for six days: the next one"
  platform() { vm "cd / && sudo -u postgres psql -XAt -d oxarium" <<<"$1"; }
  until_end() { platform "SELECT round(extract(epoch FROM not_after - now()) / 3600) || ' ' || round(extract(epoch FROM next_check_at - now()) / 3600) FROM platform_hosts WHERE hostname = '$CONSOLE'"; }
  serial() { asked "$CONSOLE" | openssl x509 -noout -serial 2>/dev/null || true; }
  hours=$(until_end)   # and until the next one is asked for
  before=$(serial)
  platform "UPDATE platform_hosts SET next_check_at = now() WHERE hostname = '$CONSOLE'" >/dev/null
  failed=0 visits=0 renewed=false start=$(date +%s)
  while [ $(( $(date +%s) - start )) -lt 150 ]; do
    visits=$((visits + 1))
    curl -fsS -o /dev/null --max-time 10 --cacert ca.pem "https://$CONSOLE/healthz" || failed=$((failed + 1))
    if [ "$(serial)" != "$before" ] && certified "$CONSOLE"; then renewed=true; break; fi
    sleep 0.5
  done
  note --arg h "$hours" '($h | split(" ") | map(tonumber? // 0)) as [$ends, $next] |
    {test: "the address'"'"'s certificate ends within a week and the next is asked for at half of that",
     ok: ($ends > 24 and $ends <= 168 and $next > $ends * 0.4 and $next < $ends * 0.6), said: $h}'
  note --argjson ok "$renewed" --argjson s "$(( $(date +%s) - start ))" --argjson f "$failed" --argjson v "$visits" \
    '{test: "a new certificate for the address, taken by the edge without a refused visit", ok: ($ok and $f == 0), seconds: $s, visits: $v, failed: $f}'
  echo "hours until its end and until the next one is asked for: $hours; the next one: $renewed, $failed of $visits visits failed"
fi
echo "== every page of the console, in a browser"
browser pages "the console in a browser: every page it links to"
echo "the installer's list of certificates:"
vm 'sudo oxarium-install certificates' 2>&1 | tee real/certificates-before-restart.txt || true

oxa=""
laptop_oxa() { # `oxa` as on the operator's computer
  [ -z "$oxa" ] || return 0
  # Of a published release `parts.sh` put it there with the install line of its page.
  oxa=$work/$(find parts/cli -type f -name 'oxa-*-x86_64-unknown-linux-musl' | head -n 1)
  chmod +x "$oxa"
}
if only_enter; then
  echo "== what the server keeps by itself; then the bucket that comes later: from the runner, with oxa"
  laptop_oxa
  vm 'sudo cat /usr/local/sbin/oxarium-install' > installer.sh
  "$repo/tests/recover/bucket.sh" "$work" "$work/installer.sh"
  later=true
  python3 -I -B "$here/later.py" state.json "$results" "$oxa" 2>&1 | tee real/later.txt || later=false
  note --argjson ok "$later" --arg said "$(tail -n 3 real/later.txt)" '{test: "the bucket that comes later: looked at to the end", ok: $ok, said: $said}'
fi

on_disk "with the site and its backups"
echo "== a restart of the machine"
boot=$(vm 'cat /proc/sys/kernel/random/boot_id')
vm 'sudo systemctl reboot' || true
for _ in $(seq 1 60); do
  sleep 3
  now=$(vm 'cat /proc/sys/kernel/random/boot_id' 2>/dev/null || true)
  [ -n "$now" ] && [ "$now" != "$boot" ] && break
done
# The second network card's address went with the restart, and PUBLIC_ADDRESS leads through it by now.
if has sandboxes && [ -n "${PUBLIC_ADDRESS:-}" ]; then "$here/card.sh" "$work" >/dev/null; fi
for _ in $(seq 1 60); do
  curl -fsS --cacert ca.pem --resolve "$CONSOLE:443:$EDGE" "https://$CONSOLE/healthz" >/dev/null 2>&1 && break
  sleep 2
done
restarted=$(date +%s)
check_cert "the console after the restart" "$CONSOLE" 90 "$restarted"
check_cert "an app after the restart" "$app" 90 "$restarted"
check_cert "the sign-in host after the restart" "$signin" 90 "$restarted"
# The app and its database start with the machine, a moment after the console: how long is noted.
back=false
for _ in $(seq 1 60); do
  curl -fsS -o /dev/null --max-time 30 --cacert ca.pem "https://$app/new" 2>/dev/null && { back=true; break; }
  sleep 1
done
note --argjson ok "$back" --argjson s "$(( $(date +%s) - restarted ))" \
  '{test: "the app and its database answer again after the restart (seconds after the console)", ok: $ok, seconds: $s}'
checks "after the restart"
app_logs "after the restart"
echo "the installer's list of certificates after the restart:"
vm 'sudo oxarium-install certificates' 2>&1 | tee real/certificates-after-restart.txt || true

if has move; then
  echo "== a domain for the installed server"
  moved=moved.test at=${PUBLIC_ADDRESS:-$edge}
  python3 -I -B "$here/names.py" "$moved=$at" "$DOMAIN=$at" elsewhere.test=192.0.2.7 > real/names.log 2>&1 &
  sudo mv /etc/resolv.conf /etc/resolv.conf.own   # a link to the file of the runner's own resolver
  echo "nameserver 127.0.0.55" | sudo tee /etc/resolv.conf >/dev/null
  for _ in $(seq 1 20); do vm "getent ahostsv4 any.apps.$moved" | grep -q "^$at " && break; sleep 1; done
  vm "getent ahostsv4 any.apps.$moved" | grep -q "^$at " || { echo "::error::the machine does not see the names of $moved"; cat real/names.log; exit 1; }
  laptop_oxa
  jq --arg slug "${signin%%.*}" --arg moved "$moved" '. + {slug: $slug, moved: $moved}' state.json > state.new
  mv state.new state.json
  move() { # one part of move.py, to its end whatever it finds
    local ok=true
    python3 -I -B "$here/move.py" "$1" state.json "$results" "${@:2}" 2>&1 | tee real/move.log || ok=false
    note --arg p "$1" --argjson ok "$ok" --arg said "$(tail -n 3 real/move.log)" \
      '{test: ("other names for the server, " + $p + ": looked at to the end"), ok: $ok, said: $said}'
  }
  move refused
  start=$(date +%s)
  move there "$moved" "$oxa"
  read -r _ app_there api_there signin_there < <(python3 -I -B "$here/move.py" names state.json "$moved" "console.$moved")
  check_cert "the console at its domain" "console.$moved" 200 "$start"
  check_cert "an app at the domain" "$app_there" 300 "$start"
  check_cert "the sign-in host at the domain" "$signin_there" 300 "$start"
  check_cert "the console at the name it had" "$CONSOLE" 30 "$start"
  app_before=$app api_before=$api
  app=$app_there api=$api_there
  checks "at its domain"
  app=$app_before api=$api_before
  move back "$moved"
  checks "back at the names it had"
  own_resolver
fi
keep_log

jq -s '{tests: ., ok: (map(.ok) | all)}' "$results" > real/real.json
{
  echo "### The install as a person does it"
  echo
  jq -r '.tests[] | "- \(if .ok then "ok" else "**FAIL**" end) \(.test)\(if .seconds then ": \(.seconds) s" else "" end)\(if (.ok | not) and .said then " (\(.said))" else "" end)"' real/real.json
  echo
  echo "The installer's output (typed answers; the password is never shown):"
  echo
  echo '```'
  grep -v '^[[:space:]]*$' real/install.txt | tail -n 60
  echo '```'
  echo
  echo "\`oxarium-install certificates\` after the install and after the restart:"
  echo
  echo '```'
  cat real/certificates-before-restart.txt
  echo '---'
  cat real/certificates-after-restart.txt
  echo '```'
} > real/summary.md
jq -r '.tests[] | "\(if .ok then "ok  " else "FAIL" end) \(.test)"' real/real.json
jq -e .ok real/real.json >/dev/null
