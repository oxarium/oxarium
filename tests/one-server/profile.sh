#!/usr/bin/env bash
# Which functions of the control plane run, for oxarium/backend's release/hot-functions.txt: with a
# backend built with profile_generate (its release dry run on a branch other than main), the
# control plane writes a profile when it stops.
#
#   tests/one-server/profile.sh WORKDIR start     before the install: where it may write
#   tests/one-server/profile.sh WORKDIR collect   after the traffic: stop it, take the profile,
#                                                 put the service back as it was, start it again
set -euo pipefail
work=${1:?usage: profile.sh WORKDIR start|collect}
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }
dir=/var/lib/oxarium-profile
dropin=/etc/systemd/system/oxarium-backend.service.d

case ${2:?usage: profile.sh WORKDIR start|collect} in
start)
	# The service user does not exist yet: a sticky directory anyone may write to, on this test
	# machine only. %%p: systemd's escape for the profile runtime's %p (the process id).
	vm "sudo install -d -m 1777 $dir && sudo install -d $dropin &&
	  printf '[Service]\nEnvironment=LLVM_PROFILE_FILE=$dir/backend-%%%%p.profraw\nReadWritePaths=$dir\n' |
	    sudo tee $dropin/profile.conf >/dev/null && sudo systemctl daemon-reload && cat $dropin/profile.conf"
	;;
collect)
	# The profile is written at exit: a stop by SIGTERM, within the unit's TimeoutStopSec.
	vm 'sudo systemctl stop oxarium-backend'
	mkdir -p profile
	vm "sudo tar -C $dir -cf - ." | tar -C profile -xf -
	vm "sudo rm -rf $dir $dropin/profile.conf && sudo rmdir --ignore-fail-on-non-empty $dropin &&
	  sudo systemctl daemon-reload && sudo systemctl start oxarium-backend"
	ls -l profile
	compgen -G 'profile/*.profraw' >/dev/null || {
		echo "::error::the control plane wrote no profile (was its binary built with profile_generate?)"
		exit 1
	}
	;;
*)
	echo "usage: profile.sh WORKDIR start|collect" >&2
	exit 64
	;;
esac
