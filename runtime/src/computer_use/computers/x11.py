"""Control an X display: a Linux desktop, or the window a remote session is drawn in.

Shortcuts, clicks and drags use xdotool; text, streamed human input, single wheel notches and pointer reads use a
persistent X connection; the DAMAGE extension says when the screen changed."""

import asyncio
import contextlib
import logging
import os
import secrets
import shutil
import tempfile
import time
from asyncio import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

from PIL import Image, ImageGrab
from Xlib import XK, X
from Xlib import display as xlib
from Xlib import error as xerror
from Xlib.ext import damage, shape

from computer_use.computers import (
    Button, Combo, ComputerClosed, ComputerError, Direction, Frame, Layout, Point, Status, Window,
)

BUTTONS = {"left": 1, "middle": 2, "right": 3}
SCROLL_BUTTONS = {"up": 4, "down": 5, "left": 6, "right": 7}

# X keysyms for the key names in `keys` that differ from them; ctrl, alt, shift, space, letters and digits
# are keysyms already.
KEYSYMS = {
    "win": "super",
    "enter": "Return",
    "esc": "Escape",
    "tab": "Tab",
    "backspace": "BackSpace",
    "delete": "Delete",
    "insert": "Insert",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pagedown": "Next",
    "/": "slash",
    "\\": "backslash",
    "-": "minus",
    "=": "equal",
    ",": "comma",
    ".": "period",
    ";": "semicolon",
    "'": "apostrophe",
    "`": "grave",
    "[": "bracketleft",
    "]": "bracketright",
}

# Full keysym names for the modifiers, which xdotool also takes by their short names.
FULL_KEYSYMS = {"ctrl": "Control_L", "alt": "Alt_L", "shift": "Shift_L", "super": "Super_L"}

# A command still running after this has hung: even a 10 s hold_key takes far less.
COMMAND_TIMEOUT_SECONDS = 60
# Text goes as key presses on key codes that carry its characters. A client reads a changed keyboard map a moment
# after the change: a key pressed sooner reads as the code's old character (measured in Chromium, "繁體" typed as
# "繁繁" by xdotool, which rebinds one code per character). So characters are bound first, each to a code of its own,
# as many at once as the keyboard has free codes (Xvfb has about ten), and pressed once clients have caught up. A
# client also reads a key's character when it handles the press, not when the press was sent (measured in Firefox), so
# no code is bound anew until the last press has had that long too.
REBOUND_SECONDS = 0.1
TYPE_KEY_SECONDS = 0.004  # between a key's press and release, and between keys

# Where an X display's socket is, which the Linux desktop shares with the runtime (runtime/linux-desktop/start.sh).
SOCKETS = Path("/tmp/.X11-unix")
# How long a Linux desktop may take to start afresh: its programs end and start again, its home is copied back.
AFRESH_SECONDS = 60
AFRESH_POLL_SECONDS = 0.25

# What a menu says of its window, and nothing else does.
MENUS = ("_NET_WM_WINDOW_TYPE_POPUP_MENU", "_NET_WM_WINDOW_TYPE_DROPDOWN_MENU", "_NET_WM_WINDOW_TYPE_MENU")

logger = logging.getLogger(__name__)


async def start_afresh(display: str, seconds: float | None = None) -> str | None:
    """Have the Linux desktop on `display` start afresh, as its start script does when asked: its user's programs end,
    its home goes back to the image's and its user's files in /tmp go. Why it did not, if it did not within `seconds`:
    then nothing says what is left on it. Only an answer written by the runtime's own user counts, which the desktop's
    user is not."""
    number = display.removeprefix(":").partition(".")[0]
    if not number.isdigit():
        return f"{display} is not a display of this machine"
    sockets, seconds = SOCKETS, AFRESH_SECONDS if seconds is None else seconds
    token = secrets.token_hex(16)
    want = sockets / f"fresh-{number}.want"
    try:
        if want.is_dir() and not want.is_symlink():  # anyone may put anything in the folder: only root's file counts
            shutil.rmtree(want)
        with tempfile.NamedTemporaryFile("w", dir=sockets, prefix=f".fresh-{number}.", delete=False) as asked:
            asked.write(token)  # readable by root alone, as NamedTemporaryFile makes it
        Path(asked.name).replace(want)
    except OSError as error:
        return f"the Linux desktop on {display} could not be asked to start afresh: {error}"
    answer = sockets / f"fresh-{number}.done"
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with contextlib.suppress(OSError):
            stat = answer.lstat()
            if answer.is_file() and not answer.is_symlink() and stat.st_uid == os.getuid() \
                    and answer.read_text(encoding="utf-8") == token:
                return None
        await asyncio.sleep(AFRESH_POLL_SECONDS)
    return f"the Linux desktop on {display} did not answer within {seconds:g} s that it started afresh"


def keysym(key: str, keysyms: Mapping[str, str] = KEYSYMS) -> str:
    if key in keysyms:
        return keysyms[key]
    if key[:1] == "f" and key[1:].isdigit():
        return key.upper()  # "f4" -> "F4"
    return key


def full_keysym(key: str, keysyms: Mapping[str, str] = KEYSYMS) -> str:
    """The X keysym name for a key, as XTest needs it."""
    name = keysym(key, keysyms)
    return FULL_KEYSYMS.get(name, name)


def xdotool_combo(combo: Combo, keysyms: Mapping[str, str] = KEYSYMS) -> str:
    return "+".join(keysym(key, keysyms) for key in combo)


def held(modifiers: Combo, *actions: str, keysyms: Mapping[str, str] = KEYSYMS) -> list[str]:
    down = [arg for key in modifiers for arg in ("keydown", keysym(key, keysyms))]
    up = [arg for key in reversed(modifiers) for arg in ("keyup", keysym(key, keysyms))]
    return [*down, *actions, *up]


def text_keysym(character: str) -> int:
    """The X keysym that types `character`."""
    code = ord(character)
    if character == "\t":
        return XK.XK_Tab
    return code if 0x20 <= code <= 0x7E or 0xA0 <= code <= 0xFF else 0x01000000 + code


def is_text(sym: int) -> bool:
    """Whether a keysym is one text_keysym gives: a character, not a key such as F1 or BackSpace."""
    return 0x20 <= sym <= 0x7E or 0xA0 <= sym <= 0xFF or sym >= 0x01000000


def moved(point: Point | None, here: Point | None) -> list[str]:
    """Move only when needed: xdotool --sync can stall on an unchanged position.

    Debian's 3.20160805 waits about 15 s on Xvfb; upstream fix: jordansissel/xdotool#463."""
    if point is None:
        return []
    return ["mousemove", *(["--sync"] if point != here else []), str(point[0]), str(point[1])]


def read_layout(display: xlib.Display) -> Layout:
    """The windows a display shows and a click can land on. A window manager puts each program's window in a frame of
    its own: the frame is the one listed, and the program's the one in front."""
    screen = display.screen()
    root = screen.root
    menus = {display.intern_atom(name) for name in MENUS}
    kind = display.intern_atom("_NET_WM_WINDOW_TYPE")
    windows, menu = [], None
    for window in reversed(root.query_tree().children):  # listed back to front
        try:
            about = window.get_attributes()
            if about.map_state != X.IsViewable or about.win_class != X.InputOutput:
                continue
            if not window.shape_get_rectangles(shape.SK.Input).rectangles:  # a compositor's overlay: clicks pass it
                continue
            at = window.get_geometry()
            types = window.get_full_property(kind, X.AnyPropertyType)
        except xerror.XError:  # closed meanwhile
            continue
        edge = 2 * at.border_width
        windows.append(Window(window.id, (at.x, at.y, at.x + at.width + edge, at.y + at.height + edge)))
        if menu is None and types is not None and menus.intersection(types.value):
            menu = window.id
    active = root.get_full_property(display.intern_atom("_NET_ACTIVE_WINDOW"), X.AnyPropertyType)
    focus = display.get_input_focus().focus  # a window, or 0 for none and 1 for whichever the pointer is over
    return Layout(
        size=(screen.width_in_pixels, screen.height_in_pixels),
        front=(active.value[0] if active is not None and len(active.value) else 0) or None,
        focus=getattr(focus, "id", None),
        menu=menu,
        windows=tuple(windows),
    )


class ScreenChanges:
    """Counts changes to the display's contents, which the X DAMAGE extension reports."""

    def __init__(self, display: str):
        self.count = 0
        self._changed = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        self._x = xlib.Display(display)
        self._closed = False
        try:
            self._fd = self._x.fileno()
            self._x.damage_query_version()
            self._damage = self._x.screen().root.damage_create(damage.DamageReportNonEmpty)
            self._x.flush()
            self._loop.add_reader(self._fd, self._on_events)
        except Exception:
            self._x.close()
            raise

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._loop.remove_reader(self._fd)
        finally:
            self._changed.set()
            with contextlib.suppress(Exception):  # the display may be gone already
                self._x.close()

    @property
    def closed(self) -> bool:
        return self._closed

    def _on_events(self) -> None:
        try:
            for _ in range(self._x.pending_events()):
                self._x.next_event()
            self._x.damage_subtract(self._damage)  # a non-empty damage is reported once until it is subtracted
            self._x.flush()
        except Exception:  # the display went away: the next look watches it afresh
            self.close()
            return
        self.count += 1
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    async def after(self, seen: int, timeout: float) -> int:
        if self.count == seen:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._changed.wait(), timeout)
        return self.count


class X11Computer:
    KEYSYMS: Mapping[str, str] = KEYSYMS

    def __init__(self, display: str):
        self.display = display
        self._env = {**os.environ, "DISPLAY": display}
        self._xtest: xlib.Display | None = None  # the lasting connection (_lasting), opened on first use
        self._changes: ScreenChanges | None = None  # watched once the live view first asks
        self._no_changes = False  # the display reports no changes: every call counts as one
        self._typing = asyncio.Lock()
        self._bound: list[int] = []  # key codes this computer bound to characters, oldest first
        self._pressed = 0.0  # when this computer last pressed a key for text
        # Closed for good: the desktop was disconnected, and its display may be another desktop's by now, so a live
        # view still holding this computer must not see or type there.
        self._closed = False

    def _open(self) -> None:
        if self._closed:
            raise ComputerClosed(f"X display {self.display}: this connection was closed")

    async def close(self) -> None:
        self._closed = True
        changes, self._changes = self._changes, None
        display, self._xtest = self._xtest, None
        try:
            if changes is not None:
                changes.close()
        finally:
            if display is not None:
                display.close()

    async def _run(self, *args: str, timeout: float = COMMAND_TIMEOUT_SECONDS) -> None:
        self._open()
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=self._env,
        )
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout)
        except (asyncio.CancelledError, TimeoutError) as stopped:  # stopped, or it hung: don't leave it running
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            if isinstance(stopped, TimeoutError):
                raise ComputerError(
                    f"{args[0]} did not finish within {timeout:g} seconds and was stopped. It may have done part of "
                    "the action: look at the screen before doing it again."
                ) from None
            raise
        if proc.returncode != 0:
            detail = err.decode(errors="replace").strip() if err else f"exit code {proc.returncode}"
            raise ComputerError(f"{args[0]} failed: {detail}")

    async def status(self) -> Status:
        try:
            self._lasting().screen().root.query_pointer()
        except Exception as error:  # e.g. the display restarted: reconnect on the next call
            self._xtest = None
            return Status(False, f"X display {self.display}: unreachable ({type(error).__name__}: {error})", final=True)
        return Status(True, f"X display {self.display}: connected")

    async def screenshot(self) -> Frame:
        return await asyncio.to_thread(self._grab)

    async def image(self) -> Image.Image:
        return await asyncio.to_thread(self._capture)

    async def layout(self) -> Layout | None:
        try:
            return read_layout(self._lasting())
        except ComputerClosed:
            raise
        except Exception as error:  # e.g. the display restarted: reconnect on the next call
            logger.debug("the display's windows could not be read: %s", error)
            self._xtest = None
            return None

    def _capture(self) -> Image.Image:
        self._open()
        try:
            return ImageGrab.grab(xdisplay=self.display)
        except OSError as error:  # e.g. no X server at the display
            raise ComputerError(f"screenshot failed: {error}") from error

    def _grab(self) -> Frame:
        return Frame.encode(self._capture())

    def _arrive(self, point: Point, here: Point | None) -> list[str]:
        """xdotool steps that leave the pointer at point, coming from here."""
        return moved(point, here)

    def _held(self, modifiers: Combo, *actions: str) -> list[str]:
        return held(modifiers, *actions, keysyms=self.KEYSYMS)

    def _combo(self, combo: Combo) -> str:
        return xdotool_combo(combo, self.KEYSYMS)

    async def click(self, point: Point | None, button: Button, count: int, modifiers: Combo) -> None:
        click = ["click", "--repeat", str(count), "--delay", "50" if count == 1 else "80", str(BUTTONS[button])]
        await self._run("xdotool", *moved(point, await self._here(point)), *self._held(modifiers, *click))

    async def drag(self, path: Sequence[Point], modifiers: Combo) -> None:
        start, *between, end = path
        # Windows starts a drag only after the pointer moves while pressed, so pass a midpoint on the way.
        between = between or [((start[0] + end[0]) // 2, (start[1] + end[1]) // 2)]
        steps, here = ["mousedown", "1", "sleep", "0.1"], start
        for point in between:
            steps += [*moved(point, here), "sleep", "0.1"]
            here = point
        steps += [*self._arrive(end, here), "sleep", "0.1", "mouseup", "1"]
        await self._run("xdotool", *moved(start, await self.cursor_position()), *self._held(modifiers, *steps))

    async def _here(self, point: Point | None) -> Point | None:
        return None if point is None else await self.cursor_position()

    def _lasting(self) -> xlib.Display:
        """The lasting X connection: a call over it takes a few hundred microseconds where xdotool takes several
        milliseconds to start."""
        self._open()
        if self._xtest is None:
            self._xtest = xlib.Display(self.display)
        return self._xtest

    def _fake_input(self, event_type: int, detail: int = 0, x: int = 0, y: int = 0) -> None:
        try:
            self._lasting().xtest_fake_input(event_type, detail, x=x, y=y)
            self._xtest.sync()
        except Exception as error:  # e.g. the display restarted: reconnect on the next event
            self._xtest = None
            raise ComputerError(f"XTest input failed: {error}") from error

    async def move(self, point: Point, settle: bool = True) -> None:
        if settle:
            await self._run("xdotool", *self._arrive(point, await self.cursor_position()))
        else:
            self._fake_input(X.MotionNotify, x=point[0], y=point[1])

    async def mouse_button(self, down: bool, button: Button = "left") -> None:
        self._fake_input(X.ButtonPress if down else X.ButtonRelease, BUTTONS[button])

    async def release_all(self) -> None:
        """Let go of the keys and mouse buttons the display has down, as XTest events; only those, so nothing else
        is sent. Keys and buttons stay down when xdotool is killed partway, between its keydown and keyup or
        mousedown and mouseup."""
        try:
            display = self._lasting()
            keymap = display.query_keymap()  # one bit per key code
            buttons = display.screen().root.query_pointer().mask
        except Exception as error:  # e.g. the display restarted: reconnect on the next call
            self._xtest = None
            raise ComputerError(f"reading which keys are down failed: {error}") from error
        for code in (8 * index + bit for index, byte in enumerate(keymap) for bit in range(8) if byte >> bit & 1):
            self._fake_input(X.KeyRelease, code)
        for button, mask in ((1, X.Button1Mask), (2, X.Button2Mask), (3, X.Button3Mask)):
            if buttons & mask:
                self._fake_input(X.ButtonRelease, button)

    async def scroll(self, point: Point | None, direction: Direction, amount: int, modifiers: Combo) -> None:
        if amount == 1 and not modifiers:  # one notch, as the live view streams them: xdotool waits out its delay
            if point is not None:
                self._fake_input(X.MotionNotify, x=point[0], y=point[1])
            self._fake_input(X.ButtonPress, SCROLL_BUTTONS[direction])
            self._fake_input(X.ButtonRelease, SCROLL_BUTTONS[direction])
            return
        wheel = ["click", "--repeat", str(amount), "--delay", "50", str(SCROLL_BUTTONS[direction])]
        await self._run("xdotool", *moved(point, await self._here(point)), *self._held(modifiers, *wheel))

    async def type_text(self, text: str) -> None:
        async with self._typing:
            for number, line in enumerate(text.replace("\r\n", "\n").split("\n")):
                if number:
                    await self.press([["enter"]])
                while line:
                    await asyncio.sleep(max(0.0, self._pressed + REBOUND_SECONDS - time.monotonic()))
                    try:
                        codes, rebound = self._bind([text_keysym(character) for character in line])
                    except ComputerError:
                        raise
                    except Exception as error:  # e.g. the display restarted: reconnect on the next call
                        self._xtest = None
                        raise ComputerError(f"preparing the keyboard failed: {error}") from error
                    if rebound:
                        await asyncio.sleep(REBOUND_SECONDS)
                    for code in codes:
                        self._fake_input(X.KeyPress, code)
                        await asyncio.sleep(TYPE_KEY_SECONDS)
                        self._fake_input(X.KeyRelease, code)
                        await asyncio.sleep(TYPE_KEY_SECONDS)
                    self._pressed = time.monotonic()
                    line = line[len(codes):]

    def _bind(self, keysyms: list[int]) -> tuple[list[int], bool]:
        """Key codes for as many of the keysyms, from the first, as the keyboard has room for: a code that types one
        unshifted already, else a free code bound to it; and whether any binding changed. A free code has no keysym,
        or was bound to a character before (here or by another process) that these keys do not use."""
        display = self._lasting()
        first = display.display.info.min_keycode
        mapping = display.get_keyboard_mapping(first, display.display.info.max_keycode - first + 1)
        typing: dict[int, int] = {}  # keysym -> a code that types it unshifted
        held: dict[int, int] = {}  # a free code -> the character it was bound to
        free = []
        for offset, syms in enumerate(mapping):
            code = first + offset
            if not any(syms):
                free.append(code)
            elif syms[0]:
                typing.setdefault(syms[0], code)
                if len(syms) > 1 and syms[1] == syms[0] and is_text(syms[0]):
                    free.append(code)
                    held[code] = syms[0]
        free.sort(key=lambda code: self._bound.index(code) if code in self._bound else -1)  # least recently bound first
        codes, used, rebound = [], set(), False
        for sym in keysyms:
            if sym not in typing:
                code = next((code for code in free if held.get(code) not in used), None)
                if code is None:
                    break
                free.remove(code)
                if typing.get(held.get(code)) == code:
                    del typing[held[code]]
                display.change_keyboard_mapping(code, [(sym, sym)])
                if code in self._bound:
                    self._bound.remove(code)
                self._bound.append(code)
                typing[sym], held[code], rebound = code, sym, True
            codes.append(typing[sym])
            used.add(sym)
        if not codes:
            raise ComputerError("the keyboard has no free key to type with")
        if rebound:
            display.sync()
        return codes, rebound

    async def press(self, combos: Sequence[Combo]) -> None:
        # Keep the default 12 ms key delay: longer Alt holds can open the task switcher.
        await self._run("xdotool", "key", "--delay", "12", *(self._combo(combo) for combo in combos))

    async def key_state(self, key: str, down: bool) -> None:
        code = 0
        with contextlib.suppress(Exception):  # no display: _fake_input fails below, or xdotool takes over
            code = self._lasting().keysym_to_keycode(XK.string_to_keysym(full_keysym(key, self.KEYSYMS)))
        if code:
            self._fake_input(X.KeyPress if down else X.KeyRelease, code)
        else:  # not on the keyboard map: xdotool maps it to a spare key code
            await self._run("xdotool", "keydown" if down else "keyup", keysym(key, self.KEYSYMS))

    async def next_change(self, seen: int, timeout: float) -> int:
        if self._closed:
            await asyncio.sleep(timeout)
            return seen
        if self._no_changes:
            return seen + 1
        if self._changes is None or self._changes.closed:
            watched, self._changes = self._changes is not None, None
            try:
                self._changes = ScreenChanges(self.display)
            except Exception as error:
                if watched:  # the display went away: look again next time
                    await asyncio.sleep(timeout)
                    return seen
                logger.warning("the display reports no changes (%s); the live view captures at its full rate", error)
                self._no_changes = True
                return seen + 1
        return await self._changes.after(seen, timeout)

    async def hold(self, combo: Combo, seconds: float) -> None:
        keys = self._combo(combo)
        await self._run("xdotool", "keydown", keys, "sleep", str(seconds), "keyup", keys)

    async def cursor_position(self) -> Point:
        try:
            pointer = self._lasting().screen().root.query_pointer()
        except Exception as error:  # e.g. the display restarted: reconnect on the next call
            self._xtest = None
            raise ComputerError(f"pointer query failed: {error}") from error
        return pointer.root_x, pointer.root_y
