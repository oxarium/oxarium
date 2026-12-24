#!/usr/bin/env bash
# The registry on the server (self-host.md "The registry on the server"), after the measurement: `oxa deploy`
# from the runner builds the app here and pushes it through the server's own edge, as a user does; pushes by
# whoever may not; the registry's memory at rest and the first push after a rest; a collection after
# retention; a push while the disk is short. Results in registry/ and registry.json (no tokens).
#
#   tests/one-server/registry.sh WORKDIR REPO_ROOT
#   env: DOMAIN, ADMIN_EMAIL, LAYER_MB (the large layer, default 300)
set -euo pipefail
work=${1:?usage: registry.sh WORKDIR REPO_ROOT}
repo=${2:?usage: registry.sh WORKDIR REPO_ROOT}
here="$repo/tests/one-server"
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }
export CA="$work/ca.pem" SSH_KEY="$work/key" ADMIN_PASSWORD_FILE="$work/admin-password"
host="console.$DOMAIN"
layer=${LAYER_MB:-300}
mkdir -p registry
results=registry/results.jsonl
: > "$results"
note() { jq -cn "$@" >> "$results"; }   # one result per line, for registry.json

oxa=$(find parts/cli -type f -name 'oxa-*-x86_64-unknown-linux-musl' | head -n 1)
[ -n "$oxa" ] || { echo "no oxa in the CLI's dry run" >&2; exit 1; }
chmod +x "$oxa"
echo "$("$oxa" --version)"

# Docker trusts the server's own CA for its registry, the file docs/install.md names.
sudo install -d "/etc/docker/certs.d/$host"
sudo install -m 0644 ca.pem "/etc/docker/certs.d/$host/ca.crt"

python3 -I -B "$here/registry.py" prepare state.json registry-secrets.json
ref=$(jq -r .ref registry-secrets.json)
project=$(jq -r .project registry-secrets.json)
echo "${EDGE:-127.0.0.1} web-$ref.apps.$DOMAIN" | sudo tee -a /etc/hosts >/dev/null
deploy_token=$(jq -r '.tokens.deploy' registry-secrets.json)

ox() { OXA_TOKEN=$deploy_token OXA_CA_FILE="$work/ca.pem" OXA_API_URL="https://$host" "$oxa" --project "$project" --env production "$@"; }
app() { # salt: the app's directory with this run's layer size and salt
  rm -rf app && cp -R "$here/registry-app" app
  sed -i -e "s/^ARG LAYER_MB=.*/ARG LAYER_MB=$layer/" -e "s/^ARG SALT=.*/ARG SALT=$1/" app/Dockerfile
}
# Nothing of the registry runs: both units inactive, no process of its user.
resting() {
  [ "$(vm 'systemctl is-active oxarium-registry.service oxarium-registry-proxy.service | sort -u' || true)" = inactive ] &&
    [ "$(vm 'pgrep -c -u oxarium-registry || true')" = 0 ]
}
until_resting() { # most seconds; prints the seconds it took
  local start=$SECONDS
  until resting; do
    [ $((SECONDS - start)) -lt "$1" ] || { echo "the registry did not come to rest in $1 s" >&2; return 1; }
    sleep 2
  done
  echo $((SECONDS - start))
}
registry_kib() { vm 'ps -o rss= -u oxarium-registry 2>/dev/null | awk "{s+=\$1} END {print s+0}"'; }
page() { # salt: the app answers with it
  local said=""
  for _ in $(seq 1 60); do
    said=$(curl -fsS --max-time 10 --cacert ca.pem "https://web-$ref.apps.$DOMAIN/" 2>&1 || true)
    [ "$said" = "registry app $1" ] && return 0
    sleep 2
  done
  echo "the app does not answer with $1: $said" >&2
  return 1
}

echo "== at rest before the first push"
resting || { echo "the registry runs before anybody used it" >&2; exit 1; }
note '{test: "at rest after the install", ok: true}'

# `oxa deploy` with a token: production waits for a human's approval (API tokens cannot change
# production directly), so `--wait` ends at awaiting_approval; the owner approves in the console
# (registry.py approve, which also checks that the token cannot approve its own deployment).
deploy() { # n
  local out=registry/deploy-$1.json status
  ox --json deploy --dir app --wait --timeout 20m > "$out" 2> "registry/deploy-$1.log" || true
  status=$(jq -r '.status // empty' "$out" 2>/dev/null || true)
  if [ "$status" = awaiting_approval ]; then
    python3 -I -B "$here/registry.py" approve state.json registry-secrets.json "$(jq -r .id "$out")" >> "$results"
    if ! python3 -I -B "$here/registry.py" wait registry-secrets.json "$(jq -r .id "$out")"; then
      vm 'sudo journalctl --no-pager -o cat --since "-20 min" -u oxarium-node -u oxarium-backend' |
        grep -iE 'pull|image|deploy|instance|registry|error|fail' | tail -n 60 |
        sed -E 's/eyJ[A-Za-z0-9_-]{4,}(\.[A-Za-z0-9_-]+){1,2}/<jwt>/g; s/(ox[a-z]_|Bearer |Basic )[A-Za-z0-9+\/=_.-]+/\1<hidden>/g' >&2 || true
      exit 1
    fi
    status=ready
  fi
  [ "$status" = ready ] || { tail -n 30 "registry/deploy-$1.log" >&2; echo "deployment $1: ${status:-no answer}" >&2; exit 1; }
}

echo "== oxa deploy, a layer of $layer MiB"
app one
start=$SECONDS
deploy 1
seconds=$((SECONDS - start))
first=$(jq -r .id registry/deploy-1.json)
kib=$(registry_kib)
page one
echo "built, pushed and live in $seconds s; the registry holds $kib KiB while it runs"
note --argjson s "$seconds" --argjson mb "$layer" --argjson kib "$kib" \
  '{test: "oxa deploy --build local through the edge, the page answers", ok: true, seconds: $s, layer_mib: $mb, registry_kib: $kib}'

echo "== pushes by whoever may not"
python3 -I -B "$here/registry.py" refusals registry-secrets.json registry/refusals.json
# The same with docker itself: a tiny image, one try per token and one without.
mkdir -p tiny && echo "$RANDOM$RANDOM" > tiny/x && printf 'FROM scratch\nCOPY x /x\n' > tiny/Dockerfile
docker build -q -t "$host/$ref/web:attack" tiny >/dev/null
docker logout "$host" >/dev/null 2>&1 || true
pushes=()
try_push() { # who
  local said
  if said=$(docker push "$host/$ref/web:attack" 2>&1); then
    echo "ALLOWED  docker push as $1" >&2
    return 0
  fi
  echo "refused  docker push as $1: $(tail -n 1 <<<"$said" | cut -c1-120)"
  pushes+=("$1")
}
try_push nobody
for who in "read-only" "pinned to another project" "another workspace"; do
  jq -r --arg w "$who" '.tokens[$w]' registry-secrets.json | docker login -u oxa --password-stdin "$host" >/dev/null 2>&1 || true
  try_push "$who"
  docker logout "$host" >/dev/null 2>&1 || true
done
note --argjson n "${#pushes[@]}" '{test: "docker push without a token and with three others: refused", ok: ($n == 4), refused: $n}'
[ "${#pushes[@]}" = 4 ]

echo "== memory at rest"
rest=$(until_resting 180)
echo "at rest $rest s after the last request (the proxy ends 60 s after the last connection)"
note --argjson s "$rest" '{test: "memory 0 from 90 s after the last push", ok: ($s <= 90), seconds: $s, registry_kib: 0}'

echo "== the first request after a rest"
# GET /v2/ without a token is answered by the registry itself (401): its time to the first byte, cold
# (the socket starts the registry) and warm.
cold=() warm=()
for i in 1 2 3; do
  [ "$i" = 1 ] || until_resting 180 >/dev/null
  cold+=("$(curl -s -o /dev/null --cacert ca.pem -w '%{time_starttransfer}' "https://$host/v2/")")
  warm+=("$(curl -s -o /dev/null --cacert ca.pem -w '%{time_starttransfer}' "https://$host/v2/")")
done
echo "cold ${cold[*]} s, warm ${warm[*]} s"
# And a whole push of a small new image, cold and warm, with the deploy token.
echo "$deploy_token" | docker login -u oxa --password-stdin "$host" >/dev/null
until_resting 180 >/dev/null
echo "$RANDOM$RANDOM" > tiny/x && docker build -q -t "$host/$ref/web:cold" tiny >/dev/null
t0=$(date +%s.%N); docker push -q "$host/$ref/web:cold" >/dev/null; t1=$(date +%s.%N)
echo "$RANDOM$RANDOM" > tiny/x && docker build -q -t "$host/$ref/web:warm" tiny >/dev/null
docker push -q "$host/$ref/web:warm" >/dev/null; t2=$(date +%s.%N)
push_cold=$(awk "BEGIN {print $t1 - $t0}") push_warm=$(awk "BEGIN {print $t2 - $t1}")
echo "a small push: cold $push_cold s, warm $push_warm s"
note --arg c "${cold[*]}" --arg w "${warm[*]}" --arg pc "$push_cold" --arg pw "$push_warm" \
  '{test: "the first push after a rest", ok: true, v2_cold_s: ($c | split(" ") | map(tonumber)),
    v2_warm_s: ($w | split(" ") | map(tonumber)), push_cold_s: ($pc | tonumber), push_warm_s: ($pw | tonumber)}'

echo "== a collection after retention"
app two
deploy 2
page two
layers() { # image reference: its layer digests, one per line
  docker manifest inspect -v "$1" | jq -r 'if type == "array" then .[0] else . end | .OCIManifest // .SchemaV2Manifest | .layers[].digest'
}
old=$(python3 -I -B "$here/registry.py" images registry-secrets.json "$first" | jq -r .web)
new=$(python3 -I -B "$here/registry.py" images registry-secrets.json "$(jq -r .id registry/deploy-2.json)" | jq -r .web)
case "$old $new" in *"$host/"*"$host/"*) ;; *) echo "the deployments name no image of this server: '$old' '$new'" >&2; exit 1 ;; esac
mapfile -t old_layers < <(layers "$old")
mapfile -t new_layers < <(layers "$new")
gone=() kept=()
for d in "${old_layers[@]}"; do grep -qx "$d" <<<"$(printf "%s\n" "${new_layers[@]}")" || gone+=("$d"); done
kept=("${new_layers[@]}")
echo "deployment 1 alone has ${#gone[@]} layer(s); deployment 2 uses ${#kept[@]}"
[ "${#gone[@]}" -ge 1 ]
# Retention keeps one deployment for this test, then the installer's value again.
vm "sudo sh -c 'echo IMAGE_RETENTION=1 >> /etc/oxarium/backend.env && systemctl restart oxarium-backend'"
deleted=""
for _ in $(seq 1 30); do
  if ! docker manifest inspect "$old" >/dev/null 2>&1; then deleted=yes; break; fi
  sleep 10
done
vm "sudo sh -c 'sed -i \"/^IMAGE_RETENTION=1\$/d\" /etc/oxarium/backend.env && systemctl restart oxarium-backend'"
[ -n "$deleted" ] || { echo "retention did not delete deployment 1's manifest" >&2; exit 1; }
until_resting 180 >/dev/null
vm 'sudo systemctl start oxarium-registry-gc.service'
blob() { vm "sudo test -e /var/lib/oxarium/registry/docker/registry/v2/blobs/sha256/${1:7:2}/${1#sha256:}/data" && echo present || echo gone; }
bad=0
for d in "${gone[@]}"; do [ "$(blob "$d")" = gone ] || { echo "a deleted layer is still there: $d" >&2; bad=1; }; done
for d in "${kept[@]}"; do [ "$(blob "$d")" = present ] || { echo "a used layer is gone: $d" >&2; bad=1; }; done
page two
note --argjson g "${#gone[@]}" --argjson k "${#kept[@]}" --argjson bad "$bad" \
  '{test: "a deleted deployment'"'"'s layers are gone after a collection, the used ones are not", ok: ($bad == 0), gone: $g, kept: $k}'
[ "$bad" = 0 ]

echo "== a push while the disk is short"
# The node reports disk_high from 85 % of its volume's file system; 87 % stays clear of the databases'
# reserve (5 %, at least 1 GiB).
vm 'sudo sh -s' <<'FILL'
set -e
read -r size used <<EOF
$(df -B1 --output=size,used /var/lib/oxarium-node | tail -n 1)
EOF
fallocate -l $((size * 87 / 100 - used)) /var/lib/oxarium-node/one-server-fill
df -h /var/lib/oxarium-node | tail -n 1
FILL
start=$SECONDS refused=""
for _ in $(seq 1 30); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --cacert ca.pem -u "oxa:$deploy_token" \
    "https://$host/v1/registry/token?service=$host&scope=repository:$ref/web:pull,push")
  [ "$code" = 507 ] && { refused=$((SECONDS - start)); break; }
  sleep 5
done
app three
said=$(ox deploy --dir app --wait 2>&1) && status=0 || status=$?
docker_said=$(docker push "$host/$ref/web:warm" 2>&1) && docker_status=0 || docker_status=$?
page two && running=true || running=false
vm 'sudo rm -f /var/lib/oxarium-node/one-server-fill'
echo "token service 507 after ${refused:-never} s; oxa deploy exit $status: $(grep -m1 -i disk <<<"$said" || tail -n 1 <<<"$said")"
echo "docker push of a known image exits $docker_status: $(tail -n 1 <<<"$docker_said" | cut -c1-120); the app answers: $running"
ok=$([ -n "$refused" ] && [ "$status" != 0 ] && grep -qi "disk" <<<"$said" && [ "$running" = true ] && echo true || echo false)
note --arg r "${refused:-}" --argjson st "$status" --argjson ok "$ok" --argjson run "$running" \
  '{test: "a push while the disk is short: 507 disk_full, oxa says so, running apps keep going", ok: $ok,
    seconds_to_507: (if $r == "" then null else ($r | tonumber) end), oxa_exit: $st, app_answers: $run}'
docker logout "$host" >/dev/null 2>&1 || true

jq -s '{tests: ., ok: (map(.ok) | all)}' "$results" > registry.json
jq -r '.tests[] | "\(if .ok then "ok  " else "FAIL" end) \(.test)"' registry.json
jq -e .ok registry.json >/dev/null
