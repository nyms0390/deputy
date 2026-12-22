"""The runtime's way into a Linux desktop besides its display: file copies, commands and its browser, over HTTP on a Unix socket.

start.sh starts it as root with the socket's path and the user's name. The socket is root's alone to open, which only
the runtime is among those that share its folder; each request is then served by a process of its own that has become
the user, so it reaches what the user could and ends with the user's other programs when the desktop starts afresh.
Paths are taken from the user's home folder when relative, and ~ is that folder.

POST /files/list {paths, limit} -> {files: [{path, name, bytes}]}: each file named, and those beneath each folder
                                   named, hidden ones too, at most `limit`; name is from the folder's own name down
GET /files?path=&bytes=         -> that many bytes, the file's size as it was listed
PUT /files?path=, the file      -> {path}; makes missing folders and replaces a file there
POST /commands {command, timeout} -> {state, exitCode, durationMs, output, outputTruncated}, as the Windows Tools host
                                   answers its exec.run: bash runs the command in the home folder, for `timeout` seconds
                                   at most. The headers come once it has started and the rest once it has ended. It is
                                   stopped when the runtime closes its side of the connection.
POST /browser/open              -> {} once Chromium runs and can be driven, opened when it was not running
POST /browser                   -> the headers, then the connection is the input and output of the browser tools' MCP
                                   server (chrome-devtools-mcp), one JSON message a line; it ends with the connection

What cannot be done returns 400 with {error}, which goes back to the agent."""

import contextlib
import ctypes
import json
import os
import pwd
import select
import selectors
import signal
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit


# Of what a command prints, the end that is kept: more than the runtime shows the agent.
OUTPUT_BYTES = 64 * 1024
EXIT_POLL_SECONDS = 0.05  # how often a command is asked whether it has ended
BROWSER_TOOLS = "/usr/local/lib/desktop/browser/build/src/bin/chrome-devtools-mcp.js"
BROWSER_SECONDS = 25  # for Chromium to open
REST_SECONDS = 0.2  # for what an ended command printed last, while a program it left running may print on


class Refused(ValueError):
    """A request that is not carried out; its message goes back to the agent."""


def full(path: str) -> str:
    if not path:
        raise Refused("a path is empty")
    return os.path.abspath(os.path.join(os.path.expanduser("~"), os.path.expanduser(path)))


def beneath(folder: str) -> Iterator[str]:
    """Every regular file beneath the folder, in name order. A link to a file is one; a link to a folder is not entered."""

    def unreadable(error: OSError) -> None:
        raise error

    for parent, folders, names in os.walk(folder, onerror=unreadable):
        folders.sort()
        for name in sorted(names):
            if os.path.isfile(file := os.path.join(parent, name)):
                yield file


def listing(paths: list[str], limit: int) -> dict:
    files = []
    for path in map(full, paths):
        if path == "/":
            raise Refused("/ is the whole computer: name a folder in it")
        if os.path.isdir(path):
            found = beneath(path)
        elif os.path.isfile(path):
            found = iter([path])
        else:
            raise Refused(f"there is no file or folder {path}")
        for file in found:
            if len(files) >= limit:
                return {"files": files}
            try:
                file.encode()
            except UnicodeEncodeError:
                raise Refused(f"the name of {file!a} is not readable text (UTF-8)") from None
            name = os.path.relpath(file, os.path.dirname(path))
            files.append({"path": file, "name": name, "bytes": os.path.getsize(file)})
    return {"files": files}


def read(path: str, size: int) -> bytes:
    with open(path, "rb") as file:
        data = file.read(size)
    if len(data) < size:
        raise Refused(f"{path} changed while it was read")
    return data


def write(path: str, data: bytes) -> dict:
    target = os.path.realpath(full(path))  # a link there stays, and what it leads to is replaced
    if path.endswith("/") or os.path.isdir(target):
        raise Refused(f"{target} is a folder: give the file name too")
    if os.path.exists(target) and not os.path.isfile(target):
        raise Refused(f"{target} is not a regular file")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    # Whole or not at all: a disk that fills meanwhile leaves the file that was there.
    mode = stat.S_IMODE(os.stat(target).st_mode) if os.path.exists(target) else 0o644
    written = None
    try:
        descriptor, written = tempfile.mkstemp(prefix=".copy-", dir=os.path.dirname(target))
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
        os.chmod(written, mode)
        os.replace(written, target)
    except OSError as error:
        if written is not None:
            os.unlink(written)
        raise Refused(f"{target}: {error.strerror}") from None
    return {"path": target}


PR_SET_CHILD_SUBREAPER = 36  # linux/prctl.h: what a descendant leaves running becomes this process's child, not init's


def descendants() -> list[int]:
    """The processes this one started, those they started, and so on, whatever group or session they are in."""
    children: dict[int, list[int]] = {}
    for each in filter(str.isdigit, os.listdir("/proc")):
        with contextlib.suppress(OSError), open(f"/proc/{each}/stat", "rb") as file:
            parent = int(file.read().rpartition(b")")[2].split()[1])  # after the name, which may hold anything
            children.setdefault(parent, []).append(int(each))
    found, waiting = [], [os.getpid()]
    while waiting:
        started = children.get(waiting.pop(), [])
        found += started
        waiting += started
    return found


def end(process: subprocess.Popen) -> None:
    """End a command and all it started: again until none is left, as one may start another meanwhile."""
    while left := descendants():
        for each in left:
            with contextlib.suppress(ProcessLookupError):
                os.kill(each, signal.SIGKILL)
        process.wait()
        with contextlib.suppress(ChildProcessError):
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        time.sleep(0.005)


def run(command: str, timeout: float, connection: socket.socket, started: Callable[[], None]) -> dict:
    """Run a command to its end, its timeout, or the runtime closing its side of `connection`; the last two stop it
    and what it started. What it started and left running when it ended by itself goes on."""
    ctypes.CDLL(None).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
    begun = time.monotonic()
    process = subprocess.Popen(["bash", "-c", command], cwd=os.path.expanduser("~"), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    state, output, cut = "", b"", False
    try:
        started()
        with selectors.DefaultSelector() as waiting:
            waiting.register(process.stdout, selectors.EVENT_READ)
            waiting.register(connection, selectors.EVENT_READ)

            def printed(seconds: float) -> bool:
                """Take what is printed within the time; whether the runtime closed its side instead."""
                nonlocal output, cut
                for key, _ in waiting.select(seconds):
                    if key.fileobj is connection:
                        return True
                    if not (more := os.read(process.stdout.fileno(), OUTPUT_BYTES)):
                        waiting.unregister(process.stdout)
                    output += more
                    cut, output = cut or len(output) > OUTPUT_BYTES, output[-OUTPUT_BYTES:]
                return False

            while process.poll() is None:
                left = begun + timeout - time.monotonic()
                if left <= 0 or printed(min(left, EXIT_POLL_SECONDS)):
                    state = "timed_out" if left <= 0 else "cancelled"
                    break
            if state:
                end(process)
            rest = time.monotonic() + REST_SECONDS
            waiting.unregister(connection)
            while waiting.get_map() and waiting.select(0) and time.monotonic() < rest:
                printed(0)
            left_running = bool(waiting.get_map())
    except BaseException:  # nobody to answer
        end(process)
        raise
    if left_running:  # a program that holds the pipe would end on a broken one: its output is read and dropped
        subprocess.Popen(["cat"], stdin=process.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    code = process.returncode
    return {"state": state or ("completed" if code == 0 else "failed"),
            "exitCode": code if code >= 0 else 128 - code,  # ended by a signal: as a shell tells it
            "durationMs": round((time.monotonic() - begun) * 1000),
            "output": output.decode(errors="replace"), "outputTruncated": cut}


def browser_address() -> str:
    """Where Chromium takes DevTools connections: the port the image starts it with, on the desktop's own loopback."""
    return f"http://127.0.0.1:{os.environ['CHROMIUM_PORT']}"


def browser_runs() -> bool:
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with direct.open(f"{browser_address()}/json/version", timeout=2):
            return True
    except OSError:
        return False


def open_browser() -> dict:
    """Open Chromium as the dock does, when it is not running. It stays open as any app the user opened."""
    if browser_runs():
        return {}
    subprocess.Popen(["chromium"], cwd=os.path.expanduser("~"), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    until = time.monotonic() + BROWSER_SECONDS
    while time.monotonic() < until:
        time.sleep(0.1)
        if browser_runs():
            return {}
    raise Refused("Chromium did not open")


def serve_browser_tools(connection: socket.socket, started: Callable[[], None]) -> None:
    """Join the browser tools' server to the connection, for as long as the runtime keeps it."""
    server = subprocess.Popen(
        ["node", BROWSER_TOOLS, "--browserUrl", browser_address(), "--no-usage-statistics", "--no-performance-crux"],
        cwd=os.path.expanduser("~"), env={**os.environ, "CHROME_DEVTOOLS_MCP_NO_UPDATE_CHECKS": "1"},
        stdin=connection, stdout=connection, stderr=subprocess.DEVNULL,
    )
    try:
        started()  # the server says nothing before it is asked, which the runtime does once it has the headers
        closed = select.poll()
        closed.register(connection, select.POLLRDHUP)
        while server.poll() is None and not closed.poll(200):
            pass
    finally:
        server.kill()
        server.wait()


class Handler(BaseHTTPRequestHandler):
    def _answer(self, status: int, data: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _refuse(self, why: str) -> None:
        why = why.encode(errors="replace").decode()  # a file's name may be no text
        self._answer(400, json.dumps({"error": why}).encode())

    def _serve(self) -> None:
        # Read before anything is refused, so that the runtime gets the answer and not a broken connection.
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if len(body) < length:  # the runtime gave up on it, as when its task was stopped: nobody to answer
            return
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        try:
            match self.command, url.path:
                case "POST", "/files/list":
                    answer = json.dumps(listing(**json.loads(body))).encode()
                case "GET", "/files":
                    answer = read(query["path"][0], int(query["bytes"][0]))
                case "PUT", "/files":
                    answer = json.dumps(write(query["path"][0], body)).encode()
                case "POST", "/commands":
                    return self._command(**json.loads(body))
                case "POST", "/browser/open":
                    answer = json.dumps(open_browser()).encode()
                case "POST", "/browser":
                    return serve_browser_tools(self.connection, self._started)
                case _:
                    return self._answer(404, b"")
        except OSError as error:  # not the user's to read or write, a disk that is full
            named = f"{error.filename}: " if error.filename else ""
            return self._refuse(f"{named}{error.strerror or error}")
        except (KeyError, TypeError, ValueError) as error:
            return self._refuse(str(error))
        self._answer(200, answer)

    def _command(self, command: str, timeout: float) -> None:
        self.wfile.write(json.dumps(run(command, timeout, self.connection, self._started)).encode())

    def _started(self) -> None:
        self.send_response(200)
        self.end_headers()  # no length: the answer ends with the connection

    do_GET = do_POST = do_PUT = _serve

    def log_message(self, format, *args) -> None:  # requests are the runtime's to log
        pass


class Server(socketserver.ForkingMixIn, socketserver.UnixStreamServer):
    def __init__(self, path: str, user: str):
        self.user = user
        before = os.umask(0o177)  # the socket opens to its owner alone from the start
        try:
            super().__init__(path, Handler)
        finally:
            os.umask(before)

    def finish_request(self, request, client_address) -> None:
        """In the request's own process: become the user for good, then serve it."""
        self.socket.close()
        account = pwd.getpwnam(self.user)
        if os.getuid() != account.pw_uid:
            os.initgroups(self.user, account.pw_gid)
            os.setgid(account.pw_gid)
            os.setuid(account.pw_uid)
            os.environ |= {"HOME": account.pw_dir, "USER": self.user, "LOGNAME": self.user, "SHELL": account.pw_shell}
        os.umask(0o022)  # for the folders it makes
        super().finish_request(request, client_address)


if __name__ == "__main__":
    Server(*sys.argv[1:3]).serve_forever()
