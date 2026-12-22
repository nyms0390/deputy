"""The files on a Linux desktop, over the socket it serves its user's files on (runtime/linux-desktop/files.py)."""

import os
import stat
from pathlib import Path

import httpx

from computer_use.computers import x11
from computer_use.desktop.executor import ActionResult, Executor
from computer_use.desktop.files import COPY_SECONDS, MAX_COPY_BYTES, CopyFailed, stopped


def linux_files(display: str, executor: Executor) -> "LinuxFiles | None":
    """The files of the Linux desktop on `display`; None when it serves none, as a display that is no such desktop's or
    one from an image built before it could."""
    files = LinuxFiles(x11.SOCKETS / f"files-{display.removeprefix(':').partition('.')[0]}.sock", executor)
    return files if files.served() else None


class LinuxFiles:
    home = "home folder"

    def __init__(self, socket: Path, executor: Executor):
        self.socket = socket
        self.executor = executor

    def served(self) -> bool:
        """Whether the desktop's own socket is there: anyone may put anything in the folder, so only one of the
        runtime's own user counts, which no desktop's user is."""
        try:
            found = self.socket.lstat()
        except OSError:
            return False
        return stat.S_ISSOCK(found.st_mode) and found.st_uid == os.getuid()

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
        if not self.served():
            raise stopped("the computer does not serve its files right now.")
        transport = httpx.AsyncHTTPTransport(uds=str(self.socket))
        async with httpx.AsyncClient(transport=transport, base_url="http://desktop", timeout=COPY_SECONDS) as client:
            try:
                answer = await client.request(method, path, **sent)
            except httpx.ConnectError as error:
                raise stopped(f"the computer's files could not be reached: {error}") from None
            except httpx.HTTPError as error:
                why = f"{type(error).__name__}: {error}".rstrip(": ")
                if method != "PUT":  # nothing is written by asking for files
                    raise stopped(f"the computer did not answer ({why}).") from None
                raise CopyFailed(ActionResult(False, f"Outcome unknown: the copy may have run ({why}).")) from None
        if answer.status_code == 400:
            raise stopped(f"the computer answered: {answer.json()['error']}.")
        if answer.status_code != 200:
            raise stopped(f"the computer answered HTTP {answer.status_code}.")
        return answer
