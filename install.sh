#!/bin/sh
# Answers are assigned by ask/choose through eval, which shellcheck cannot follow.
# shellcheck disable=SC2154
# Oxarium installer: the whole platform on one Linux server.
#
#   curl -fsSL https://github.com/oxarium/oxarium/releases/latest/download/install.sh | sudo sh
#
# Asks a few questions (domain and admin account required; mail, object storage, sign-in with
# GitHub/Google, Telegram and analytics can be skipped and set later), then installs. The same
# script upgrades, shows the status and uninstalls:
#
#   sh install.sh [install] [--version V | --from DIR] [--yes] [-- <oxarium-install options>]
#   sh install.sh upgrade   [--version V | --from DIR] [--no-backup] [--yes]
#   sh install.sh status
#   sh install.sh uninstall [--purge] [--yes]
#   sh install.sh restore   [--version V | --from DIR] [--at TIME | --file OBJECT] [--yes] [-- <options>]
#
# --yes answers from the environment instead of asking (docs/install.md lists the variables:
# OXARIUM_DOMAIN, OXARIUM_ADMIN_EMAIL, OXARIUM_ADMIN_PASSWORD_FILE, ...). Secrets are read
# without echo, kept in 0600 files on a private tmpfs directory only while the install runs,
# and never put on a command line or printed. The release itself is unpacked in /var/tmp, in a
# directory that is removed when the script ends.
#
# Licensed under the Apache License, Version 2.0.

set -eu

RELEASES=${OXARIUM_RELEASES_URL:-https://github.com/oxarium/oxarium/releases}

# Everything runs from main(), at the end: a download cut short runs nothing.

die() { printf 'oxarium: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*" >&2; }
step() { printf '\n==> %s\n' "$*" >&2; }

WORK=""
BIG=""
TTY_STATE=""
cleanup() {
  if [ -n "$TTY_STATE" ]; then stty "$TTY_STATE" <&3 2>/dev/null || true; fi
  if [ -n "$WORK" ]; then rm -rf "$WORK"; fi
  if [ -n "$BIG" ]; then rm -rf "$BIG"; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

# A private working directory on tmpfs for the answers and secrets (they never touch the disk when
# /run is tmpfs). Small: /run is a fifth of the memory.
workdir() {
  [ -z "$WORK" ] || return 0
  umask 077
  WORK=$(mktemp -d /run/oxarium-setup.XXXXXX 2>/dev/null || mktemp -d)
  chmod 0700 "$WORK"
}
# The release on the disk: its package (about 55 MB) and content (about 150 MB) would take a 1 GB
# server's /run, and /tmp is in memory on many servers too. Made before get_release, whose command
# substitution cannot hand a directory back to cleanup.
BIG_ROOT=/var/tmp
BIG_NEED_MB=400
bigdir() {
  [ -z "$BIG" ] || return 0
  free=$(df -Pm "$BIG_ROOT" | awk 'NR == 2 {print $4}')
  [ "${free:-0}" -ge "$BIG_NEED_MB" ] || die "$BIG_ROOT needs $BIG_NEED_MB MiB free for the release (${free:-0} MiB)"
  BIG=$(umask 077 && mktemp -d "$BIG_ROOT/oxarium-install.XXXXXX") || die "cannot make a directory in $BIG_ROOT"
  chmod 0700 "$BIG"
}

# A server's first minutes, or GitHub's bad ones: an answer 5xx, a refused connection and a timeout are tried again.
https() { curl -fsSL --proto '=https' --tlsv1.2 --connect-timeout 20 --retry 5 --retry-delay 2 --retry-connrefused "$@"; }

fetch() { # url dest
  https -o "$2" "$1" || die "download failed: $1"
}

# --- the release ----------------------------------------------------------------

latest_version() {
  # The "latest" page redirects to .../tag/v<version>: no API, no rate limit.
  url=$(https -I -o /dev/null -w '%{url_effective}' "$RELEASES/latest") ||
    die "cannot reach $RELEASES"
  v=${url##*/tag/v}
  if [ "$v" = "$url" ] || ! valid_version "$v"; then die "cannot tell the latest release from $url"; fi
  printf '%s' "$v"
}
valid_version() { case "$1" in "" | *[!0-9A-Za-z.+_-]*) return 1 ;; esac; }

# Prints the directory of the unpacked, checked release.
get_release() { # version from
  if [ -n "$2" ]; then
    [ -f "$2/selfhost/oxarium-install" ] || die "$2 is not an Oxarium release (no selfhost/oxarium-install)"
    (cd "$2" && pwd)
    return
  fi
  v=$1
  [ -n "$v" ] || v=$(latest_version)
  valid_version "$v" || die "bad version: $v"
  [ -n "$BIG" ] || die "internal: no directory for the release"
  name="oxarium-$v-linux-amd64.tar.gz"
  say "Downloading Oxarium $v"
  fetch "$RELEASES/download/v$v/SHA256SUMS" "$BIG/SHA256SUMS"
  fetch "$RELEASES/download/v$v/$name" "$BIG/$name"
  line=$(grep " $name\$" "$BIG/SHA256SUMS" | head -n 1) || true
  [ -n "$line" ] || die "SHA256SUMS of $v does not list $name"
  (cd "$BIG" && printf '%s\n' "$line" | sha256sum -c --quiet -) >/dev/null 2>&1 ||
    die "checksum mismatch for $name: not installed"
  mkdir "$BIG/release"
  tar -C "$BIG/release" -xzf "$BIG/$name" --strip-components=1 --no-same-owner
  rm -f "$BIG/$name" "$BIG/SHA256SUMS"
  printf '%s' "$BIG/release"
}

# --- questions --------------------------------------------------------------------

INTERACTIVE=true
tty_open() {
  if [ "$INTERACTIVE" = true ]; then
    # Under `curl | sh` stdin is the script: questions go to the terminal itself.
    if [ -r /dev/tty ] && [ -w /dev/tty ] && (exec 3</dev/tty) 2>/dev/null; then
      exec 3</dev/tty 4>/dev/tty
    else
      die "no terminal to ask on: run it from a terminal, or answer with --yes and the OXARIUM_* variables (docs/install.md)"
    fi
  fi
}
out() { printf '%s' "$*" >&4; }
outln() { printf '%s\n' "$*" >&4; }

ask() { # var prompt default
  while :; do
    if [ -n "$3" ]; then out "$2 [$3]: "; else out "$2: "; fi
    IFS= read -r a <&3 || die "no answer (input closed)"
    [ -n "$a" ] || a=$3
    case "$a" in *[[:cntrl:]]*) outln "  One line, please." ; continue ;; esac
    eval "$1=\$a"
    return 0
  done
}
ask_required() { # var prompt default
  while :; do
    ask "$1" "$2" "$3"
    eval "[ -n \"\$$1\" ]" && return 0
    outln "  This one is required."
  done
}
yes_no() { # prompt default(y|n)
  while :; do
    if [ "$2" = y ]; then out "$1 [Y/n]: "; else out "$1 [y/N]: "; fi
    IFS= read -r a <&3 || die "no answer (input closed)"
    [ -n "$a" ] || a=$2
    case "$a" in [Yy] | [Yy][Ee][Ss]) return 0 ;; [Nn] | [Nn][Oo]) return 1 ;; esac
  done
}
choose() { # var prompt default options... (numbered)
  var=$1 prompt=$2 def=$3; shift 3
  while :; do
    outln "$prompt"
    i=1; for o in "$@"; do outln "  $i) $o"; i=$((i + 1)); done
    out "Choose [${def}]: "
    IFS= read -r a <&3 || die "no answer (input closed)"
    [ -n "$a" ] || a=$def
    case "$a" in *[!0-9]* | "") continue ;; esac
    if [ "$a" -ge 1 ] && [ "$a" -le $# ]; then eval "$var=\$a"; return 0; fi
  done
}
# Reads a secret without echo straight into a 0600 file; never into a variable that is printed.
ask_secret() { # file prompt [confirm]
  while :; do
    # Echo goes off before the prompt shows: an answer typed or pasted early is not echoed.
    TTY_STATE=$(stty -g <&3); stty -echo <&3
    out "$2: "
    IFS= read -r s <&3 || s=""
    stty "$TTY_STATE" <&3; TTY_STATE=""; outln ""
    [ -n "$s" ] || { outln "  This one is required."; continue; }
    case "$s" in *[[:cntrl:]]*) outln "  No control characters, please."; continue ;; esac
    if [ "${3:-}" = confirm ]; then
      TTY_STATE=$(stty -g <&3); stty -echo <&3
      out "Again: "
      IFS= read -r s2 <&3 || s2=""
      stty "$TTY_STATE" <&3; TTY_STATE=""; outln ""
      [ "$s" = "$s2" ] || { outln "  They differ; once more."; s2=""; continue; }
      s2=""
    fi
    (umask 077; printf '%s\n' "$s" > "$1")
    s=""
    return 0
  done
}

# The last label of a name begins with a letter; an address is none.
valid_domain() { printf '%s' "$1" | grep -Eq '^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]([a-z0-9-]*[a-z0-9])?$'; }
# An IPv4 address has no names below it. sslip.io answers every name in front of 203-0-113-5.sslip.io
# with 203.0.113.5. Anything else comes back as it is, in small letters.
as_domain() {
  if printf '%s' "$1" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$'; then
    printf '%s.sslip.io' "$1" | sed 's/\./-/; s/\./-/; s/\./-/'
  else
    printf '%s' "$1" | tr '[:upper:]' '[:lower:]'
  fi
}
valid_email() { printf '%s' "$1" | grep -Eq '^[^@[:space:],]+@[^@[:space:],]+\.[^@[:space:],]+$'; }

# Percent-encodes a value for a URL's user or password part.
urlencode() {
  LC_ALL=C
  s=$1 r=""
  while [ -n "$s" ]; do
    c=${s%"${s#?}"}; s=${s#?}
    case "$c" in
      [A-Za-z0-9._~-]) r="$r$c" ;;
      *) r="$r$(printf '%%%02X' "'$c")" ;;
    esac
  done
  printf '%s' "$r"
}

# The address this server goes out with, if it is a public one; empty behind address translation.
public_ipv4() {
  a=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n 1)
  case "$a" in
    10.* | 127.* | 169.254.* | 192.168.* | 172.1[6-9].* | 172.2[0-9].* | 172.3[01].*) ;;
    100.6[4-9].* | 100.[7-9][0-9].* | 100.1[01][0-9].* | 100.12[0-7].*) ;;
    *) printf '%s' "$a" ;;
  esac
}

# Which addresses the server's names point at, against this server's own addresses.
dns_check() { # domain
  own=$(ip -o addr show scope global 2>/dev/null | awk '{sub("/.*", "", $4); print $4}' | tr '\n' ' ')
  probe=check-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')
  bad=0 proxied=0 mixed=0 v6=0
  for h in "console.$1" "$probe.apps.$1" "$probe.auth.$1"; do
    got=$(getent ahosts "$h" 2>/dev/null | awk '{print $1}' | sort -u | tr '\n' ' ')
    shown=$(printf '%s' "$h" | sed "s/^$probe\./*./")
    if [ -z "$got" ]; then
      outln "  $shown: no DNS record"; bad=1
    else
      match=no stranger=no line=""
      for a in $got; do
        case "$a" in *:*) v6=1 ;; esac
        case " $own " in
          *" $a "*) match=yes line="$line $a (this server)" ;;
          *) stranger=yes line="$line $a" ;;
        esac
      done
      outln "  $shown ->$line"
      if [ $match = no ]; then bad=2; elif [ $stranger = yes ]; then mixed=1; fi
      case " $got" in
        *" 104."1[6-9].* | *" 104.2"[0-7].* | *" 172.6"[4-9].* | *" 172.7"[01].* | *" 188.114."* | *" 2606:4700:"*) proxied=1 ;;
      esac
    fi
  done
  if [ $proxied = 1 ]; then
    outln "  That is Cloudflare's proxy. Set these records to 'DNS only' (the grey cloud): its free"
    outln "  certificate covers one level of names, not *.apps.$1 and *.auth.$1."
  elif [ $bad = 1 ]; then
    outln "  Add DNS records for console.$1, *.apps.$1 and *.auth.$1 pointing at this server."
    outln "  You can install now; certificates are issued once the names resolve."
  elif [ $bad = 2 ]; then
    outln "  These addresses are not this server's own (${own% }). Fine behind NAT or a load balancer"
    outln "  that forwards 80 and 443 here; otherwise fix the records."
  elif [ $mixed = 1 ]; then
    outln "  Some lead to another machine too: remove those records, or visitors and Let's Encrypt go there."
  fi
  [ $v6 = 0 ] || [ $proxied = 1 ] || outln "  Oxarium answers on IPv4 only for now: leave AAAA records out."
}

# --- install ------------------------------------------------------------------------

# Answers become oxarium-install options; secrets become files in $WORK.
ARGS_FILE=""
arg() { for x in "$@"; do printf '%s\n' "$x" >> "$ARGS_FILE"; done; }

secret_env() { # name-of-file-var target prompt-for-error
  eval "f=\${$1:-}"
  [ -n "$f" ] || die "$3: set $1 (a file holding it)"
  [ -r "$f" ] || die "$1: cannot read $f"
  cp "$f" "$2" && chmod 0600 "$2"
}

questions() {
  say ""
  say "Oxarium setup. Required: a domain and the admin account. Everything else can be skipped"
  say "and set later with 'oxa settings' or in /etc/oxarium/backend.env."

  # Domain.
  outln ""; outln "-- Domain --"
  outln "The console is served at console.<domain>, apps at <name>.apps.<domain>,"
  outln "sign-in pages at <workspace>.auth.<domain>. Another domain later means installing again."
  offer=${OXARIUM_DOMAIN:-}
  if [ -z "$offer" ]; then
    offer=$(as_domain "$(public_ipv4)")
    if [ -n "$offer" ]; then
      outln "None yet? For a try press Enter: $offer leads here without a DNS record."
    else
      outln "None yet? For a try type the server's public address, e.g. 203.0.113.5."
    fi
  fi
  while :; do
    ask_required typed "Domain (e.g. example.com)" "$offer"
    domain=$(as_domain "$typed")
    valid_domain "$domain" && break
    outln "  That is not a DNS name."
  done
  case "$typed" in *[!0-9.]*) ;; *) outln "  An address has no names below it, so this server is $domain, which leads to $typed." ;; esac
  dns_check "$domain"

  # Certificates.
  outln ""; outln "-- HTTPS certificates --"
  choose tls_choice "How should the console and apps get certificates?" 1 \
    "Let's Encrypt (ports 80 and 443 reachable from the internet; you accept its terms)" \
    "My own certificate (a wildcard for console, *.apps and *.auth)" \
    "Self-signed only (testing, private networks)"
  case "$tls_choice" in
    1) arg --tls self-signed
       while :; do ask_required acme "Email for Let's Encrypt notices" "${OXARIUM_ACME_EMAIL:-}"; valid_email "$acme" && break; outln "  Not an email address."; done
       arg --acme-email "$acme" ;;
    2) while :; do ask_required cert "Certificate chain file (PEM)" "${OXARIUM_TLS_CERT:-}"; [ -r "$cert" ] && break; outln "  Cannot read $cert."; done
       while :; do ask_required key "Private key file (PEM)" "${OXARIUM_TLS_KEY:-}"; [ -r "$key" ] && break; outln "  Cannot read $key."; done
       arg --tls-cert "$cert" --tls-key "$key"
       if yes_no "Get Let's Encrypt certificates for your apps' custom domains?" y; then
         while :; do ask_required acme "Email for Let's Encrypt notices" "${OXARIUM_ACME_EMAIL:-}"; valid_email "$acme" && break; outln "  Not an email address."; done
         arg --acme-email "$acme"
       fi ;;
    3) arg --tls self-signed ;;
  esac

  # Admin.
  outln ""; outln "-- Admin account (owner of the first workspace and of this server) --"
  while :; do ask_required admin_email "Email" "${OXARIUM_ADMIN_EMAIL:-}"; valid_email "$admin_email" && break; outln "  Not an email address."; done
  ask_required admin_name "Your name" "${OXARIUM_ADMIN_NAME:-}"
  while :; do
    ask_secret "$WORK/admin-password" "Password (at least 10 characters; not shown)" confirm
    [ "$(head -n 1 "$WORK/admin-password" | tr -d '\n' | wc -m)" -ge 10 ] && break
    outln "  At least 10 characters, please."
  done
  def_ws="$admin_name's workspace"
  ask_required workspace "Name of the first workspace" "${OXARIUM_WORKSPACE_NAME:-$def_ws}"
  arg --admin-email "$admin_email" --admin-name "$admin_name" --admin-password-file "$WORK/admin-password" --workspace-name "$workspace"
  SUMMARY_ADMIN=$admin_email

  # Mail.
  outln ""; outln "-- Mail (sign-in codes, invitations, alerts) --"
  SUMMARY_MAIL=skipped
  if yes_no "Set up an SMTP server now?" n; then
    ask_required smtp_host "SMTP host" "${OXARIUM_SMTP_HOST:-}"
    while :; do ask_required smtp_port "Port (465 = TLS, 587 = STARTTLS)" "${OXARIUM_SMTP_PORT:-587}"; case "$smtp_port" in *[!0-9]*) ;; *) break ;; esac; done
    ask smtp_user "User (empty: none)" "${OXARIUM_SMTP_USER:-}"
    userinfo=""
    if [ -n "$smtp_user" ]; then
      ask_secret "$WORK/smtp-password" "Password (not shown)"
      userinfo="$(urlencode "$smtp_user"):$(urlencode "$(head -n 1 "$WORK/smtp-password")")@"
      rm -f "$WORK/smtp-password"
    fi
    scheme=smtp; [ "$smtp_port" = 465 ] && scheme=smtps
    (umask 077; printf '%s://%s%s:%s\n' "$scheme" "$userinfo" "$smtp_host" "$smtp_port" > "$WORK/smtp-url")
    userinfo=""
    while :; do ask_required mail_from "From address (e.g. Oxarium <no-reply@$domain>)" "${OXARIUM_MAIL_FROM:-Oxarium <no-reply@$domain>}"; printf '%s' "$mail_from" | grep -q '@' && break; done
    arg --smtp-url-file "$WORK/smtp-url" --mail-from "$mail_from"
    SUMMARY_MAIL="$smtp_host:$smtp_port"
  fi

  # Object storage.
  outln ""; outln "-- Object storage (database backups, WAL archive, point-in-time restore) --"
  choose s3_choice "Where should backups go?" 1 \
    "An S3-compatible bucket (Cloudflare R2, AWS S3, Backblaze B2, Wasabi, ...)" \
    "On this server (Garage): backups work, but they are lost with this server's disk" \
    "Skip: no backups (add a bucket later)"
  SUMMARY_S3=skipped
  if [ "$s3_choice" = 1 ]; then
    ask_required s3_endpoint "Endpoint URL (e.g. https://<account>.r2.cloudflarestorage.com)" "${OXARIUM_S3_ENDPOINT:-}"
    ask_required s3_region "Region" "${OXARIUM_S3_REGION:-auto}"
    ask_required s3_bucket "Bucket" "${OXARIUM_S3_BUCKET:-}"
    ask_required s3_key "Access key id" "${OXARIUM_S3_ACCESS_KEY_ID:-}"
    ask_secret "$WORK/s3-secret" "Secret access key (not shown)"
    ask s3_prefix "Prefix inside the bucket (empty: none; e.g. oxarium/)" "${OXARIUM_S3_PREFIX:-}"
    arg --s3-endpoint "$s3_endpoint" --s3-region "$s3_region" --s3-bucket "$s3_bucket" \
      --s3-access-key-id "$s3_key" --s3-secret-access-key-file "$WORK/s3-secret"
    [ -z "$s3_prefix" ] || arg --s3-prefix "$s3_prefix"
    if yes_no "Path-style addressing (MinIO, Garage, Ceph; not R2 or AWS)?" n; then arg --s3-path-style; fi
    SUMMARY_S3="$s3_bucket at $s3_endpoint"
  elif [ "$s3_choice" = 2 ]; then
    arg --local-s3
    SUMMARY_S3="Garage on this server (copy backups off it, or move to a bucket elsewhere later)"
  else
    outln "  Without object storage your databases have no backups, WAL archive or restore."
  fi

  # Optional extras.
  outln ""; outln "-- Optional --"
  SUMMARY_OAUTH=skipped
  if yes_no "Let people sign in to the console with GitHub or Google?" n; then
    SUMMARY_OAUTH=""
    if yes_no "  GitHub (create an OAuth app; callback https://console.$domain/v1/auth/oauth/github/callback)?" n; then
      ask_required gh_id "  GitHub client id" "${OXARIUM_GITHUB_OAUTH_CLIENT_ID:-}"
      ask_secret "$WORK/github-secret" "  GitHub client secret (not shown)"
      arg --github-oauth-client-id "$gh_id" --github-oauth-client-secret-file "$WORK/github-secret"
      SUMMARY_OAUTH="GitHub"
    fi
    if yes_no "  Google (OAuth client; redirect https://console.$domain/v1/auth/oauth/google/callback)?" n; then
      ask_required google_id "  Google client id" "${OXARIUM_GOOGLE_OAUTH_CLIENT_ID:-}"
      ask_secret "$WORK/google-secret" "  Google client secret (not shown)"
      arg --google-oauth-client-id "$google_id" --google-oauth-client-secret-file "$WORK/google-secret"
      SUMMARY_OAUTH="${SUMMARY_OAUTH:+$SUMMARY_OAUTH, }Google"
    fi
    [ -n "$SUMMARY_OAUTH" ] || SUMMARY_OAUTH=skipped
  fi
  SUMMARY_TG=skipped
  if yes_no "Send alerts by Telegram (a bot you made with @BotFather)?" n; then
    while :; do
      ask_secret "$WORK/telegram-token" "  Bot token (not shown)"
      head -n 1 "$WORK/telegram-token" | grep -Eq '^[0-9]+:[A-Za-z0-9_-]+$' && break
      outln "  That does not look like a bot token (digits:letters)."
    done
    ask_required tg_user "  Bot username (without @)" "${OXARIUM_TELEGRAM_BOT_USERNAME:-}"
    arg --telegram-bot-token-file "$WORK/telegram-token" --telegram-bot-username "${tg_user#@}"
    SUMMARY_TG="@${tg_user#@}"
  fi
  choose an_choice "Web analytics for your apps:" 1 \
    "Embedded: visitors, pages, referrers; no raw events kept (inside the backend, a few MiB)" \
    "Full: also explorer, funnels, retention, countries and devices (one more service, ~50 MiB)" \
    "Off"
  case "$an_choice" in 1) analytics=embedded ;; 2) analytics=full ;; 3) analytics=off ;; esac
  arg --analytics "$analytics"

  # Summary.
  outln ""; outln "-- Summary --"
  outln "  Console:    https://console.$domain"
  outln "  Apps:       https://<name>.apps.$domain"
  case "$tls_choice" in 1) tls_text="Let's Encrypt" ;; 2) tls_text="your certificate" ;; *) tls_text=self-signed ;; esac
  outln "  TLS:        $tls_text"
  outln "  Admin:      $SUMMARY_ADMIN (password set)"
  outln "  Mail:       $SUMMARY_MAIL"
  outln "  Backups:    $SUMMARY_S3"
  outln "  Sign-in:    $SUMMARY_OAUTH"
  outln "  Telegram:   $SUMMARY_TG"
  outln "  Analytics:  $analytics"
  yes_no "Install now?" y || die "nothing installed"
}

# --yes: the same answers from the environment.
answers_from_env() {
  domain=$(as_domain "${OXARIUM_DOMAIN:-}")
  valid_domain "$domain" || die "set OXARIUM_DOMAIN to your domain (e.g. example.com), or for a try to the server's address"
  case "${OXARIUM_TLS:-letsencrypt}" in
    letsencrypt) valid_email "${OXARIUM_ACME_EMAIL:-}" || die "Let's Encrypt needs OXARIUM_ACME_EMAIL (or OXARIUM_TLS=self-signed|files)"
                 arg --tls self-signed --acme-email "$OXARIUM_ACME_EMAIL" ;;
    files) arg --tls-cert "${OXARIUM_TLS_CERT:?set OXARIUM_TLS_CERT}" --tls-key "${OXARIUM_TLS_KEY:?set OXARIUM_TLS_KEY}"
           [ -z "${OXARIUM_ACME_EMAIL:-}" ] || arg --acme-email "$OXARIUM_ACME_EMAIL" ;;
    self-signed) arg --tls self-signed ;;
    *) die "OXARIUM_TLS is letsencrypt, files or self-signed" ;;
  esac
  if [ -n "${OXARIUM_ADMIN_EMAIL:-}" ]; then
    valid_email "$OXARIUM_ADMIN_EMAIL" || die "OXARIUM_ADMIN_EMAIL is not an email address"
    secret_env OXARIUM_ADMIN_PASSWORD_FILE "$WORK/admin-password" "the admin password"
    arg --admin-email "$OXARIUM_ADMIN_EMAIL" --admin-name "${OXARIUM_ADMIN_NAME:?set OXARIUM_ADMIN_NAME}" \
      --admin-password-file "$WORK/admin-password"
    [ -z "${OXARIUM_WORKSPACE_NAME:-}" ] || arg --workspace-name "$OXARIUM_WORKSPACE_NAME"
  else
    say "No OXARIUM_ADMIN_EMAIL: the install prints a one-time setup link for the admin account."
  fi
  if [ -n "${OXARIUM_SMTP_URL_FILE:-}" ]; then
    secret_env OXARIUM_SMTP_URL_FILE "$WORK/smtp-url" "the SMTP URL"
    arg --smtp-url-file "$WORK/smtp-url" --mail-from "${OXARIUM_MAIL_FROM:?set OXARIUM_MAIL_FROM}"
  fi
  if [ "${OXARIUM_S3:-}" = local ]; then
    [ -z "${OXARIUM_S3_ENDPOINT:-}" ] || die "OXARIUM_S3=local or OXARIUM_S3_ENDPOINT, not both"
    arg --local-s3
  elif [ -n "${OXARIUM_S3_ENDPOINT:-}" ]; then
    secret_env OXARIUM_S3_SECRET_ACCESS_KEY_FILE "$WORK/s3-secret" "the S3 secret key"
    arg --s3-endpoint "$OXARIUM_S3_ENDPOINT" --s3-region "${OXARIUM_S3_REGION:-auto}" \
      --s3-bucket "${OXARIUM_S3_BUCKET:?set OXARIUM_S3_BUCKET}" \
      --s3-access-key-id "${OXARIUM_S3_ACCESS_KEY_ID:?set OXARIUM_S3_ACCESS_KEY_ID}" \
      --s3-secret-access-key-file "$WORK/s3-secret"
    [ -z "${OXARIUM_S3_PREFIX:-}" ] || arg --s3-prefix "$OXARIUM_S3_PREFIX"
    case "${OXARIUM_S3_PATH_STYLE:-false}" in true | 1) arg --s3-path-style ;; esac
  else
    say "No OXARIUM_S3_ENDPOINT (or OXARIUM_S3=local): databases get no backups."
  fi
  if [ -n "${OXARIUM_GITHUB_OAUTH_CLIENT_ID:-}" ]; then
    secret_env OXARIUM_GITHUB_OAUTH_CLIENT_SECRET_FILE "$WORK/github-secret" "the GitHub client secret"
    arg --github-oauth-client-id "$OXARIUM_GITHUB_OAUTH_CLIENT_ID" --github-oauth-client-secret-file "$WORK/github-secret"
  fi
  if [ -n "${OXARIUM_GOOGLE_OAUTH_CLIENT_ID:-}" ]; then
    secret_env OXARIUM_GOOGLE_OAUTH_CLIENT_SECRET_FILE "$WORK/google-secret" "the Google client secret"
    arg --google-oauth-client-id "$OXARIUM_GOOGLE_OAUTH_CLIENT_ID" --google-oauth-client-secret-file "$WORK/google-secret"
  fi
  if [ -n "${OXARIUM_TELEGRAM_BOT_TOKEN_FILE:-}" ]; then
    secret_env OXARIUM_TELEGRAM_BOT_TOKEN_FILE "$WORK/telegram-token" "the Telegram bot token"
    arg --telegram-bot-token-file "$WORK/telegram-token" \
      --telegram-bot-username "${OXARIUM_TELEGRAM_BOT_USERNAME:?set OXARIUM_TELEGRAM_BOT_USERNAME}"
  fi
  arg --analytics "${OXARIUM_ANALYTICS:-embedded}"
}

# Quick checks before the download (oxarium-install checks everything again).
precheck() {
  [ "$(id -u)" = 0 ] || die "run as root: curl -fsSL .../install.sh | sudo sh"
  [ "$(uname -s)" = Linux ] || die "Linux only"
  [ "$(uname -m)" = x86_64 ] || die "x86_64 only for now"
  # A container shares its host's kernel, which keeps the networks, firewall and sandboxes to itself.
  kind=$(systemd-detect-virt --container 2>/dev/null) || kind=none
  [ "$kind" = none ] ||
    die "this server is a container ($kind) without a kernel of its own. Oxarium needs a virtual machine (KVM) or hardware"
  [ -d /run/systemd/system ] || die "systemd is required"
  command -v apt-get >/dev/null || die "Debian or Ubuntu is required (apt-get)"
  for c in curl tar sha256sum bash; do command -v "$c" >/dev/null || die "$c is required"; done
  mem=$(awk '/^MemTotal:/ {print int($2 / 1024)}' /proc/meminfo)
  [ "$mem" -ge 900 ] || die "at least 900 MiB of memory is required ($mem MiB here)"
  [ ! -e /opt/oxarium/current ] || die "Oxarium is already installed here: use 'sh install.sh upgrade'"
  # Its own containerd (the marker) may be left from an install cut short.
  [ -f /etc/oxarium/.installed-containerd ] || for u in docker containerd k3s kubelet; do
    ! systemctl cat "$u.service" >/dev/null 2>&1 ||
      die "this server already runs containers ($u.service). Oxarium brings its own containerd and would break them: use a server of its own"
  done
}

# The release's own checks of this server (ports, firewall, networks): before anybody types an
# answer. A release before 0.1.0-rc.3 has them only inside its install.
check_server() { # release [restore]
  grep -q '^  preflight)' "$1/selfhost/oxarium-install" || return 0
  bash "$1/selfhost/oxarium-install" preflight ${2:+"$2"}
}

cmd_install() {
  version="" from=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --version) version=${2:?--version needs a value}; shift 2 ;;
      --from) from=${2:?--from needs a value}; shift 2 ;;
      --yes | -y) INTERACTIVE=false; shift ;;
      --) shift; break ;;
      *) die "unknown option: $1 (oxarium-install options go after --)" ;;
    esac
  done
  precheck
  workdir
  ARGS_FILE="$WORK/args"; : > "$ARGS_FILE"
  tty_open
  [ "$INTERACTIVE" = true ] || answers_from_env
  step "Getting the release"
  [ -n "$from" ] || bigdir
  rel=$(get_release "$version" "$from")
  check_server "$rel"
  [ "$INTERACTIVE" = false ] || questions
  arg --domain "$domain" --from "$rel"
  # Unattended: the recovery key is not printed into a log, the installer names the command.
  if [ "$INTERACTIVE" = false ] && knows_backup "$rel"; then arg --yes; fi
  for x in "$@"; do arg "$x"; done
  step "Installing (a few minutes: packages, container runtime, database, edge)"
  start=$(date +%s)
  # One argument per line: values with spaces stay whole, nothing goes through eval.
  set --
  while IFS= read -r x; do set -- "$@" "$x"; done < "$ARGS_FILE"
  bash "$rel/selfhost/oxarium-install" install "$@"
  say ""
  say "Installed in $(( $(date +%s) - start )) s. Health:"
  /usr/local/sbin/oxarium-install status >&2 || true
}

# self-host.md "Getting a server back": the bucket and the recovery key bring the whole platform
# back on a fresh server. oxarium-install opens the backup before it changes anything.
cmd_restore() {
  version="" from="" at="" file=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --version) version=${2:?--version needs a value}; shift 2 ;;
      --from) from=${2:?--from needs a value}; shift 2 ;;
      --at) at=${2:?--at needs a time}; shift 2 ;;
      --file) file=${2:?--file needs a file}; shift 2 ;;
      --yes | -y) INTERACTIVE=false; shift ;;
      --) shift; break ;;
      *) die "unknown option: $1 (oxarium-install options go after --)" ;;
    esac
  done
  precheck
  workdir
  ARGS_FILE="$WORK/args"; : > "$ARGS_FILE"
  tty_open
  step "Getting the release"
  [ -n "$from" ] || bigdir
  rel=$(get_release "$version" "$from")
  knows_backup "$rel" || die "this release has no restore: give --version 0.1.0-rc.3 or newer"
  check_server "$rel" restore
  if [ "$INTERACTIVE" = true ]; then
    outln ""; outln "-- Restore Oxarium from its backup --"
    ask_secret "$WORK/recovery.key" "Recovery key (OXR1-..., not shown)"
    if [ -z "$file" ]; then
      ask_required s3_endpoint "Bucket endpoint URL" "${OXARIUM_S3_ENDPOINT:-}"
      ask_required s3_region "Region" "${OXARIUM_S3_REGION:-auto}"
      ask_required s3_bucket "Bucket" "${OXARIUM_S3_BUCKET:-}"
      ask_required s3_key "Access key id" "${OXARIUM_S3_ACCESS_KEY_ID:-}"
      ask_secret "$WORK/s3-secret" "Secret access key (not shown)"
      ask s3_prefix "Prefix inside the bucket (empty: none)" "${OXARIUM_S3_PREFIX:-}"
      arg --s3-endpoint "$s3_endpoint" --s3-region "$s3_region" --s3-bucket "$s3_bucket" \
        --s3-access-key-id "$s3_key" --s3-secret-access-key-file "$WORK/s3-secret"
      [ -z "$s3_prefix" ] || arg --s3-prefix "$s3_prefix"
      if yes_no "Path-style addressing (MinIO, Garage, Ceph; not R2 or AWS)?" n; then arg --s3-path-style; fi
    fi
  else
    secret_env OXARIUM_RECOVERY_KEY_FILE "$WORK/recovery.key" "the recovery key"
    if [ -n "${OXARIUM_S3_ENDPOINT:-}" ]; then
      secret_env OXARIUM_S3_SECRET_ACCESS_KEY_FILE "$WORK/s3-secret" "the S3 secret key"
      arg --s3-endpoint "$OXARIUM_S3_ENDPOINT" --s3-region "${OXARIUM_S3_REGION:-auto}" \
        --s3-bucket "${OXARIUM_S3_BUCKET:?set OXARIUM_S3_BUCKET}" \
        --s3-access-key-id "${OXARIUM_S3_ACCESS_KEY_ID:?set OXARIUM_S3_ACCESS_KEY_ID}" \
        --s3-secret-access-key-file "$WORK/s3-secret"
      [ -z "${OXARIUM_S3_PREFIX:-}" ] || arg --s3-prefix "$OXARIUM_S3_PREFIX"
      case "${OXARIUM_S3_PATH_STYLE:-false}" in true | 1) arg --s3-path-style ;; esac
    else
      [ -n "$file" ] || die "set OXARIUM_S3_ENDPOINT (and the other OXARIUM_S3_* of the bucket), or give --file"
    fi
    arg --yes
  fi
  arg --recovery-key-file "$WORK/recovery.key"
  [ -z "$at" ] || arg --at "$at"
  [ -z "$file" ] || arg --file "$file"
  arg --from "$rel"
  for x in "$@"; do arg "$x"; done
  step "Restoring (the backup is opened first; nothing changes before it is whole)"
  start=$(date +%s)
  set --
  while IFS= read -r x; do set -- "$@" "$x"; done < "$ARGS_FILE"
  bash "$rel/selfhost/oxarium-install" restore "$@"
  say ""
  say "Restored in $(( $(date +%s) - start )) s. Health:"
  /usr/local/sbin/oxarium-install status >&2 || true
}

# A release whose installer has the platform backup (0.1.0-rc.2 has not): it takes --yes and
# --no-backup.
knows_backup() { grep -q 'cmd_recovery_key' "$1/selfhost/oxarium-install"; }

cmd_upgrade() {
  version="" from="" no_backup=false
  while [ $# -gt 0 ]; do
    case "$1" in
      --version) version=${2:?--version needs a value}; shift 2 ;;
      --from) from=${2:?--from needs a value}; shift 2 ;;
      --no-backup) no_backup=true; shift ;;
      --yes | -y) INTERACTIVE=false; shift ;;
      *) die "unknown option: $1" ;;
    esac
  done
  [ "$(id -u)" = 0 ] || die "run as root"
  [ -e /opt/oxarium/current ] || die "Oxarium is not installed here (sh install.sh installs it)"
  workdir
  [ -n "$from" ] || bigdir
  rel=$(get_release "$version" "$from")
  # The new release's own installer: it knows what the new release needs (the first upgrade of a
  # server from before the platform backup gets the recovery key and its first backup from it).
  set -- upgrade --from "$rel"
  if knows_backup "$rel"; then
    ! $no_backup || set -- "$@" --no-backup
    [ "$INTERACTIVE" = true ] || set -- "$@" --yes
  else
    ! $no_backup || die "release at $rel has no platform backup: leave out --no-backup"
  fi
  bash "$rel/selfhost/oxarium-install" "$@"
}

cmd_uninstall() {
  purge=false
  while [ $# -gt 0 ]; do
    case "$1" in
      --purge) purge=true; shift ;;
      --yes | -y) INTERACTIVE=false; shift ;;
      *) die "unknown option: $1" ;;
    esac
  done
  [ "$(id -u)" = 0 ] || die "run as root"
  [ -x /usr/local/sbin/oxarium-install ] || die "Oxarium is not installed here"
  tty_open
  if [ "$INTERACTIVE" = true ]; then
    if $purge; then
      outln "This removes Oxarium AND its data: the control-plane database, settings and secrets,"
      outln "every app and database on this server. Object storage is not touched."
      if [ -f /etc/oxarium/recovery.key ]; then
        outln "The recovery key goes too: without it nobody can open the platform's backups in the bucket."
        outln "Keep it first: sudo oxarium-install recovery-key"
      fi
      ask confirm "Type 'delete everything' to go on" ""
      [ "$confirm" = "delete everything" ] || die "nothing removed"
    else
      outln "This removes Oxarium and stops every app and database on this server."
      outln "Kept: the control-plane database, /etc/oxarium and data directories (uninstall --purge removes them)."
      yes_no "Uninstall?" n || die "nothing removed"
    fi
  fi
  if $purge; then /usr/local/sbin/oxarium-install uninstall --purge; else /usr/local/sbin/oxarium-install uninstall; fi
}

main() {
  cmd=install
  case "${1:-}" in
    install | upgrade | status | uninstall | restore) cmd=$1; shift ;;
    -h | --help) sed -n '4,23p' "$0" 2>/dev/null || say "See https://github.com/oxarium/oxarium"; exit 0 ;;
  esac
  case "$cmd" in
    install) cmd_install "$@" ;;
    upgrade) cmd_upgrade "$@" ;;
    status) [ -x /usr/local/sbin/oxarium-install ] || die "Oxarium is not installed here"; /usr/local/sbin/oxarium-install status ;;
    uninstall) cmd_uninstall "$@" ;;
    restore) cmd_restore "$@" ;;
  esac
}

main "$@"
