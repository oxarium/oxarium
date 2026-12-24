#!/usr/bin/env bash
# The console in the runner's Chrome, on the installed server (console.mjs): `first`, what the admin
# does after the install, or `pages`, every page the console links to. Results in console/PART/.
#
#   tests/one-server/console.sh WORKDIR REPO_ROOT first|pages
#   env: DOMAIN, ADMIN_EMAIL
set -euo pipefail
work=${1:?usage: console.sh WORKDIR REPO_ROOT first|pages}
repo=${2:?usage: console.sh WORKDIR REPO_ROOT first|pages}
part=${3:?usage: console.sh WORKDIR REPO_ROOT first|pages}
cd "$work"
# The version of the dashboard's own browser tests; it drives the Chrome that the runner has.
[ -d browser/node_modules/playwright-core ] ||
  npm install --prefix browser --no-save --no-audit --no-fund --ignore-scripts --loglevel=error playwright-core@1.66.0 >/dev/null
ADMIN_PASSWORD_FILE="$work/admin-password" TOTP_SECRET_FILE="$work/totp-secret" BROWSER_DIR="$work/browser" \
  node "$repo/tests/one-server/console.mjs" "$part" "console/$part"
