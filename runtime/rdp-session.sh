#!/usr/bin/env bash
# One RDP session on a virtual display of its own, started by the runtime when it connects a desktop (desktops.py)
# and detached from it, so the session outlives the server that started it, as the eval's second server needs.
# Usage: rdp-session FOLDER HOST USER [DOMAIN], the password as the first line on stdin: never in an argument, which
# `ps` would show. FOLDER holds what other processes read: the display, the keyboard pipe and a refused sign-in.
set -euo pipefail

folder=$1 host=$2 user=$3 domain=${4:-}
IFS= read -r password || true
width=1280 height=800
pipe="$folder/keyboard"
signin_failed="$folder/rdp-signin-failed"  # computers/rdp.py reports it as the desktop's status
rdp_log="$folder/rdp-attempt.log"

# Held while the session lives: a process that can lock it knows the session is gone.
exec 9>"$folder/session.lock"
flock -n 9 || { echo "a session already runs in $folder" >&2; exit 1; }
rm -f "$signin_failed" "$folder/display"

# Xvfb picks a display no other session uses and writes its number. It listens on no socket file, only on the
# container's abstract socket: /tmp/.X11-unix is shared with the Linux desktop, which must not reach this session.
# Xvfb only moves the pointer once a window is mapped; xfreerdp's window always is while connected.
# -noreset: Xvfb would otherwise reset the keymap below once its last client disconnects.
Xvfb -displayfd 3 -screen 0 "${width}x${height}x24" -nolisten tcp -nolisten unix -noreset 3>"$folder/display.number" &
until [ -s "$folder/display.number" ]; do sleep 0.05; done
export DISPLAY=":$(tr -dc 0-9 <"$folder/display.number")"
until xdotool getdisplaygeometry >/dev/null 2>&1; do sleep 0.2; done
# FreeRDP's Unicode input (unicode:on below, which its text pipe needs) sends a key whose keysym has text as that
# text: Tab, Escape, Backspace and Delete would reach Windows as characters (U+0009, U+001B, U+0008, U+007F) that move
# no focus, close nothing and delete nothing.
# Their keys get keysyms without text, so their scancodes go through; computers/rdp.py names them so (KEYSYMS).
python -c '
from Xlib import XK, display
XK.load_keysym_group("xkb")
d = display.Display()
for code, name in ((23, "ISO_Left_Tab"), (9, "Cancel"), (22, "Execute"), (119, "Select")):
    d.change_keyboard_mapping(code, [[XK.string_to_keysym(name)] * 2])
d.sync()
'
echo "$DISPLAY" >"$folder/display"

# The arguments go on stdin, one per line, so the password is in no process's command line.
args="/v:$host
/u:$user
/p:$password
/size:${width}x${height}
/bpp:24
/gfx:AVC444
/cert:tofu,deny
+clipboard
-wallpaper
/log-level:WARN
/wm-class:rdp-session
/kbd:layout:0x00000409,lang:0x0409,pipe:$pipe,unicode:on"
[[ -n "$domain" ]] && args+=$'\n'"/d:$domain"

# Keep the session open, sized to the virtual display; reconnect if it drops. This loop is the only reconnect:
# with FreeRDP's own, its window stays up while it retries, so a lost session looks connected.
while true; do
  # FreeRDP creates the keyboard pipe and fails if it exists, as after a killed xfreerdp.
  rm -f "$pipe" "$folder/rdp-unreached"
  xfreerdp3 /args-from:stdin <<<"$args" 2>&1 | tee "$rdp_log" >&2 || true
  # Windows refused the sign-in: every retry is another failed sign-in, and enough of them lock the account. The
  # log names the refusal; the exit code does not tell it from a crash (134 is also an abort).
  if error=$(grep -oEm1 "ERRCONNECT_(LOGON_FAILURE|WRONG_PASSWORD|ACCOUNT_(LOCKED_OUT|DISABLED))" "$rdp_log"); then
    echo "RDP sign-in failed ($error); not retrying: check the computer's user and password" >&2
    echo "$error" >"$signin_failed"
    break
  fi
  # Did not reach it: computers/rdp.py says why while it waits to try again.
  grep -oEm1 "ERRCONNECT_[A-Z_]+" "$rdp_log" >"$folder/rdp-unreached" || rm -f "$folder/rdp-unreached"
  echo "RDP session ended; reconnecting in 5s" >&2
  sleep 5
done
# Signed in nowhere: the display stays, so the page still shows the session's last screen until disconnected.
wait
