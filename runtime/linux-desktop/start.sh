#!/usr/bin/env bash
# The display $DISPLAY names (:99 unless set, so a second desktop beside the first takes another) on the shared socket
# folder, then the desktop's own programs, run as the user "desktop". The display takes connections only through that
# folder, which no one but the runtime shares.
set -euo pipefail

number=${DISPLAY#:}
mkdir -p /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix
rm -f "/tmp/.X$number-lock" "/tmp/.X11-unix/X$number"  # left by a container that stopped
Xvfb ":$number" -screen 0 1280x800x24 -nolisten tcp -ac &
until [ -S "/tmp/.X11-unix/X$number" ]; do sleep 0.1; done

# The window manager, then a plain backdrop (once the window manager has painted its own), the compositor and, drawn
# through it, the dock; the apps open from the dock.
su desktop -s /bin/bash -c "cd ~; export DISPLAY=:$number; openbox &
  until xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | grep -q \"window id\"; do sleep 0.1; done
  hsetroot -solid \"#d9dee5\" && picom --config /etc/xdg/picom.conf --daemon && tint2 &"
wait
