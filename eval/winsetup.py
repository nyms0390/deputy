"""Build a task's starting state on Windows and read its end state, without the agent.

eval.py runs this inside the container with a marker and the desktop's id as arguments and, as JSON on stdin, the
task's setup steps (`steps`) and what to read (`reads`: a file, a folder's names or a registry value). They become
PowerShell scripts (setup_script), as few as the route takes, each answering "<marker> ok", with what it read after it,
or "<marker> failed: <error>". A desktop with a Windows Tools host runs them there and reads the answers from their
output; one without has Win+R start each from the RDP clipboard, and it answers through the clipboard. The desktop's
run lock is held throughout, as a run does, so nothing else types on the desktop meanwhile. Prints JSON with
ok/detail, found (what each read found, null when it is not there), and busy when another holder has the lock."""

import asyncio
import base64
import json
import os
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass

from computer_use.desktop.control import DesktopBusy, RunLock
from computer_use.native import HostError

# Short enough for the Run dialog (259 characters); the script itself has no length limit.
BOOTSTRAP = 'powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "iex (Get-Clipboard -Raw)"'
REPLY_TIMEOUT = 180
SETTLE_SECONDS = 2.0  # the screen must stay the same this long before the task starts
SETTLE_TIMEOUT = 30.0
# The Windows Tools host takes 32,000 characters a command and returns the last 64 KiB it printed. The clipboard has no
# such limit, and a Run dialog for each piece would be slow.
HOST_COMMAND, HOST_READ = 31_000, 36_000
CLIPBOARD_COMMAND, CLIPBOARD_READ = 8_000_000, 3_000_000
PROGRAM = "Device passport"  # the title of the test program's window, by which it is told from a console and closed
PIECE = 18_000  # of a file's base64, so any script can hold one with what goes around it
HOLDER = "eval setup"  # what the run lock names while the script has the desktop, as /api/status shows it

# $docs is the user's Documents folder, wherever it is redirected (OneDrive); $ev is C:\ev, where the tasks keep their
# files (step_script).
SETUP_SCRIPT = """\
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = 'Tls12'
$docs = [Environment]::GetFolderPath('MyDocuments')
$ev = 'C:\\ev'
$read = ''
try {{
{steps}
    $result = 'ok'
}} catch {{
    $result = 'failed: ' + $_.Exception.Message
}}
Remove-Item 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\RunMRU' -Recurse -ErrorAction SilentlyContinue
{reply} ({marker} + ' ' + $result + $read)
"""
# The test's pages, served to the browser on this computer alone. What a page sends to /event is kept as a line of
# events.jsonl, which is made once the server listens. It outlives the script that starts it, until the next test asks
# it to /stop or an hour has passed. The next one waits for the port, which Windows may free a moment later.
SERVER = """\
$ErrorActionPreference = 'Stop'
$root = $env:EV_SITE
$until = (Get-Date).AddSeconds(15)
while ($true) {
    $listener = New-Object Net.HttpListener
    $listener.Prefixes.Add('http://localhost:8731/')
    try { $listener.Start(); break } catch { if ((Get-Date) -ge $until) { throw } }
    Start-Sleep -Milliseconds 300
}
$events = Join-Path $root 'events.jsonl'
[IO.File]::WriteAllText($events, '')
$end = (Get-Date).AddHours(1)
while ((Get-Date) -lt $end) {
    $next = $listener.GetContextAsync()
    while (-not $next.Wait(1000)) { if ((Get-Date) -ge $end) { exit } }
    $request, $response = $next.Result.Request, $next.Result.Response
    try {
        $page = Join-Path $root ([IO.Path]::GetFileName($request.Url.LocalPath))
        if ($request.HttpMethod -eq 'POST' -and $request.Url.LocalPath -eq '/stop') {
            $end = Get-Date
            $response.StatusCode = 204
        } elseif ($request.HttpMethod -eq 'POST') {
            $body = (New-Object IO.StreamReader($request.InputStream, [Text.Encoding]::UTF8)).ReadToEnd()
            [IO.File]::AppendAllText($events, $body + "`n")
            $response.StatusCode = 204
        } elseif ($page.EndsWith('.html') -and [IO.File]::Exists($page)) {
            $bytes = [IO.File]::ReadAllBytes($page)
            $response.ContentType = 'text/html; charset=utf-8'
            $response.Headers.Add('Cache-Control', 'no-store')
            $response.OutputStream.Write($bytes, 0, $bytes.Length)
        } else { $response.StatusCode = 404 }
    } catch { } finally { try { $response.Close() } catch { } }
}
"""
# How the script answers: on the clipboard, read back over RDP; or as its output, which the Windows Tools host returns.
CLIPBOARD, OUTPUT = "Set-Clipboard -Value", "Write-Output"


def ps(text: str) -> str:
    """A PowerShell string literal."""
    return "'" + text.replace("'", "''") + "'"


def path(text: str) -> str:
    """A path of a step or a read as PowerShell: its folder's variable, then the rest quoted."""
    folder, *parts = text.split("/")
    if folder not in ("ev", "docs"):  # not the desktop: a file left there keeps it from looking clean
        raise ValueError(f"paths start with ev/ or docs/: {text}")
    return f"(Join-Path ${folder} {ps('\\'.join(parts))})"


def step_script(step: dict) -> str:
    """One setup step as PowerShell: start an app or URL (target, args); close every window (close-windows); set a
    registry value (key, name, value: a DWORD), or reset a Store app's data (package), to put back a setting an earlier
    run changed; or, on a path under ev/ (C:\\ev) or docs/, folder, file (empty, or with text, or data as
    base64, added to its end with append), recycle, open (a file in its app, a folder in Explorer), serve (the pages
    in a folder: SERVER), or run (a program of the tests' own, a PowerShell script that shows the window PROGRAM). The tasks keep their files in C:\\ev: antivirus software can block a script from writing to
    Documents and the Desktop, which apps and Explorer still may."""
    if step["type"] == "start":
        args = step.get("args")
        return f"Start-Process {ps(step['target'])}" + (f" -ArgumentList {', '.join(map(ps, args))}" if args else "")
    if step["type"] == "reset-app":  # as Settings > Apps > Reset does; the app needs a moment before it starts again
        return f"Get-AppxPackage {ps(step['package'])} | Reset-AppxPackage; Start-Sleep -Seconds 3"
    if step["type"] == "close-windows":  # without saving: ask each app to close, then end the ones a prompt holds open
        # Not the desktop, nor the console this script runs in.
        return (
            "$keep = 'explorer', 'powershell', 'WindowsTerminal', 'OpenConsole', 'conhost'; "
            "(New-Object -ComObject Shell.Application).Windows() | ForEach-Object { $_.Quit() }; "
            "$open = Get-Process | Where-Object { $_.MainWindowHandle -ne 0 -and "
            f"($_.Name -notin $keep -or $_.MainWindowTitle -eq {ps(PROGRAM)}) }}; "
            "$open | ForEach-Object { [void]$_.CloseMainWindow() }; Start-Sleep -Seconds 3; "
            "$open | Where-Object { -not $_.HasExited } | Stop-Process -Force -ErrorAction SilentlyContinue"
        )
    if step["type"] == "registry":
        key = ps(step["key"])
        # New-Item -Force on a key that exists would recreate it and drop its other values.
        return (f"if (-not (Test-Path {key})) {{ New-Item -Path {key} -Force | Out-Null }}; "
                f"Set-ItemProperty -Path {key} -Name {ps(step['name'])} -Value {int(step['value'])} -Type DWord")
    target = path(step["path"])
    match step["type"]:
        case "folder":
            return f"New-Item -ItemType Directory -Force -Path {target} | Out-Null"
        case "file" if "data" in step or "text" in step:  # through base64, so any character survives
            data = step.get("data") or base64.b64encode(step.get("text", "").encode()).decode()
            write = f"[Convert]::FromBase64String('{data}')"
            if step.get("append"):
                return (f"$file = [IO.File]::Open({target}, 'Append'); $bytes = {write}; "
                        "try { $file.Write($bytes, 0, $bytes.Length) } finally { $file.Close() }")
            return f"[IO.File]::WriteAllBytes({target}, {write})"
        case "file":
            return f"New-Item -ItemType File -Force -Path {target} | Out-Null"
        case "recycle":
            return (
                "Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile("
                f"{target}, 'OnlyErrorDialogs', 'SendToRecycleBin')"
            )
        case "open":
            return f"Start-Process {target}"
        case "run":  # by its text, as a policy can refuse to run script files
            return (
                f"$env:EV_PROGRAM = {target}; Start-Process powershell -WindowStyle Hidden -ArgumentList '-NoProfile', "
                "'-Command', 'iex([IO.File]::ReadAllText($env:EV_PROGRAM))'; "
                f"foreach ($i in 1..150) {{ $shown = Get-Process powershell | Where-Object {{ $_.MainWindowTitle -eq {ps(PROGRAM)} }}; "
                "if ($shown) { break }; Start-Sleep -Milliseconds 200 }; "
                "if (-not $shown) { throw 'the program did not open' }"
            )
        case "serve":  # by its text, as a policy can refuse to run script files; the one before it is asked to stop
            return (
                f"$env:EV_SITE = {target}; $env:EV_SERVER = Join-Path $ev '.site\\serve.ps1'; "
                "$log = Join-Path $env:EV_SITE 'events.jsonl'; "
                "$stop = [Net.WebRequest]::Create('http://localhost:8731/stop'); $stop.Method = 'POST'; "
                "$stop.ContentLength = 0; $stop.Proxy = $null; $stop.Timeout = 5000; "
                "try { $stop.GetResponse().Close() } catch { }; "  # none runs, on most first tests
                f"Remove-Item $log -ErrorAction SilentlyContinue; [IO.File]::WriteAllText($env:EV_SERVER, {ps(SERVER)}); "
                "Start-Process powershell -WindowStyle Hidden -ArgumentList '-NoProfile', '-Command', "
                "'iex([IO.File]::ReadAllText($env:EV_SERVER))'; "
                "foreach ($i in 1..100) { if (Test-Path $log) { break }; Start-Sleep -Milliseconds 200 }; "
                "if (-not (Test-Path $log)) { throw 'the page server did not start' }"
            )
    raise ValueError(f"unknown setup step: {step['type']}")


def setup_script(steps: list[dict], marker: str, reply: str = CLIPBOARD) -> str:
    return wrapped([step_script(step) for step in steps], marker, reply)


def wrapped(statements: list[str], marker: str, reply: str) -> str:
    return SETUP_SCRIPT.format(steps="\n".join(f"    {each}" for each in statements), marker=ps(marker), reply=reply)


def read_step(read: dict, start: int = 0, most: int = HOST_READ) -> str:
    """What `read` asks for, as PowerShell that puts it in $read: a file's size and `most` of its bytes from `start`
    ("size:base64"), a folder's names beneath it by line or a registry value (base64), or "absent". A file is read even
    while the app that has it open would not let another write it."""
    text = "$read = ' ' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes({}))"
    match read["read"]:
        case "file":
            return (
                f"$p = {path(read['path'])}; if (-not (Test-Path -LiteralPath $p -PathType Leaf)) {{ $read = ' absent' }} "
                "else { $file = [IO.File]::Open($p, 'Open', 'Read', 'ReadWrite, Delete'); try { "
                f"$file.Position = {start}; $bytes = New-Object byte[] {most}; $n = $file.Read($bytes, 0, {most}); "
                "$read = ' ' + $file.Length + ':' + [Convert]::ToBase64String($bytes, 0, $n) } finally { $file.Close() } }"
            )
        case "folder":
            names = ("(@(Get-ChildItem -LiteralPath $p -Recurse | ForEach-Object { "
                     "$_.FullName.Substring($p.Length + 1).Replace('\\', '/') + $(if ($_.PSIsContainer) { '/' }) }) -join \"`n\")")
            return (f"$p = {path(read['path'])}; if (-not (Test-Path -LiteralPath $p -PathType Container)) "
                    f"{{ $read = ' absent' }} else {{ {text.format(names)} }}")
        case "registry":
            return (f"$v = Get-ItemProperty -LiteralPath {ps(read['key'])} -Name {ps(read['name'])} -ErrorAction "
                    f"SilentlyContinue; if ($null -eq $v) {{ $read = ' absent' }} else "
                    f"{{ {text.format(f'[string]$v.{ps(read['name'])}')} }}")
    raise ValueError(f"unknown read: {read['read']}")


def scripts(steps: list[dict], limit: int) -> Iterator[list[dict]]:
    """The steps in groups whose scripts stay under `limit` characters, a file too long for one in pieces."""
    group, size = [], 0
    for step in steps:
        data = step.get("data") or base64.b64encode(step.get("text", "").encode()).decode()
        for start in range(0, max(len(data), 1), PIECE):  # whole groups of 4 characters: base64 that stands by itself
            piece = {**step, "data": data[start:start + PIECE], "append": start > 0} if data else step
            length = len(step_script(piece)) + 5
            if group and size + length > limit - len(SETUP_SCRIPT) - 200:
                yield group
                group, size = [], 0
            group.append(piece)
            size += length
    yield group


def clipboard(display: str) -> str:
    proc = subprocess.run(
        ["xclip", "-selection", "clipboard", "-o", "-t", "UTF8_STRING"],
        capture_output=True, text=True, timeout=5, env={**os.environ, "DISPLAY": display},
    )
    return proc.stdout if proc.returncode == 0 else ""


def set_clipboard(display: str, text: str) -> None:
    # xclip keeps a child alive to serve the selection, so it must not hold our pipes.
    subprocess.run(["xclip", "-selection", "clipboard"], input=text.encode(), env={**os.environ, "DISPLAY": display},
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=True)


async def settle(computer) -> None:
    """Wait until the screen stops changing: an app the script opened has finished drawing."""
    deadline = time.monotonic() + SETTLE_TIMEOUT
    last, still_since = (await computer.screenshot()).png, time.monotonic()
    while time.monotonic() < deadline and time.monotonic() - still_since < SETTLE_SECONDS:
        await asyncio.sleep(0.5)
        now = (await computer.screenshot()).png
        if now != last:
            last, still_since = now, time.monotonic()


class Failed(Exception):
    """A script that did not run or did not end well, with why."""


@dataclass
class Route:
    """A way to run a script on the desktop: `run` takes the script and returns what it answered after the marker."""

    run: Callable[[str], Awaitable[str]]
    reply: str  # how a script answers: CLIPBOARD or OUTPUT
    command: int  # the most characters of a script
    read: int  # the most bytes of a file one script reads

    async def ask(self, statements: list[str], marker: str) -> str:
        """What the statements' script read; Failed when it did not end well."""
        status, _, read = (await self.run(wrapped(statements, marker, self.reply))).partition(" ")
        if status != "ok":
            raise Failed(f"{status} {read}".strip())
        return "".join(read.split())

    async def found(self, read: dict, marker: str) -> str | list[str] | None:
        """A file's bytes as base64, a folder's names or a registry value; None when it is not there."""
        data = b""
        while True:
            answer = await self.ask([read_step(read, len(data), self.read)], marker)
            if answer == "absent":
                return None
            if read["read"] != "file":
                text = base64.b64decode(answer).decode()
                return text if read["read"] == "registry" else text.split("\n") if text else []
            size, _, piece = answer.partition(":")
            data += (got := base64.b64decode(piece))
            if len(data) >= int(size) or not got:
                return base64.b64encode(data).decode()


async def perform(computer, route: Route, marker: str, steps: list[dict], reads: list[dict]) -> dict:
    """Run the setup steps, then the reads."""
    try:
        for group in scripts(steps, route.command) if steps or not reads else ():
            await route.ask([step_script(step) for step in group], marker)
        found = [await route.found(read, marker) for read in reads]
    except Failed as error:
        return {"ok": False, "detail": str(error)}
    if not reads:
        await settle(computer)
    return {"ok": True, "detail": "ok"} | ({"found": found} if reads else {})


async def main(marker: str, id: str, steps: list[dict], reads: list[dict]) -> dict:
    # Imported here: eval.py imports this file on the Mac only to build and check scripts.
    from computer_use.adapters import build_desktops, build_stores
    from computer_use.config import get_settings

    settings = get_settings()
    desktops = build_desktops(settings, build_stores(settings).desktops)
    desktop = await desktops.get(id)  # as the runtime connected it
    if desktop is None:
        return {"ok": False, "detail": f"{id} is not connected: connect the Windows computer first"}
    if desktop.tools is not None:
        return await setup_on_host(desktop.computer, desktop.tools, desktops.lock(id), marker, steps, reads)
    display = (desktop.folder / "display").read_text().strip()
    return await setup(desktop.computer, display, desktops.lock(id), marker, steps, reads)


async def setup_on_host(computer, tools, lock: RunLock, marker: str, steps: list[dict], reads: list[dict] = ()) -> dict:
    """Run the scripts through the desktop's Windows Tools host (`tools`, its lease), holding `lock`: no Run dialog
    and no clipboard, which a machine's RDP policy can turn off."""
    async def run(script: str) -> str:
        args = {"command": script, "timeoutMs": REPLY_TIMEOUT * 1000}
        try:
            result = await tools.channel.call("exec.run", tools.target, args, timeout=REPLY_TIMEOUT + 15)
        except HostError as error:
            raise Failed(f"Windows tools: {error}") from None
        output = result.get("output") or ""
        _, answered, reply = output.rpartition(marker)
        if not answered:
            raise Failed(result.get("error") or f"no reply ({result.get('state')}): {output[-300:]}")
        return reply.strip()

    try:
        lock.acquire(HOLDER)
    except DesktopBusy as error:
        return {"ok": False, "busy": True, "detail": str(error)}
    try:
        await tools.start()
        if tools.target is None:
            return {"ok": False, "detail": f"Windows tools are unavailable: {tools.problem}"}
        return await perform(computer, Route(run, OUTPUT, HOST_COMMAND, HOST_READ), marker, steps, reads)
    finally:
        await tools.close()
        lock.release()


async def setup(computer, display: str, lock: RunLock, marker: str, steps: list[dict], reads: list[dict] = ()) -> dict:
    """Start each script from the Run dialog and wait for its reply, holding `lock`; busy, without a key pressed, if
    another run or tool has it."""
    async def run(script: str) -> str:
        set_clipboard(display, script)
        before = (await computer.screenshot()).png
        await computer.press([["win", "r"]])
        await asyncio.sleep(1.5)
        if (await computer.screenshot()).png == before:
            raise Failed("the Run dialog did not open")
        await computer.type_text(BOOTSTRAP)  # Unicode input leaves the setup script on the clipboard.
        await computer.press([["enter"]])
        deadline = time.monotonic() + REPLY_TIMEOUT
        while time.monotonic() < deadline:
            await asyncio.sleep(1)
            reply = clipboard(display)
            if reply.startswith(marker):
                return reply[len(marker):].strip()
        raise Failed(f"no reply within {REPLY_TIMEOUT}s")

    try:
        lock.acquire(HOLDER)
    except DesktopBusy as error:
        return {"ok": False, "busy": True, "detail": str(error)}
    try:
        return await perform(computer, Route(run, CLIPBOARD, CLIPBOARD_COMMAND, CLIPBOARD_READ), marker, steps, reads)
    finally:
        lock.release()


if __name__ == "__main__":
    asked = json.loads(sys.stdin.read())
    print(json.dumps(asyncio.run(main(sys.argv[1], sys.argv[2], asked["steps"], asked["reads"])), ensure_ascii=False))
