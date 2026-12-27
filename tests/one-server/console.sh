#!/usr/bin/env bash
# The console in the runner's Chrome, on the installed server: `first-hour` (first-hour.mjs), the first
# hour of somebody who has just installed it, `pages` (console.mjs), every page the console links to, or
# `first-line` (console.mjs), the site's Logs page until its first line. And `supabase`
# (supabase.mjs): a page of the site's app that uses the project's API with supabase-js, sign-in and data.
# And `hosted` (hosted.mjs): the workspace's own sign-in and account pages, as a visitor of the app sees them.
# Results in console/PART/.
#
#   tests/one-server/console.sh WORKDIR REPO_ROOT first-hour|pages|first-line|supabase|hosted
#   env: DOMAIN, CONSOLE, PUBLIC_ADDRESS, ADMIN_EMAIL; for supabase and hosted also SSH_KEY and MAIL_DIR
set -euo pipefail
work=${1:?usage: console.sh WORKDIR REPO_ROOT first-hour|pages|first-line|supabase|hosted}
repo=${2:?usage: console.sh WORKDIR REPO_ROOT first-hour|pages|first-line|supabase|hosted}
part=${3:?usage: console.sh WORKDIR REPO_ROOT first-hour|pages|first-line|supabase|hosted}
cd "$work"
# playwright-core: the version of the dashboard's own browser tests; it drives the Chrome that the runner
# has. supabase-js: the version of the control plane's conformance test.
[ -d browser/node_modules/playwright-core ] ||
  npm install --prefix browser --no-save --no-audit --no-fund --ignore-scripts --loglevel=error \
    playwright-core@1.66.0 @supabase/supabase-js@2.121.0 >/dev/null
export ADMIN_PASSWORD_FILE="$work/admin-password" TOTP_SECRET_FILE="$work/totp-secret" BROWSER_DIR="$work/browser"
if [ "$part" = first-hour ]; then
  oxa=$(find parts/cli -type f -name 'oxa-*-x86_64-unknown-linux-musl' | head -n 1)
  [ -n "$oxa" ] || { echo "no oxa in parts/cli" >&2; exit 1; }
  rm -rf laptop
  OXA="$work/$oxa" APP_DIR="$repo/tests/one-server/first-hour-app" CA="$work/ca.pem" LAPTOP_DIR="$work/laptop" \
    node "$repo/tests/one-server/first-hour.mjs" "console/$part"
elif [ "$part" = first-line ]; then
  LOGS_PROJECT=$(jq -r .project state.json) node "$repo/tests/one-server/console.mjs" "$part" "console/$part"
elif [ "$part" = supabase ]; then
  CA="$work/ca.pem" node "$repo/tests/one-server/supabase.mjs" state.json "console/$part"
elif [ "$part" = hosted ]; then
  CA="$work/ca.pem" node "$repo/tests/one-server/hosted.mjs" state.json "console/$part"
else
  node "$repo/tests/one-server/console.mjs" "$part" "console/$part"
fi
