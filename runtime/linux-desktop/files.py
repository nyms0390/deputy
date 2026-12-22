"""The files of a Linux desktop's user, for the runtime's file copies, over HTTP on a Unix socket.

start.sh starts it as root with the socket's path and the user's name. The socket is root's alone to open, which only
the runtime is among those that share its folder; each request is then served by a process of its own that has become
the user, so it reaches what the user could and ends with the user's other programs when the desktop starts afresh.
Paths are taken from the user's home folder when relative, and ~ is that folder.

POST /files/list {paths, limit} -> {files: [{path, name, bytes}]}: each file named, and those beneath each folder
                                   named, hidden ones too, at most `limit`; name is from the folder's own name down
GET /files?path=&bytes=         -> that many bytes, the file's size as it was listed
PUT /files?path=, the file      -> {path}; makes missing folders and replaces a file there

What cannot be done returns 400 with {error}, which goes back to the agent."""

import json
import os
import pwd
import socketserver
import stat
import sys
import tempfile
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit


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
                case _:
                    return self._answer(404, b"")
        except OSError as error:  # not the user's to read or write, a disk that is full
            named = f"{error.filename}: " if error.filename else ""
            return self._refuse(f"{named}{error.strerror or error}")
        except (KeyError, TypeError, ValueError) as error:
            return self._refuse(str(error))
        self._answer(200, answer)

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
            os.environ["HOME"] = account.pw_dir
        os.umask(0o022)  # for the folders it makes
        super().finish_request(request, client_address)


if __name__ == "__main__":
    Server(*sys.argv[1:3]).serve_forever()
