#!/usr/bin/env bash
# Projects of the usual frameworks with a Postgres of their own, each made with its framework's own create command:
# FOLDER/NAME is the project, and FOLDER/NAME.json says which page it has and what stands there.
#
#   tests/apps/frameworks.sh FOLDER COMMIT NAME…
#
# A NAME is a file in frameworks/ beside this one, or a sample of the builder (builder/try/projects.d in oxarium/node, at
# COMMIT). Both are made by the first half of the builder's own trial there (builder/try/app.sh). Needs docker, pipx and cargo.
set -euo pipefail
folder=${1:?usage: frameworks.sh FOLDER COMMIT NAME…}
commit=${2:?usage: frameworks.sh FOLDER COMMIT NAME…}
shift 2
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$folder"
folder=$(cd "$folder" && pwd)
node=$(mktemp -d)
git init -q "$node"
git -C "$node" fetch -q --depth 1 https://github.com/oxarium/node "$commit"
git -C "$node" checkout -q FETCH_HEAD
cp "$here"/frameworks/*.sh "$node/builder/try/projects.d/"
cd "$node"
until_made='# As a clone of its repository has it'
grep -q "^$until_made" builder/try/app.sh || { echo "builder/try/app.sh is another one now" >&2; exit 1; }
{
  sed "/^$until_made/,\$d" builder/try/app.sh
  cat <<'SAID'
[ ! -d "$made/$name/.git" ] || mv "$made/$name/.git" "$(mktemp -d)"
jq -n --arg path "$path" --arg text "$text" --argjson grows "${grows:-0}" '{$path, $text, $grows, also: $ARGS.positional}' \
  --args "${also[@]}" > "$made/$name.json"
SAID
} > make.sh
making=()
for name in "$@"; do
  bash make.sh "$name" > "$name.log" 2>&1 &
  making+=("$!")
done
failed=0
for i in "${!making[@]}"; do
  name=${*:$((i + 1)):1}
  if wait "${making[$i]}"; then mv "work/$name" "work/$name.json" "$folder/"
  else echo "== $name could not be made" >&2; tail -n 30 "$name.log" >&2; failed=1; fi
done
exit "$failed"
