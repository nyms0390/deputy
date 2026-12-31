"""How long ago the files a step acts on were made, as their Windows computer tells it: auto review lets a step delete
or overwrite only what was made during the work (agent.review).

An age is taken by the computer's own clock, so one that differs from the runtime's changes nothing. Whatever leaves it
in doubt gives none. One case is not told apart: a program that saves a file by renaming a new one over it leaves a
file as new as the save."""

import re
from collections.abc import Sequence

from computer_use.desktop.commands import REPLY_MARGIN_SECONDS
from computer_use.native import HostError
from computer_use.native.files import MAX_COMMAND, quoted
from computer_use.native.lease import Lease
from computer_use.native.screen import layout

AGE_SECONDS = 10  # for one request to the computer
# Files and folders looked at for one step, those beneath its folders included; with more, the age is not known.
MOST_LOOKED_AT = 2000

# What is selected in the File Explorer window {window}, or on the desktop when that is the one: a line each, the name
# as the window shows it and the path. A window with several tabs is several here, and which one shows is not told.
SELECTED = (
    "$ErrorActionPreference = 'Stop'; $s = New-Object -ComObject Shell.Application; $h = 0; "
    "$all = @($s.Windows()) + @($s.Windows().FindWindowSW(0, 0, 8, [ref]$h, 1)); "
    "$w = @($all | Where-Object {{ $_ -and $_.HWND -eq {window} }}); "
    "if ($w.Count -ne 1) {{ throw 'not one File Explorer window' }}; "
    'foreach ($i in $w[0].Document.SelectedItems()) {{ "$($i.Name)|$($i.Path)" }}'
)
# How many milliseconds ago the oldest of the files and folders at the paths, and all beneath them, was made. A file moved
# from another drive counts as made there and then, but keeps when it was last written, so the earlier of the two
# stands. Only for a disk of the computer's own that keeps both: a network folder's are by another clock, and a link's
# are not its target's.
OLDEST = (
    "$ErrorActionPreference = 'Stop'; $n = 0; $o = [DateTime]::MaxValue; "
    "foreach ($q in @({paths})) {{ "
    "$d = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($q)); "
    "if ($d.DriveType -ne 'Fixed' -or $d.DriveFormat -notin 'NTFS', 'ReFS') {{ throw 'not a disk that tells' }}; "
    "$r = Get-Item -LiteralPath $q -Force; "
    "& {{ $r; if ($r.PSIsContainer) {{ Get-ChildItem -LiteralPath $q -Recurse -Force }} }} | "
    "Select-Object -First ({most} + 1) | ForEach-Object {{ $n++; "
    "if ($_.LinkType -in 'SymbolicLink', 'Junction') {{ throw 'a link' }}; "
    "foreach ($t in $_.CreationTimeUtc, $_.LastWriteTimeUtc) {{ if ($t -lt $o) {{ $o = $t }} }} }}; "
    "if ($n -gt {most}) {{ throw 'too many' }} }}; "
    "[Math]::Floor(([DateTime]::UtcNow - $o).TotalMilliseconds)"
)
FULL = re.compile(r"[A-Za-z]:[\\/]")


class FileAges:
    def __init__(self, lease: Lease):
        self.lease = lease

    async def oldest(self, targets: Sequence[str], written: Sequence[str], pointed: bool) -> float | None:
        """How many seconds ago the oldest of a step's `targets` was made, or None when that cannot be told. A full
        path counts only where the step's own arguments, `written`, hold it. Names count only for a step by mouse or
        keyboard (`pointed`), when they are among what is selected in the File Explorer window in front, and then all
        that is selected does: the step acts on all. A command or a copy acts on no selection."""
        full = [target for target in targets if FULL.match(target)]
        if full and (len(full) < len(targets) or not all(holds(written, path) for path in full)):
            return None
        paths = full or (await self._selected(targets) if pointed else [])
        if not paths:
            return None
        told = await self._told(OLDEST.format(paths=", ".join(quoted(path) for path in paths), most=MOST_LOOKED_AT))
        # Below zero, it was made in the computer's future: its clock was set back.
        return int(told[0]) / 1000 if told and len(told) == 1 and told[0].isdigit() else None

    async def _selected(self, names: Sequence[str]) -> list[str]:
        """The paths of everything selected in the window in front, when each of `names` is among it."""
        windows = await layout(self.lease)
        if windows is None or not windows.front:
            return []
        selected = [line.split("|", 1) for line in await self._told(SELECTED.format(window=windows.front)) or []]
        if any(len(each) < 2 for each in selected):
            return []
        # The window may hide a file's extension, so its own name for it counts as well.
        shown = {name for name, _ in selected} | {path.rpartition("\\")[2] for _, path in selected}
        return [path for _, path in selected] if set(names) <= shown else []

    async def _told(self, command: str) -> list[str] | None:
        """The lines a command that only looks printed; None when it did not run to its end without an error."""
        target = self.lease.target
        if target is None or len(command) > MAX_COMMAND:
            return None
        args = {"command": command, "timeoutMs": AGE_SECONDS * 1000}
        try:
            result = await self.lease.channel.call("exec.run", target, args, timeout=AGE_SECONDS + REPLY_MARGIN_SECONDS)
        except HostError:
            return None
        if result.get("state") != "succeeded" or result.get("exitCode") != 0 or result.get("error"):
            return None
        return [line.strip() for line in (result.get("output") or "").splitlines() if line.strip()]


def holds(written: Sequence[str], path: str) -> bool:
    """Whether one of the texts has the path, and not only as the start of a longer name."""
    return any(re.search(re.escape(path) + r"(?![\w.-])", text) for text in written)
