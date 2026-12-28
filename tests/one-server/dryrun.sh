#!/usr/bin/env bash
# Downloads what one release dry run kept, checked: the run must be a successful `release` run started
# by hand on main or on a ci/ branch, and every file that an artifact lists in its sums must match.
# The backend's may also come from a profile/ branch, where a build made for a measurement (instrumented,
# or without the order of its functions) starts no CI; it is never a dry run on main.
# Of `oxa` a gate runs the program for Linux only, which is kept as soon as it is built, whatever becomes of the one for
# the Mac: GitHub has few of those machines. Without it parts.sh stops.
# Prints the commit and the branch.
#
#   tests/one-server/dryrun.sh REPO RUN_ID DIR      env: GH_TOKEN (read-only)
set -euo pipefail
repo=${1:?usage: dryrun.sh REPO RUN_ID DIR}
id=${2:?usage: dryrun.sh REPO RUN_ID DIR}
dir=${3:?usage: dryrun.sh REPO RUN_ID DIR}
branches='^ci/[a-z0-9.-]+$'
[ "$repo" != backend ] || branches='^(ci|profile)/[a-z0-9.-]+$'
over='.conclusion == "success"'
[ "$repo" != cli ] || over=true
read -r sha branch < <(gh run view "$id" -R "oxarium/$repo" --json headSha,headBranch,event,conclusion \
  --jq 'if (.headBranch == "main" or (.headBranch | test("'"$branches"'"))) and .event == "workflow_dispatch"
        and '"$over"' then "\(.headSha) \(.headBranch)" else "- -" end')
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || { echo "oxarium/$repo run $id is not a successful dry run on main or ci/* (backend: profile/* too)" >&2; exit 1; }
# GitHub's storage refuses a download now and then; what came of it before is taken away, or `gh` stops at it.
for wait in 5 30 120 300 0; do
  ! gh run download "$id" -R "oxarium/$repo" -D "$dir" >&2 || break
  [ "$wait" -gt 0 ] || { echo "oxarium/$repo run $id: its files cannot be downloaded" >&2; exit 1; }
  rm -rf -- "${dir:?}"
  sleep "$wait"
done
while IFS= read -r sums; do
  (cd "$(dirname "$sums")" && sha256sum -c --quiet "$(basename "$sums")") >&2
done < <(find "$dir" -name 'SHA256SUMS*' -type f)
echo "$sha $branch"
