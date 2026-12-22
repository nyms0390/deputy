"""Computer commands contract: commands run on the computer itself that an agent works on, by its own shell
(tools.commands).

native.execution runs them through the Windows Tools host, and LinuxCommands (computers.linux_desktop) through the
socket a Linux desktop serves. A computer with neither runs none."""

from typing import Protocol

from computer_use.desktop.executor import ActionResult

# What a command printed, as the model reads it: its end, where the errors are.
MAX_OUTPUT_CHARACTERS = 12_000
# How much longer than the command's own deadline its reply is waited for.
REPLY_MARGIN_SECONDS = 15
# How long the screen is watched for what a command opens to show; it is shown as soon as it has drawn.
PROGRAM_SECONDS = 3.0


class ComputerCommands(Protocol):
    async def run(self, command: str, timeout: int, opens: bool = False) -> ActionResult:
        """Run a command, only while the agent may act on the computer: how it ended, what it printed and the screen
        after it, once what it `opens` has drawn."""


def report(result: dict) -> str:
    """How a command ended and what it printed."""
    seconds = f"{result['durationMs'] / 1000:.1f} s"
    match result["state"]:
        case "timed_out":
            first = f"Stopped after {seconds}: the command did not finish in time."
        case "cancelled":
            first = f"Stopped after {seconds}: the desktop changed hands."
        case _ if result.get("error"):
            first = f"The command could not be started: {result['error']}"
        case _:
            first = f"Exit code {result['exitCode']} after {seconds}."
    output = result.get("output") or ""
    cut = len(output) - MAX_OUTPUT_CHARACTERS
    if cut > 0 or result.get("outputTruncated"):
        output = output[-MAX_OUTPUT_CHARACTERS:]
        first += " Only the end of its output is shown."
    return f"{first}\n{output.rstrip()}" if output.strip() else f"{first}\n(no output)"
