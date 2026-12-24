#!/usr/bin/env bash
# Downloads what one release dry run kept, checked: the run must be a successful `release` run started
# by hand on main or on a ci/ branch, and every file that an artifact lists in its sums must match.
# A run that profiles the control plane (PROFILE_FUNCTIONS) also takes the backend's instrumented
# build from a profile/ branch, where it starts no CI (it is never a dry run on main).
# Prints the commit and the branch.
#
#   tests/one-server/dryrun.sh REPO RUN_ID DIR      env: GH_TOKEN (read-only), PROFILE_FUNCTIONS
set -euo pipefail
repo=${1:?usage: dryrun.sh REPO RUN_ID DIR}
id=${2:?usage: dryrun.sh REPO RUN_ID DIR}
dir=${3:?usage: dryrun.sh REPO RUN_ID DIR}
branches='^ci/[a-z0-9-]+$'
[ -n "${PROFILE_FUNCTIONS:-}" ] && [ "$repo" = backend ] && branches='^(ci|profile)/[a-z0-9-]+$'
read -r sha branch < <(gh run view "$id" -R "oxarium/$repo" --json headSha,headBranch,event,conclusion \
  --jq 'if (.headBranch == "main" or (.headBranch | test("'"$branches"'"))) and .event == "workflow_dispatch"
        and .conclusion == "success" then "\(.headSha) \(.headBranch)" else "- -" end')
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "oxarium/$repo run $id is not a successful dry run on main or ci/*" >&2; exit 1; }
gh run download "$id" -R "oxarium/$repo" -D "$dir" >&2
while IFS= read -r sums; do
  (cd "$(dirname "$sums")" && sha256sum -c --quiet "$(basename "$sums")") >&2
done < <(find "$dir" -name 'SHA256SUMS*' -type f)
echo "$sha $branch"
