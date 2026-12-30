#!/usr/bin/env bash
# The display $DISPLAY names (:99 unless set; compose sets auto, below) on the socket folder
# it shares with the runtime, then the desktop's own programs, run as the user "desktop". Other desktops may share that
# folder too, so the display takes only root (the runtime, and this script) and this desktop's own user, who has a user
# id of its own for that (2000 + the display's number), so that no other desktop's user is this one. Displays go from :0
# to :99, as the ids 2000 to 2099 are the ones whose files go when the desktop starts afresh (afresh, below).
#
# The desktop starts afresh when the runtime asks, for the next user of a desktop shared between users: every program
# of the user "desktop" ends, its files go wherever it could write them, its home goes back to what the image had,
# then its programs start again; the display stays up. The runtime asks by writing a token to
# fresh-<display number>.want in the socket folder, and this answers with the same token in fresh-<display number>.done
# once the desktop is up again. Both are root's alone to read and write, so the user "desktop" can neither answer nor
# learn the token.
#
# The runtime copies files in and out, runs commands and drives the browser through desktop-<display number>.sock in
# the socket folder, which serve.py serves as the user "desktop" and only root can open.
#
# DISPLAY=auto takes the first display from :91 to :98 that no other desktop on the socket folder has, for the machines
# of a pool, which are told apart by their display alone (start-vm.linux.example.sh); :99 stays outside them. A display
# is a desktop's for as long as it runs: it holds a lock on it, in a folder of the socket folder that is root's alone.
set -euo pipefail

[[ $DISPLAY =~ ^(auto|:(0|[1-9][0-9]?))$ ]] || { echo "not auto or a display from :0 to :99: $DISPLAY" >&2; exit 1; }

sockets=/tmp/.X11-unix
mkdir -p "$sockets" && chmod 1777 "$sockets"
locks=$sockets/.displays
# Made once and never removed, as desktops starting at the same time each take their display in it; one that is not
# root's (made by a user before any desktop was up) is moved aside instead.
mkdir -m 700 "$locks" 2> /dev/null || true
if [ -L "$locks" ] || [ ! -d "$locks" ] || [ "$(stat -c %u "$locks")" != 0 ]; then
  mv -T "$locks" "$(mktemp -u "$sockets/.displays-not-root.XXXXXX")" && mkdir -m 700 "$locks"
fi
take() { exec 9> "$locks/$1" && flock -n 9; }  # held by this script (fd 9) until it ends; its programs don't get it
if [ "$DISPLAY" = auto ]; then
  for candidate in 91 92 93 94 95 96 97 98; do take "$candidate" && number=$candidate && break; done
  [ -n "${number:-}" ] || { echo "every display from :91 to :98 is another desktop's" >&2; exit 1; }
else
  number=${DISPLAY#:}
  take "$number" || { echo "display :$number is another desktop's" >&2; exit 1; }
fi
export DISPLAY=:$number
want=$sockets/fresh-$number.want
done=$sockets/fresh-$number.done
home=/home/desktop
clean=/var/lib/desktop/home  # the home as the image has it, kept from this container's first start, root's alone
uid=$((2000 + number))

if [ "$(id -u desktop)" != "$uid" ]; then
  groupmod -g "$uid" desktop && usermod -u "$uid" -g "$uid" desktop && chown -R desktop:desktop "$home"
fi
install -d -m 700 "${clean%/*}"
[ -d "$clean" ] || { rm -rf "$clean.new" && cp -a "$home" "$clean.new" && mv "$clean.new" "$clean"; }
chown -R desktop:desktop "$clean"  # a copy from before the user id changed

# The socket is made in root's own folder and then moved to its name, over whatever a user or a container that stopped
# left there, so that no one can take the name first.
serve() {
  local made=$locks/desktop-$number.sock
  rm -f "$made"
  python3 -I /usr/local/lib/desktop/serve.py "$made" desktop 9>&- &
  server=$!
  until [ -S "$made" ]; do kill -0 "$server" 2> /dev/null || return 1; sleep 0.1; done
  until mv -fT "$made" "$sockets/desktop-$number.sock" 2> /dev/null; do rm -rf "$sockets/desktop-$number.sock"; done
}

# The display admits holders of a cookie that only root has, and, by who they are, root and this desktop's user.
rm -f "/tmp/.X$number-lock" "$sockets/X$number"  # left by a container that stopped
cookie=/root/.Xauthority-$number
rm -f "$cookie" && xauth -q -f "$cookie" add ":$number" . "$(mcookie)"
Xvfb ":$number" -screen 0 1280x800x24 -nolisten tcp -auth "$cookie" -noreset 9>&- &  # keeps its access list when no one is connected
xvfb=$!
# Its socket is root's: one a user made meanwhile is not the display (Xvfb then ends, and so does this).
until [ -S "$sockets/X$number" ] && [ "$(stat -c %u "$sockets/X$number")" = 0 ]; do
  kill -0 "$xvfb" 2> /dev/null || { echo "the display :$number did not start" >&2; exit 1; }
  sleep 0.1
done
until XAUTHORITY=$cookie DISPLAY=":$number" xhost +si:localuser:root +si:localuser:desktop > /dev/null 2>&1; do
  sleep 0.1
done

# Everything of the user "desktop" goes: its programs (killed until none is left, as one may start another meanwhile),
# its files wherever it could write them, its home as the image has it again, and what its programs set on the display
# (the window manager's mark, cut buffers, X resources, where the bus of what programs tell of their elements was).
# Whether it all went; a desktop that did not is not answered for, and is put back again at the next request.
afresh() {
  while pgrep -u desktop > /dev/null; do pkill -KILL -u desktop || true; sleep 0.1; done
  # Its files first, which may be what filled the disk, also those of the user id it had on another display before
  # this container started again (2000 to 2099). In the socket folder, which other desktops' users write to as well,
  # only what it put there itself, as a whole: rm does not follow links inside.
  { find / -xdev \( -path /proc -o -path "$home" -o -path "${clean%/*}" -o -path "$sockets" \) -prune \
      -o -uid +1999 -uid -2100 -print0
    find /tmp /var/tmp /run /dev/shm /dev/mqueue -mindepth 1 -path "$sockets" -prune -o -uid +1999 -uid -2100 -print0 \
      2> /dev/null; } | xargs -0r rm -rf \
    || true  # a folder this system lacks, or a file gone meanwhile
  find "$sockets" -mindepth 1 -maxdepth 1 -user desktop -exec rm -rf {} + || true
  rm -rf "$home" && cp -a "$clean" "$home" || return 1
  for property in _NET_SUPPORTING_WM_CHECK RESOURCE_MANAGER AT_SPI_BUS CUT_BUFFER{0..7}; do
    DISPLAY=":$number" xprop -root -remove "$property" || true
  done
}

# The window manager, then a plain backdrop (once the window manager has painted its own), the compositor and, drawn
# through it, the dock; the apps open from the dock. Before them, the bus on which programs tell of their elements:
# Chromium looks for it only as it opens. Returns once the window manager is up.
desktop() {
  su desktop -s /bin/bash -c "cd ~; export DISPLAY=:$number
    timeout 10 dbus-send --session --print-reply --dest=org.a11y.Bus /org/a11y/bus org.a11y.Bus.GetAddress > /dev/null
    openbox &
    until xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | grep -q \"window id\"; do sleep 0.1; done
    hsetroot -solid \"#d9dee5\" && picom --config /etc/xdg/picom.conf --daemon && tint2 &" 9>&- &
  until DISPLAY=":$number" xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | grep -q "window id"; do sleep 0.1; done
}

# A request only counts from root, as a file of its own: not a link, not the user's.
asked() {
  [ -f "$want" ] && [ ! -L "$want" ] && [ "$(stat -c %u "$want")" = 0 ] && cat "$want"
}

afresh || true  # a container started again keeps its last user's files
desktop || true
serve || echo "the desktop's files and commands are not served" >&2  # only now: afresh ends every command
while kill -0 "$xvfb" 2> /dev/null; do
  kill -0 "$server" 2> /dev/null || serve || true
  token=$(asked || true)
  if [ -n "$token" ] && [ "$token" != "$(cat "$done" 2> /dev/null || true)" ] && afresh && desktop; then
    answer=$(mktemp "$sockets/.fresh-$number.XXXXXX")
    printf '%s' "$token" > "$answer" && rm -rf "$done" && mv -fT "$answer" "$done" || rm -f "$answer"
  fi
  sleep 0.5
done
