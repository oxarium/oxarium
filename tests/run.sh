#!/bin/sh
# Tests install.sh's questions, unattended mode and uninstall confirmation in a throwaway
# Debian container, against a stub release (nothing is really installed).
#
#   tests/run.sh
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
image=${TEST_IMAGE:-python:3.13-slim-trixie}
name=oxarium-installer-test-$$
docker run -d --rm --name "$name" --tmpfs /run:exec -v "$here:/src:ro" "$image" sleep 600 >/dev/null
trap 'docker rm -f "$name" >/dev/null 2>&1' EXIT
docker exec -i "$name" sh -s <<'EOF'
set -eu
apt-get -qq update >/dev/null && apt-get -qq install -y --no-install-recommends curl iproute2 >/dev/null
mkdir -p /run/systemd/system /rel/selfhost /out
cat > /rel/selfhost/oxarium-install <<'STUB'
#!/bin/bash
# Stub: records the arguments and every secret file handed over (mode, directory, content). Its
# checks of the server refuse while /out/refuse is there. A release that restores has a cmd_recovery_key,
# one that puts the console at an address takes --console-host, one with a storage of its own --own-storage.
case "$1" in
  preflight) echo "${2:-}" > /out/preflight
    [ ! -e /out/refuse ] || { echo "oxarium-install: port 80 is taken" >&2; exit 1; }; exit 0 ;;
esac
python3 - "$@" <<'PY'
import json, os, stat, sys
args = sys.argv[1:]
files = {}
for i, a in enumerate(args):
    if a.endswith("-file") and i + 1 < len(args):
        p = args[i + 1]
        files[a] = {"path": p, "mode": oct(stat.S_IMODE(os.stat(p).st_mode))[2:].zfill(4),
                    "dir_mode": oct(stat.S_IMODE(os.stat(os.path.dirname(p)).st_mode))[2:].zfill(4),
                    "content": open(p).read()}
json.dump({"args": args, "files": files}, open("/out/record.json", "w"))
PY
STUB
printf '#!/bin/sh\n[ "$1" = status ] && { echo "release: test"; exit 0; }\necho "$*" > /out/uninstalled\n' > /usr/local/sbin/oxarium-install
chmod 755 /rel/selfhost/oxarium-install /usr/local/sbin/oxarium-install
mkdir -p /old/selfhost && grep -v -e '--console-host' /rel/selfhost/oxarium-install > /old/selfhost/oxarium-install
EOF
rc=0
for t in container refused shortest names interactive unattended restore; do
  echo "--- $t"
  docker exec "$name" python3 /src/tests/drive.py "$t" || rc=1
done
echo "--- uninstall"
docker exec "$name" sh -c 'mkdir -p /opt/oxarium && ln -s x /opt/oxarium/current'
docker exec "$name" python3 /src/tests/drive.py uninstall || rc=1
exit $rc
