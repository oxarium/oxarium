#!/usr/bin/env bash
# Gathers the parts of one release from the `release` workflows of the component repositories,
# run by hand (workflow_dispatch) on their main branch, or on a `ci/` branch when its run id is
# given (the report then names the branch). Those dry runs publish nothing: they keep the
# binaries and the console as workflow artifacts. The three images a tag would push to GHCR
# are built here from the same bytes:
# - router and http-router: the last stage of the repository's own Dockerfile at the dry run's
#   commit (`FROM scratch` and the binary), with the dry run's binary in place of the build stage;
# - postgres: node's images/postgres at the node dry run's commit.
# They go to a registry on the runner's loopback, which the machine reaches as 10.0.2.2:5000.
#
#   tests/one-server/parts.sh WORKDIR
#   env: RUN_BACKEND RUN_NODE RUN_ROUTER RUN_HTTP_ROUTER RUN_DASHBOARD (run ids; empty: the
#        newest successful dry run on main), GH_TOKEN (read-only).
# Writes WORKDIR/release (the directory install.sh --from takes) and WORKDIR/parts.json.
set -euo pipefail
work=${1:?usage: parts.sh WORKDIR}
mkdir -p "$work/parts"
cd "$work"

# The registry image is pinned by digest. It listens on the loopback only.
REGISTRY_IMAGE=registry:3@sha256:5632e29d4a6e320ed59c1a137df0eb5180f5902d27f737f7ff0e337b5c4efa04
docker run -d --name one-server-registry --restart no -p 127.0.0.1:5000:5000 "$REGISTRY_IMAGE" >/dev/null

run_of() { # repo given-run-id
  if [ -n "$2" ]; then echo "$2"; return; fi
  gh run list -R "oxarium/$1" --workflow release.yml --branch main --event workflow_dispatch \
    --status success -L 1 --json databaseId --jq '.[0].databaseId'
}
echo '{}' > parts.json
fetch() { # repo given-run-id
  local repo=$1 id sha branch
  id=$(run_of "$repo" "$2")
  [ -n "$id" ] || { echo "no successful release dry run of oxarium/$repo on main" >&2; exit 1; }
  read -r sha branch < <(gh run view "$id" -R "oxarium/$repo" --json headSha,headBranch,event,conclusion \
    --jq 'if (.headBranch == "main" or (.headBranch | test("^ci/[a-z0-9-]+$"))) and .event == "workflow_dispatch"
          and .conclusion == "success" then "\(.headSha) \(.headBranch)" else "- -" end')
  [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "oxarium/$repo run $id is not a successful dry run on main or ci/*" >&2; exit 1; }
  gh run download "$id" -R "oxarium/$repo" -D "parts/$repo"
  # Every file an artifact lists in its sums must be there and match.
  while IFS= read -r sums; do
    (cd "$(dirname "$sums")" && sha256sum -c --quiet "$(basename "$sums")")
  done < <(find "parts/$repo" -name 'SHA256SUMS*' -type f)
  jq --arg r "$repo" --arg id "$id" --arg sha "$sha" --arg branch "$branch" \
    '.[$r] = {run: ("https://github.com/oxarium/\($r)/actions/runs/\($id)"), commit: $sha, branch: $branch}' \
    parts.json > parts.json.new && mv parts.json.new parts.json
  echo "oxarium/$repo: run $id, commit $sha of $branch"
}
fetch backend "${RUN_BACKEND:-}"
fetch node "${RUN_NODE:-}"
fetch router "${RUN_ROUTER:-}"
fetch http-router "${RUN_HTTP_ROUTER:-}"
fetch dashboard "${RUN_DASHBOARD:-}"

one() { # glob: exactly one file
  local found=()
  mapfile -t found < <(compgen -G "$1" || true)
  [ "${#found[@]}" -eq 1 ] || { echo "expected one file for $1, found ${#found[@]}" >&2; exit 1; }
  echo "${found[0]}"
}
commit() { jq -r --arg r "$1" '.[$r].commit' parts.json; }

image() { # name: build, push, print the digest reference as the machine sees it
  local name=$1
  docker tag "one-server/$name" "127.0.0.1:5000/oxarium/$name:dry"
  docker push -q "127.0.0.1:5000/oxarium/$name:dry" >/dev/null
  local digest
  digest=$(docker inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "127.0.0.1:5000/oxarium/$name:dry" |
    sed -n "s|^127.0.0.1:5000/oxarium/$name@||p")
  digest=${digest%%$'\n'*}
  [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "no digest for $name" >&2; exit 1; }
  jq --arg n "$name" --arg d "$digest" '.images[$n] = $d' parts.json > parts.json.new && mv parts.json.new parts.json
  echo "10.0.2.2:5000/oxarium/$name@$digest"
}

for bin in router http-router; do
  dir="images/$bin" exe="oxarium-$bin"
  mkdir -p "$dir"
  curl -fsSL "https://raw.githubusercontent.com/oxarium/$bin/$(commit "$bin")/Dockerfile" -o "$dir/Dockerfile.repo"
  install -m 0755 "$(one "parts/$bin/*/$exe-*-linux-amd64")" "$dir/$exe"
  cp "$(one "parts/$bin/*/LICENSE")" "$(one "parts/$bin/*/THIRD-PARTY-NOTICES.md")" "$dir/"
  # The last stage, unchanged but for where the binary comes from.
  awk '/^FROM scratch/{f=1} f' "$dir/Dockerfile.repo" |
    sed "s#^COPY --from=builder /out/$exe /$exe\$#COPY $exe /$exe#" > "$dir/Dockerfile"
  if ! grep -q "^COPY $exe /$exe\$" "$dir/Dockerfile" || grep -q -- '--from=' "$dir/Dockerfile"; then
    echo "the last stage of $bin's Dockerfile changed shape:" >&2
    cat "$dir/Dockerfile" >&2
    exit 1
  fi
  docker build -q -t "one-server/$bin" "$dir" >/dev/null
done
git clone -q --filter=blob:none --no-checkout https://github.com/oxarium/node.git images/node-src
git -C images/node-src checkout -q "$(commit node)"
docker buildx build -q --platform linux/amd64 --load -t one-server/postgres images/node-src/images/postgres >/dev/null
# make-release.sh takes the database roles from ../../../backend/scripts beside itself.
mkdir -p images/backend/scripts
curl -fsSL "https://raw.githubusercontent.com/oxarium/backend/$(commit backend)/scripts/db-roles.sql" \
  -o images/backend/scripts/db-roles.sql

ROUTER=$(image router)
HTTP_ROUTER=$(image http-router)
POSTGRES=$(image postgres)
printf 'router %s\nhttp-router %s\npostgres %s\n' "$ROUTER" "$HTTP_ROUTER" "$POSTGRES" | tee images.txt

# The console, the agent's containerd and the release directory, as the release workflow makes it.
mkdir -p parts/dashboard/out
tar -C parts/dashboard/out --no-same-owner -xzf "$(one 'parts/dashboard/*/oxarium-dashboard-*.tar.gz')"
images/node-src/dist/selfhost/make-release.sh --version 0.0.0-one-server --out release \
  --backend "$(one 'parts/backend/oxarium-backend-selfhost-linux-amd64/oxarium-backend-selfhost-*-linux-amd64')" \
  --node "$(one 'parts/node/oxarium-node-linux-amd64/oxarium-node-*-linux-amd64')" \
  --dashboard parts/dashboard/out \
  --router-image "$ROUTER" --http-router-image "$HTTP_ROUTER" --postgres-image "$POSTGRES" \
  --containerd "$(one 'parts/node/containerd-linux-amd64/containerd')"
jq . parts.json
