#!/usr/bin/env bash
# deputy's program for its pool of virtual machines (CU_VM_COUNT, CU_VM_COMMAND): run by the runtime, in its
# container, for each machine once and again whenever a user is done with it. Usage: start-vm NUMBER, from 1.
# It starts that machine from its clean disk, waits until Remote Desktop answers and prints, as its last line, the
# machine's address and, after a space, its Windows Tools URL. Any other exit code than 0: it failed, what it printed
# goes to the runtime's log, and the runtime tries again later. The runtime gives it 600 s.
# Copy it to runtime/data/start-vm, make it executable and set CU_VM_COMMAND=/app/data/start-vm.
#
# This one is for Windows machines that run as containers (QEMU in Docker, the disk in a storage folder) on a Docker
# host reached over SSH. On that host, container vm-N keeps its storage in $root/vm-N, publishes Remote Desktop on port
# 13389+N and Windows Tools on 18767+N, and was created once (stopped is fine). $root/clean is the storage folder of
# a machine that was set up once and then shut down: Windows installed, Windows Tools installed, and the account in
# CU_VM_USERNAME signed in once. Every machine starts as a copy of it.
# Measured on one such host (NVMe, ext4, a 64 GB disk of which 15 GB is used): the copy 9 s, Windows up 12 s later.
set -euo pipefail

number=$1
[[ $number =~ ^[1-9][0-9]*$ ]] || { echo "not a machine's number: $number"; exit 2; }
host=vm-host.example.test              # the Docker host
login=deputy                           # its user, who may run docker
key=/app/data/start-vm.key             # a private key that host accepts, readable by the runtime only
known=/app/data/start-vm.known_hosts   # the host's key, kept from the first connection
root=/srv/vms
image=dockurr/windows                  # the machines' image, on the host already: its shell and cp do the copy
tools="TOKEN@$host:$((18767 + number))/PIN"   # the clean machine's Windows Tools URL after https://, at this machine's port

name=vm-$number rdp=$((13389 + number))

# The disk is thrown away, so the machine is not shut down first. The machines write their storage as root, so it is
# removed and copied in a container. A copy that shares blocks (XFS, Btrfs) takes seconds whatever the size; another
# copies what the disk has in use. One start of a machine at a time on the host: a start the runtime gave up on may
# still be copying there when the next one comes, which then waits for it.
ssh -i "$key" -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$known" \
  "$login@$host" "flock $root/$name.lock sh -c 'set -e; docker stop -t 0 $name >/dev/null; docker run --rm --entrypoint sh -v $root:/vms $image -c \"rm -rf /vms/$name && cp -a --sparse=always --reflink=auto /vms/clean /vms/$name\"; docker start $name >/dev/null'"

# Started once Windows answers a Remote Desktop connection request, which the next user's connection needs: the
# published port alone accepts connections as soon as the container is up. Ends before the runtime's 600 s do,
# counted from when this program began, so that its last line reaches the log.
answers='exec 3<>"/dev/tcp/$0/$1"; printf "\x03\x00\x00\x13\x0e\xe0\x00\x00\x00\x00\x00\x01\x00\x08\x00\x03\x00\x00\x00" >&3
  [ "$(head -c 2 <&3 | od -An -tx1 | tr -d " \n")" = 0300 ]'
while (( SECONDS < 570 )); do
  if timeout 5 bash -c "$answers" "$host" "$rdp" 2>/dev/null; then
    echo "$host:$rdp https://$tools"
    exit 0
  fi
  sleep 2
done
echo "$name was started from its clean disk but Remote Desktop at $host:$rdp did not answer in time"
exit 1
