"""Desktop backend contract: lossless screenshots and mouse/keyboard input.

Executor applies agent input rules; desktop.webrtc handles human input. Backends map
the normalized names in desktop.keys to their own key codes. They reconnect their
transport without replaying input or changing desktop ownership. Constructors do
not open connections; resources are acquired lazily and owned by one server."""

import io
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from PIL import Image


Point = tuple[int, int]
Button = Literal["left", "middle", "right"]
Direction = Literal["up", "down", "left", "right"]
Combo = Sequence[str]  # keys pressed together, e.g. ["ctrl", "s"]
OS = Literal["windows", "linux"]  # the system a desktop runs, for the words and skills its agent gets


class ComputerError(RuntimeError):
    """Input or a screenshot could not be delivered."""

    failure_code = "E-DESKTOP"  # agent.failures


class ComputerClosed(ComputerError):
    """This connection to the desktop was closed for good (it was disconnected): what still holds it needs a new one."""


@dataclass(frozen=True)
class Frame:
    """One lossless screenshot. Coordinates in actions are pixels of the screen it shows."""

    png: bytes
    width: int
    height: int

    @classmethod
    def of(cls, png: bytes) -> "Frame":
        with Image.open(io.BytesIO(png)) as image:
            return cls(png, image.width, image.height)

    @classmethod
    def encode(cls, image: Image.Image) -> "Frame":
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return cls(buffer.getvalue(), image.width, image.height)


@dataclass(frozen=True)
class Status:
    connected: bool
    detail: str = ""  # shown to the model with every screenshot, e.g. "RDP session: connected"
    final: bool = False  # not connected, and waiting will not soon change that: say so now


@dataclass(frozen=True)
class Window:
    """One window on the screen: the desktop's own id for it, and its left, top, right and bottom."""

    id: int
    box: tuple[int, int, int, int]


@dataclass(frozen=True)
class Layout:
    """The windows on a screen, as its desktop tells them; an id is None where it names none."""

    size: tuple[int, int]
    front: int | None  # the window in front
    focus: int | None  # what has the keyboard: often a control inside that window
    menu: int | None  # the window of an open menu, which takes the keys
    windows: tuple[Window, ...]  # front to back

    def at(self, point: Point) -> Window | None:
        """The window a click at `point` lands on."""
        x, y = point
        return next((each for each in self.windows if each.box[0] <= x < each.box[2] and each.box[1] <= y < each.box[3]), None)


class Computer(Protocol):
    # After callers have stopped, close this server's connections, leaving any shared desktop session running.
    # Safe after partial initialization and repeated calls. Closing sends no input.
    async def close(self) -> None: ...
    async def status(self) -> Status: ...
    async def screenshot(self) -> Frame: ...
    async def image(self) -> Image.Image: ...  # the screen unencoded: cheaper than a PNG
    async def layout(self) -> Layout | None: ...  # the windows on it; None when it cannot say
    # A point of None means "where the pointer already is"; modifiers are held during the action.
    async def click(self, point: Point | None, button: Button, count: int, modifiers: Combo) -> None: ...
    async def drag(self, path: Sequence[Point], modifiers: Combo) -> None: ...
    # A person's pointer moves come in a stream, so they need no settling; the agent's single moves do.
    async def move(self, point: Point, settle: bool = True) -> None: ...
    async def mouse_button(self, down: bool, button: Button = "left") -> None: ...
    async def scroll(self, point: Point | None, direction: Direction, amount: int, modifiers: Combo) -> None: ...
    async def type_text(self, text: str) -> None: ...  # a newline presses Enter
    async def press(self, combos: Sequence[Combo]) -> None: ...
    async def hold(self, combo: Combo, seconds: float) -> None: ...
    async def key_state(self, key: str, down: bool) -> None: ...  # one key down or up, for a person's typing
    # Lets go of every key and mouse button still down, and only those: after input stopped partway, or a handover.
    async def release_all(self) -> None: ...
    # Waits until the screen may have changed since `seen` (0, or what the last call returned), or `timeout` seconds
    # pass; returns the number to pass next time. Lets the live view capture right after a change.
    async def next_change(self, seen: int, timeout: float) -> int: ...
    async def cursor_position(self) -> Point: ...
