"""A Linux desktop's files, commands and the elements on its screen, over the socket it serves them on (runtime/linux-desktop/serve.py)."""

import asyncio
import json
import os
import socket
import stat
from contextlib import suppress
from pathlib import Path

import httpx

from computer_use.computers import x11
from computer_use.desktop.commands import PROGRAM_SECONDS, REPLY_MARGIN_SECONDS, report
from computer_use.desktop.control import Control
from computer_use.computers import Point
from computer_use.desktop.elements import READ_SECONDS, ElementsUnread
from computer_use.desktop.facts import LOOKUP_SECONDS, Element, NoFacts
from computer_use.desktop.executor import ActionResult, Executor
from computer_use.desktop.files import COPY_SECONDS, MAX_COPY_BYTES, CopyFailed, stopped

# How often the desktop is looked at for the user having taken it, while a command or browser call runs: that is stopped
# this soon after.
TAKEN_POLL_SECONDS = 0.25


class DesktopSocket:
    """The socket the Linux desktop on `display` serves."""

    def __init__(self, display: str):
        self.path: Path = x11.SOCKETS / f"desktop-{display.removeprefix(':').partition('.')[0]}.sock"

    def served(self) -> bool:
        """Whether the desktop's own socket is there, which a display that is no such desktop's lacks, as does one from
        an image built before it served any: anyone may put anything in the folder, so only one of the runtime's own
        user counts, which no desktop's user is."""
        try:
            found = self.path.lstat()
        except OSError:
            return False
        return stat.S_ISSOCK(found.st_mode) and found.st_uid == os.getuid()

    def client(self, timeout: float) -> httpx.AsyncClient:
        transport = httpx.AsyncHTTPTransport(uds=str(self.path))
        return httpx.AsyncClient(transport=transport, base_url="http://desktop", timeout=timeout)


def why(error: Exception) -> str:
    return f"{type(error).__name__}: {error}".rstrip(": ")


class LinuxFiles:
    home = "home folder"

    def __init__(self, socket: DesktopSocket, executor: Executor):
        self.socket = socket
        self.executor = executor

    def most(self) -> int:
        return MAX_COPY_BYTES

    async def listed(self, paths: list[str], limit: int) -> list[tuple[int, str, str]]:
        answer = await self._ask("POST", "/files/list", json={"paths": paths, "limit": limit})
        return [(each["bytes"], each["name"], each["path"]) for each in answer.json()["files"]]

    async def fetched(self, full: str, size: int) -> bytes:
        return (await self._ask("GET", "/files", params={"path": full, "bytes": size})).content

    def beneath(self, folder: str, name: str) -> str:
        return f"{folder.rstrip('/')}/{name}"

    async def stored(self, to: str, data: bytes) -> str:
        return (await self._ask("PUT", "/files", params={"path": to}, content=data)).json()["path"]

    async def _ask(self, method: str, path: str, **sent) -> httpx.Response:
        if held := await self.executor.held():
            raise CopyFailed(held)
        if not self.socket.served():
            raise stopped("the computer does not serve its files right now.")
        async with self.socket.client(COPY_SECONDS) as client:
            try:
                answer = await client.request(method, path, **sent)
            except httpx.ConnectError as error:
                raise stopped(f"the computer's files could not be reached: {error}") from None
            except httpx.HTTPError as error:
                if method != "PUT":  # nothing is written by asking for files
                    raise stopped(f"the computer did not answer ({why(error)}).") from None
                raise CopyFailed(ActionResult(False, f"Outcome unknown: the copy may have run ({why(error)}).")) from None
        if answer.status_code == 400:
            raise stopped(f"the computer answered: {answer.json()['error']}.")
        if answer.status_code != 200:
            raise stopped(f"the computer answered HTTP {answer.status_code}.")
        return answer


class LinuxElements:
    def __init__(self, socket: DesktopSocket):
        self.socket = socket

    async def read(self) -> dict:
        try:
            async with self.socket.client(READ_SECONDS) as client:
                answer = await client.post("/elements")
        except httpx.HTTPError as error:
            raise ElementsUnread(f"the computer did not answer ({why(error)})") from None
        if answer.status_code == 400:
            raise ElementsUnread(f"the computer answered: {answer.json()['error']}")
        if answer.status_code != 200:  # also one from an image built before it read any
            raise ElementsUnread(f"the computer answered HTTP {answer.status_code}")
        return answer.json()


def element_of(told: dict, point: Point | None, screen: tuple[int, int]) -> Element | None:
    """The element at `point` among those a window told of (desktop.elements), or the one with the keyboard: the
    innermost that holds the point, with what holds it, in the first window told of that the point is in (an open
    menu comes before the window it lies over). None when the reading was cut short, the screen is drawn at another
    size than the screenshot, nothing told of is there, or two elements are there of which neither holds the
    other."""
    if told["cut"] is not None or (told["screen"]["width"], told["screen"]["height"]) != tuple(screen):
        return None

    def holds(each: dict) -> bool:
        if "offscreen" in each["states"]:
            return False
        if point is None:
            return "focused" in each["states"]
        return each["left"] <= point[0] < each["right"] and each["top"] <= point[1] < each["bottom"]

    found, holding, above, within = None, [], [], False  # `above`: what holds the element at hand, outermost first
    for each in told["elements"]:
        while above and above[-1]["depth"] >= each["depth"]:
            above.pop()
        if not above:  # a window begins
            if found is not None:
                break
            within = point is None or holds(each)
        if within and holds(each):
            holding.append(each)
            found = (each, list(above))
        above.append(each)
    if found is None:
        return None
    element, inside = found
    # Which of two boxes is drawn over the other is not told: with one there that does not hold the element found,
    # what a click lands on is not known.
    if any(each is not element and all(each is not held for held in inside) for each in holding):
        return None
    window = inside[0] if inside else element
    return Element(
        element["role"], element["name"], frozenset(element["states"]),
        tuple((each["role"], each["name"]) for each in inside), window["name"] or None,
    )


class LinuxFacts(NoFacts):
    """What a Linux desktop's socket tells of a step: the element at a point or with the keyboard, read off the
    elements of the window in front. Its program's name, a command's parse and a file's age are not told."""

    def __init__(self, socket: DesktopSocket):
        self.socket = socket

    async def at(self, point: Point | None, screen: tuple[int, int]) -> Element | None:
        try:
            async with self.socket.client(LOOKUP_SECONDS) as client:
                answer = await client.post("/elements")
            return element_of(answer.json(), point, screen) if answer.status_code == 200 else None
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return None


class LinuxCommands:
    def __init__(self, socket: DesktopSocket, executor: Executor):
        self.socket = socket
        self.executor = executor

    async def run(self, command: str, timeout: int, opens: bool = False) -> ActionResult:
        try:
            if held := await self.executor.held():
                return held
            if not self.socket.served():
                return ActionResult(False, "Not executed: the computer runs no commands right now.")
            try:
                text = report(await self._sent(command, timeout))
            except httpx.ConnectError as error:
                return ActionResult(False, f"Not executed: the computer could not be reached: {error}")
            except Refused as error:
                return ActionResult(False, f"Not executed: {error}")
            except (httpx.HTTPError, ValueError) as error:  # no answer, or one cut short
                text = f"Outcome unknown: the command may have run ({why(error)}). Check before running it again."
            return await self.executor.acted(text, PROGRAM_SECONDS if opens else None)
        finally:  # an approval covers the one call it was given for
            self.executor.approved = False

    async def _sent(self, command: str, timeout: int) -> dict:
        """How the command ended, as the desktop's server tells it; stopped once the user has the desktop."""
        async with (
            self.socket.client(timeout + REPLY_MARGIN_SECONDS) as client,
            client.stream("POST", "/commands", json={"command": command, "timeout": timeout}) as answer,
        ):
            stopping = asyncio.create_task(stop_once_taken(self.executor.control, answer))
            try:
                body = await answer.aread()
            finally:
                stopping.cancel()
        if answer.status_code == 400:
            raise Refused(f"the computer answered: {json.loads(body)['error']}.")
        if answer.status_code != 200:
            raise Refused(f"the computer answered HTTP {answer.status_code}.")
        if not body:  # its server ended, as when the desktop started afresh
            raise httpx.RemoteProtocolError("the computer closed the connection")
        return json.loads(body)


class Refused(Exception):
    """What the desktop's server did not start."""


async def until_taken(control: Control) -> None:
    while control.read().allows_input("agent"):
        await asyncio.sleep(TAKEN_POLL_SECONDS)


async def stop_once_taken(control: Control, answer: httpx.Response) -> None:
    """Close the runtime's side of the connection once the agent no longer has the desktop: the server then stops the
    command and still answers with what it printed."""
    await until_taken(control)
    with suppress(OSError):  # it ended meanwhile
        answer.extensions["network_stream"].get_extra_info("socket").shutdown(socket.SHUT_WR)
