"""The files on a Windows computer, moved by its Windows Tools host: by the host's own file calls, or by commands."""

import base64
import binascii

from computer_use.desktop.executor import ActionResult
from computer_use.desktop.files import COPY_SECONDS, MAX_COPY_BYTES, CopyFailed, stopped
from computer_use.native.execution import Commands

# The most one copy call moves through commands, where 15 MB took 3.5 minutes in and over 10 minutes out on a real host.
MAX_PIECED_BYTES = 20 * 2**20
# A copy goes through the host's commands in pieces: one command returns the last 64 KiB it printed and takes 32,000
# characters, so a piece read is 48,000 characters of base64 and a piece written 28,000.
READ_BYTES = 36_000
WRITE_BYTES = 21_000
MAX_COMMAND = 32_000
# A host that has file.read and file.write moves a file itself, this much a call at most (its own limit): no process
# for each piece.
FILE_BYTES = 512 * 1024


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


class WindowsFiles:
    home = "profile folder"

    def __init__(self, commands: Commands):
        self.commands = commands

    def most(self) -> int:
        """The bytes one call takes with the host as it is: whether it has the file calls is known once the lease
        was taken, which a task does before it builds its tools."""
        itself = self.commands.offers("file.read") and self.commands.offers("file.write")
        return MAX_COPY_BYTES if itself else MAX_PIECED_BYTES

    async def listed(self, paths: list[str], limit: int) -> list[tuple[int, str, str]]:
        command = LISTED.format(paths=", ".join(quoted(path) for path in paths), most=limit)
        if len(command) > MAX_COMMAND:
            raise stopped("the paths are too long for one call; name fewer.")
        files = []
        for line in (await powershell(self.commands, command)).splitlines():
            length, name, full = (line.strip().split("|", 2) + ["", ""])[:3]
            if not length.isdigit() or not name or not full:
                raise stopped(f"the computer answered: {line}")
            files.append((int(length), name.replace("\\", "/"), full))
        return files

    def beneath(self, folder: str, name: str) -> str:
        return folder.rstrip("\\/") + "\\" + name.replace("/", "\\")

    async def fetched(self, full: str, size: int) -> bytes:
        """The file's bytes, read off the computer in pieces."""
        data = bytearray()
        while self.commands.offers("file.read") and len(data) < size:
            piece = await host_call(self.commands, "file.read", {"path": full, "offset": len(data), "length": FILE_BYTES})
            try:
                read = base64.b64decode(piece["data"], validate=True)
            except (KeyError, TypeError, binascii.Error):
                raise stopped(f"a piece of {full} came back unreadable.") from None
            if not read:
                raise stopped(f"{full} changed while it was read.")
            data += read
        while len(data) < size:
            piece = await powershell(self.commands, (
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

    async def stored(self, to: str, data: bytes) -> str:
        """The full path the bytes were written to on the computer, in pieces, its folder made when missing."""
        named = (FULL_PATH.format(path=quoted(to))
                 + "if (Test-Path -LiteralPath $p -PathType Container) { throw 'It is a folder: give the file name too.' }; ")
        if self.commands.offers("file.write"):
            full = await powershell(self.commands, named + "$p")
            written = None
            for start in range(0, max(len(data), 1), FILE_BYTES):
                piece = base64.b64encode(data[start:start + FILE_BYTES]).decode()
                written = await host_call(self.commands, "file.write", {"path": full, "data": piece, "append": start > 0})
            if written.get("size") != len(data):
                raise CopyFailed(ActionResult(False, f"Not copied whole: {full} holds {written.get('size')} of {len(data)} bytes."))
            return full
        full = await powershell(self.commands, (
            named + "$null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($p)); "
            + "[IO.File]::WriteAllBytes($p, (New-Object byte[] 0)); $p"
        ))
        for start in range(0, len(data), WRITE_BYTES):
            piece = base64.b64encode(data[start:start + WRITE_BYTES]).decode()
            await powershell(self.commands, (
                f"$b = [Convert]::FromBase64String('{piece}'); "
                f"$f = [IO.File]::Open({quoted(full)}, [IO.FileMode]::Append); "
                "try { $f.Write($b, 0, $b.Length) } finally { $f.Close() }"
            ))
        written = await powershell(self.commands, f"(Get-Item -LiteralPath {quoted(full)}).Length")
        if written != str(len(data)):
            raise CopyFailed(ActionResult(False, f"Not copied whole: {full} holds {written} of {len(data)} bytes."))
        return full
