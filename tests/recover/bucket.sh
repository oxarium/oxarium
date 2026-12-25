#!/usr/bin/env bash
# The bucket of the recover gate: Garage, the build that oxarium-install uses for --local-s3 (version and
# checksum read from the release's installer), one node on the runner's loopback. Both machines reach it as
# http://10.0.2.2:3900, as they reach this run's registry. Throwaway: it lives as long as the runner.
#
#   tests/recover/bucket.sh WORKDIR INSTALLER
# Writes WORKDIR/bucket/ (Garage's files) and WORKDIR/bucket.env (0600: the bucket and its key, for the
# machines and for the aws CLI here).
set -euo pipefail
work=${1:?usage: bucket.sh WORKDIR INSTALLER}
installer=${2:?usage: bucket.sh WORKDIR INSTALLER}
cd "$work"
umask 077
version=$(sed -n 's/^GARAGE_VERSION=//p' "$installer")
sum=$(sed -n 's/^GARAGE_SHA256=//p' "$installer")
[[ "$version" =~ ^[0-9.]+$ ]] && [[ "$sum" =~ ^[0-9a-f]{64}$ ]] || { echo "no Garage version in $installer" >&2; exit 1; }
mkdir -p bucket/meta bucket/data
curl -fsSL --retry 10 --retry-max-time 900 --retry-all-errors -o bucket/garage "https://garagehq.deuxfleurs.fr/_releases/v$version/x86_64-unknown-linux-musl/garage"
echo "$sum  bucket/garage" | sha256sum -c --quiet -
chmod 0700 bucket/garage
openssl rand -hex 32 > bucket/rpc_secret
openssl rand -base64 32 > bucket/admin_token
cat > bucket/garage.toml <<TOML
metadata_dir = "$work/bucket/meta"
data_dir = "$work/bucket/data"
db_engine = "sqlite"
replication_factor = 1
rpc_bind_addr = "127.0.0.1:3901"
rpc_public_addr = "127.0.0.1:3901"
rpc_secret_file = "$work/bucket/rpc_secret"

[s3_api]
s3_region = "garage"
api_bind_addr = "127.0.0.1:3900"

[admin]
api_bind_addr = "127.0.0.1:3903"
admin_token_file = "$work/bucket/admin_token"
TOML
garage() { bucket/garage -c bucket/garage.toml "$@"; }
garage server > bucket/garage.log 2>&1 &
echo $! > bucket/garage.pid
for _ in $(seq 1 30); do garage status >/dev/null 2>&1 && break; sleep 1; done
node=$(garage node id -q) && node=${node%%@*}
[[ "$node" =~ ^[0-9a-f]{16,}$ ]] || { echo "cannot read Garage's node id" >&2; tail -20 bucket/garage.log >&2; exit 1; }
garage layout assign -z runner -c 10G "$node" >/dev/null
garage layout apply --version 1 >/dev/null
garage bucket create recover >/dev/null
out=$(garage key create recover)
id=$(awk '/^Key ID:/ {print $3}' <<<"$out")
secret=$(awk '/^Secret key:/ {print $3}' <<<"$out")
out=""
[[ "$id" =~ ^GK[0-9a-f]+$ ]] && [[ "$secret" =~ ^[0-9a-f]{32,}$ ]] || { echo "cannot read the key Garage made" >&2; exit 1; }
garage bucket allow --read --write recover --key recover >/dev/null
{
  echo "OXARIUM_S3_ENDPOINT=http://10.0.2.2:3900"
  echo "OXARIUM_S3_REGION=garage"
  echo "OXARIUM_S3_BUCKET=recover"
  echo "OXARIUM_S3_ACCESS_KEY_ID=$id"
  echo "OXARIUM_S3_PATH_STYLE=true"
} > bucket.env
printf '%s' "$secret" > bucket.secret
echo "bucket recover on Garage $version, 127.0.0.1:3900 (10.0.2.2:3900 from the machines)"
