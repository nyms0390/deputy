"""Isolated command runner with per-conversation folders under /workspace.

Each task runs one command at a time, in its conversation's folder, which the
conversation's tasks share; tasks of one conversation run side by side. Commands
use bash with only PATH, HOME, TMPDIR, LANG and PYTHONSAFEPATH, confined to their
folder (sandbox.py), in a process group stopped as a unit when the command returns.
The socket answers only callers outside this container, so a command cannot use
it. In a project's conversation they may also read, and not change, the reference
folder of the project's root folder, PROJECTS/<name>/reference, and nothing else
there. Files stay on the workspace volume until the conversation is deleted or
goes unused for IDLE_DAYS (expire). The runtime uses HTTP over SOCKET in a shared
volume; without SOCKET, the server listens on PORT.

POST /run   {thread, task, script, seconds[, project]} -> {code, output, cut}; code null on timeout
POST /write {thread, path, content}         -> {path, bytes}
PUT /files?thread=&path=[&source=], the file -> {path, bytes, written}; keeps the same or a newer source run
HEAD /files?thread=&path=[&source=]         -> 200 when that revision or newer is there, else 404
GET /files?thread=&path=                    -> the file's bytes; 404 when missing
GET /files/list?thread=&path=&limit=        -> {folder, files: [{path, bytes}]}: the file, or those beneath a folder
POST /stop  {task}                          -> {stopped}
POST /delete {thread}                       -> {deleted}; false when it had no folder
GET /reference?project=                     -> {folder, texts: [{name, version}]}: the project's reference texts
GET /status                                -> {ok: true}

Invalid ids and paths outside the working folder return 400 with {error}."""

import contextlib
import json
import os
import re
import shutil
import signal
import socket
import struct
import sys
import stat
import socketserver
import subprocess
import tempfile
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

WORKSPACE = Path("/workspace")
# The projects' root folders, mounted read-only (compose.yaml), each by its project's name (key). Its folder `reference`
# holds a folder for each reference text, whose file VERSION, if it has one, says on its first line which edition it is.
PROJECTS = Path("/projects")
VERSION_LENGTH = 200  # what is told of that line, in characters
SOCKET = os.environ.get("SOCKET")
SANDBOX = Path(__file__).with_name("sandbox.py")
PORT = int(os.environ.get("PORT", "8080"))
# What a command's output keeps: this many bytes from its start and as many from its end.
KEEP = 8000
# The longest a command may run, whatever the runtime asks.
MAX_SECONDS = 600
# The largest request body: a script or a file to write.
MAX_BODY = 8 * 1024 * 1024
# The largest file a download reads or a PUT writes: above the largest file a user attaches (the runtime's
# attachments.MAX_KEPT), which the runtime PUTs here.
MAX_FILE = 128 * 1024 * 1024
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")  # a conversation's or a task's
# A folder no request has used for this long goes, as do the folders of conversations never deleted (an eval's) or
# deleted while the runner was out of reach. Checked at start and then hourly.
IDLE_DAYS = 30
EXPIRE_SECONDS = 3600

running: dict[str, subprocess.Popen] = {}  # each task's command in progress
lock = threading.Lock()
# A conditional PUT's check and write belong to the same operation, as do an expiry's check and delete.
files_lock = threading.RLock()


class Refused(ValueError):
    """A request the runner will not carry out; its message goes back to the agent."""


def folder(thread: str) -> Path:
    """The conversation's working folder, made on first use and marked as used now."""
    if not isinstance(thread, str) or not ID.fullmatch(thread):
        raise Refused("thread must be a conversation id")
    path = WORKSPACE / thread
    with files_lock:
        path.mkdir(parents=True, exist_ok=True)
        mark_used(thread)
    return path


def mark_used(thread: str) -> None:
    """Note the conversation as used now; the caller holds files_lock. A mark that cannot be written, as on a full
    disk, is let go: it only makes the folder look older, and a command must still be able to free the space."""
    with contextlib.suppress(OSError):
        save(thread, used=time.time())


def record(thread: str) -> Path:
    """What the runner keeps of a conversation, as JSON: when it was last used ("used") and the originating run of
    each of its attachments ("sources"). Beside the folders, where commands cannot write, and under a name no
    conversation's folder can have. The time is kept inside, not as the file's: a command can change that."""
    return WORKSPACE / ".conversations" / f"{thread}.json"


def load(thread: str) -> dict:
    """The conversation's record; {} for none or a broken one, whose attachments are then put again. One a command
    made unreadable raises PermissionError, so expiry passes over it."""
    try:
        return json.loads(record(thread).read_text())
    except (FileNotFoundError, ValueError):
        return {}


def save(thread: str, **changes) -> None:
    """Change the conversation's record, whole or not at all. The caller holds files_lock."""
    path = record(thread)
    path.parent.mkdir(exist_ok=True)
    written = path.with_name(f"{path.name}.tmp")
    written.write_text(json.dumps({**load(thread), **changes}))
    os.replace(written, path)


def delete(thread: str) -> bool:
    """Remove the conversation's folder and everything in it; False when it has none. Something a command put in its
    place, such as a symlink, is removed, not followed."""
    if not isinstance(thread, str) or not ID.fullmatch(thread):
        raise Refused("thread must be a conversation id")
    with files_lock:
        record(thread).unlink(missing_ok=True)
        path = WORKSPACE / thread
        if path.is_symlink() or path.is_file():
            path.unlink()
            return True
        if not path.exists():
            return False
        shutil.rmtree(path)
        return True


def expire() -> list[str]:
    """Delete the conversations' folders no request has used for IDLE_DAYS; returns their ids."""
    cutoff = time.time() - IDLE_DAYS * 24 * 3600
    expired = []
    for path in WORKSPACE.iterdir():
        with files_lock, contextlib.suppress(OSError):  # one that cannot go now is tried again next time
            if not ID.fullmatch(path.name):
                continue
            used = load(path.name).get("used")
            if used is None:  # its record is broken or gone: its time starts now
                mark_used(path.name)
            elif used < cutoff:
                delete(path.name)
                expired.append(path.name)
    return expired


def expire_hourly() -> None:
    while True:
        with contextlib.suppress(OSError):  # as when the workspace cannot be listed: next time, then
            expire()
        time.sleep(EXPIRE_SECONDS)


def inside(base: Path, name: str) -> Path:
    """A path in the folder, refusing any that leads out of it."""
    if not isinstance(name, str) or not name:
        raise Refused("path must be a file name in the working folder")
    path = (base / name).resolve()
    if not path.is_relative_to(base.resolve()):
        raise Refused(f"{name} is outside the working folder")
    return path


def clipped(file) -> tuple[str, int]:
    """What a command printed, its middle cut when it is long, and how many bytes were cut."""
    size = file.seek(0, os.SEEK_END)
    file.seek(0)
    if size <= 2 * KEEP:
        return file.read().decode("utf-8", "replace"), 0
    head = file.read(KEEP)
    file.seek(size - KEEP)
    tail = file.read(KEEP)
    cut = size - 2 * KEEP
    text = f"{head.decode('utf-8', 'replace')}\n[... {cut} bytes cut ...]\n{tail.decode('utf-8', 'replace')}"
    return text, cut


def run(thread: str, task: str, script: str, seconds: float, project: str = "") -> dict:
    """Run a script for a task with bash in its conversation's folder until it exits or `seconds` pass. `project`: the
    name of the conversation's project, whose reference texts it may read; empty for none."""
    if not isinstance(script, str):
        raise Refused("script must be text")
    if not isinstance(task, str) or not ID.fullmatch(task):
        raise Refused("task must be a task id")
    lent = reference_folder(project) if project else None
    cwd = folder(thread)
    seconds = min(max(float(seconds), 1.0), MAX_SECONDS)
    # /tmp is every conversation's, so a command's temporary files go in its own folder.
    # PYTHONSAFEPATH keeps a script's own folder off the import path: a script named inspect.py hides no module.
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(cwd), "TMPDIR": str(cwd), "LANG": "C.UTF-8",
        "PYTHONSAFEPATH": "1",
    }
    # Output goes to a file, not memory, so a command that prints without end cannot take the runner down with it.
    with tempfile.TemporaryFile() as output:
        with lock:
            if task in running:
                raise Refused("a command of this task is still running")
            process = subprocess.Popen(
                [sys.executable, "-I", str(SANDBOX), str(cwd), str(lent or ""), "bash", "-c", script], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=output,
                stderr=subprocess.STDOUT, start_new_session=True,
            )
            running[task] = process
        try:
            code = process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            code = None
        finally:
            # On time or not, what it started goes with it: a command leaves nothing running once it returns.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            with lock:
                running.pop(task, None)
        text, cut = clipped(output)
    return {"code": code, "output": text, "cut": cut}


def write(thread: str, path: str, content: str) -> dict:
    """Write a text file in the conversation's folder, replacing any there."""
    if not isinstance(content, str):
        raise Refused("content must be text")
    written = put(thread, path, content.encode("utf-8"))
    return {"path": written["path"], "bytes": written["bytes"]}


def current(thread: str, target: Path, source: str | None) -> bool:
    """An existing file from this source run or a later one (run ids sort by time), including the agent's edits."""
    return target.is_file() and (source is None or load(thread).get("sources", {}).get(str(target), "") >= source)


def put(thread: str, path: str, data: bytes, source: str | None = None) -> dict:
    """Put a file, preserving edits to one already supplied by this source run or a later one."""
    with files_lock:
        base = folder(thread)
        target = inside(base, path)
        shown = str(target.relative_to(base.resolve()))
        if source is not None and current(thread, target, source):
            return {"path": shown, "bytes": target.stat().st_size, "written": False}
        write_beneath(thread, shown, data)
        if source is not None:
            save(thread, sources={**load(thread).get("sources", {}), str(target): source})
        return {"path": shown, "bytes": len(data), "written": True}


def write_beneath(thread: str, name: str, data: bytes) -> None:
    """Write a file in the conversation's folder by its checked path there, making its folders.

    Like `read`, open each component relative to the preceding directory descriptor, following no symlink: a running
    command that swaps a checked folder for a symlink has the write refused, not sent where the symlink leads.
    """
    *folders, last = name.split("/")
    directory = os.open(WORKSPACE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in [thread, *folders]:
            with contextlib.suppress(FileExistsError):
                os.mkdir(part, dir_fd=directory)
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
        with os.fdopen(os.open(last, flags, 0o666, dir_fd=directory), "wb") as file:
            file.write(data)
    finally:
        os.close(directory)


def stop(task: str) -> bool:
    """Stop the task's command and everything it started; False when none runs."""
    with lock:
        process = running.get(task)
    if process is None:
        return False
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:  # it ended meanwhile
        pass
    return True


def listing(thread: str, path: str, limit: int) -> dict:
    """The regular files at a path of the working folder: the file itself, or those beneath a folder, each by its path
    from that folder, in name order and at most `limit`. Symlinks are neither listed nor entered, as `read` takes none."""
    if not isinstance(thread, str) or not ID.fullmatch(thread):
        raise Refused("thread must be a conversation id")
    base = WORKSPACE / thread
    if isinstance(path, str):
        path = path.removeprefix(f"{base}/")
    if not base.is_dir():
        raise FileNotFoundError(path)
    target = inside(base, path)
    if target.is_file():
        return {"folder": False, "files": [{"path": target.name, "bytes": target.stat().st_size}]}
    if not target.is_dir():
        raise FileNotFoundError(path)
    files = []
    for folder_path, folders, names in os.walk(target):  # not through symlinks to folders
        folders.sort()
        for name in sorted(names):
            file = Path(folder_path, name)
            if file.is_symlink() or not file.is_file():
                continue
            if len(files) >= limit:
                return {"folder": True, "files": files}
            files.append({"path": file.relative_to(target).as_posix(), "bytes": file.stat().st_size})
    return {"folder": True, "files": files}


def key(name: str) -> str:
    """What a project and its root folder share: the name in lower case, with "-" for what a folder's name cannot hold.
    Accents are composed alike: macOS may store a folder's name with them apart."""
    return re.sub(r'[\\/:*?"<>|]', "-", unicodedata.normalize("NFC", name.strip()).casefold())


def reference_folder(project: str) -> Path | None:
    """The reference folder in the root folder of the project by this name; None when it has none. Chosen among the
    folders there are, so no name leads out of PROJECTS."""
    if not isinstance(project, str):
        raise Refused("project must be a project's name")
    try:
        roots = sorted(path for path in PROJECTS.iterdir() if not path.name.startswith("."))
    except OSError:
        return None
    root = next((path for path in roots if key(path.name) == key(project)), None)
    return root / "reference" if root is not None and (root / "reference").is_dir() else None


def reference(project: str) -> dict:
    """The project's reference texts: where they are, and each by its folder's name, with the edition its VERSION file
    names ("" for none). Read anew each time, so a text put there or taken away needs no restart."""
    folder = reference_folder(project)
    try:
        texts = sorted(path for path in folder.iterdir() if path.is_dir() and not path.name.startswith(".")) if folder else []
    except OSError:  # one the runner may not read
        texts = []
    return {"folder": str(folder or ""), "texts": [{"name": printable(path.name), "version": version_of(path)} for path in texts]}


def printable(name: str) -> str:
    """The name with "?" for bytes that are no UTF-8, which no request to a model could carry."""
    return name.encode("utf-8", "replace").decode("utf-8")


def version_of(text: Path) -> str:
    try:
        with open(text / "VERSION", encoding="utf-8-sig", errors="replace") as file:
            return file.readline(VERSION_LENGTH).strip()
    except OSError:
        return ""


def read(thread: str, path: str) -> bytes:
    """Read a regular file, without following symlinks or creating a missing conversation.

    Open each component relative to the preceding directory descriptor so a running command cannot
    swap a checked directory for a symlink between checking and reading it.
    """
    if not isinstance(thread, str) or not ID.fullmatch(thread):
        raise Refused("thread must be a conversation id")
    if isinstance(path, str):
        path = path.removeprefix(f"{WORKSPACE / thread}/")
    parts = path.split("/") if isinstance(path, str) else []
    if not parts or any(part in ("", ".", "..") or "\x00" in part for part in parts):
        raise Refused("path must be a file name in the working folder")
    directory = os.open(WORKSPACE, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in [thread, *parts[:-1]]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:  # closed here, whatever it turns out to be: fdopen leaves one it refuses, such as a folder's, open
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise Refused("only regular files can be downloaded")
            with os.fdopen(descriptor, "rb", closefd=False) as file:
                data = file.read(MAX_FILE + 1)
        finally:
            os.close(descriptor)
        if len(data) > MAX_FILE:
            raise Refused(f"the file is over {MAX_FILE} bytes")
        with files_lock:  # a download is a use, of a folder expiry has not taken meanwhile
            if (WORKSPACE / thread).is_dir():
                mark_used(thread)
        return data
    except FileNotFoundError:
        raise
    except OSError as error:
        raise Refused("file cannot be downloaded") from error
    finally:
        os.close(directory)


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path == "/files/list":
            query = parse_qs(url.query)
            try:
                limit = int(query.get("limit", ["1000"])[0])
                self._send(200, listing(query.get("thread", [None])[0], query.get("path", [None])[0], limit))
            except FileNotFoundError:
                self._send(404, {"error": "no such file or folder"})
            except ValueError as error:
                self._send(400, {"error": str(error)})
        elif url.path == "/files":
            query = parse_qs(url.query)
            try:
                data = read(query.get("thread", [None])[0], query.get("path", [None])[0])
            except FileNotFoundError:
                return self._send(404, {"error": "no such file"})
            except ValueError as error:
                return self._send(400, {"error": str(error)})
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/status":
            self._send(200, {"ok": True})
        elif url.path == "/reference":
            self._send(200, reference(parse_qs(url.query).get("project", [""])[0]))
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        handlers = {
            "/run": lambda body: run(body.get("thread"), body.get("task"), body.get("script"), body.get("seconds", 120), body.get("project") or ""),
            "/write": lambda body: write(body.get("thread"), body.get("path"), body.get("content")),
            "/stop": lambda body: {"stopped": stop(body.get("task"))},
            "/delete": lambda body: {"deleted": delete(body.get("thread"))},
        }
        handler = handlers.get(self.path)
        if handler is None:
            return self._send(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._send(413, {"error": f"the request is over {MAX_BODY} bytes"})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise Refused("the request must be a JSON object")
            self._send(200, handler(body))
        except (Refused, ValueError) as error:
            self._send(400, {"error": str(error)})
        except OSError as error:  # a name too long, a folder where a file goes
            self._send(400, {"error": error.strerror or str(error)})

    def do_HEAD(self) -> None:
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        try:
            thread = query.get("thread", [None])[0]
            with files_lock:
                there = url.path == "/files" and current(thread, inside(
                    folder(thread), query.get("path", [None])[0]
                ), query.get("source", [None])[0])
        except (ValueError, OSError):  # refused, or the folder or its record cannot be used
            there = False
        self.send_response(200 if there else 404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_PUT(self) -> None:
        url = urlsplit(self.path)
        if url.path != "/files":
            return self._send(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_FILE:
            return self._send(413, {"error": f"the file is over {MAX_FILE} bytes"})
        query = parse_qs(url.query)
        try:
            self._send(200, put(
                query.get("thread", [None])[0], query.get("path", [None])[0], self.rfile.read(length),
                source=query.get("source", [None])[0],
            ))
        except (Refused, ValueError) as error:
            self._send(400, {"error": str(error)})
        except OSError as error:  # a name too long, a folder where the file goes
            self._send(400, {"error": f"the file cannot be written: {error.strerror}"})

    def log_message(self, format, *args) -> None:  # requests are the runtime's to log
        pass


class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def verify_request(self, request, client_address) -> bool:
        """Only a caller in another container, the runtime: its pid is not in this one's namespace, so it reads as 0.
        A command, which can reach the socket's file, is turned away."""
        pid, _, _ = struct.unpack("3i", request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        return pid == 0


if __name__ == "__main__":
    threading.Thread(target=expire_hourly, daemon=True).start()
    if SOCKET:
        Path(SOCKET).unlink(missing_ok=True)  # left by the runner's last start
        UnixHTTPServer(SOCKET, Handler).serve_forever()
    else:
        ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
