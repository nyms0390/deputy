"""Model-facing commands and browser tools on the Windows machine itself."""

import base64
import binascii
import posixpath
import re
from dataclasses import replace
from typing import Annotated

from langchain.tools import ToolRuntime
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, StructuredTool, tool
from pydantic import Field, TypeAdapter

from computer_use.desktop.executor import ActionResult
from computer_use.native.execution import Commands
from computer_use.sandbox import CodeRunner, CodeRunnerError
from computer_use.tools.common import CallId, confirmation
from computer_use.tools.desktop import ConsequenceArg, NeedsConfirmationArg, reply


def command_tools(commands: Commands) -> list[BaseTool]:
    @tool
    async def run_command(
        command: Annotated[str, Field(min_length=1, max_length=32000, description="PowerShell, one line or several")],
        timeout: Annotated[int, Field(ge=1, le=600, description="seconds to let it run")] = 30,
        opens: Annotated[bool, Field(description=(
            "true when it opens a window, an app or a file in its app: the screen is then shown once that has drawn"
        ))] = False,
        *,
        call_id: CallId,
        needs_confirmation: NeedsConfirmationArg,
        consequence: ConsequenceArg = None,
    ) -> ToolMessage:
        """Run a PowerShell command on this Windows computer, as the signed-in user, and wait for it. Returns its
        exit code, what it printed and the screen after it.

        Use it for what a command does faster or more surely than the mouse: finding, reading, creating, moving and
        renaming files, reading or changing data in bulk, checking that something exists. It starts in the user's
        profile folder, in a new PowerShell each time, so nothing carries over from one call to the next. It is
        stopped when the timeout ends; start what must keep running, such as an app, with Start-Process.
        A command's own report is not proof: when its effect shows on the screen, check it there.
        The same rules apply as to mouse and keyboard: set needs_confirmation as you would for the same change
        made by hand.
        """
        return reply(await commands.run(command, timeout, opens), call_id, "run_command")

    return [run_command]


# The largest file copied between a computer and the working folder.
MAX_COPY_BYTES = 20 * 2**20
# A copy goes through the host's commands in pieces: one command returns the last 64 KiB it printed and takes 32,000
# characters, so a piece read is 48,000 characters of base64 and a piece written 28,000.
READ_BYTES = 36_000
WRITE_BYTES = 21_000
COPY_SECONDS = 60  # for each piece


class CopyFailed(Exception):
    """A copy that stopped, with what the agent is told as its result."""

    def __init__(self, result: ActionResult):
        super().__init__(result.text)
        self.result = result


def quoted(text: str) -> str:
    """A PowerShell string holding exactly `text`."""
    return "'" + text.replace("'", "''") + "'"


async def powershell(commands: Commands, command: str) -> str:
    """What a quiet command printed; CopyFailed when it was not sent, did not end, or ended with an error."""
    result = await commands.quiet(command, COPY_SECONDS)
    if isinstance(result, ActionResult):
        raise CopyFailed(result)
    output = (result.get("output") or "").strip()
    if result.get("state") != "succeeded" or result.get("exitCode") != 0 or result.get("error"):
        raise CopyFailed(ActionResult(False, f"Not copied: the computer answered: {result.get('error') or output or result.get('state')}"))
    return output


# The full path of a path as PowerShell reads it, from the user's profile folder when it is relative.
FULL_PATH = "$p = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath({path}); "


def megabytes(count: int) -> str:
    return f"{count / 2**20:.1f} MB"


def file_tools(commands: Commands, runner: CodeRunner, thread: str, source: str) -> list[BaseTool]:
    """Copies of one file between this Windows computer and the conversation's folder on the code runner, which the
    main agent's code tools work in. `source`: the task's log, which the folder keeps the file under."""
    limit = megabytes(MAX_COPY_BYTES)
    folder = f"/workspace/{thread}"

    @tool(description=(
        "Copy a file from this computer into the conversation's working folder: a folder outside this computer, where "
        f"the main agent runs code on files and from which the user can download them. Takes a file up to {limit}. "
        "Returns the copy's path in the folder and its size. The same rules apply as to mouse and keyboard: set "
        "needs_confirmation as you would for the same change made by hand."
    ))
    async def copy_to_folder(
        path: Annotated[str, Field(min_length=1, description="The file on this computer; from the user's profile folder when relative.")],
        to: Annotated[str | None, Field(description="Its path in the working folder; its own name there when omitted.")] = None,
        *,
        call_id: CallId,
        needs_confirmation: NeedsConfirmationArg,
        consequence: ConsequenceArg = None,
    ) -> ToolMessage:
        try:
            found = await powershell(commands, (
                FULL_PATH.format(path=quoted(path))
                + "$i = Get-Item -LiteralPath $p -ErrorAction Stop; "
                + "if ($i.PSIsContainer) { throw 'It is a folder, not a file.' }; "
                + '"$($i.Length)|$($i.FullName)"'
            ))
            length, _, full = found.partition("|")
            if not length.isdigit() or not full:
                raise CopyFailed(ActionResult(False, f"Not copied: the computer answered: {found}"))
            size = int(length)
            if size > MAX_COPY_BYTES:
                raise CopyFailed(ActionResult(False, f"Not copied: {full} is {megabytes(size)}; a copy takes up to {limit}."))
            data = bytearray()
            while len(data) < size:
                piece = await powershell(commands, (
                    f"$f = [IO.File]::OpenRead({quoted(full)}); "
                    f"try {{ $f.Position = {len(data)}; $b = New-Object byte[] {READ_BYTES}; "
                    f"$n = $f.Read($b, 0, {READ_BYTES}); [Convert]::ToBase64String($b, 0, $n) }} finally {{ $f.Close() }}"
                ))
                try:
                    read = base64.b64decode("".join(piece.split()), validate=True)
                except binascii.Error:
                    raise CopyFailed(ActionResult(False, f"Not copied: a piece of {full} came back unreadable.")) from None
                if not read:  # shorter than it was: it changed meanwhile
                    raise CopyFailed(ActionResult(False, f"Not copied: {full} changed while it was read."))
                data += read
            name = to or full.replace("\\", "/").rsplit("/", 1)[-1]
            try:
                await runner.put(thread, name, bytes(data[:size]), source)
            except ValueError as refused:
                raise CopyFailed(ActionResult(False, f"Not copied: {refused}.")) from None
            except CodeRunnerError as error:
                raise CopyFailed(ActionResult(False, f"Not copied: the working folder could not be used: {error}")) from None
            there = name if name.startswith("/") else posixpath.join(folder, name)
            result = ActionResult(True, f"Copied {full} ({megabytes(size)}) to {there} in the working folder.")
        except CopyFailed as failed:
            result = failed.result
        finally:
            commands.done()
        return reply(result, call_id, "copy_to_folder")

    @tool(description=(
        "Copy a file from the conversation's working folder onto this computer, replacing any file at that path. "
        f"Takes a file up to {limit}. Returns the copy's full path on this computer and its size. The same rules apply "
        "as to mouse and keyboard: set needs_confirmation as you would for the same change made by hand."
    ))
    async def copy_from_folder(
        path: Annotated[str, Field(min_length=1, description="The file's path in the working folder.")],
        to: Annotated[str, Field(min_length=1, description="Where it goes on this computer, with its file name; from the user's profile folder when relative.")],
        *,
        call_id: CallId,
        needs_confirmation: NeedsConfirmationArg,
        consequence: ConsequenceArg = None,
    ) -> ToolMessage:
        try:
            try:
                data = await runner.read(thread, path)
            except FileNotFoundError:
                raise CopyFailed(ActionResult(False, f"Not copied: there is no {path} in the working folder.")) from None
            except ValueError as refused:
                raise CopyFailed(ActionResult(False, f"Not copied: {refused}.")) from None
            except CodeRunnerError as error:
                raise CopyFailed(ActionResult(False, f"Not copied: the working folder could not be used: {error}")) from None
            if len(data) > MAX_COPY_BYTES:
                raise CopyFailed(ActionResult(False, f"Not copied: {path} is {megabytes(len(data))}; a copy takes up to {limit}."))
            full = await powershell(commands, (
                FULL_PATH.format(path=quoted(to))
                + "if (Test-Path -LiteralPath $p -PathType Container) { throw 'It is a folder: give the file name too.' }; "
                + "[IO.File]::WriteAllBytes($p, (New-Object byte[] 0)); $p"
            ))
            for start in range(0, len(data), WRITE_BYTES):
                piece = base64.b64encode(data[start:start + WRITE_BYTES]).decode()
                await powershell(commands, (
                    f"$b = [Convert]::FromBase64String('{piece}'); "
                    f"$f = [IO.File]::Open({quoted(full)}, [IO.FileMode]::Append); "
                    "try { $f.Write($b, 0, $b.Length) } finally { $f.Close() }"
                ))
            written = await powershell(commands, f"(Get-Item -LiteralPath {quoted(full)}).Length")
            if written != str(len(data)):
                raise CopyFailed(ActionResult(False, f"Not copied whole: {full} holds {written} of {len(data)} bytes."))
            result = ActionResult(True, f"Copied {path} ({megabytes(len(data))}) to {full} on this computer.")
        except CopyFailed as failed:
            result = failed.result
        finally:
            commands.done()
        return reply(result, call_id, "copy_from_folder")

    return [copy_to_folder, copy_from_folder]


# The host's browser tools offered, without the prefix: enough to open, read and act on a page. Those that commit
# nothing take no confirmation. Screenshots, uploads, files and diagnostics are left out: the screen covers them, and
# every listed tool costs each call's input.
BROWSER_PREFIX = "browser_"
READ_ONLY = {"list_pages", "select_page", "take_snapshot", "wait_for"}
OFFERED = READ_ONLY | {
    "new_page", "navigate_page", "click", "fill", "fill_form", "press_key", "type_text", "evaluate_script",
    "handle_dialog",
}
# Opening a page is mostly followed by reading it: its snapshot comes along, which saves the agent a step.
SHOWS_PAGE = {"new_page", "navigate_page"}
# What the host's descriptions leave out, said where it holds (prompt rule 7): the Chrome these tools drive, and that a
# call's screen comes after it (Commands.browse).
CHROME = ("The browser tools start Google Chrome when it is not running, in a profile of its own: it has none of the "
          "user's tabs or sign-ins and does not see pages opened another way.")
SNAPSHOT = "The page's snapshot comes with the result."
ADDED = {"new_page": (SNAPSHOT, CHROME), "navigate_page": (SNAPSHOT,), "list_pages": (CHROME,)}
RETURNS = "Returns text; the screen comes before your next step."
SELECTED = re.compile(r"^(\d+): .*\[selected\]$", re.M)
CONFIRM = {
    "needs_confirmation": TypeAdapter(NeedsConfirmationArg).json_schema(),
    "consequence": TypeAdapter(ConsequenceArg).json_schema(),
}


def browser_tools(listed: list[dict], commands: Commands) -> list[BaseTool]:
    """The offered browser tools among those the host lists, called through it."""
    offered = {BROWSER_PREFIX + name for name in OFFERED}
    return [_browser_tool(spec, commands) for spec in listed if spec.get("name") in offered]


def _browser_tool(spec: dict, commands: Commands) -> BaseTool:
    name = spec["name"]
    short = name.removeprefix(BROWSER_PREFIX)
    schema = spec.get("inputSchema", {"type": "object"})
    # No file is written from a page: the tools' file paths are left out.
    properties = {key: value for key, value in schema.get("properties", {}).items() if key != "filePath"}
    required = [key for key in schema.get("required", []) if key in properties]
    confirms = short not in READ_ONLY
    if confirms:
        properties |= CONFIRM
        required = [*required, "needs_confirmation"]
    schema = {**schema, "properties": properties, "required": required}
    shows_page = short in SHOWS_PAGE

    async def call(runtime: ToolRuntime, **args) -> ToolMessage:
        if confirms:
            try:
                confirmation(args)
            except ValueError as error:
                return ToolMessage(f"Not executed: {error}", tool_call_id=runtime.tool_call_id, name=name, status="error")
        # A strict schema has the model write every field: one left out comes as null.
        sent = {
            key: value for key, value in args.items()
            if key not in CONFIRM and not (value is None and key not in required)
        }
        result = await commands.browse(name, sent)
        page = sent.get("pageId") or next(iter(SELECTED.findall(result.text)), None)
        if shows_page and page is not None and result.ok:
            snapshot = await commands.browse(BROWSER_PREFIX + "take_snapshot", {"pageId": int(page)})
            result = replace(result, text=f"{result.text}\n{snapshot.text}")
        return reply(result, runtime.tool_call_id, name)

    description = " ".join([spec.get("description") or name, *ADDED.get(short, ()), RETURNS])
    return StructuredTool.from_function(
        coroutine=call, name=name, description=description, args_schema=schema, infer_schema=False,
    )
