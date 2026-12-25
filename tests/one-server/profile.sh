#!/usr/bin/env bash
# Which functions of the control plane's program run, for oxarium/backend's release/hot-functions.txt: with
# a backend built with profile_generate (its release dry run on a branch other than main), each process of
# that program writes a profile when it stops.
#
#   tests/one-server/profile.sh WORKDIR start       before the install: where they may write
#   tests/one-server/profile.sh WORKDIR mark NAME   what the control plane ran until now goes to profile/NAME:
#                                                   it starts anew, and the next mark holds only what comes
#   tests/one-server/profile.sh WORKDIR collect     after the traffic: the rest goes to profile/rest, what the
#                                                   other processes ran (the server's own storage, the
#                                                   platform's own backup) to profile/others; the services are
#                                                   put back as they were
set -euo pipefail
work=${1:?usage: profile.sh WORKDIR start|mark NAME|collect}
cd "$work"
ssh_opts=(-i key -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR)
# The commands are written here and run on the machine: expanding them on this side is meant.
# shellcheck disable=SC2029
vm() { ssh "${ssh_opts[@]}" debian@127.0.0.1 "$@"; }
dir=/var/lib/oxarium-profile
units=(oxarium-backend oxarium-storage oxarium-platform-backup)

# The profiles that the control plane has written so far go to a folder of their own.
keep_as() {
	vm "sudo sh -c 'install -d $dir/$1 && find $dir -maxdepth 1 -name \"oxarium-backend-*.profraw\" -exec mv -t $dir/$1 {} +'"
}

case ${2:?usage: profile.sh WORKDIR start|mark NAME|collect} in
start)
	# The service users do not exist yet: a sticky directory anyone may write to, on this test machine
	# only. %b: the machine's start, as process ids come again after the next one. %%p: systemd's escape
	# for the profile runtime's %p (the process id).
	vm "sudo install -d -m 1777 $dir"
	for unit in "${units[@]}"; do
		vm "sudo install -d /etc/systemd/system/$unit.service.d &&
		  printf '[Service]\nEnvironment=LLVM_PROFILE_FILE=$dir/$unit-%%b-%%%%p.profraw\nReadWritePaths=$dir\n' |
		    sudo tee /etc/systemd/system/$unit.service.d/profile.conf"
	done
	vm 'sudo systemctl daemon-reload'
	;;
mark)
	name=${3:?usage: profile.sh WORKDIR mark NAME}
	[[ "$name" =~ ^[a-z]+$ ]] || { echo "not a name: $name" >&2; exit 64; }
	# The profile is written at exit: a stop by SIGTERM, within the unit's TimeoutStopSec. systemd holds
	# the sockets meanwhile, so that no request is refused.
	vm 'sudo systemctl restart oxarium-backend'
	keep_as "$name"
	;;
collect)
	vm 'sudo systemctl stop oxarium-backend'
	# Its socket too: the next upload would start it again. A server without a storage of its own has none.
	vm 'sudo systemctl stop oxarium-storage.socket oxarium-storage.service' || true
	keep_as rest
	vm "sudo sh -c 'install -d $dir/others && find $dir -maxdepth 1 -name \"*.profraw\" -exec mv -t $dir/others {} +'"
	mkdir -p profile
	vm "sudo tar -C $dir -cf - ." | tar -C profile -xf -
	for unit in "${units[@]}"; do
		vm "sudo rm /etc/systemd/system/$unit.service.d/profile.conf && sudo rmdir --ignore-fail-on-non-empty /etc/systemd/system/$unit.service.d"
	done
	vm "sudo find $dir -name '*.profraw' -delete && sudo find $dir -type d -empty -delete && sudo systemctl daemon-reload &&
	  { sudo systemctl start oxarium-storage.socket || true; } && sudo systemctl restart oxarium-backend"
	find profile -name '*.profraw' -size +0 -printf '%s %P\n' | sort -k2
	compgen -G 'profile/rest/*.profraw' >/dev/null || {
		echo "::error::the control plane wrote no profile (was its binary built with profile_generate?)"
		exit 1
	}
	;;
*)
	echo "usage: profile.sh WORKDIR start|mark NAME|collect" >&2
	exit 64
	;;
esac
