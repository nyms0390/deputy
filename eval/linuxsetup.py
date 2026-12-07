"""Build a task's starting state on a Linux desktop, without the agent: a bash script run as the desktop's user in its
container (docker exec), as the user's own shell would. On Windows the same steps go through the Run dialog
(winsetup.py); here nothing is typed on the screen.

Paths under ev/, docs/ and desktop/ are ~/ev, ~/Documents and ~/Desktop. A start step's arguments that begin with one
of those are paths too, so `chromium ev/{name}/report.html` opens that file."""

import base64
import shlex

FOLDERS = {"ev": "$HOME/ev", "docs": "$HOME/Documents", "desktop": "$HOME/Desktop"}
# Apps started detached, then waited for: until a window shows and the screen has had a moment to draw.
WINDOW_WAIT = "for _ in $(seq 100); do wmctrl -l | awk '$2 != -1' | grep -q . && break; sleep 0.1; done; sleep 2"


def path(text: str) -> str:
    """A setup path as bash: its folder's variable, then the rest quoted."""
    folder, _, rest = text.partition("/")
    if folder not in FOLDERS:
        raise ValueError(f"setup paths start with ev/, docs/ or desktop/: {text}")
    return f'"{FOLDERS[folder]}"/{shlex.quote(rest)}' if rest else f'"{FOLDERS[folder]}"'


def argument(text: str) -> str:
    return path(text) if text.partition("/")[0] in FOLDERS else shlex.quote(text)


def step_script(step: dict) -> str:
    """One setup step as bash: start an app (target, args) or close every window (close-windows); or, on a path,
    folder, file (empty, or with text), download (url) or open (in the app the desktop opens it with)."""
    match step["type"]:
        case "start":
            command = " ".join([shlex.quote(step["target"]), *map(argument, step.get("args", []))])
            return f"setsid -f {command} >/dev/null 2>&1; {WINDOW_WAIT}"
        case "close-windows":  # politely, then the apps still open; not the dock, which is on every workspace (-1)
            return ("{ wmctrl -l | awk '$2 != -1 {print $1}' | xargs -r -n1 wmctrl -i -c; sleep 2; "
                    "pkill -x chromium; pkill -x lxterminal; pkill -x pcmanfm; sleep 1; } || true")
        case "folder":
            return f"mkdir -p {path(step['path'])}"
        case "file" if "text" in step:  # through base64, so any character survives
            data = base64.b64encode(step["text"].encode()).decode()
            return f"mkdir -p \"$(dirname {path(step['path'])})\"; printf %s {data} | base64 -d > {path(step['path'])}"
        case "file":
            return f"touch {path(step['path'])}"
        case "download":
            return (f"python3 -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' "
                    f"{shlex.quote(step['url'])} {path(step['path'])}")
        case "open":
            return f"setsid -f xdg-open {path(step['path'])} >/dev/null 2>&1; {WINDOW_WAIT}"
    raise ValueError(f"unknown setup step on Linux: {step['type']}")


def setup_script(steps: list[dict]) -> str:
    """The steps as one bash script that stops at the first that fails."""
    return "\n".join(["set -euo pipefail", "cd \"$HOME\"", *map(step_script, steps)]) + "\n"
