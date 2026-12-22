"""Computer browser contract: calls that read and act on the pages of a browser on the computer itself
(tools.browser), which chrome-devtools-mcp there carries out.

native.execution makes them through the Windows Tools host, and LinuxBrowser (computers.linux_browser) through the
socket a Linux desktop serves. A computer with neither has none."""

from typing import Protocol

from computer_use.desktop.commands import MAX_OUTPUT_CHARACTERS
from computer_use.desktop.executor import ActionResult

# What the names of the browser server's tools begin with where the agent sees them.
BROWSER_PREFIX = "browser_"
# The deadline for one browser call.
BROWSER_SECONDS = 60


class ComputerBrowser(Protocol):
    async def browse(self, name: str, args: dict) -> ActionResult:
        """Make a browser call, only while the agent may act on the computer: its text alone, as the screen comes once
        before the next model call (middleware.desktop), not after each of several calls in one reply. A failed call,
        or one whose outcome is unknown, is a failure."""


def page_report(result: dict) -> str:
    """What a browser call returned: its text, the start kept, where a page snapshot begins."""
    text = "\n".join(block["text"] for block in result.get("content", []) if block.get("type") == "text").strip()
    if len(text) > MAX_OUTPUT_CHARACTERS:
        text = text[:MAX_OUTPUT_CHARACTERS] + "\n(Only the start is shown.)"
    if result.get("isError"):
        return f"The browser call failed.\n{text}"
    return text or "Done."
