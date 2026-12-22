"""The browser tools of a Linux desktop: chrome-devtools-mcp, which its container runs and joins to a connection on the
socket it serves (runtime/linux-desktop/serve.py), so that it lasts as long as the connection does."""

import asyncio
import json
from contextlib import suppress

import httpx

from computer_use.computers.linux_desktop import DesktopSocket, Refused, until_taken, why
from computer_use.desktop.browser import BROWSER_PREFIX, BROWSER_SECONDS, page_report
from computer_use.desktop.executor import ActionResult, Executor

PROTOCOL = "2025-11-25"
LIST_SECONDS = 15  # for the browser server to start and list its tools, which takes about one
PAGES_SECONDS = 10  # for a new browser server to reach the pages that are open
OPEN_SECONDS = 30  # for the browser to open; the desktop's server gives up before
MESSAGE_BYTES = 64 * 1024 * 1024  # the longest message read; a page's snapshot is one


class Lost(Exception):
    """The connection to the browser server ended, or was given up, before it answered."""


class LinuxBrowser:
    """One desktop task's browser calls. Connected at the first use, and again after a connection is lost."""

    def __init__(self, socket: DesktopSocket, executor: Executor):
        self.socket = socket
        self.executor = executor
        self._connection: tuple[asyncio.StreamReader, asyncio.StreamWriter] | None = None
        self._reached = False  # whether the browser server connected to has answered about the pages
        self._asked = 0

    async def listed(self) -> list[dict]:
        """The browser server's tools, by the names the agent sees; none on a desktop without it, and the task goes on
        without them. Listing opens no browser."""
        if not self.socket.served():
            return []
        try:
            async with asyncio.timeout(LIST_SECONDS):
                await self._connect()
                tools = (await self._ask("tools/list", {})).get("tools", [])
        except (Lost, OSError, Refused, TimeoutError):
            self.close()
            return []
        return [{**tool, "name": BROWSER_PREFIX + tool["name"]} for tool in tools]

    async def browse(self, name: str, args: dict) -> ActionResult:
        try:
            if held := await self.executor.held():
                return held
            if not self.socket.served():
                return ActionResult(False, "Not executed: the computer's browser cannot be reached right now.")
            try:
                await self._open()
                async with asyncio.timeout(LIST_SECONDS):
                    await self._connect()
            except (Lost, OSError, Refused, httpx.HTTPError) as error:  # a TimeoutError is an OSError
                self.close()
                return ActionResult(False, f"Not executed: {why(error)}")
            if not await self._reaches_pages():
                self.close()
                return ActionResult(False, (
                    "Not executed: the browser tools cannot reach the browser's pages. One that waits on a dialog, or is "
                    "stuck, holds up all of them until the dialog is answered or its tab is closed on the screen."
                ))
            if held := await self.executor.held():  # opening takes seconds, in which the user may have taken it
                return held
            try:
                result = await self._called(name.removeprefix(BROWSER_PREFIX), args)
            except (Lost, OSError) as error:
                self.close()  # so it does no more; the next call starts the browser server again
                text = (f"Outcome unknown: the browser call may have run ({error}), and a script it started in a page may "
                        "still run there. Check before running it again: the pages' ids have changed.")
                failed = True
            else:
                text, failed = page_report(result), bool(result.get("isError"))
            self.executor.acted_unshown()
            return ActionResult(not failed, text)
        finally:  # an approval covers the one call it was given for
            self.executor.approved = False

    def close(self) -> None:
        """End the browser server. The browser stays open, as an app the user opened does."""
        if self._connection is not None:
            self._connection[1].close()
            self._connection = None
            self._reached = False

    async def _open(self) -> None:
        """Have the desktop open its browser when it is not running."""
        async with self.socket.client(OPEN_SECONDS) as client:
            answer = await client.post("/browser/open")
        if answer.status_code == 400:
            raise Refused(f"the computer answered: {answer.json()['error']}.")
        if answer.status_code != 200:
            raise Refused(f"the computer answered HTTP {answer.status_code}.")

    async def _connect(self) -> None:
        if self._connection is not None and not self._connection[0].at_eof():
            return
        self.close()
        reader, writer = self._connection = await asyncio.open_unix_connection(str(self.socket.path), limit=MESSAGE_BYTES)
        writer.write(b"POST /browser HTTP/1.0\r\n\r\n")
        try:
            head = await reader.readuntil(b"\r\n\r\n")
        except asyncio.IncompleteReadError:
            raise Lost("the computer closed the connection") from None
        if head.split()[1] != b"200":
            raise Refused(f"the computer answered HTTP {head.split()[1].decode()}.")
        await self._ask("initialize", {
            "protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "computer-use", "version": "1"},
        })
        self._send({"method": "notifications/initialized"})

    async def _reaches_pages(self) -> bool:
        """Whether the browser server can work on the open pages: a new one first joins each of them, and waits without
        an end for one that a dialog or a script holds."""
        if not self._reached:
            with suppress(Lost, OSError):
                async with asyncio.timeout(PAGES_SECONDS):
                    await self._ask("tools/call", {"name": "list_pages", "arguments": {}})
                    self._reached = True
        return self._reached

    async def _called(self, name: str, args: dict) -> dict:
        """A tool's result, given up at its deadline or once the user has the desktop."""
        asking = asyncio.create_task(self._ask("tools/call", {"name": name, "arguments": args}))
        taken = asyncio.create_task(until_taken(self.executor.control))
        try:
            await asyncio.wait({asking, taken}, timeout=BROWSER_SECONDS, return_when=asyncio.FIRST_COMPLETED)
            if asking.done():
                return asking.result()
            raise Lost("the desktop changed hands" if taken.done() else f"no answer in {BROWSER_SECONDS} s")
        finally:
            asking.cancel()
            taken.cancel()

    def _send(self, message: dict) -> None:
        self._connection[1].write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")

    async def _ask(self, method: str, params: dict) -> dict:
        self._asked += 1
        self._send({"id": self._asked, "method": method, "params": params})
        while True:  # past its notifications
            try:
                line = await self._connection[0].readline()
            except ValueError:
                raise Lost("the answer was too long") from None
            if not line.endswith(b"\n"):
                raise Lost("the browser server ended")
            message = json.loads(line)
            if message.get("id") == self._asked and "method" not in message:
                break
        if error := message.get("error"):
            return {"isError": True, "content": [{"type": "text", "text": error.get("message", "The call was refused.")}]}
        return message["result"]
