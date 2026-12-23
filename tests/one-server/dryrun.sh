#!/usr/bin/env bash
# Downloads what one release dry run kept, checked: the run must be a successful `release` run started
# by hand on main or on a ci/ branch, and every file that an artifact lists in its sums must match.
# Prints the commit and the branch.
#
#   tests/one-server/dryrun.sh REPO RUN_ID DIR      env: GH_TOKEN (read-only)
set -euo pipefail
repo=${1:?usage: dryrun.sh REPO RUN_ID DIR}
id=${2:?usage: dryrun.sh REPO RUN_ID DIR}
dir=${3:?usage: dryrun.sh REPO RUN_ID DIR}
read -r sha branch < <(gh run view "$id" -R "oxarium/$repo" --json headSha,headBranch,event,conclusion \
  --jq 'if (.headBranch == "main" or (.headBranch | test("^ci/[a-z0-9-]+$"))) and .event == "workflow_dispatch"
        and .conclusion == "success" then "\(.headSha) \(.headBranch)" else "- -" end')
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "oxarium/$repo run $id is not a successful dry run on main or ci/*" >&2; exit 1; }
gh run download "$id" -R "oxarium/$repo" -D "$dir" >&2
while IFS= read -r sums; do
  (cd "$(dirname "$sums")" && sha256sum -c --quiet "$(basename "$sums")") >&2
done < <(find "$dir" -name 'SHA256SUMS*' -type f)
echo "$sha $branch"
