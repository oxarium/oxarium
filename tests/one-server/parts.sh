#!/usr/bin/env bash
# Gathers the parts of one release from the `release` workflows of the component repositories,
# run by hand (workflow_dispatch) on their main branch, or on a `ci/` branch when its run id is
# given (the report then names the branch). Those dry runs publish nothing: they keep the
# binaries and the console as workflow artifacts. The images a tag would push to GHCR
# are built here from the same bytes:
# - router and http-router: the last stage of the repository's own Dockerfile at the dry run's
#   commit (`FROM scratch` and the binary), with the dry run's binary in place of the build stage;
# - oxa-data (the Data API): the same from the backend's data/Dockerfile, when its dry run has it;
# - postgres: node's images/postgres at the node dry run's commit;
# - builder and static (builds from Git): the node's dry run keeps the two images themselves, since 0.2. Here the builder
#   also learns that this registry speaks plain HTTP;
# - sandbox, what a sandbox has when nobody names an image for it: the same, since 0.3.
# They go to a registry on the runner's loopback, which the machine reaches as 10.0.2.2:5000.
# A router or an `oxa` that keeps the release it had (a line of release/components/RELEASE_VERSION, by which the release
# workflow takes it) is that published one, the routers by their own digest from GHCR: the server gets what people get, and an
# upgrade replaces no container of theirs. Its run id is not looked at then.
#
#   tests/one-server/parts.sh WORKDIR
#   env: RUN_BACKEND RUN_NODE RUN_ROUTER RUN_HTTP_ROUTER RUN_DASHBOARD RUN_CLI (run ids; empty: the
#        newest successful dry run on main; RUN_CLI=none: without `oxa`), GH_TOKEN (read-only).
#        PUBLISHED (a version): that release comes from GitHub and GHCR, so only its `oxa` is gathered,
#        by the line of its page, and its package, for what the runner itself needs of it; and the
#        registry runs, for the test's own app.
#        PARTS_BRANCH: the newest successful dry run on this branch where a repository has one, else main.
#        RELEASE_VERSION: the version of the package (default 0.0.0-one-server).
# Writes WORKDIR/dist (the release as GitHub would serve it: its package, install.sh and SHA256SUMS)
# and WORKDIR/parts.json.
set -euo pipefail
RELEASE_VERSION=${RELEASE_VERSION:-0.0.0-one-server}
work=${1:?usage: parts.sh WORKDIR}
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
mkdir -p "$work/parts"
cd "$work"
# A download that is refused is asked for again, waiting twice as long each time, for a quarter of an hour: GitHub
# answers 503 for a few minutes now and then, and that says nothing about the release.
get() { curl -fsSL --retry 10 --retry-max-time 900 --retry-all-errors "$@"; }
published_oxa() { # version: by the line of its page
  get "https://github.com/oxarium/cli/releases/download/v$1/install.sh" |
    OXA_INSTALL_DIR="$PWD/parts/cli" sh
  mv parts/cli/oxa "parts/cli/oxa-$1-x86_64-unknown-linux-musl"
}

# The registry image is pinned by digest. It listens on the loopback only.
REGISTRY_IMAGE=registry:3@sha256:5632e29d4a6e320ed59c1a137df0eb5180f5902d27f737f7ff0e337b5c4efa04
docker run -d --name one-server-registry --restart no -p 127.0.0.1:5000:5000 "$REGISTRY_IMAGE" >/dev/null
if [ -n "${PUBLISHED:-}" ]; then
  # Each part of a release may have a version of its own.
  cli=$(sed -n 's/^cli=//p' "$here/../../release/components/$PUBLISHED" 2>/dev/null || true)
  cli=${cli:-$PUBLISHED}
  published_oxa "$cli"
  mkdir -p dist
  for file in "oxarium-$PUBLISHED-linux-amd64.tar.gz" SHA256SUMS; do
    get -o "dist/$file" \
      "https://github.com/oxarium/oxarium/releases/download/v$PUBLISHED/$file"
  done
  (cd dist && sha256sum -c --strict --ignore-missing SHA256SUMS)
  jq -n --arg v "$PUBLISHED" --arg cli "$cli" \
    '{published: $v, page: ("https://github.com/oxarium/oxarium/releases/tag/v" + $v), oxa: $cli}' | tee parts.json
  exit 0
fi

run_of() { # repo given-run-id
  if [ -n "$2" ]; then echo "$2"; return; fi
  local branch id=""
  for branch in ${PARTS_BRANCH:-} main; do
    id=$(gh run list -R "oxarium/$1" --workflow release.yml --branch "$branch" --event workflow_dispatch \
      --status success -L 1 --json databaseId --jq '.[0].databaseId // empty')
    [ -z "$id" ] || break
  done
  echo "$id"
}
echo '{}' > parts.json
# Whether the part keeps a release that is out: its line, and what GitHub says of that release. Its version is in `kept`,
# its notes are in `notes`. A version that is still to come has a dry run.
kept="" notes=""
keeps() { # repo
  kept=$(sed -n "s/^$1=//p" "$here/../../release/components/$RELEASE_VERSION" 2>/dev/null || true)
  [ -n "$kept" ] || return 1
  if notes=$(gh release view "v$kept" -R "oxarium/$1" --json body --jq .body 2>&1); then return 0; fi
  [ "$notes" = "release not found" ] || { echo "oxarium/$1 $kept: $notes" >&2; exit 1; }
  return 1
}
declare -A pinned=()
fetch() { # repo given-run-id
  local repo=$1 id sha branch from
  if [[ "$repo" =~ ^(router|http-router|cli)$ ]] && keeps "$repo"; then
    sha=$(gh api "repos/oxarium/$repo/commits/v$kept" --jq .sha)
    if [ "$repo" = cli ]; then
      published_oxa "$kept"
    else
      pinned[$repo]=$(grep -oE "ghcr\.io/oxarium/$repo@sha256:[0-9a-f]{64}" <<<"$notes" | head -n 1 || true)
      [ -n "${pinned[$repo]}" ] || { echo "the notes of oxarium/$repo $kept name no image" >&2; exit 1; }
    fi
    jq --arg r "$repo" --arg v "$kept" --arg sha "$sha" '.[$r] = {published: $v, commit: $sha}' \
      parts.json > parts.json.new && mv parts.json.new parts.json
    echo "oxarium/$repo: the published $kept, commit $sha"
    return
  fi
  id=$(run_of "$repo" "$2")
  [ -n "$id" ] || { echo "no successful release dry run of oxarium/$repo on main" >&2; exit 1; }
  from=$("$here/dryrun.sh" "$repo" "$id" "parts/$repo")
  read -r sha branch <<<"$from"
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
# `oxa`, for the registry's part (registry.sh): it pushes from the runner as a user does.
[ "${RUN_CLI:-}" = none ] || fetch cli "${RUN_CLI:-}"

one() { # glob: exactly one file
  local found=()
  mapfile -t found < <(compgen -G "$1" || true)
  [ "${#found[@]}" -eq 1 ] || { echo "expected one file for $1, found ${#found[@]}" >&2; exit 1; }
  echo "${found[0]}"
}
commit() { jq -r --arg r "$1" '.[$r].commit' parts.json; }

image() { # name: build, push, print the digest reference as the machine sees it; or that of a published one
  local name=$1
  if [ -n "${pinned[$name]:-}" ]; then
    jq --arg n "$name" --arg d "${pinned[$name]#*@}" '.images[$n] = $d' parts.json > parts.json.new && mv parts.json.new parts.json
    echo "${pinned[$name]}"
    return
  fi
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
  [ -z "${pinned[$bin]:-}" ] || continue
  dir="images/$bin" exe="oxarium-$bin"
  mkdir -p "$dir"
  get "https://raw.githubusercontent.com/oxarium/$bin/$(commit "$bin")/Dockerfile" -o "$dir/Dockerfile.repo"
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
mapfile -t found < <(compgen -G 'parts/backend/*/oxa-data-*-linux-amd64' || true)
if [ "${#found[@]}" -eq 1 ]; then
  dir=images/oxa-data
  mkdir -p "$dir"
  get "https://raw.githubusercontent.com/oxarium/backend/$(commit backend)/data/Dockerfile" -o "$dir/Dockerfile.repo"
  install -m 0755 "${found[0]}" "$dir/oxa-data"
  cp "$(one 'parts/backend/*/THIRD-PARTY-NOTICES-oxa-data.md')" "$dir/THIRD-PARTY-NOTICES.md"
  awk '/^FROM scratch/{f=1} f' "$dir/Dockerfile.repo" | sed 's#^COPY --from=builder /out/oxa-data /oxa-data$#COPY oxa-data /oxa-data#' > "$dir/Dockerfile"
  if ! grep -q '^COPY oxa-data /oxa-data$' "$dir/Dockerfile" || grep -q -- '--from=' "$dir/Dockerfile"; then
    echo "the last stage of oxa-data's Dockerfile changed shape:" >&2
    cat "$dir/Dockerfile" >&2
    exit 1
  fi
  docker build -q -t one-server/oxa-data "$dir" >/dev/null
fi
if [ -f parts/node/oxarium-builder/image.tar ]; then
  for name in builder static; do docker load -q -i "parts/node/oxarium-$name/image.tar"; done
  docker tag oxarium-static:1 one-server/static
  docker build -q -t one-server/builder - >/dev/null <<<'FROM oxarium-builder:1
ENV OXARIUM_BUILD_HTTP_REGISTRIES=10.0.2.2:5000'
fi
if [ -f parts/node/oxarium-sandbox/image.tar ]; then
  docker load -q -i parts/node/oxarium-sandbox/image.tar
  docker tag oxarium-sandbox:1 one-server/sandbox
fi
git clone -q --filter=blob:none --no-checkout https://github.com/oxarium/node.git images/node-src
git -C images/node-src checkout -q "$(commit node)"
docker buildx build -q --platform linux/amd64 --load -t one-server/postgres images/node-src/images/postgres >/dev/null
# make-release.sh takes the database roles from ../../../backend/scripts beside itself.
mkdir -p images/backend/scripts
get "https://raw.githubusercontent.com/oxarium/backend/$(commit backend)/scripts/db-roles.sql" \
  -o images/backend/scripts/db-roles.sql

ROUTER=$(image router)
HTTP_ROUTER=$(image http-router)
POSTGRES=$(image postgres)
data=()
if [ -d images/oxa-data ]; then
  DATA=$(image oxa-data)
  data=(--data-image "$DATA")
fi
builds=()
if [ -f parts/node/oxarium-builder/image.tar ]; then
  BUILDER=$(image builder)
  STATIC=$(image static)
  builds=(--builder-image "$BUILDER" --static-image "$STATIC")
fi
sandboxes=()
if [ -f parts/node/oxarium-sandbox/image.tar ]; then
  SANDBOX=$(image sandbox)
  sandboxes=(--sandbox-image "$SANDBOX")
fi
printf 'router %s\nhttp-router %s\npostgres %s\n' "$ROUTER" "$HTTP_ROUTER" "$POSTGRES" | tee images.txt
[ "${#data[@]}" -eq 0 ] || echo "oxa-data $DATA" | tee -a images.txt
[ "${#builds[@]}" -eq 0 ] || printf 'builder %s\nstatic %s\n' "$BUILDER" "$STATIC" | tee -a images.txt
[ "${#sandboxes[@]}" -eq 0 ] || echo "sandbox $SANDBOX" | tee -a images.txt

# The console, the agent's containerd and the release, packed by the release workflow's own script
# (release/package.sh): the package, install.sh and SHA256SUMS in dist/, served to the machine as
# GitHub serves a release (gate.sh). The analytics service ships as in a release when the backend's
# dry run has it.
mkdir -p parts/dashboard/out
tar -C parts/dashboard/out --no-same-owner -xzf "$(one 'parts/dashboard/*/oxarium-dashboard-*.tar.gz')"
analytics=()
mapfile -t found < <(compgen -G 'parts/backend/*/oxa-analytics-*-linux-amd64' || true)
[ "${#found[@]}" -ne 1 ] || analytics=(--analytics "${found[0]}")
"$here/../../release/package.sh" --version "$RELEASE_VERSION" --out dist \
  --make-release images/node-src/dist/selfhost/make-release.sh -- \
  --backend "$(one 'parts/backend/oxarium-backend-linux-amd64/oxarium-backend-*-linux-amd64')" \
  --node "$(one 'parts/node/oxarium-node-linux-amd64/oxarium-node-*-linux-amd64')" \
  --dashboard parts/dashboard/out \
  --router-image "$ROUTER" --http-router-image "$HTTP_ROUTER" --postgres-image "$POSTGRES" "${data[@]}" "${builds[@]}" "${sandboxes[@]}" \
  --containerd "$(one 'parts/node/containerd-linux-amd64/containerd')" "${analytics[@]}"
ls -l dist
jq . parts.json
