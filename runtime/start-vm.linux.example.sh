#!/usr/bin/env bash
# deputy's program for a pool of Linux desktops (CU_VM_COUNT, CU_VM_COMMAND, and no CU_VM_USERNAME): run by the
# runtime, in its container, for each machine once and again whenever a user is done with it. Usage: start-vm NUMBER,
# from 1. It prints machine N's X display; the runtime then has that desktop start afresh itself, as its image has it.
# Copy it to runtime/data/start-vm, make it executable and set CU_VM_COMMAND=/app/data/start-vm.
#
# Machine N is the Linux desktop on display :(90+N): compose's linux-vm service starts CU_VM_COUNT of them, each taking
# the first free display from :91 (up to 8), on the X socket folder it shares with the runtime.
set -euo pipefail

number=$1
[[ $number =~ ^[1-8]$ ]] || { echo "not a machine's number from 1 to 8: $number"; exit 2; }
display=":$((90 + number))"
socket=/tmp/.X11-unix/X${display#:}
# A desktop's display is root's; a desktop's user may have made one in the shared folder while this one was down.
[ -S "$socket" ] && [ "$(stat -c %u "$socket")" = 0 ] || { echo "no Linux desktop on display $display"; exit 1; }
echo "$display"
