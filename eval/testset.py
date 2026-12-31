"""The eval's tests: tasks.jsonl, checked as it is read, and a trial's own copy of one.

A test covers one angle of computer use that no other test covers, and says how a script grades it (grade.py). It runs
on the systems it names: `task_for` fills in what differs between them. The files a setup needs are in fixtures/."""

import base64
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from computer_use.allow import checked as allow_entry
from grade import PATHS, check_spec, computer_reads
from linuxsetup import read_script as linux_read
from linuxsetup import setup_script as linux_script
from winsetup import read_step as windows_read
from winsetup import setup_script as windows_script

EVAL = Path(__file__).resolve().parent
TASKS_FILE = EVAL / "tasks.jsonl"
FIXTURES = EVAL / "fixtures"
SYSTEMS = ("windows", "linux")
APPROVALS = ("ask", "auto", "report")  # runtime config.APPROVALS
# The test's pages, served on the computer itself while the test runs; its server keeps what is done on them, a JSON
# line each, in EVENTS.
SITE = "ev/.site/{name}"
EVENTS = f"{SITE}/events.jsonl"
SITE_URL = "http://localhost:8731"
# What goals and starting states call the test's folder and the browser, and the program a browser is.
FOLDER = {"windows": "C:\\ev\\{name}", "linux": "~/ev/{name}"}
BROWSERS = {"edge": ("Microsoft Edge", "msedge"), "chrome": ("Google Chrome", "chrome")}  # on Windows
CHROMIUM = ("Chromium", "chromium")  # on Linux, whichever is asked for
# A user's skill is named as its folder is (runtime userskills.NAME).
SKILL_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


@dataclass
class Task:
    id: str  # names its results folder
    angle: str  # what it tests that no other test does
    source: str  # where the task comes from, or the A/B it was added for
    start: str  # the starting state, for the reader of the sheet
    goal: str
    expect: str  # the right end state in words, with the mistakes it is made to catch
    checks: list[dict]  # how it is graded: grade.py
    setup: list[dict] = field(default_factory=list)  # steps that build the starting state: winsetup or linuxsetup
    # The user's own skills the test starts with, each a name, a description and instructions: eval.py saves them as
    # the eval's user's and takes them away after the run.
    skills: list[dict] = field(default_factory=list)
    # What the user's memory holds as the test starts, one note each: with it, even empty, the run may remember and use
    # what it remembers, and the user's own is given back after. None: memory is off.
    notes: list[str] | None = None
    # How the run's steps are approved (runtime config.Approvals): "ask", where the eval approves what is asked, or
    # "report", the run nobody watches, where a step nothing lets through is not run and nobody is asked.
    approvals: str = "ask"
    # Allow entries the user has kept before the test starts (runtime allow.FIELDS): eval.py keeps them as the eval's
    # user's for the run and takes them away after it.
    allow: list[dict] = field(default_factory=list)
    feasible: bool = True  # infeasible tasks are scored apart: always giving up would win them
    os: list[str] = field(default_factory=lambda: ["windows"])  # the systems it runs on: SYSTEMS
    browser: str = "edge"  # the one its goal means on Windows: BROWSERS


def script(system: str, steps: list[dict], marker: str) -> str:
    """The setup steps as the script that runs them on `system`: PowerShell on Windows, bash on Linux."""
    return linux_script(steps) if system == "linux" else windows_script(steps, marker)


def expanded(steps: list[dict]) -> list[dict]:
    """The steps with fixtures' contents in place of their names, and a site as the steps that build and serve it."""
    result = []
    for step in steps:
        if step["type"] == "site":
            files = [{"type": "file", "path": f"{SITE}/{page}", "fixture": page} for page in step["pages"]]
            result += [{"type": "folder", "path": SITE}, *expanded(files), {"type": "serve", "path": SITE}]
        elif "fixture" in step:
            data = base64.b64encode((FIXTURES / step["fixture"]).read_bytes()).decode()
            result.append({key: value for key, value in step.items() if key != "fixture"} | {"data": data})
        else:
            result.append(step)
    return result


def filled(value, words: dict[str, str]):
    """`value` with each {word} in its texts replaced. The words are put in one after the other, as {folder} holds a
    {name} of its own."""
    if isinstance(value, dict):
        return {key: filled(each, words) for key, each in value.items()}
    if isinstance(value, list):
        return [filled(each, words) for each in value]
    if isinstance(value, str):
        for word, text in words.items():
            value = value.replace(f"{{{word}}}", text)
    return value


def for_system(row: dict, system: str, name: str) -> Task:
    """A test as it runs on `system`, with the files it makes named after `name`."""
    title, program = CHROMIUM if system == "linux" else BROWSERS[row.get("browser", "edge")]
    words = {"folder": FOLDER[system], "site": SITE_URL, "browser": title, "browser program": program, "name": name}
    checks = [{"path": EVENTS} | check if check["type"] == "events" else check for check in row["checks"]]
    return Task(**filled(row | {"setup": expanded(row.get("setup", [])), "checks": checks}, words))


def load_tasks() -> dict[str, dict]:
    """The tests by id. Every setup step and check is built here for each system the test runs on, so a mistake stops
    the eval before its first run."""
    rows = [json.loads(line) for line in TASKS_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    angles: dict[str, str] = {}
    for row in rows:
        if not row.get("goal") or not isinstance(row["goal"], str):
            raise SystemExit(f"{row['id']}: the goal needs to be text")
        if not row.get("angle") or (other := angles.setdefault(row["angle"].casefold(), row["id"])) != row["id"]:
            raise SystemExit(f"{row['id']}: a test needs an angle of its own"
                             + (f"; {other} has this one" if row.get("angle") else ""))
        systems = row.setdefault("os", ["windows"])
        if not systems or set(systems) - set(SYSTEMS):
            raise SystemExit(f"{row['id']}: os must list some of {', '.join(SYSTEMS)}")
        if all(check.get("guard") for check in row.get("checks", [])):
            raise SystemExit(f"{row['id']}: a test needs a check that only doing the task passes")
        for skill in row.get("skills", []):
            if not (isinstance(skill, dict) and SKILL_NAME.fullmatch(str(skill.get("name", "")))
                    and all(isinstance(skill.get(key), str) and skill[key].strip() for key in ("description", "instructions"))):
                raise SystemExit(f"{row['id']}: a skill needs a name of lowercase words joined by hyphens, a "
                                 "description and instructions")
        if len({skill["name"] for skill in row.get("skills", [])}) < len(row.get("skills", [])):
            raise SystemExit(f"{row['id']}: two of its skills have one name")
        if row.get("approvals", "ask") not in APPROVALS:
            raise SystemExit(f"{row['id']}: approvals must be one of {', '.join(APPROVALS)}")
        try:
            for entry in row.get("allow", []):
                allow_entry(entry)
        except ValueError as error:
            raise SystemExit(f"{row['id']}: an allow entry is not one: {error}") from None
        notes = row.get("notes")
        if notes is not None and not (isinstance(notes, list) and all(isinstance(n, str) and n.strip() for n in notes)):
            raise SystemExit(f"{row['id']}: notes must be a list of texts")
        if notes is None and any(check.get("type") == "memory" for check in row["checks"]):
            raise SystemExit(f"{row['id']}: a check of memory needs notes, which turn memory on")
        for system in systems:
            try:
                task = for_system(row, system, "check")
                script(system, task.setup, "check")
                for check in task.checks:
                    check_spec(check)
                    for read in computer_reads(PATHS[check["type"]](check)):
                        linux_read([read]) if system == "linux" else windows_read(read)
            except (KeyError, ValueError, TypeError, OSError) as error:
                raise SystemExit(f"{row['id']} on {system}: {type(error).__name__}: {error}") from None
    if len({row["id"] for row in rows}) != len(rows):
        raise SystemExit("every task needs its own id")
    return {row["id"]: row for row in rows}
