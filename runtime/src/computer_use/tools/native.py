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


# The most one copy call moves between a computer and the working folder, in bytes and in files: as large as an
# attachment may be (attachments.MAX_KEPT) when the host moves files itself, and less through its commands, where
# 15 MB took 3.5 minutes in and over 10 minutes out on a real host.
MAX_COPY_BYTES = 100 * 2**20
MAX_PIECED_BYTES = 20 * 2**20
MAX_COPY_FILES = 100
# A copy goes through the host's commands in pieces: one command returns the last 64 KiB it printed and takes 32,000
# characters, so a piece read is 48,000 characters of base64 and a piece written 28,000.
READ_BYTES = 36_000
WRITE_BYTES = 21_000
MAX_COMMAND = 32_000
# A host that has file.read and file.write moves a file itself, this much a call at most (its own limit): no process
# for each piece.
FILE_BYTES = 512 * 1024
COPY_SECONDS = 60  # for each piece


class CopyFailed(Exception):
    """A copy that stopped, with what the agent is told as its result."""

    def __init__(self, result: ActionResult):
        super().__init__(result.text)
        self.result = result


def stopped(why: str) -> CopyFailed:
    return CopyFailed(ActionResult(False, f"Not copied: {why}"))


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
        raise stopped(f"the computer answered: {result.get('error') or output or result.get('state')}")
    return output


async def host_call(commands: Commands, method: str, args: dict) -> dict:
    """What a file call of the host's returned; CopyFailed when it was not sent or failed."""
    result = await commands.host(method, args, COPY_SECONDS)
    if isinstance(result, ActionResult):
        raise CopyFailed(result)
    return result


# The full path of a path as PowerShell reads it, from the user's profile folder when it is relative.
FULL_PATH = "$p = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath({path}); "
# One line for each file at the paths, hidden ones too: its size, its name (from its folder's name down, for a file
# beneath a folder that was named) and its full path. One more than a call takes at most, to tell when there are more.
LISTED = (
    "& {{ foreach ($q in @({paths})) {{ " + FULL_PATH.format(path="$q")
    + "$i = Get-Item -LiteralPath $p -Force -ErrorAction Stop; "
    + 'if (-not $i.PSIsContainer) {{ "$($i.Length)|$($i.Name)|$($i.FullName)" }} '
    + "elseif (-not $i.Parent) {{ throw 'It is a whole drive: name a folder on it.' }} "
    + "else {{ $r = $i.FullName.TrimEnd('\\'); "
    + "Get-ChildItem -LiteralPath $r -Recurse -File -Force -ErrorAction Stop | "
    + 'ForEach-Object {{ "$($_.Length)|$($i.Name)\\$($_.FullName.Substring($r.Length + 1))|$($_.FullName)" }} }} '
    + "}} }} | Select-Object -First {most}"
)


def megabytes(count: int) -> str:
    return f"{count / 2**20:.1f} MB"


def within(files: list[tuple[int, str]], most: int) -> None:
    """CopyFailed unless a call takes these (bytes, name): some, no more than MAX_COPY_FILES or `most` bytes in all."""
    limit = megabytes(most)
    if not files:
        raise stopped("there are no files there.")
    if len(files) > MAX_COPY_FILES:
        raise stopped(f"that is more than {MAX_COPY_FILES} files; a call takes up to {MAX_COPY_FILES} files, {limit} in all.")
    total = sum(size for size, _ in files)
    if total > most and len(files) == 1:
        raise stopped(f"{files[0][1]} is {megabytes(total)}; a call takes up to {limit}.")
    if total > most:
        size, largest = max(files)
        raise stopped(f"they are {len(files)} files, {megabytes(total)} in all, the largest {largest} "
                      f"({megabytes(size)}); a call takes up to {limit}.")


def told(done: list[str], total: int, where: str) -> str:
    """What a copy of several files says: how many, how much, and where each is."""
    files = "1 file" if len(done) == 1 else f"{len(done)} files"
    return f"Copied {files} ({megabytes(total)}) to {where}:\n" + "\n".join(done)


def file_tools(commands: Commands, runner: CodeRunner, thread: str, source: str) -> list[BaseTool]:
    """Copies of files between this Windows computer and the conversation's folder on the code runner, which the main
    agent's code tools work in. `source`: the task's log, which the folder keeps the files under."""
    folder = f"/workspace/{thread}"

    def most() -> int:
        """The bytes one call takes with the host as it is: whether it has the file calls is known once the lease
        was taken, which a task does before it builds these tools."""
        itself = commands.offers("file.read") and commands.offers("file.write")
        return MAX_COPY_BYTES if itself else MAX_PIECED_BYTES

    limit = megabytes(most())

    async def fetched(full: str, size: int) -> bytes:
        """The file's bytes, read off the computer in pieces."""
        data = bytearray()
        while commands.offers("file.read") and len(data) < size:
            piece = await host_call(commands, "file.read", {"path": full, "offset": len(data), "length": FILE_BYTES})
            try:
                read = base64.b64decode(piece["data"], validate=True)
            except (KeyError, TypeError, binascii.Error):
                raise stopped(f"a piece of {full} came back unreadable.") from None
            if not read:
                raise stopped(f"{full} changed while it was read.")
            data += read
        while len(data) < size:
            piece = await powershell(commands, (
                f"$f = [IO.File]::OpenRead({quoted(full)}); "
                f"try {{ $f.Position = {len(data)}; $b = New-Object byte[] {READ_BYTES}; "
                f"$n = $f.Read($b, 0, {READ_BYTES}); [Convert]::ToBase64String($b, 0, $n) }} finally {{ $f.Close() }}"
            ))
            try:
                read = base64.b64decode("".join(piece.split()), validate=True)
            except binascii.Error:
                raise stopped(f"a piece of {full} came back unreadable.") from None
            if not read:  # shorter than it was: it changed meanwhile
                raise stopped(f"{full} changed while it was read.")
            data += read
        return bytes(data[:size])

    async def stored(to: str, data: bytes) -> str:
        """The full path the bytes were written to on the computer, in pieces, its folder made when missing."""
        named = (FULL_PATH.format(path=quoted(to))
                 + "if (Test-Path -LiteralPath $p -PathType Container) { throw 'It is a folder: give the file name too.' }; ")
        if commands.offers("file.write"):
            full = await powershell(commands, named + "$p")
            written = None
            for start in range(0, max(len(data), 1), FILE_BYTES):
                piece = base64.b64encode(data[start:start + FILE_BYTES]).decode()
                written = await host_call(commands, "file.write", {"path": full, "data": piece, "append": start > 0})
            if written.get("size") != len(data):
                raise CopyFailed(ActionResult(False, f"Not copied whole: {full} holds {written.get('size')} of {len(data)} bytes."))
            return full
        full = await powershell(commands, (
            named + "$null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($p)); "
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
        return full

    def partly(failed: CopyFailed, done: list[str]) -> ActionResult:
        """The failure, with the files copied before it: they stay where they were put."""
        if not done:
            return failed.result
        return replace(failed.result, text=f"{failed.result.text}\nCopied before that:\n" + "\n".join(done))

    @tool(description=(
        "Copy files from this computer into the conversation's working folder: a folder outside this computer, where "
        "the main agent runs code on files and from which the user can download them. A folder is copied with every "
        f"file beneath it, hidden ones too, under its own name. Takes up to {MAX_COPY_FILES} files a call, {limit} in "
        "all, and copies none when they are more. Returns each copy's path in the folder. The same rules apply as to "
        "mouse and keyboard: set needs_confirmation as you would for the same change made by hand."
    ))
    async def copy_to_folder(
        paths: Annotated[list[str], Field(min_length=1, max_length=MAX_COPY_FILES, description=(
            "Files and folders on this computer; from the user's profile folder when relative."
        ))],
        to: Annotated[str | None, Field(description=(
            "For one file, its path in the working folder; for several or a folder, the folder there they go under. "
            "Omitted, each keeps its own name at the top of the working folder."
        ))] = None,
        *,
        call_id: CallId,
        needs_confirmation: NeedsConfirmationArg,
        consequence: ConsequenceArg = None,
    ) -> ToolMessage:
        done: list[str] = []
        try:
            command = LISTED.format(paths=", ".join(quoted(path) for path in paths), most=MAX_COPY_FILES + 1)
            if len(command) > MAX_COMMAND:
                raise stopped("the paths are too long for one call; name fewer.")
            files = []
            for line in (await powershell(commands, command)).splitlines():
                length, name, full = (line.strip().split("|", 2) + ["", ""])[:3]
                if not length.isdigit() or not name or not full:
                    raise stopped(f"the computer answered: {line}")
                files.append((int(length), name.replace("\\", "/"), full))
            within([(size, full) for size, _, full in files], most())
            one = len(paths) == 1 and len(files) == 1 and "/" not in files[0][1]
            names = [to if one and to else posixpath.join(to or "", name) for _, name, _ in files]
            if len(set(names)) < len(names):
                raise stopped("two of them have the same name and would land on one path; copy them in separate calls.")
            for (size, _, full), name in zip(files, names):
                data = await fetched(full, size)
                try:
                    await runner.put(thread, name, data, source)
                except ValueError as refused:
                    raise stopped(f"{refused}.") from None
                except CodeRunnerError as error:
                    raise stopped(f"the working folder could not be used: {error}") from None
                done.append(name if name.startswith("/") else posixpath.join(folder, name))
            if one:
                size, _, full = files[0]
                result = ActionResult(True, f"Copied {full} ({megabytes(size)}) to {done[0]} in the working folder.")
            else:
                result = ActionResult(True, told(done, sum(size for size, _, _ in files), "the working folder"))
        except CopyFailed as failed:
            result = partly(failed, done)
        finally:
            commands.done()
        return reply(result, call_id, "copy_to_folder")

    @tool(description=(
        "Copy files from the conversation's working folder onto this computer, replacing any file at the same path and "
        "making folders that are missing. A folder is copied with every file beneath it, under its own name. Takes up "
        f"to {MAX_COPY_FILES} files a call, {limit} in all, and copies none when they are more. Returns each copy's "
        "full path on this computer. The same rules apply as to mouse and keyboard: set needs_confirmation as you "
        "would for the same change made by hand."
    ))
    async def copy_from_folder(
        paths: Annotated[list[str], Field(min_length=1, max_length=MAX_COPY_FILES, description=(
            "Files and folders in the working folder."
        ))],
        to: Annotated[str, Field(min_length=1, description=(
            "For one file, where it goes on this computer, with its file name; for several or a folder, the folder "
            "here they go under. From the user's profile folder when relative."
        ))],
        *,
        call_id: CallId,
        needs_confirmation: NeedsConfirmationArg,
        consequence: ConsequenceArg = None,
    ) -> ToolMessage:
        done: list[str] = []
        try:
            files, one = [], False  # (bytes, its path in the working folder, its name beneath `to`)
            for path in paths:
                try:
                    is_folder, found = await runner.listing(thread, path, MAX_COPY_FILES + 1)
                except FileNotFoundError:
                    raise stopped(f"there is no {path} in the working folder.") from None
                except ValueError as refused:
                    raise stopped(f"{refused}.") from None
                except CodeRunnerError as error:
                    raise stopped(f"the working folder could not be used: {error}") from None
                # A folder keeps its own name, one that starts with a dot too; the working folder itself (".") has
                # none, so what it holds goes straight under `to`.
                inside = posixpath.normpath(path)
                top = "" if inside == "." else posixpath.basename(inside)
                for name, size in found:
                    files.append((size, posixpath.normpath(posixpath.join(inside, name)), posixpath.join(top, name))
                                 if is_folder else (size, path, name))
                one = len(paths) == 1 and not is_folder
                if len(files) > MAX_COPY_FILES:
                    break
            within([(size, path) for size, path, _ in files], most())
            names = [name for _, _, name in files]
            if len(set(names)) < len(names):
                raise stopped("two of them have the same name and would land on one path; copy them in separate calls.")
            for size, path, name in files:
                try:
                    data = await runner.read(thread, path)
                except FileNotFoundError:
                    raise stopped(f"there is no {path} in the working folder.") from None
                except ValueError as refused:
                    raise stopped(f"{refused}.") from None
                except CodeRunnerError as error:
                    raise stopped(f"the working folder could not be used: {error}") from None
                if len(data) > most():  # it grew since it was listed
                    raise stopped(f"{path} is {megabytes(len(data))}; a call takes up to {megabytes(most())}.")
                done.append(await stored(to if one else to.rstrip("\\/") + "\\" + name.replace("/", "\\"), data))
            if one:
                size, path, _ = files[0]
                result = ActionResult(True, f"Copied {path} ({megabytes(size)}) to {done[0]} on this computer.")
            else:
                result = ActionResult(True, told(done, sum(size for size, _, _ in files), "this computer"))
        except CopyFailed as failed:
            result = partly(failed, done)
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
