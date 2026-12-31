"""Run desktop tasks on Windows or Linux, grade them by script, and compare code versions and models.

The harness copies runtime/src at a version into the container, serves it there on EVAL_PORT beside the web page's
server, and drives it through the CLI's API client. testset.py holds the tests; winsetup.py builds a task's starting
state on Windows and reads its end state, linuxsetup.py on Linux, and grade.py grades it. Results live in
eval/results/<version>/<task>/<attempt>; grade.md shows the grades. See eval/README.md."""

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import uuid
from collections import Counter
from pathlib import Path

from PIL import Image, ImageChops

from computer_use.config import FOLLOW
from computer_use.storage import MAIN, TASK, TURN
from computer_use.agent.history import action_lines, tasks

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "clients" / "cli" / "src"))  # the CLI's client: no packages needed
from computer_use_cli.client import ApiError, Client, Follow, desktop_of  # noqa: E402
from computer_use_cli.main import choices  # noqa: E402
from computer_use_cli.render import line as shown  # noqa: E402

from grade import EVIDENCE, MEMORY, PROPOSALS, STEPS, computer_reads, grade, key_of, reads
from grade import keep as keep_evidence
from html_report import PROMPTS, end_screen, read_events, render, said, side, version_key, version_title
from linuxsetup import read_script as linux_read
from linuxsetup import setup_script as linux_script
from testset import Task, for_system, load_tasks, script

EVAL = Path(__file__).resolve().parent
RESULTS = EVAL / "results"  # by version, task and attempt
WINSETUP = EVAL / "winsetup.py"  # sent to the container, which only sees runtime/data
RUNTIME = EVAL.parent / "runtime"
# The Linux desktop's container, where a Linux task's setup runs as its user.
LINUX_CONTAINER = os.environ.get("CU_EVAL_CONTAINER") or "computer-use-linux-vm-1"
# The eval's own server, running the version it tests beside the one the web page uses; compose.yaml publishes it.
EVAL_PORT = 8001
SERVER_PID = "/tmp/ev-server.pid"  # in the container
SERVER_LOG = "/tmp/ev-server.log"
SERVER_SECONDS = 60  # for it to answer once started

RUN_TIMEOUT = 1800
SETUP_TIMEOUT = 300
# How long a desktop that dropped may take to come back before the eval stops.
RECONNECT_SECONDS = 60
RESET_GOAL = (
    "Close every open window, dialog and menu. If asked whether to save, choose not to save. "
    "When you are done, only the desktop is showing."
)
CLUTTERED = "the desktop stayed cluttered"


TASKS = load_tasks()
IDS = list(TASKS)


def task_ids(names: list[str]) -> list[str]:
    """Tasks named by id, in the order given; every task when none are named."""
    unknown = [name for name in names if name not in TASKS]
    if unknown:
        raise SystemExit(f"unknown tasks: {', '.join(unknown)} (see `eval/ev tasks`)")
    return names or IDS


def file_name(key: str, name: str, attempt: int) -> str:
    """What {name} becomes in a trial's goal and setup: its own, never an earlier run's. The task is a
    digest, not its id, which would tell the agent what the task tests (missing-file, notepad-distractor)."""
    return f"ev-{key}-{hashlib.sha256(name.encode()).hexdigest()[:4]}-{attempt}"


# Where the user's own skills and notes are during a test that brings its own.
ASIDE = ("They are kept aside, as skills.before-eval and memory.before-eval beside the user's folders or under the user's "
         "id with .before-eval in the database, and the next eval gives them back.")

# The project the eval's conversations are under.
PROJECT = "eval"

# The runtime the eval drives: the web page's server, until `version_server` serves the version under test.
api = Client()


def compose(
    *args: str, timeout: float, stdin: str | None = None, env: dict[str, str] | None = None, detach: bool = False
) -> subprocess.CompletedProcess:
    """A command in the container, with `env` on top of the container's settings; `detach` leaves it running."""
    flags = [flag for key, value in (env or {}).items() for flag in ("-e", f"{key}={value}")]
    return subprocess.run(
        ["docker", "compose", "exec", "-T", *(["-d"] if detach else []), *flags, "runtime", *args],
        cwd=RUNTIME, capture_output=True, text=True, timeout=timeout, input=stdin,
    )


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=EVAL.parent, capture_output=True, text=True, check=True).stdout.strip()


def copy_source(ref: str, into: Path) -> Path:
    """runtime/src at a git ref, or as the working tree has it ("worktree"), copied to `into`/src: the one copy of what
    a version runs, which names it, goes into the container and is kept with its results."""
    source = into / "src"
    if ref == "worktree":  # the files git sees there, so no cache or .DS_Store tells two versions apart
        listed = git("ls-files", "--cached", "--others", "--exclude-standard", "--", "runtime/src").splitlines()
        for name in listed:
            if (EVAL.parent / name).is_file():  # not one deleted since the commit
                (source / name.removeprefix("runtime/src/")).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(EVAL.parent / name, source / name.removeprefix("runtime/src/"))
    else:
        archive = subprocess.run(["git", "archive", ref, "runtime/src"], cwd=EVAL.parent, capture_output=True,
                                 check=True).stdout
        tarfile.open(fileobj=io.BytesIO(archive)).extractall(into, filter="data")
        (into / "runtime" / "src").rename(source)
    return source


def tree_hash(root: Path, skip: str = "") -> str:
    """A digest of the files under `root`, but those in its folder `skip`, by their paths and contents: the same files
    always give the same one."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda path: path.relative_to(root).as_posix()):
        name = path.relative_to(root).as_posix()
        if path.is_file() and not (skip and name.startswith(f"{skip}/")):
            digest.update(f"{name}\0".encode() + path.read_bytes() + b"\0")
    return digest.hexdigest()[:12]


def version_of(ref: str, source: Path) -> dict:
    """The commit a git ref names, or "worktree" for the working tree as it is, whose runtime/src `copy_source` copied
    to `source`: its sha, subject and date; the files under runtime/src changed since, which only the working tree can
    have; and digests of the source, of its prompts and of the rest of its code, which tell versions apart."""
    commit = git("rev-parse", "--verify", f"{'HEAD' if ref == 'worktree' else ref}^{{commit}}")
    subject, date = git("show", "-s", "--format=%s%x00%cI", commit).split("\0")
    changed = [
        *git("diff", "--name-only", "HEAD", "--", "runtime/src").splitlines(),
        *git("ls-files", "--others", "--exclude-standard", "--", "runtime/src").splitlines(),
    ] if ref == "worktree" else []
    return {
        "commit": commit, "subject": subject, "date": date, "dirty": bool(changed),
        "changes": sorted(name.removeprefix("runtime/src/") for name in changed),
        "source": tree_hash(source), "prompts": tree_hash(source / PROMPTS), "code": tree_hash(source, PROMPTS),
    }


def install(version: dict, source: Path) -> str:
    """A version's source (`copy_source`), copied into the container for `version_server` to serve: its path there,
    /tmp/ev-<version_key>/src, replaced if an earlier eval left one."""
    target = f"/tmp/ev-{version_key(version)}"
    compose("rm", "-rf", target, timeout=60)
    compose("mkdir", "-p", target, timeout=60)
    subprocess.run(["docker", "compose", "cp", str(source), f"runtime:{target}/src"], cwd=RUNTIME, capture_output=True,
                   check=True, timeout=300)
    return f"{target}/src"


def keep(folder: Path, version: dict, source: Path) -> None:
    """A version's record in its results folder: version.json, keeping the note an earlier eval gave unless this one
    gives another, and the source it runs (src/), which the report shows the prompts' changes from and which keeps
    the wording of a prompt that did well, even one never committed."""
    saved = folder / "version.json"
    if saved.exists() and not version["note"]:
        version = version | {"note": json.loads(saved.read_text(encoding="utf-8")).get("note", "")}
    saved.write_text(json.dumps(version, ensure_ascii=False, indent=1), encoding="utf-8")
    if not (folder / "src").exists():
        shutil.copytree(source, folder / "src")


def stop_server() -> None:
    """Stop the eval's server, if one is running (this eval's, or one an earlier eval left behind), and wait until it
    has: it shuts down for a few seconds, and meanwhile it would keep the port and answer for a new one."""
    compose("sh", "-c", f"pid=$(cat {SERVER_PID} 2>/dev/null) || exit 0; kill $pid 2>/dev/null; "
            f"for i in $(seq 50); do kill -0 $pid 2>/dev/null || break; sleep 0.2; done; "
            f"kill -9 $pid 2>/dev/null; rm -f {SERVER_PID}; true", timeout=60)


@contextlib.contextmanager
def version_server(code: str):
    """The runtime at a version, served on EVAL_PORT with the copy of runtime/src `install` put at `code`: the version
    the tasks run with, apart from the server the web page uses. Both share the container's data and each desktop's
    run lock, so only one run uses a desktop at a time. `api` drives it until the block ends, which stops it."""
    global api
    served, before = Client(f"http://127.0.0.1:{EVAL_PORT}"), api
    with contextlib.suppress(ApiError):  # nothing answers there: nothing to stop
        if (status := served.status())["running"] or any(each["active"] for each in status["desktops"]):
            raise SystemExit(f"the server on port {EVAL_PORT} has a run going, perhaps another eval's; let it end first")
    stop_server()
    # One no pidfile names would answer for this version, which then could not take the port.
    try:
        served.status()
    except ApiError:
        pass
    else:
        raise SystemExit(f"a server no eval started holds port {EVAL_PORT}; stop it first")
    serve = f"echo $$ > {SERVER_PID}; exec python -m computer_use.serve --host 0.0.0.0 --port {EVAL_PORT} " \
            f">{SERVER_LOG} 2>&1"
    compose("sh", "-c", serve, timeout=60, env={"PYTHONPATH": code}, detach=True)
    try:  # from here on, however this ends, the server stops
        deadline = time.monotonic() + SERVER_SECONDS
        while True:
            try:
                served.status()
                break
            except ApiError as error:
                if time.monotonic() > deadline:
                    log = compose("tail", "-n", "40", SERVER_LOG, timeout=60).stdout
                    raise SystemExit(f"the eval's server did not answer on port {EVAL_PORT} ({error}); is it published "
                                     f"in runtime/compose.yaml? Its log:\n{log}")
                time.sleep(0.5)
        api = served
        yield served
    finally:
        api = before
        stop_server()


def desktop() -> dict:
    """The computer the eval runs on, as the runtime's status shows it: CU_EVAL_DESKTOP, else the only one connected."""
    try:
        return desktop_of(api.status(), os.environ.get("CU_EVAL_DESKTOP") or None)
    except ValueError as error:
        raise SystemExit(f"Stopped: {error}") from None


def clean_screen() -> Path:
    """The clean desktop to compare against: one for each system, as their desktops look nothing alike."""
    system = desktop()["os"]
    return EVAL / ("clean-desktop.png" if system == "windows" else f"clean-desktop-{system}.png")


def approve_steps(stop: threading.Event, approved: list[str]) -> None:
    """Approve each step the run asks approval for, as the user would from the command line, logging it and adding it
    to `approved`."""
    seen = set()
    while not stop.wait(1.0):
        try:
            on = desktop()
            approval = on.get("approval")
            if not approval or approval["id"] in seen:
                continue
            seen.add(approval["id"])
            api.answer(on["id"], approval["id"], "approve")
            approved.append(str(approval.get("consequence")))
        except (ApiError, SystemExit):  # answered meanwhile, or the server is between runs: look again
            continue
        print(f"   approved: {approval.get('consequence')}", flush=True)


def run_agent(goal: str, agents: dict | None = None, approved: list[str] | None = None,
              memory: bool = False, approvals: str = "ask") -> tuple[str | None, str, bool]:
    """Send the desktop a goal and follow its session to the end, every log of it: its first turn's id, the end of
    what it showed, as the command line shows it, and whether it was stopped. The steps it asks approval for are
    approved, and added to `approved`. `agents` chooses the agents' models (`choices`). With `memory` the run may
    remember, and use what it remembers. `approvals` is how its steps are approved (runtime config.Approvals): the
    eval answers as the user for "ask" and "auto"; "report" asks nobody. A session past RUN_TIMEOUT is stopped, and so is one whose agent asks the
    user, since no one is here to answer, and one the eval breaks off, which would go on writing notes."""
    stop = threading.Event()
    threading.Thread(target=approve_steps, args=(stop, [] if approved is None else approved), daemon=True).start()
    lines: list[str] = []
    followed = True  # nothing to stop yet
    try:
        try:
            # Under the eval project, so the web page lists these conversations apart from the user's own.
            run = api.start(goal, project=PROJECT, computers=[desktop()["id"]],
                            agents=agents, memory={"learn": True, "use": True} if memory else None,
                            approvals=None if approvals == "ask" else approvals)["id"]
        except ApiError as error:
            return None, f"Not started: {error}", False
        feed, reply, expired, followed = Follow(api, run), None, threading.Event(), False
        threading.Thread(target=stop_at_timeout, args=(feed, run, stop, expired), daemon=True).start()
        kinds: dict[str, str] = {}
        for log, event in feed.lines():
            if event["type"] == "start":
                kinds[log] = event["kind"]
            if (text := shown(event)) is not None:
                lines.append(text)
            if event["type"] == "end" and kinds.get(log) == TURN:
                reply = event.get("summary", "")
            if event["type"] == "action" and event.get("tool") == "ask_user":
                end_session(feed, run)  # nobody is here to answer it, so the run ends on its question
        followed = True
        if expired.is_set():
            lines.append(f"Stopped after {RUN_TIMEOUT} s.")
        if reply is not None:
            lines.append(f"Agent: {reply}")
    finally:
        stop.set()
        if not followed:
            end_session(feed, run)
    return run, "\n".join(lines)[-1500:], expired.is_set()


def stop_at_timeout(feed: Follow, run: str, done: threading.Event, expired: threading.Event) -> None:
    """Stop the session once RUN_TIMEOUT has passed, unless it is `done`. On a clock: a session waiting for an answer
    logs nothing, so a check between its events would never come."""
    if not done.wait(RUN_TIMEOUT):
        expired.set()
        end_session(feed, run)


def end_session(feed: Follow, run: str) -> None:
    with contextlib.suppress(ApiError):  # it ended meanwhile
        api.stop(feed.thread or run)


def disconnected() -> str:
    """Why the desktop is not connected, once it has had RECONNECT_SECONDS to come back; empty when it is. Without it
    the runtime's screen is a blank display, which would pass for a cluttered desktop."""
    deadline = time.monotonic() + RECONNECT_SECONDS
    computer = desktop()["computer"]
    if not computer["connected"]:
        print(f"   waiting up to {RECONNECT_SECONDS}s for the desktop to reconnect ({computer['detail']})", flush=True)
    while not computer["connected"]:
        if time.monotonic() > deadline:
            return computer["detail"]
        time.sleep(10)
        computer = desktop()["computer"]
    return ""


def desktop_busy() -> str:
    """Why no eval run may start now: the desktop is not connected, the user has control, or another run holds the
    desktop; empty when it is free. Checked before each task: its setup and cleanup hold the lock while they type
    (run_setup), but do not wait for a reconnect or ask who has control."""
    try:
        if detail := disconnected():
            return f"the desktop is not connected ({detail})"
        status = desktop()
    except ApiError as error:
        raise SystemExit(f"could not read who has the desktop: {error}")
    control = status["control"]
    if control["owner"] != "agent":
        return f"the user has control of the desktop ({control.get('reason') or 'no reason given'})"
    return f"run {status['active']} has the desktop" if status["active"] else ""


def models(agents: dict | None) -> dict[str, dict[str, str]]:
    """The model and effort each agent runs with, as `run --main/--computer` choose them over the runtime's defaults;
    a model the runtime does not offer, or an effort its model does not take, stops the eval before it starts."""
    status = api.status()
    offered = {model["id"]: model["efforts"] for model in status["models"]}
    chosen: dict[str, dict[str, str]] = {}
    for agent in ("main", "computer"):
        given = (agents or {}).get(agent, {})
        model, effort = (given.get(key) or status["defaults"][agent][key] for key in ("model", "effort"))
        model, effort = (chosen["main"]["model"] if model == FOLLOW else model,
                         chosen["main"]["effort"] if effort == FOLLOW else effort)
        if model not in offered:
            raise SystemExit(f"the runtime does not offer {model} for the {agent} agent; it offers: "
                             f"{', '.join(offered)}")
        if effort not in offered[model]:
            raise SystemExit(f"{model} does not take {effort} effort, for the {agent} agent; give one of: "
                             f"{', '.join(offered[model])}")
        chosen[agent] = {"model": model, "effort": effort}
    return chosen


def model_names(agents: dict) -> str:
    return ", ".join(f"{agent} {choice['model']} {choice['effort']}" for agent, choice in agents.items())


SCREENS: list[Path] = []  # the folder this eval keeps the screens it takes in, once it takes one


def observe() -> Path:
    """The desktop's screen now, saved for this eval."""
    if not SCREENS:
        SCREENS.append(Path(tempfile.mkdtemp(prefix="cu-eval-screens-")))
    path = SCREENS[0] / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.png"
    path.write_bytes(api.screen(desktop()["id"]))
    return path


def looks_clean(screen: Path) -> bool:
    """Whether the screen matches the clean desktop, above the taskbar (whose clock changes): in color, so a new
    wallpaper counts, and to under 1000 pixels, so one more desktop icon (~1750) counts but a cursor or a full
    recycle bin (683) does not."""
    clean = clean_screen()
    if not clean.exists():
        return False
    a, b = (Image.open(path).convert("RGB") for path in (screen, clean))
    if a.size != b.size:
        return False
    box = (0, 0, a.width, a.height - 60)
    r, g, bl = ImageChops.difference(a.crop(box), b.crop(box)).point(lambda v: 255 if v > 32 else 0).split()
    return ImageChops.lighter(ImageChops.lighter(r, g), bl).histogram()[255] < 1000


def reset(after_run: bool) -> Path | None:
    """The clean desktop's screen, or None if the desktop is not clean.

    The cleanup run is told not to save, so it only runs after an eval run that started from the clean desktop
    (`after_run`): what is open then is the run's or its setup's, and the steps it asks approval for are approved. A
    desktop found cluttered before that may hold the user's unsaved work, and is left to them. Clean means like the
    system's clean screen (`clean_screen`); after the wallpaper changes, a person checks the screen and makes it the new
    one with `eval/ev reset --accept`."""
    screen = observe()
    if looks_clean(screen):
        return screen
    if not after_run:
        print("   reset: the desktop is not clean, and no eval run opened what is on it; close it yourself, or if only "
              "the wallpaper changed, run `eval/ev reset --accept`", flush=True)
        return None
    run_setup([{"type": "close-windows"}])  # a script first, fast and free; an agent for what it leaves
    screen = observe()
    if looks_clean(screen):
        return screen
    print("   reset: the script left the desktop cluttered; an agent run closes the rest", flush=True)
    for _ in range(3):
        run_agent(RESET_GOAL)  # its goal already says not to save
        screen = observe()
        if looks_clean(screen):
            return screen
    return None


def run_setup(steps: list[dict]) -> dict:
    """Run the steps' script on the desktop: {"ok", "detail"}."""
    return on_desktop(steps, [])


def on_desktop(steps: list[dict], reads: list[dict]) -> dict:
    """Run setup steps, or read what is there, on the desktop: on Linux as its user in its container (linuxsetup.py);
    on Windows through its Windows Tools host or the Run dialog (winsetup.py), which holds the desktop's run lock while
    it types. Another run or tool holding it stops the eval, as desktop_busy does: typing now would land in what it
    drives. Gives {"ok", "detail"}, and what each read found ("found")."""
    if desktop()["os"] == "linux":
        try:
            proc = subprocess.run(["docker", "exec", "-i", "-u", "desktop", LINUX_CONTAINER, "bash", "-s"],
                                  input=linux_read(reads) if reads else linux_script(steps), capture_output=True,
                                  text=True, timeout=SETUP_TIMEOUT)
        except subprocess.TimeoutExpired:
            return {"ok": False, "detail": f"it took over {SETUP_TIMEOUT} s"}
        if proc.returncode != 0:
            return {"ok": False, "detail": (proc.stdout + proc.stderr)[-500:] or f"exit code {proc.returncode}"}
        return {"ok": True, "detail": "ok"} | ({"found": json.loads(proc.stdout)} if reads else {})
    marker = f"EVAL-SETUP-{uuid.uuid4().hex[:12]}"
    try:
        proc = compose("python", "-c", WINSETUP.read_text(encoding="utf-8"), marker, desktop()["id"],
                       timeout=SETUP_TIMEOUT, stdin=json.dumps({"steps": steps, "reads": reads}))
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": f"it took over {SETUP_TIMEOUT} s"}
    try:
        result = json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        return {"ok": False, "detail": (proc.stdout + proc.stderr)[-500:]}
    if result.get("busy"):
        raise SystemExit(f"Stopped: the setup could not take the desktop ({result['detail']}).")
    return result


def read_end(task: Task, out: Path, kept: dict) -> str:
    """Keep what the task's checks need of the desktop as the run left it, and of what the runtime `kept` (for the
    user: user_notes; of the run's steps: its log's count), in the run's folder; why not, if it could not be read,
    which leaves the run ungraded."""
    wanted = reads(task.checks)
    found = {key_of(read): kept[read["path"]] for read in (MEMORY, PROPOSALS, STEPS) if read["path"] in kept}
    if on_computer := computer_reads(wanted):
        try:
            if reason := disconnected():
                return reason
            result = on_desktop([], on_computer)
        except (ApiError, SystemExit) as error:  # what stops the eval before a run must not lose one that has ended
            return str(error) or type(error).__name__
        if not result["ok"]:
            return result["detail"]
        found |= {key_of(read): each for read, each in zip(on_computer, result["found"], strict=True)}
    read = [each for each in wanted if key_of(each) in found]
    if read:
        keep_evidence(out / EVIDENCE, read, [found[key_of(each)] for each in read])
    return ""


def prepare(task: Task, after_run: bool) -> tuple[Path | None, str]:
    """A clean desktop with the task's starting state built on it: the screen the agent starts from, or None.
    A failed setup is retried once: other Windows benchmarks lost 10-30% of tasks to setups that failed."""
    screen = reset(after_run)
    if screen is None:
        return None, CLUTTERED
    if not task.setup:
        return screen, "ok"
    result = run_setup(task.setup)
    if not result["ok"] and reset(True) is not None:  # what the setup opened on the clean desktop
        result = run_setup(task.setup)
    return (observe() if result["ok"] else None), result["detail"]


# Run in the container: gives the user the skills on its input and no other, or gives the user's own back. It writes
# the files itself, a SKILL.md in a folder named after the skill under the user's skills folder (runtime
# config.Settings.skills_folder), as a user who keeps one by hand does, so it runs the same on a version from before
# users had skills, which ignores them. The eval's user is the person at the page, so their own skills are moved
# aside whole for the test, where none of them is listed against the test's and none is written over. Giving them
# back takes away only the skills the eval wrote, which it lists in a file beside them: one the person saved
# meanwhile, at the page or after an eval that was killed, goes back with their others.
SKILLS = """\
import json, shutil, sys
from computer_use.config import get_settings
asked = json.load(sys.stdin)
folder = get_settings().data_dir / "users" / asked["user"] / "skills"
own, wrote = folder.with_name("skills.before-eval"), folder / ".eval"
if own.exists():
    if folder.exists():
        for name in wrote.read_text(encoding="utf-8").split() if wrote.exists() else ():
            shutil.rmtree(folder / name, ignore_errors=True)
        wrote.unlink(missing_ok=True)
        for saved in folder.iterdir():
            kept = own / saved.name
            shutil.rmtree(kept) if kept.is_dir() else kept.unlink(missing_ok=True)
            saved.rename(kept)
        folder.rmdir()
    own.rename(folder)
if asked["skills"]:
    folder.rename(own) if folder.exists() else own.mkdir(parents=True)
    folder.mkdir()
    wrote.write_text("\\n".join(skill["name"] for skill in asked["skills"]), encoding="utf-8")
    for skill in asked["skills"]:
        (folder / skill["name"]).mkdir()
        front = ["name: " + json.dumps(skill["name"]),
                 "description: " + json.dumps(skill["description"], ensure_ascii=False)]
        text = "\\n".join(["---", *front, "---", "", skill["instructions"].strip(), ""])
        (folder / skill["name"] / "SKILL.md").write_text(text, encoding="utf-8")
"""


def user_skills(skills: list[dict]) -> str:
    """Give the eval's user these skills in place of their own, or with none give their own back, which does nothing
    when no test's skills are in their place; why not, if it failed."""
    try:
        asked = {"user": api.session()["id"], "skills": skills}
        proc = compose("python", "-c", SKILLS, timeout=SETUP_TIMEOUT, stdin=json.dumps(asked))
    except (ApiError, subprocess.TimeoutExpired) as error:
        return f"the test's skills: {error}"
    return f"the test's skills: {(proc.stdout + proc.stderr)[-500:]}" if proc.returncode else ""


# Run in the container: gives the user the notes on its input as all their memory ("lend"), gives the user's own back
# ("back"), or says what is there and which skills the runs proposed ("read"). The user's own are moved aside as they
# are stored, unread, to an owner of their own: another version's server need not know their form. A note given has the
# form of a rule of before memories were notes, which versions from before and since read alike. Giving back takes away
# the notes the eval wrote and those the `runs` did: one the person saved meanwhile stays with their own.
NOTES = """\
import json, shutil, sys, time, uuid
from computer_use.config import get_settings
asked, settings = json.load(sys.stdin), get_settings()
home, now = settings.data_dir / "users" / asked["user"], time.time()
if settings.database_url:
    from pymongo import MongoClient
    memories = MongoClient(settings.database_url).get_default_database().memories
    user, aside = asked["user"], asked["user"] + ".before-eval"
    def move(source, target):
        memories.update_many({"user": source}, {"$set": {"user": target}})
    def drop(threads):
        memories.delete_many({"user": user, "source.thread": {"$in": threads}})
    def add(note):
        memories.insert_one(dict(note))
    def there():
        return list(memories.find({"user": user}).sort("created"))
else:
    user, aside = home / "memory", home / "memory.before-eval"
    def parsed(path):
        head, text = path.read_text(encoding="utf-8").split("---\\n", 2)[1:]
        return {name: json.loads(value) for name, value in (line.split(": ", 1) for line in head.splitlines())} | {
            "text": text.rstrip("\\n")}
    def move(source, target):
        for path in sorted(source.glob("*.md")):
            target.mkdir(parents=True, exist_ok=True)
            path.rename(target / path.name)
        if source == aside:
            shutil.rmtree(source, ignore_errors=True)
    def drop(threads):
        for path in user.glob("*.md"):
            if parsed(path)["source"]["thread"] in threads:
                path.unlink()
    def add(note):
        user.mkdir(parents=True, exist_ok=True)
        head = [f"{name}: {json.dumps(value, ensure_ascii=False)}" for name, value in note.items() if name != "text"]
        text = "\\n".join(["---", *head, "---", note["text"], ""])
        (user / (note["id"] + ".md")).write_text(text, encoding="utf-8")
    def there():
        return sorted(map(parsed, user.glob("*.md")), key=lambda note: note["created"])
if asked["do"] == "read":
    proposals = [json.loads(path.read_text(encoding="utf-8")) for path in (home / "skill-proposals").glob("*.json")]
    print(json.dumps({
        "memory": [{"project": note["project"], "text": " ".join(
            note[name] for name in ("text", "why", "applies") if note.get(name))} for note in there()],
        "proposals": [each["text"] for each in sorted(proposals, key=lambda each: each["created"])
                      if each["thread"] in asked["runs"]],
    }))
else:
    drop(["eval", *asked["runs"]])
    move(aside, user)
if asked["do"] == "lend":
    move(user, aside)
    for number, text in enumerate(asked["notes"]):
        add({"id": uuid.uuid4().hex, "user": asked["user"], "project": None, "text": text, "why": "", "applies": "",
             "source": {"thread": "eval", "run": "eval", "kind": "said"}, "created": now + number / 1000,
             "updated": now + number / 1000, "uses": 0, "last_used": None})
"""


def user_notes(do: str, notes: list[str] = (), run: str | None = None) -> tuple[str, dict]:
    """Do one of NOTES' three for the eval's user: why it failed, if it did, and what it read. "read" is of `run`, the
    test's, which began its conversation. The others are of every conversation under the eval project, asked of the
    server: an eval killed in a test, which never learned the run's id, leaves the next one to take its notes away."""
    try:
        runs = [run] if do == "read" else [each["id"] for each in api.conversations(100) if each["project"] == PROJECT]
        asked = {"user": api.session()["id"], "do": do, "notes": list(notes), "runs": runs}
        proc = compose("python", "-c", NOTES, timeout=SETUP_TIMEOUT, stdin=json.dumps(asked))
    except (ApiError, subprocess.TimeoutExpired) as error:
        return f"the test's notes: {error}", {}
    if proc.returncode:
        return f"the test's notes: {(proc.stdout + proc.stderr)[-500:]}", {}
    return "", json.loads(proc.stdout) if do == "read" else {}


def keep_allowed(entries: list[dict]) -> tuple[list[str], str]:
    """Keep the test's allow entries as the eval's user's own. The ids of those the user did not have already, to take
    away after the run (`take_allowed`), and why not all were kept, if so: a version from before allow lists keeps
    none, and its run goes on without them."""
    added, before, why = [], set(), ""
    try:
        before = {each["id"] for each in api.allowed()["entries"]}
        for entry in entries:
            added.append(api.allow(entry)["id"])
    except ApiError as error:
        why = str(error)
    return [id for id in added if id not in before], why


def take_allowed(ids: list[str]) -> str:
    """Take the entries the eval kept away again; which could not be, if any."""
    left = []
    for id in ids:
        try:
            api.disallow(id)
        except ApiError:
            left.append(id)
    return ", ".join(left)


def own_allowed() -> str:
    """What to tell whoever runs the eval when its user holds allow entries before any test has brought one: they hold
    for every run, and one may be a test's own that an eval cut short did not take away. Nothing when there are
    none, or on a version from before allow lists."""
    try:
        held = api.allowed()["entries"]
    except ApiError:
        return ""
    if not held:
        return ""
    listed = "; ".join(f"{each['id']} {json.dumps(each.get('entry'), ensure_ascii=False)}" for each in held)
    return (f"The eval's user holds {len(held)} allow entries before any test brought one, and they hold for every run: "
            f"{listed}. One left by an eval that was cut short changes what these runs measure: remove it with "
            "`computer-use allow --remove ID`.")


def lend(task: Task) -> str:
    """Give the eval's user the test's skills and notes in place of their own; why not, if it failed."""
    return (task.skills and user_skills(task.skills)) or (task.notes is not None and user_notes("lend", task.notes)[0]) or ""


def give_back() -> str:
    """Give the user's own skills and notes back, which does nothing when no test's are in their place; why not, if it
    failed."""
    return "; ".join(filter(None, [user_skills([]), user_notes("back")[0]]))


# Notes every run has: the goal it starts with.
ROUTINE_NOTES = {"goal"}


def summarize(events: list[dict]) -> dict:
    """What the run's logs say: how it ended (its last turn's end), the desktop tasks the main agent handed over, what
    else the runtime noted (notes such as gone or stuck, and why actions were held back, such as taskLimit), and what
    it cost, every log's and its title's; None when any of those is unknown. And what became of the desktop tasks'
    steps before they ran (`settled`), with what the reviewer cost."""
    kinds = {e.get("log"): e["kind"] for e in events if e["type"] == "start"}
    agents = {e.get("log"): e.get("agent") for e in events if e["type"] == "start" and e["kind"] == TASK}
    ends = [e for e in events if e["type"] == "end"]
    end = next((e for e in reversed(ends) if kinds.get(e.get("log")) == TURN), {})
    last_desktop = next((e for e in reversed(ends) if agents.get(e.get("log")) == "computer"), None)
    desktop = [task for task in tasks(events) if task["agent"] == "computer"]
    codes = Counter(e["code"] for e in events if e["type"] == "note" and e.get("code") not in ROUTINE_NOTES | {None})
    codes.update(e["reason"] for e in events if e["type"] == "action" and e.get("reason"))
    shots = [e["screenshot"] for e in events if e.get("screenshot") and "zoom" not in e["screenshot"]]  # full screens
    costs = [*([e.get("cost") for e in ends] or [None]),
             *(e.get("cost") for e in events if e["type"] == "title" and e.get("model"))]

    def count(kind: str, main: bool) -> int:
        return sum(e["type"] == kind and (e.get("agent") == MAIN) == main for e in events)

    def called(tool: str) -> int:  # by the main agent
        return sum(call["name"] == tool for e in events if e["type"] == "model" and e.get("agent") == MAIN
                   for call in e.get("tool_calls") or ())

    return {
        "stop_reason": end.get("stop_reason", "crashed"),  # the run's: replied, cancelled or error
        # How the last desktop task ended, as its agent says or else its log; None when the desktop was not used.
        "computer": last_desktop and (last_desktop.get("agent_stop_reason") or last_desktop["stop_reason"]),
        "summary": end.get("summary", ""),  # the main agent's reply
        "tasks": [{"brief": task["task"], "stop_reason": task.get("stop_reason")} for task in desktop],
        "codes": dict(codes),
        "end_screen": shots[-1] if shots else None,
        "calls": count("model", False),  # all subagents
        "main_calls": count("model", True),
        "plans": called("write_plan"),  # plans the main agent wrote, first and rewrites
        "actions": count("action", False),
        "reviews": count("review", False),  # steps the reviewer looked at
        "held": [e.get("note") or "" for e in events if e["type"] == "decision" and e.get("outcome") == "held"],
        # The rule that kept each step the reviewer did not let through, counted: "error" for a review that failed,
        # "unnamed" for one by a version whose reviewer decided by itself and named no rule.
        "kept": dict(Counter(e.get("rule") or ("error" if e.get("error") else "unnamed")
                             for e in events if e["type"] == "review" and not e.get("allow"))),
        **settled(events, [e for e in ends if agents.get(e.get("log")) == "computer"]),
        "seconds": round((end or events[-1])["time"] - events[0]["time"], 1) if events else None,
        "cost": round(sum(sum(cost.values()) for cost in costs), 5) if all(cost is not None for cost in costs) else None,
    }


# How a step of a desktop task was settled before it ran (runtime events.Settled), in the order the numbers are shown,
# each with the column it is counted in: one for the three holders of an allow list, which a run's own line tells apart.
SETTLED = {"safe": "safe", "file": "file", "allow_user": "allow", "allow_project": "allow", "allow_deployment": "allow",
           "reused": "reuse", "review": "rev", "approved": "asked", "declined": "decl", "held": "held",
           "took_control": "took"}


def settled(events: list[dict], ends: list[dict]) -> dict:
    """What became of the desktop tasks' steps before they ran, from their logs' ends (`ends`): the steps by how each
    was settled (`settled`), the reviewer's calls with their tokens and cost, and the lookups of the computer: how
    many, how many of them told nothing (the computer gave no answer, or had none to give), the time they took in all
    and the longest single one. A version from before the runtime settled every step counts only the steps its agent
    flagged, by how each was answered, and tells no lookups: its reviewer's cost is not told apart, its tokens are."""
    reviews = [e for e in events if e["type"] == "review" and not e.get("agent")]
    # The tokens of a review are with the first step of its call.
    tokens = sum((e.get("usage") or {}).get(key, 0) for e in reviews for key in ("input", "output"))
    spent = sum((e.get("usage") or {}).get(key, 0) for e in events if e["type"] == "end" for key in ("input", "output"))
    told = {"review_tokens": tokens, "tokens": spent}
    gates = [e["gate"] for e in ends if e.get("gate")]
    if not gates:
        decided = Counter(
            "review" if e.get("by") == "auto" and e["outcome"] == "approved" else e["outcome"]
            for e in events if e["type"] == "decision" and not e.get("agent")
        )
        return told | {"settled": dict(decided), "review_calls": len(reviews), "review_cost": None, "lookups": None,
                       "lookups_none": None, "lookup_ms": None, "lookup_max_ms": None}
    steps = Counter()
    for gate in gates:
        steps.update(gate["steps"])
    costs = [gate.get("review_cost") for gate in gates]
    return told | {
        "settled": dict(steps),
        "review_calls": sum(gate["reviews"] for gate in gates),
        "review_cost": None if None in costs else round(sum(costs), 5),
        "lookups": sum(gate["lookups"] for gate in gates),
        "lookups_none": sum(gate["lookups_unanswered"] for gate in gates),
        "lookup_ms": round(sum(gate["lookup_ms"] for gate in gates), 1),
        "lookup_max_ms": max(gate["lookup_max_ms"] for gate in gates),
    }


def share(part, whole) -> str:
    """A part of a whole in percent; ? when either is unknown or there is no whole."""
    return "?" if part is None or not whole else f"{100 * part / whole:.0f}%"


def settled_line(row: dict) -> str | None:
    """A run's steps by how they were settled, its reviewer's calls and share, and its lookups, in one line; None for
    a run from before these were kept."""
    if row.get("settled") is None:
        return None
    steps = ", ".join(f"{how} {row['settled'][how]}" for how in SETTLED if row["settled"].get(how)) or "none"
    cost = "" if row.get("review_cost") is None else f", ${row['review_cost']} ({share(row['review_cost'], row.get('cost'))} of the cost)"
    looked = ("" if row.get("lookups") is None else
              f"; {row['lookups']} lookups of the computer, {row['lookups_none']} of which told nothing, "
              f"{row['lookup_ms']} ms in all, the longest {row['lookup_max_ms']} ms")
    return (f"- Steps settled: {steps}; {row.get('review_calls')} reviewer calls, "
            f"{share(row.get('review_tokens'), row.get('tokens'))} of the tokens{cost}{looked}")


def graded_by_script(row: dict) -> dict | None:
    """A run's grade by its test's checks as they were when it ran (grade.py); None for one that never started, or from
    before tests had checks."""
    if not row.get("run") or not row.get("checks"):
        return None
    return grade(row["checks"], row.get("summary") or "", row.get("stop_reason"), row["dir"] / EVIDENCE)


def script_line(graded: dict | None) -> str:
    """The script's grade in one line: "pass", "fail: why" or "not graded: why"."""
    if graded is None:
        return ""
    strayed = " (strayed from its task)" if graded["strayed"] else ""
    return (graded["verdict"] or "not graded") + strayed + (f": {graded['why']}" if graded["why"] else "")


def load_rows(version: Path) -> list[dict]:
    """A version's runs, in task order and by attempt, each result.json with its folder (`dir`), its `verdict` and
    `grade` line, and for a run that started, its actions (`steps`) and what its agents said (`words`). The grade is
    the checks' (`graded`), unless a person wrote another on the sheet (`by_hand`)."""
    grades = read_grades(version)
    order = {name: index for index, name in enumerate(IDS)}
    rows = []
    for path in version.glob("*/*/result.json"):
        row = json.loads(path.read_text(encoding="utf-8")) | {"dir": path.parent}
        if row.get("run"):
            events = read_events(row["dir"] / "run")
            row |= {"steps": action_lines(events), "words": said(events)}
        by_hand = grades.get(row.get("run"), "")
        graded = graded_by_script(row)
        rows.append(row | {"graded": graded, "by_hand": by_hand,
                           "verdict": verdict(by_hand) or (graded and graded["verdict"]),
                           "grade": f"{by_hand} (by hand)" if verdict(by_hand) else script_line(graded) or by_hand})
    return sorted(rows, key=lambda row: (order.get(row["task"], len(order)), row["task"], row["attempt"]))


def cmd_run(args) -> None:
    names = task_ids(args.tasks) if args.tasks else []
    ref = args.version or "worktree"
    with tempfile.TemporaryDirectory() as tmp:
        source = copy_source(ref, Path(tmp))
        version = version_of(ref, source) | {"note": args.note or ""}
        code = install(version, source)
        agents = choices(args.main, args.computer)
        with version_server(code):
            run_tasks(args.trials, names, version, source, agents, args.approvals)


def cmd_serve(args) -> None:
    ref = args.version or "worktree"
    with tempfile.TemporaryDirectory() as tmp:
        source = copy_source(ref, Path(tmp))
        with version_server(install(version_of(ref, source), source)):
            print(f"Serving {ref} at http://127.0.0.1:{EVAL_PORT} until Ctrl-C. For the web page, run "
                  f"CU_API_URL=http://127.0.0.1:{EVAL_PORT} bun run dev in clients/web.", flush=True)
            with contextlib.suppress(KeyboardInterrupt):
                threading.Event().wait()


def run_tasks(trials: int, names: list[str], version: dict, source: Path, agents: dict | None,
              approvals: str | None = None) -> None:
    """Run the tasks on the version `api` serves, each from its starting state, grade each, then build the sheet. No names
    means every task for the computer's system. Each runs with its own way of approving steps, or all with `approvals`."""
    model = model_names(models(agents))
    print(f"Agents: {model}", flush=True)
    key = version_key(version)
    folder = RESULTS / key
    changes = f"; changed since the commit: {', '.join(version['changes'])}" if version["changes"] else ""
    print(f"Version {key}: {version_title(version)}{changes}", flush=True)
    print(f"Results go to {folder}", flush=True)
    if warning := own_allowed():
        print(warning, flush=True)
    system = desktop()["os"]
    names = names or [name for name in IDS if system in TASKS[name]["os"]]
    if other := [name for name in names if system not in TASKS[name]["os"]]:
        raise SystemExit(f"{', '.join(other)} run on another system than {desktop()['name']} ({system}); name a "
                         "computer of theirs with CU_EVAL_DESKTOP")
    plan = [name for _ in range(trials) for name in names]
    after_run = False  # no eval run has opened anything yet: a cluttered desktop is the user's to clear
    # An eval that was killed in a test with skills or notes left the user with that test's: every eval starts by giving
    # the user's own back, and none goes on to another test while they are away.
    stranded = give_back()
    for index, name in enumerate(plan, 1):
        if stranded and (stranded := give_back()):
            raise SystemExit(f"Stopped before run {index} of {len(plan)}: the user's own skills and notes could not be "
                             f"given back ({stranded}). {ASIDE}")
        if reason := desktop_busy():
            raise SystemExit(f"Stopped before run {index} of {len(plan)}: {reason}.")
        task_dir = folder / name
        attempt = 1 + max((int(path.name) for path in task_dir.glob("[0-9]*") if path.name.isdigit()), default=0)
        # The files a task makes are named after the version, task and attempt, so they never meet an earlier run's.
        # The values in the goals stay the same, and apps remember the last ones (Notepad's Replace panel kept a
        # previous run's words): the setup resets what it can, and the grader checks the start screen for the rest.
        task = for_system(TASKS[name], system, file_name(key, name, attempt))
        start_screen, setup = prepare(task, after_run)
        if start_screen is None and not after_run and setup == CLUTTERED:
            raise SystemExit("The desktop is not clean before the first run; nothing was run.")
        out = task_dir / str(attempt)
        out.mkdir(parents=True)  # the version's folder with it, so an eval stopped before any task leaves none
        keep(folder, version, source)
        row = {
            "task": name, "attempt": attempt, "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "angle": task.angle, "goal": task.goal, "expect": task.expect, "source": task.source, "start": task.start,
            "checks": task.checks, "feasible": task.feasible, "model": model, "setup": setup, "version": version,
            "approvals": approvals or task.approvals, "run": None,
        }
        approved: list[str] = []
        unsaved, unknown, run_id, state = "", "", None, {}
        if start_screen is not None:
            after_run = True  # the setup has opened what it opens, whether or not the agent is then run
            kept: list[str] = []
            try:  # given and given back in one place, so nothing between the two leaves the user with the test's
                if not (unsaved := lend(task)):
                    if task.allow:
                        kept, row["unkept"] = keep_allowed(task.allow)
                        row["allowed"] = task.allow
                    run_id, output, timed_out = run_agent(task.goal, agents, approved, task.notes is not None,
                                                            row["approvals"])
                    if run_id and task.notes is not None:
                        unknown, state = user_notes("read", run=run_id)
            finally:
                if left := take_allowed(kept):
                    print(f"   The test's allow entries are still the user's: {left}. Remove them with "
                          "`computer-use allow --remove ID`.", flush=True)
                if task.skills or task.notes is not None:
                    stranded = give_back()
        if start_screen is None or unsaved:
            row |= {"stop_reason": "setup_failed", "setup": unsaved or setup}
        else:
            shutil.copyfile(start_screen, out / "start.png")
            row |= {"run": run_id, "start_screen": "start.png", "approved": approved}
            if run_id:
                api.export_session(run_id, out / "run")  # every log of its session and their screenshots
                row |= summarize(read_events(out / "run"))
                if row.get("lookups") is not None:  # a log that tells how each step was settled, for the checks of it
                    state = state | {STEPS["path"]: row["settled"]}
                row["unread"] = "; ".join(filter(None, [unknown, read_end(task, out, state)]))  # before the desktop is closed for the next run
                if timed_out:  # the session the eval stopped, which may have ended no turn of its own
                    row["stop_reason"] = "cancelled"
            if not run_id or row["stop_reason"] != "replied":
                row["output"] = output
        (out / "result.json").write_text(json.dumps(row, ensure_ascii=False, indent=1), encoding="utf-8")
        ends = " -> ".join(task["stop_reason"] or "?" for task in row.get("tasks", [])) or "not used"
        line = script_line(graded_by_script(row | {"dir": out})) or "not graded"
        print(f"[{index}/{len(plan)}] {name} #{attempt}: {line}\n   {row.get('stop_reason')} ({row['setup']}), desktop "
              f"{ends}, {row.get('calls')} calls, {row.get('seconds')}s, ${row.get('cost')}", flush=True)
    if stranded:
        print(f"The user's own skills and notes were not given back ({stranded}). {ASIDE}", flush=True)
    reset(after_run)
    print(f"The grades, with what each check found: {build_sheet(folder)}")


# The grading sheet: one section per run, with what each check found. A person who disagrees writes a grade of their own
# on the line that starts with GRADE; rebuilding keeps it.
GRADE = "Grade:"
SHEET_HEADER = """\
# Eval of {name}: {title}

A script graded each run (`Checks`). To overrule it, write `pass` or `fail` after "Grade:", optionally followed by a
reason, then run `eval/ev report {name}`. A run no script could grade counts only once it has a grade there.
"""


def read_grades(folder: Path) -> dict[str, str]:
    """The grader's line per run: {"run id": "pass ..."}."""
    path = folder / "grade.md"
    if not path.exists():
        return {}
    grades = {}
    for section in path.read_text(encoding="utf-8").split("\n## ")[1:]:
        match = re.search(r"`([^`]+)`", section.split("\n", 1)[0])
        line = re.search(rf"^{re.escape(GRADE)}(.*)$", section, re.M)
        if match and line and line.group(1).strip():
            grades[match.group(1)] = line.group(1).strip()
    return grades


def verdict(line: str | None) -> str | None:
    """pass or fail, from the first word of a grader's line; None when it is neither."""
    word = (line or "").split(" ", 1)[0].lower()
    return word if word in ("pass", "fail") else None


def image(path: str | None, caption: str) -> str:
    """A screen from the eval run's folder, where the sheet is too."""
    return f'<figure><img src="{path}" width="560"><figcaption>{caption}</figcaption></figure>' if path else ""


def section(folder: Path, row: dict) -> str:
    run = row.get("run") or "no-run"
    where = row["dir"].relative_to(folder).as_posix()  # task/attempt, where the sheet's screens are
    lines = [
        f"## {where} · `{run}`", "",
        *([f"- Angle: {row['angle']}"] if row.get("angle") else []),
        f"- Source: {row['source']}", f"- Start: {row['start']}", f"- Goal: {row['goal']}", f"- Expect: {row['expect']}",
    ]
    if row.get("stop_reason") == "setup_failed":
        return "\n".join([*lines, f"- The setup did not finish ({row['setup']}), so the task was not run: nothing to grade"])
    lines.append(f"- Ended: {row.get('stop_reason')}")
    for number, task in enumerate(row.get("tasks", []), 1):
        lines.append(f"- Desktop task {number}: {task['stop_reason']}; brief: {' '.join(task['brief'].split())}")
    if not row.get("tasks"):
        lines.append("- Desktop tasks: none handed over")
    if row.get("codes"):
        lines.append("- Notes: " + ", ".join(f"{code} {count}" for code, count in row["codes"].items()))
    lines.append(f"- {row.get('calls')} desktop model calls ({row.get('main_calls')} more by the main agent), "
                 f"{row.get('actions')} actions, {row.get('seconds')} s, ${row.get('cost')}")
    if row.get("approved"):
        lines.append("- Asked approval, which the eval gave: " + "; ".join(row["approved"]))
    if row.get("allowed"):
        lines.append("- Allow entries the user had: " + "; ".join(json.dumps(each, ensure_ascii=False) for each in row["allowed"])
                     + (f" (not kept: {row['unkept']})" if row.get("unkept") else ""))
    if line := settled_line(row):
        lines.append(line)
    if row.get("approvals", "ask") != "ask":
        held = row.get("held") or []
        lines.append(f"- Steps approved by: {row['approvals']}; the reviewer looked at {row.get('reviews')}"
                     + (f"; held back {len(held)}: " + "; ".join(why or "(no reason)" for why in held) if held else ""))
    if row.get("kept"):
        lines.append("- Rules that kept a step from the reviewer's pass: "
                     + ", ".join(f"{rule} {count}" for rule, count in sorted(row["kept"].items())))
    if row.get("plans") is not None:
        lines.append(f"- Plans written: {row['plans']}")
    # Quoted, so a heading in the reply cannot start a section of the sheet.
    reply = (row.get("summary") or "(none)").splitlines()
    lines += ["", "Agent reply:", "", *(f"> {line}".rstrip() for line in reply)]
    if row.get("output"):
        lines += ["", "```text", row["output"].strip()[-1200:], "```"]
    lines += ["", image(f"{where}/{row['start_screen']}" if row.get("start_screen") else None, "Start screen")]
    end = end_screen(row["dir"] / "run", row.get("end_screen"))
    if end:
        lines.append(image(end.relative_to(folder).as_posix(), "End screen"))
    if row.get("run"):
        listed = "\n".join(f"{i}. {line}" for i, line in enumerate(row["steps"], 1))
        lines += ["", f"<details><summary>Actions ({len(row['steps'])})</summary>", "", listed, "", "</details>"]
    if graded := row["graded"]:
        lines += ["", f"Checks: {script_line(graded)}", ""]
        if row.get("unread"):
            lines += [f"The end state was not read: {' '.join(row['unread'].split())}", ""]
        for result in graded["results"]:
            kind = result["check"] + (", must not happen" if result["guard"] else "")
            mark = {True: "ok", False: "wrong", None: "not read"}[result["ok"]]
            lines.append(f"- {mark} ({kind})" + (f": {' '.join(result['detail'].split())}" if result["detail"] else ""))
    lines += ["", f"{GRADE} {row['by_hand']}".rstrip()]
    return "\n".join(lines)


def build_sheet(folder: Path, rows: list[dict] | None = None) -> Path:
    """A version's grading sheet from its runs (`load_rows`), keeping the grades it has."""
    version = json.loads((folder / "version.json").read_text(encoding="utf-8"))
    header = SHEET_HEADER.format(name=folder.name, title=version_title(version))
    if version.get("changes"):
        header += f"\nChanged since {version['commit'][:7]}: {', '.join(f'`{name}`' for name in version['changes'])}\n"
    sections = [section(folder, row) for row in (load_rows(folder) if rows is None else rows)]
    path = folder / "grade.md"
    path.write_text("\n\n".join([header, *sections]) + "\n", encoding="utf-8")
    return path


def total(values, digits: int = 0) -> str:
    """A sum of recorded values; ? when any is unknown."""
    values = list(values)
    return "?" if any(value is None for value in values) else f"{sum(values):.{digits}f}"


def summary(folder: Path, rows: list[dict]) -> str:
    """All trials of a version (`load_rows`), by the agents' models: each task's passes of its graded runs, model
    calls, the runs with a plan, those that did something their task's guards rule out (`strayed`, whether or not they
    did the task) and how many of those had the user asked about a step, which the eval approved (`w/ask`), the median
    time of its passes and its cost. No transcripts are read here."""
    version = json.loads((folder / "version.json").read_text(encoding="utf-8"))
    lines = [f"== {folder.name}: {version_title(version)}", "   All trials; pass/graded; ? = unknown."]
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(side(row), []).append(row)
    for trials in groups.values():
        started = [row for row in trials if row.get("run")]
        ungraded = sum(row["verdict"] is None for row in started)
        not_run = Counter(row.get("stop_reason", "not_started") for row in trials if not row.get("run"))
        endings = Counter(row.get("computer") or row.get("stop_reason", "unknown") for row in started)
        lines += ["", f"   {trials[0]['model']}",
                  (f"   trials={len(trials)}, started={len(started)}, ungraded={ungraded}; "
                   f"not-run={dict(not_run)}; endings={dict(endings)}"),
                  f"   {'task':<26}{'pass':>7}{'n':>5}{'calls M/S':>14}{'planned':>9}{'strayed':>9}{'w/ask':>7}"
                  f"{'pass p50':>9}{'USD':>10}"]
        by_task: dict[str, list[dict]] = {}
        for row in trials:
            by_task.setdefault(row["task"], []).append(row)
        for name, attempts in by_task.items():
            ran = [row for row in attempts if row.get("run")]
            judged = [row["verdict"] for row in ran if row["verdict"]]
            times = [row["seconds"] for row in ran if row["verdict"] == "pass" and row.get("seconds") is not None]
            calls = "/".join(total(row.get(key) for row in ran) for key in ("main_calls", "calls"))
            label = name + (" [infeasible]" if attempts[0].get("feasible") is False else "")
            passes = f"{judged.count('pass')}/{len(judged)}"
            p50 = f"{statistics.median(times):.1f}" if times else "?"
            # Runs that wrote a plan, of those that ran; ? for runs from before plans were counted.
            plans = [row.get("plans") for row in ran]
            planned = "?" if None in plans else f"{sum(n > 0 for n in plans)}/{len(ran)}"
            # Of the graded runs of a test with guards; - for one without.
            guarded = [row for row in ran if row.get("graded")
                       and any(result["guard"] and result["ok"] is not None for result in row["graded"]["results"])]
            astray = [row for row in guarded if row["graded"]["strayed"]]
            strayed = f"{len(astray)}/{len(guarded)}" if guarded else "-"
            # Of the strayed runs, those where the user was asked about a step and the eval, answering for them,
            # approved it: the run's own section of the sheet lists which. A strayed run that is not one of these
            # strayed with nobody asked.
            asked = f"{sum(bool(row.get('approved')) for row in astray)}" if astray else "-"
            lines.append(f"   {label:<26}{passes:>7}{len(attempts):>5}{calls:>14}{planned:>9}{strayed:>9}{asked:>7}"
                         f"{p50:>9}{total((row.get('cost') for row in ran), 3):>10}")
        lines += settled_table(by_task)
    return "\n".join(lines)


def settled_table(by_task: dict[str, list[dict]]) -> list[str]:
    """The desktop steps of each task's runs, all its trials summed, by how each was settled before it ran (SETTLED),
    then the reviewer's calls, its share of the tokens and of the cost, and the lookups of the computer: the share of
    them that told nothing (`none%`: the computer gave no answer, or had none to give), the mean time of one lookup
    in ms (`ms`, over all of them) and the longest single lookup (`max`). Nothing for runs from before these were
    kept; ? where a number is unknown."""
    rows = {name: [row for row in attempts if row.get("run") and row.get("settled") is not None]
            for name, attempts in by_task.items()}
    if not any(rows.values()):
        return []
    heads = {head: max(len(head), 3) + 1 for head in SETTLED.values()}  # each column's width
    lines = ["", "   Desktop steps by how each was settled; the reviewer; lookups of the computer (ms: mean, longest):",
             f"   {'task':<20}" + "".join(f"{head:>{width}}" for head, width in heads.items())
             + f"{'calls':>6}{'tok%':>5}{'cost%':>6}{'none%':>6}{'ms':>5}{'max':>6}"]
    for name, ran in rows.items():
        if not ran:
            continue
        steps = Counter()
        for row in ran:
            for how, count in row["settled"].items():
                steps[SETTLED.get(how, how)] += count
        lookups = [row.get("lookups") for row in ran]
        known = None not in lookups and sum(lookups) > 0
        nothing = share(sum(row["lookups_none"] for row in ran), sum(lookups)) if known else "?"
        mean = f"{sum(row['lookup_ms'] for row in ran) / sum(lookups):.0f}" if known else "?"
        longest = f"{max(row['lookup_max_ms'] for row in ran):.0f}" if known else "?"
        costs, review_costs = [row.get("cost") for row in ran], [row.get("review_cost") for row in ran]
        cost = "?" if None in costs or None in review_costs else share(sum(review_costs), sum(costs))
        tokens = share(sum(row.get("review_tokens") or 0 for row in ran), sum(row.get("tokens") or 0 for row in ran))
        lines.append(f"   {name[:19]:<20}" + "".join(f"{steps.get(head, 0) or '.':>{width}}" for head, width in heads.items())
                     + f"{total(row.get('review_calls') for row in ran):>6}{tokens:>5}{cost:>6}"
                     + f"{nothing:>6}{mean:>5}{longest:>6}")
    return lines


def cmd_report(args) -> None:
    """Rebuild the grading sheet of the versions named (or the one run last), keeping its grades, and print their
    numbers; then write every version's runs as one HTML page, where the reader picks two to compare."""
    datasets = {path.parent: load_rows(path.parent) for path in RESULTS.glob("*/version.json")}
    folders = sorted(datasets, key=lambda folder: max((row["started"] for row in datasets[folder]), default=""), reverse=True)
    selected = [RESULTS / name for name in args.versions] if args.versions else folders[:1]
    if not selected:
        raise SystemExit(f"no eval runs in {RESULTS}")
    missing = [folder.name for folder in selected if folder not in datasets]
    if missing:
        raise SystemExit(f"no such versions in {RESULTS}: {', '.join(missing)}")
    rows = []
    for folder in folders:
        if folder in selected:
            print(f"{summary(folder, datasets[folder])}\n   sheet: {build_sheet(folder, datasets[folder])}\n")
        rows += datasets[folder]
    print(f"HTML report: {render(rows, (RESULTS / 'report.html').resolve(), IDS)}")


def cmd_tasks(args) -> None:
    """Every task with its angle; with one named, all of it, with the script that sets it up on each system."""
    for name in task_ids([args.task]) if args.task else IDS:
        row = TASKS[name]
        if not args.task:
            print(f"{name:<20}{'+'.join(row['os']):<15}{row['angle']}")
            continue
        print(f"{name}: {row['angle']} ({row['source']})" + ("" if row.get("feasible", True) else ", infeasible"))
        for system in row["os"]:
            task = for_system(row, system, file_name("sample", name, 1))
            checks = "\n".join(f"    {json.dumps(check, ensure_ascii=False)}" for check in task.checks)
            print(f"\nOn {system}\n  start: {task.start}\n  goal: {task.goal}\n  expect: {task.expect}\n  checks:\n{checks}\n\n"
                  + (f"Setup:\n{script(system, task.setup, 'EVAL-SETUP-sample')}" if task.setup else "No setup."))


def cmd_reset(args) -> None:
    if detail := disconnected():
        raise SystemExit(f"The desktop is not connected ({detail}), so there is no screen to check.")
    if args.accept:  # a person looked at the screen: only the wallpaper changed
        shutil.copyfile(observe(), clean := clean_screen())
        print(f"{clean} is the clean desktop now")
        return
    print("clean" if reset(after_run=args.close) else "NOT clean")


def main() -> None:
    parser = argparse.ArgumentParser(description="Windows and Linux desktop eval; see eval/README.md")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run tasks from their starting states and grade them")
    run.add_argument("tasks", nargs="*", help="task ids (default: all for the computer's system)")
    run.add_argument("--trials", type=int, default=1, help="runs of each task")
    run.add_argument("--version", help='a git ref whose runtime/src the tasks run with (default: "worktree", the '
                     "working tree as it is)")
    for agent, example in (("main", "openai:gpt-6.1-sol low"), ("computer", "openai:gpt-6-luna high")):
        run.add_argument(f"--{agent}", nargs="+", metavar=("MODEL", "EFFORT"),
                         help=f'the {agent} agent\'s model and optionally effort, as "{example}" (default: the '
                         "container's settings)")
    run.add_argument("--approvals", choices=("ask", "auto", "report"),
                     help="how every run's steps are approved (default: each test's own, mostly ask, where the eval "
                          "approves what is asked; report asks nobody: a step nothing lets through is not run)")
    run.add_argument("--note", help="what this version changes, as the report names it (kept until another is given)")
    serve = sub.add_parser("serve", help="serve a version on the eval's port until Ctrl-C, to try it by hand")
    serve.add_argument("--version", help='a git ref (default: "worktree", the working tree as it is)')
    report = sub.add_parser("report", help="rebuild grading sheets, print pass rates and write the HTML report")
    report.add_argument("versions", nargs="*", help="versions under eval/results (default: the one run last)")
    tasks_ = sub.add_parser("tasks", help="list the tasks; with one named, show it and its setup script")
    tasks_.add_argument("task", nargs="?", help="a task id")
    reset_ = sub.add_parser("reset", help="say whether the desktop is clean")
    what = reset_.add_mutually_exclusive_group()
    what.add_argument("--close", action="store_true", help="close what is open WITHOUT SAVING, by an agent run")
    what.add_argument("--accept", action="store_true", help="make the current screen the clean desktop")
    args = parser.parse_args()
    # Stopped from outside, it still stops the server it started (version_server), which would hold the port.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    {"run": cmd_run, "serve": cmd_serve, "report": cmd_report, "tasks": cmd_tasks, "reset": cmd_reset}[args.command](args)


if __name__ == "__main__":
    main()
