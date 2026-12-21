#!/usr/bin/env bash
# deputy's program for its pool of virtual machines (CU_VM_COUNT, CU_VM_COMMAND), for machines in Hyper-V on a
# Windows host. The runtime runs it in its container as start-vm.example.sh describes: start-vm NUMBER, from 1; the
# last line printed is the machine's address and, after a space, its Windows Tools URL; any other exit code than 0
# is a failure that the runtime logs and tries again later; it has 600 s.
# Copy it to runtime/data/start-vm, make it executable and set CU_VM_COMMAND=/app/data/start-vm.
#
# On the host (Windows 10/11 Pro or Enterprise, or Windows Server, with Hyper-V), done once:
# - OpenSSH Server running, and an account in the groups Administrators or Hyper-V Administrators that accepts the
#   key below (for an administrator, in C:\ProgramData\ssh\administrators_authorized_keys).
# - A machine set up once and shut down: Windows installed, Windows Tools installed, and the account in
#   CU_VM_USERNAME signed in once. Machine vm-N is a copy of it (Export-VM, then Import-VM -Copy -GenerateNewId),
#   on a virtual switch the runtime can reach (an external switch puts each on the network with its own address),
#   with a checkpoint named clean taken while it is off: Checkpoint-VM -Name vm-N -SnapshotName clean.
# If deputy runs in Docker Desktop on that same host, host=host.docker.internal reaches it.
set -euo pipefail

number=$1
[[ $number =~ ^[1-9][0-9]*$ ]] || { echo "not a machine's number: $number"; exit 2; }
host=vm-host.example.test              # the Windows host
login=deputy                           # its account that may run Hyper-V
key=/app/data/start-vm.key             # a private key that host accepts, readable by the runtime only
known=/app/data/start-vm.known_hosts   # the host's key, kept from the first connection
tools_token=TOKEN tools_pin=PIN        # the clean machine's Windows Tools URL is https://TOKEN@address:8767/PIN

name=vm-$number

# The machine is turned off, not shut down, as what is on it is thrown away, and goes back to its clean checkpoint.
# One start of a machine at a time on the host: a start the runtime gave up on may still be running there when the
# next one comes, which then waits for it. It prints the machine's IPv4 address once Hyper-V reports one.
script=$(cat <<PS
\$ErrorActionPreference = 'Stop'
\$lock = New-Object Threading.Mutex(\$false, 'Global\\deputy-$name')
try { [void]\$lock.WaitOne() } catch [Threading.AbandonedMutexException] {}
try {
  Stop-VM -Name $name -TurnOff -Force -WarningAction SilentlyContinue
  Restore-VMCheckpoint -VMName $name -Name clean -Confirm:\$false
  Start-VM -Name $name
} finally { \$lock.ReleaseMutex() }
\$until = (Get-Date).AddSeconds(300)
while ((Get-Date) -lt \$until) {
  \$ip = (Get-VMNetworkAdapter -VMName $name).IPAddresses | Where-Object { \$_ -match '^[0-9.]+\$' -and \$_ -notlike '169.254.*' } | Select-Object -First 1
  if (\$ip) { \$ip; break }
  Start-Sleep -Seconds 2
}
PS
)
address=$(ssh -i "$key" -o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new \
  -o UserKnownHostsFile="$known" "$login@$host" \
  powershell -NoProfile -NonInteractive -EncodedCommand "$(printf '%s' "$script" | iconv -t UTF-16LE | base64 -w 0)")
address=$(printf '%s' "$address" | tr -d '\r' | tail -n 1)
[[ $address =~ ^[0-9]+(\.[0-9]+){3}$ ]] || { echo "$name was started but its address is unknown: $address"; exit 1; }

# Started once Windows answers a Remote Desktop connection request, which the next user's connection needs. Ends
# before the runtime's 600 s do, counted from when this program began, so that its last line reaches the log.
answers='exec 3<>"/dev/tcp/$0/3389"; printf "\x03\x00\x00\x13\x0e\xe0\x00\x00\x00\x00\x00\x01\x00\x08\x00\x03\x00\x00\x00" >&3
  [ "$(head -c 2 <&3 | od -An -tx1 | tr -d " \n")" = 0300 ]'
while (( SECONDS < 570 )); do
  if timeout 5 bash -c "$answers" "$address" 2>/dev/null; then
    echo "$address:3389 https://$tools_token@$address:8767/$tools_pin"
    exit 0
  fi
  sleep 2
done
echo "$name was started from its clean checkpoint but Remote Desktop at $address did not answer in time"
exit 1
