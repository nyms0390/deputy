# A small Linux desktop for the agent: a virtual display shared with the runtime through a volume, a window manager
# with plain frames and a dock of three apps, Chromium, a terminal and a file manager, with fonts for Chinese.
FROM node:24-slim AS browser-tools
# The browser tools' MCP server, whole in its one package. The Windows Tools host runs the same version.
RUN cd /tmp && npm pack chrome-devtools-mcp@1.10.1 \
    && echo "012cbcf6e832d4f6709dad0c21d7bef17089e94adee9cf33179d15ea0a9adf2b  chrome-devtools-mcp-1.10.1.tgz" | sha256sum -c \
    && mkdir /browser && tar -xzf chrome-devtools-mcp-1.10.1.tgz -C /browser --strip-components=1

FROM debian:trixie-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        xvfb openbox tint2 lxterminal pcmanfm chromium hsetroot x11-utils x11-xserver-utils xauth papirus-icon-theme librsvg2-common picom wmctrl procps python3 \
        fonts-noto-core fonts-noto-cjk dbus-x11 ca-certificates \
        at-spi2-core dbus-bin gir1.2-atspi-2.0 python3-gi python3-xlib \
    && rm -rf /var/lib/apt/lists/* /usr/share/icons/Papirus-Dark /usr/share/icons/Papirus-Light /usr/share/icons/ePapirus* \
    && useradd --create-home --shell /bin/bash desktop

# Chromium's own sandbox needs privileges the container does not have; the container is its sandbox, so Chromium need
# not warn of the flag on every window. A container stopped with Chromium open is no crash to offer restoring from.
# It tells assistive tools of its windows and pages from the start (serve.py's elements), not only once one asks.
# The browser tools (serve.py) drive it through its DevTools port, which only this container's own loopback has.
ENV CHROMIUM_PORT=9222
RUN echo 'export ACCESSIBILITY_ENABLED=1 CHROMIUM_FLAGS="$CHROMIUM_FLAGS --no-sandbox --disable-dev-shm-usage --no-first-run --hide-crash-restore-bubble --force-renderer-accessibility --remote-debugging-port=$CHROMIUM_PORT"' \
        > /etc/chromium.d/container \
    && mkdir -p /etc/chromium/policies/managed \
    && echo '{"CommandLineFlagSecurityWarningsEnabled": false}' > /etc/chromium/policies/managed/container.json

# Plain window frames (openbox-theme), the title in a larger regular face, no window icon and no minimize button (a
# window is brought back from the dock); a new window opens in the middle of the screen.
COPY openbox-theme /usr/share/themes/Plain/openbox-3/themerc
RUN sed -i -e 's|<name>Clearlooks</name>|<name>Plain</name>|' -e 's|<titleLayout>NLIMC</titleLayout>|<titleLayout>LMC</titleLayout>|' \
        -e 's|<size>8</size>|<size>10</size>|g' -e 's|<weight>bold</weight>|<weight>normal</weight>|g' \
        -e 's|^</applications>|<application type="normal"><position force="no"><x>center</x><y>center</y></position></application></applications>|' \
        /etc/xdg/openbox/rc.xml

ENV LANG=C.UTF-8 DISPLAY=:99
COPY tint2rc /etc/xdg/tint2/tint2rc
COPY picom.conf /etc/xdg/picom.conf
COPY browser.desktop terminal.desktop files.desktop /usr/local/share/applications/
COPY open-app /usr/local/bin/open-app
# The apps' own looks: the icons and font of the desktop, a dark terminal, a tidy file manager (home/).
COPY --chown=desktop:desktop home/ /home/desktop/
RUN install -d -o desktop -g desktop /home/desktop/Documents /home/desktop/Downloads
COPY --from=browser-tools /usr/local/bin/node /usr/local/bin/node
COPY --from=browser-tools /browser /usr/local/lib/desktop/browser
COPY serve.py /usr/local/lib/desktop/serve.py
COPY start.sh /usr/local/bin/start-desktop
CMD ["start-desktop"]
