#!/usr/bin/env bash
# deputy reset command: run by the runtime, in its container, when another user takes a shared computer after it was
# released, before they connect or their task acts. Usage: reset-vm ID ADDRESS NAME, the computer as it is saved.
# Exit code 0: the computer is reset (the reset script is then not run on it); 3: not one of mine, leave it to the
# reset script; anything else: it failed, and what this printed is shown as the cause. The runtime gives it 300 s.
# Copy it to runtime/data/reset-vm, make it executable and set CU_RESET_COMMAND=/app/data/reset-vm.
#
# This one puts back the clean disk of a Windows virtual machine that runs as a container (QEMU in Docker, its disk in
# a storage folder) on a Docker host reached over SSH. On that host, each machine's storage folder is $root/<container>
# and $root/clean is the folder of a machine that was set up once (Windows installed, Windows Tools installed, the
# saved account signed in once) and then shut down. A computer is one of these when it is saved under its container's
# name as its id.
set -euo pipefail

id=$1 address=$2
machines="win-1 win-2"                 # the containers' names, which are the computers' ids
host=deputy@vm-host.example.test       # the Docker host
key=/app/data/reset-vm.key             # a private key that host accepts, readable by the runtime only
known=/app/data/reset-vm.known_hosts   # the host's key, kept from the first connection
root=/srv/vms

[[ " $machines " == *" $id "* ]] || exit 3

# The disk is thrown away, so the machine is not shut down first. A copy that shares blocks (XFS, Btrfs) takes
# seconds; a full one takes as long as the disk is big.
ssh -i "$key" -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$known" \
  "$host" "set -e; docker stop -t 0 $id >/dev/null; rm -rf $root/$id; cp -a --reflink=auto $root/clean $root/$id; docker start $id >/dev/null"

# Back once Remote Desktop answers, which the next user's connection needs.
rdp=${address%%:*} port=3389
[[ $address == *:* ]] && port=${address##*:}
for _ in $(seq 120); do
  if timeout 2 bash -c "exec 3<>/dev/tcp/$rdp/$port" 2>/dev/null; then exit 0; fi
  sleep 2
done
echo "$id was started from its clean disk but Remote Desktop at $address did not answer in 4 min"
exit 1
