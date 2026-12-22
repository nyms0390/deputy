"""Computer files contract: the files on the computer an agent works on, for copies to and from the conversation's
working folder (tools.files).

WindowsFiles (native.files) goes through the Windows Tools host, and LinuxFiles (computers.linux_desktop) through the
socket a Linux desktop serves. A computer with neither has no copy tools."""

from typing import Protocol

from computer_use.desktop.executor import ActionResult

# The most bytes one copy call moves: as large as an attachment may be (attachments.MAX_KEPT).
MAX_COPY_BYTES = 100 * 2**20
COPY_SECONDS = 60  # for one request to the computer


class CopyFailed(Exception):
    """A copy that stopped, with what the agent is told as its result."""

    def __init__(self, result: ActionResult):
        super().__init__(result.text)
        self.result = result


def stopped(why: str) -> CopyFailed:
    return CopyFailed(ActionResult(False, f"Not copied: {why}"))


class ComputerFiles(Protocol):
    """Each call is made only while the agent may act on the computer, and raises CopyFailed when it was not made or
    failed."""

    home: str  # the folder relative paths start from, in words for the agent

    def most(self) -> int: ...  # the bytes one copy call takes, now
    # Every file at the paths and beneath the folders among them, up to `limit`: (bytes, its name, from its folder's
    # name down with "/" for a file beneath a folder that was named, its full path).
    async def listed(self, paths: list[str], limit: int) -> list[tuple[int, str, str]]: ...
    async def fetched(self, full: str, size: int) -> bytes: ...  # a listed file's bytes
    def beneath(self, folder: str, name: str) -> str: ...  # the path of `name`, with "/" between its parts, there
    async def stored(self, to: str, data: bytes) -> str: ...  # the full path written, its folder made when missing
