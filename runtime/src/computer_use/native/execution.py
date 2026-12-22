"""One desktop task's commands and browser calls on Windows: sent only while the agent may act, their result told
with the screen after them."""

from collections.abc import Awaitable, Callable

from computer_use.desktop.commands import MAX_OUTPUT_CHARACTERS, PROGRAM_SECONDS, REPLY_MARGIN_SECONDS, report
from computer_use.desktop.executor import ActionResult, Executor
from computer_use.native import HostError
from computer_use.native.lease import Lease

# The host's deadline for one browser call.
BROWSER_SECONDS = 60


def page_report(result: dict) -> str:
    """What a browser call returned: its text, the start kept, where a page snapshot begins."""
    text = "\n".join(block["text"] for block in result.get("content", []) if block.get("type") == "text").strip()
    if len(text) > MAX_OUTPUT_CHARACTERS:
        text = text[:MAX_OUTPUT_CHARACTERS] + "\n(Only the start is shown.)"
    if result.get("isError"):
        return f"The browser call failed.\n{text}"
    return text or "Done."


class Commands:
    def __init__(self, lease: Lease, executor: Executor):
        self.lease = lease
        self.executor = executor

    async def run(self, command: str, timeout: int, opens: bool = False) -> ActionResult:
        def send(target: dict) -> Awaitable[dict]:
            args = {"command": command, "timeoutMs": timeout * 1000}
            return self.lease.channel.call("exec.run", target, args, timeout=timeout + REPLY_MARGIN_SECONDS)

        return await self._call(send, report, "the command may have run", opens=opens)

    async def quiet(self, command: str, timeout: int) -> dict | ActionResult:
        """A command the runtime runs for a tool of its own (native.files' copies): its result as the host
        returned it, with no screen after it; or why it was not sent or its outcome is unknown. The caller ends its
        tool call with the executor's `acted_unshown`."""
        return await self.host("exec.run", {"command": command, "timeoutMs": timeout * 1000}, timeout)

    def offers(self, method: str) -> bool:
        """Whether the host said it has the method when it was last described; older hosts lack the file calls."""
        return method in self.lease.capabilities

    async def host(self, method: str, args: dict, timeout: int) -> dict | ActionResult:
        """A call of the host's the runtime makes for a tool of its own, as `quiet` makes a command."""
        if held := await self.executor.held():
            return held
        target = self.lease.target
        if target is None:
            return ActionResult(False, f"Not executed: Windows tools are unavailable right now ({self.lease.problem}).")
        try:
            return await self.lease.channel.call(method, target, args, timeout=timeout + REPLY_MARGIN_SECONDS)
        except HostError as error:
            if not error.sent:
                return ActionResult(False, f"Not executed: {error}")
            return ActionResult(False, f"Outcome unknown: the call may have run ({error}).")

    async def browse(self, name: str, args: dict) -> ActionResult:
        """A browser call's text alone: the screen comes once before the next model call (middleware.desktop), not after
        each of several calls in one reply. A failed call, or one whose outcome is unknown, is a failure."""
        def send(target: dict) -> Awaitable[dict]:
            return self.lease.channel.call_tool(name, target, args, timeout=BROWSER_SECONDS + REPLY_MARGIN_SECONDS)

        unknown = "the browser call may have run, and if the browser closed, its pages are gone"
        return await self._call(send, page_report, unknown, shown=False)

    async def _call(
        self, send: Callable[[dict], Awaitable[dict]], told: Callable[[dict], str], unknown: str, *, shown: bool = True,
        opens: bool = False,
    ) -> ActionResult:
        try:
            if held := await self.executor.held():
                return held
            target = self.lease.target
            if target is None:
                return ActionResult(False, f"Not executed: Windows tools are unavailable right now ({self.lease.problem}).")
            try:
                result = await send(target)
            except HostError as error:
                if not error.sent:
                    return ActionResult(False, f"Not executed: {error}")
                text, failed = f"Outcome unknown: {unknown} ({error}). Check before running it again.", True
            else:
                text, failed = told(result), bool(result.get("isError"))
            if not shown:
                self.executor.acted_unshown()
                return ActionResult(not failed, text)
            return await self.executor.acted(text, PROGRAM_SECONDS if opens else None)
        finally:  # an approval covers the one call it was given for
            self.executor.approved = False
