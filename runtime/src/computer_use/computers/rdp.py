"""Control a Windows RDP session: FreeRDP draws it in a window on an X display, which X11Computer drives.

Text goes through FreeRDP's Unicode pipe; the rest is the X display's, with FreeRDP's own key names and pointer moves."""

import asyncio
import contextlib
import fcntl
import os
import stat
import termios
import time
from array import array
from pathlib import Path

from Xlib import XK, X

from computer_use.computers import ComputerError, Point, Status
from computer_use.computers.x11 import KEYSYMS as X11_KEYSYMS, X11Computer, moved

XK.load_keysym_group("xkb")  # ISO_Left_Tab, for Tab (KEYSYMS)

SESSION_CLASS = "rdp-session"  # the WM_CLASS rdp-session.sh gives xfreerdp's window

# Keysyms without text on these keys (rdp-session.sh): FreeRDP would send Escape, Tab, Backspace and Delete as
# characters.
KEYSYMS = {**X11_KEYSYMS, "esc": "Cancel", "tab": "ISO_Left_Tab", "backspace": "Execute", "delete": "Select"}

TEXT_TIMEOUT_SECONDS = 3
# FreeRDP reads the text pipe 63 bytes at a time; 15 characters never take more.
TEXT_CHUNK_CHARACTERS = 15
# FreeRDP sends a press and a release per UTF-16 unit, 5 ms apart. Faster garbles text: Windows queues 100 key events,
# and when the network delivers more at once, later characters replace earlier ones.
TEXT_KEY_EVENT_SECONDS = 0.005


def settled(point: Point, here: Point | None) -> list[str]:
    """Move to point so Windows registers it: over RDP it applies a pointer move only when the next one
    arrives (measured with a drag selection box), so nudge one pixel aside and come back."""
    x, y = point
    aside = (x - 1 if x > 0 else x + 1, y)
    return [*moved(point, here), "sleep", "0.05", *moved(aside, point), "sleep", "0.05", *moved(point, aside)]


def shows_session(window) -> bool:
    """Whether a viewable window under `window` is the session's: xfreerdp maps it (WM_CLASS set by
    rdp-session.sh) only once the session is up. Nothing under a window that is not viewable is viewable."""
    for child in window.query_tree().children:
        if child.get_attributes().map_state != X.IsViewable:
            continue
        if (child.get_wm_class() or ("", ""))[1] == SESSION_CLASS or shows_session(child):
            return True
    return False


class RdpComputer(X11Computer):
    KEYSYMS = KEYSYMS

    def __init__(self, display: str, keyboard_pipe: Path = Path("/tmp/rdp-keyboard")):
        super().__init__(display)
        self.keyboard_pipe = keyboard_pipe

    def _arrive(self, point: Point, here: Point | None) -> list[str]:
        return settled(point, here)

    async def status(self) -> Status:
        # rdp-session.sh stops reconnecting after a refused sign-in and leaves FreeRDP's error here.
        with contextlib.suppress(OSError):
            error = self.keyboard_pipe.with_name("rdp-signin-failed").read_text().strip()
            return Status(False, f"RDP session: SIGN-IN FAILED ({error}), not retrying: check the computer's user "
                          "and password, then connect it again", final=True)
        try:
            up = shows_session(self._lasting().screen().root)
        except Exception as error:  # e.g. the display restarted: reconnect on the next call
            self._xtest = None
            return Status(False, f"RDP session: DISCONNECTED ({type(error).__name__}: {error})")
        if up:
            return Status(True, "RDP session: connected")
        # Its last try did not connect: off, asleep, not at that address, or a changed certificate. It tries every 5 s.
        with contextlib.suppress(OSError):
            error = self.keyboard_pipe.with_name("rdp-unreached").read_text().strip()
            return Status(False, f"RDP session: DISCONNECTED ({error}): could not connect; retrying", final=True)
        return Status(False, "RDP session: DISCONNECTED (no window)")

    async def layout(self) -> None:
        """This display holds the session's one window; those inside it only Windows knows (native.screen)."""
        return None

    async def type_text(self, text: str) -> None:
        async with self._typing:
            for number, line in enumerate(text.replace("\r\n", "\n").split("\n")):
                if number:
                    await self.press([["enter"]])
                chunk = ""
                for start in range(0, len(line), TEXT_CHUNK_CHARACTERS):
                    chunk = line[start:start + TEXT_CHUNK_CHARACTERS]
                    await self._unicode_chunk(chunk)
                # FreeRDP has just read the last chunk: let it type that before Enter or the next action.
                await asyncio.sleep(0.05 + len(chunk.encode("utf-16-le")) * TEXT_KEY_EVENT_SECONDS)

    async def _unicode_chunk(self, text: str) -> None:
        # Return once FreeRDP has read it, which it does after typing the chunk before.
        reader = None
        try:
            if not stat.S_ISFIFO(os.stat(self.keyboard_pipe).st_mode):
                raise ComputerError("The RDP text input path is not a pipe; nothing was sent.")
            # Open and write back to back: FreeRDP stops reading the pipe for good if it finds a writer but no text.
            writer = os.open(self.keyboard_pipe, os.O_WRONLY | os.O_NONBLOCK)
            try:
                payload = text.encode("utf-8")
                if os.write(writer, payload) != len(payload):
                    raise ComputerError("The RDP text transfer was partial; check the screen before retrying.")
            finally:
                os.close(writer)
            reader = os.open(self.keyboard_pipe, os.O_RDONLY | os.O_NONBLOCK)
            due = time.monotonic() + TEXT_TIMEOUT_SECONDS
            while True:
                pending = array("i", [0])
                fcntl.ioctl(reader, termios.FIONREAD, pending, True)
                if not pending[0]:
                    break
                if time.monotonic() >= due:
                    raise ComputerError("RDP did not take the text; check the connection before retrying.")
                await asyncio.sleep(0.002)
        except OSError as error:
            raise ComputerError("The RDP text input pipe is unavailable; check the desktop connection.") from error
        finally:
            if reader is not None:
                os.close(reader)

