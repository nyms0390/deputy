"""Build a task's starting state on a Linux desktop and read its end state, without the agent: a bash script run as the desktop's user in its
container (docker exec), as the user's own shell would. On Windows the same steps go through the Run dialog
(winsetup.py); here nothing is typed on the screen.

Paths under ev/, docs/ and desktop/ are ~/ev, ~/Documents and ~/Desktop. A start step's arguments that begin with one
of those are paths too, so `chromium ev/{name}/report.html` opens that file."""

import base64
import json
import shlex

FOLDERS = {"ev": "$HOME/ev", "docs": "$HOME/Documents", "desktop": "$HOME/Desktop"}
# Apps started detached, then waited for: until a window shows and the screen has had a moment to draw.
WINDOW_WAIT = "for _ in $(seq 100); do wmctrl -l | awk '$2 != -1' | grep -q . && break; sleep 0.1; done; sleep 2"


# The test's pages, served to the browser in this container alone. What a page sends to /event is kept as a line of
# events.jsonl, which is made once the server listens. It runs until the next test's server takes its place or an hour
# has passed.
SERVER = """\
import sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
root = Path(sys.argv[1])
events = root / "events.jsonl"
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        page = root / Path(self.path.partition("?")[0]).name
        found = page.suffix == ".html" and page.is_file()
        self.send_response(200 if found else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if found:
            self.wfile.write(page.read_bytes())
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        with events.open("ab") as log:
            log.write(body + b"\\n")
        self.send_response(204)
        self.end_headers()
    def log_message(self, *args):
        pass
server = ThreadingHTTPServer(("127.0.0.1", 8731), Handler)
events.write_bytes(b"")
threading.Timer(3600, server.shutdown).start()
server.serve_forever()
"""
# What a read asks for, one JSON list for all of them: a file's bytes as base64, a folder's names beneath it, or null.
READER = """\
import base64, json, os, sys
from pathlib import Path
found = []
for kind, path in json.loads(sys.argv[1]):
    path = Path(os.path.expandvars(path))
    if kind == "file":
        found.append(base64.b64encode(path.read_bytes()).decode() if path.is_file() else None)
    else:
        found.append([each.relative_to(path).as_posix() + "/" * each.is_dir() for each in sorted(path.rglob("*"))
                      if not each.name.startswith(".")] if path.is_dir() else None)
print(json.dumps(found))
"""


def path(text: str) -> str:
    """A setup path as bash: its folder's variable, then the rest quoted."""
    folder, _, rest = text.partition("/")
    if folder not in FOLDERS:
        raise ValueError(f"paths start with ev/, docs/ or desktop/: {text}")
    return f'"{FOLDERS[folder]}"/{shlex.quote(rest)}' if rest else f'"{FOLDERS[folder]}"'


def argument(text: str) -> str:
    return path(text) if text.partition("/")[0] in FOLDERS else shlex.quote(text)


def step_script(step: dict) -> str:
    """One setup step as bash: start an app (target, args) or close every window (close-windows); or, on a path,
    folder, file (empty, or with text, or data as base64), open (in the app the desktop opens it with) or serve (the
    pages in a folder: SERVER)."""
    match step["type"]:
        case "start":
            command = " ".join([shlex.quote(step["target"]), *map(argument, step.get("args", []))])
            return f"setsid -f {command} >/dev/null 2>&1; {WINDOW_WAIT}"
        case "close-windows":  # politely, then the apps still open; not the dock, which is on every workspace (-1)
            return ("{ wmctrl -l | awk '$2 != -1 {print $1}' | xargs -r -n1 wmctrl -i -c; sleep 2; "
                    "pkill -x chromium; pkill -x lxterminal; pkill -x pcmanfm; sleep 1; } || true")
        case "folder":
            return f"mkdir -p {path(step['path'])}"
        case "file" if "data" in step or "text" in step:  # through base64, so any character survives
            data = step.get("data") or base64.b64encode(step.get("text", "").encode()).decode()
            return f"mkdir -p \"$(dirname {path(step['path'])})\"; printf %s {data} | base64 -d > {path(step['path'])}"
        case "file":
            return f"touch {path(step['path'])}"
        case "serve":  # the one before it gives up its port
            site, id = path(step["path"]), path("ev/.site/server.id")
            return (f"if [ -f {id} ]; then kill $(cat {id}) 2>/dev/null || true; sleep 0.5; fi; rm -f {site}/events.jsonl; "
                    f"setsid python3 -c {shlex.quote(SERVER)} {site} >/dev/null 2>&1 & echo $! > {id}; "
                    f"for _ in $(seq 100); do [ -f {site}/events.jsonl ] && break; sleep 0.1; done; "
                    f"[ -f {site}/events.jsonl ] || {{ echo 'the page server did not start' >&2; exit 1; }}")
        case "open":
            return f"setsid -f xdg-open {path(step['path'])} >/dev/null 2>&1; {WINDOW_WAIT}"
    raise ValueError(f"unknown setup step on Linux: {step['type']}")


def setup_script(steps: list[dict]) -> str:
    """The steps as one bash script that stops at the first that fails."""
    return "\n".join(["set -euo pipefail", "cd \"$HOME\"", *map(step_script, steps)]) + "\n"


def read_script(reads: list[dict]) -> str:
    """The reads as one bash script that prints what they found, as JSON (READER)."""
    if other := [read["read"] for read in reads if read["read"] not in ("file", "folder")]:
        raise ValueError(f"nothing on Linux to read as {other[0]}")
    asked = json.dumps([[read["read"], f"{FOLDERS[place]}/{rest}"] for read in reads
                        for place, _, rest in [read["path"].partition("/")]], ensure_ascii=False)
    return f"python3 -c {shlex.quote(READER)} {shlex.quote(asked)}\n"
