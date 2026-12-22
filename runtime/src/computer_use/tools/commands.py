"""Commands on the computer a task works on, in its own shell."""

from typing import Annotated

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, tool
from pydantic import Field

from computer_use.computers import OS
from computer_use.desktop.commands import ComputerCommands
from computer_use.tools.common import CallId
from computer_use.tools.desktop import ConsequenceArg, NeedsConfirmationArg, reply

WINDOWS = """\
Run a PowerShell command on this Windows computer, as the signed-in user, and wait for it. Returns its
exit code, what it printed and the screen after it.

Use it for what a command does faster or more surely than the mouse: finding, reading, creating, moving and
renaming files, reading or changing data in bulk, checking that something exists. It starts in the user's
profile folder, in a new PowerShell each time, so nothing carries over from one call to the next. It is
stopped when the timeout ends; start what must keep running, such as an app, with Start-Process.
A command's own report is not proof: when its effect shows on the screen, check it there.
The same rules apply as to mouse and keyboard: set needs_confirmation as you would for the same change
made by hand."""
LINUX = """\
Run a bash command on this Linux computer, as its user, and wait for it. Returns its exit code, what it printed and
the screen after it.

It starts in the user's home folder, in a new bash each time, so nothing carries over from one call to the next, and
gets no input. When the timeout ends or the user takes the desktop, it is stopped with what it started; an app started
with & stays open once the command has ended by itself.
The same rules apply as to mouse and keyboard: set needs_confirmation as you would for the same change made by hand."""
SHELLS = {"windows": ("PowerShell", WINDOWS), "linux": ("bash", LINUX)}  # by OS: what runs a command, and the tool's description


def command_tools(commands: ComputerCommands, os: OS) -> list[BaseTool]:
    shell, about = SHELLS[os]

    @tool(description=about)
    async def run_command(
        command: Annotated[str, Field(min_length=1, max_length=32000, description=f"{shell}, one line or several")],
        timeout: Annotated[int, Field(ge=1, le=600, description="seconds to let it run")] = 30,
        opens: Annotated[bool, Field(description=(
            "true when it opens a window, an app or a file in its app: the screen is then shown once that has drawn"
        ))] = False,
        *,
        call_id: CallId,
        needs_confirmation: NeedsConfirmationArg,
        consequence: ConsequenceArg = None,
    ) -> ToolMessage:
        return reply(await commands.run(command, timeout, opens), call_id, "run_command")

    return [run_command]
