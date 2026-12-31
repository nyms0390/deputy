"""Eval runs, metadata and all-trial statistics, with fake API/export data and no desktop, subprocesses or model calls."""

import base64
import copy
import importlib.util
import io
import json
import re
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from computer_use.desktop.control import RunLock


MODEL = "openai:offline-model"


def events(cost=None):
    tokens = {"input": 100, "cached": 20, "cache_write": 10, "output": 8, "reasoning": 3}
    return [
        {"type": "start", "kind": "turn", "time": 0, "goal": "Draw a box"},
        {"type": "model", "time": 1, "model": MODEL, "text": "Draw.", "tool_calls": [{"name": "left_click"}],
         "usage": tokens},
        {"type": "end", "time": 10, "stop_reason": "replied", "summary": "Done.",
         "usage": tokens, "cost": cost,
         "agents": [{"agent": "computer", "model": MODEL, "usage": tokens, "cost": cost}]},
        {"type": "title", "time": 11, "model": MODEL, "cost": {"input": .001, "output": .002}},
    ]


@pytest.fixture
def evaluator(monkeypatch, tmp_path):
    root = Path(__file__).resolve().parents[3]
    monkeypatch.syspath_prepend(str(root / "eval"))
    spec = importlib.util.spec_from_file_location("desktop_eval", root / "eval/eval.py")
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)

    def forbidden(*args, **kwargs):
        raise AssertionError("offline eval tests must not start a server, subprocess or network request")

    monkeypatch.setattr(module, "compose", forbidden)
    monkeypatch.setattr(module.subprocess, "run", forbidden)
    monkeypatch.setattr(module.api, "_send", forbidden)
    monkeypatch.setattr(module.api, "allowed", lambda: {"entries": [], "deployment": []})  # a user with no entries
    monkeypatch.setattr(module, "RESULTS", tmp_path / "results")
    return module


def status():
    return {
        "defaults": {"main": {"model": MODEL, "effort": "medium"},
                     "computer": {"model": "follow", "effort": "follow"}},
        "models": [{"id": MODEL, "efforts": ["low", "medium"]}],
    }


def version():
    return {"commit": "abcdef123456", "source": "snapshot1234", "prompts": "prompts1234", "code": "code12345678", "dirty": False,
            "subject": "Offline fixture", "date": "2026-10-27", "changes": [], "note": ""}


def trial(evaluator, attempt=1, effort="medium", **changes):
    """A run's result.json; with `verdict`, as `load_rows` reads it back."""
    agents = {"main": {"model": MODEL, "effort": "medium"}, "computer": {"model": MODEL, "effort": effort}}
    return {
        "task": "paint-canvas", "attempt": attempt, "started": f"2026-10-27T12:{attempt:02d}:00",
        "goal": "Draw a box", "expect": "A box", "source": "offline fixture", "start": "Empty canvas",
        "feasible": True, "model": evaluator.model_names(agents), "setup": "ok",
        "version": version(), "run": f"run-{attempt}", "stop_reason": "replied", "computer": "replied",
        "calls": 2, "main_calls": 1, "plans": 1, "seconds": 10, "cost": .013, **changes,
    }


def save_version(evaluator):
    record = version()
    folder = evaluator.RESULTS / evaluator.version_key(record)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "version.json").write_text(json.dumps(record))
    return folder


def save_trial(folder, row, log=None):
    where = folder / "paint-canvas" / str(row["attempt"])
    where.mkdir(parents=True)
    (where / "result.json").write_text(json.dumps(row))
    if row.get("run"):
        turn = where / "run" / "turn-1"
        turn.mkdir(parents=True)
        (turn / "steps.jsonl").write_text("".join(json.dumps(event) + "\n" for event in (log or events())))
    return where


def test_models_record_effective_choices_without_reimplementing_the_runtime(evaluator, monkeypatch):
    replies = []
    monkeypatch.setattr(evaluator.api, "status", lambda: replies.append(True) or status())
    requested = {"computer": {"effort": "low"}}
    original = copy.deepcopy(requested)
    resolved = evaluator.models(requested)
    assert resolved == {"main": {"model": MODEL, "effort": "medium"},
                        "computer": {"model": MODEL, "effort": "low"}}
    assert evaluator.model_names(resolved) == f"main {MODEL} medium, computer {MODEL} low"
    assert requested == original and replies == [True]


@pytest.mark.parametrize("choice, message", [
    ({"model": "openai:not-offered"}, "does not offer"),
    ({"effort": "high"}, "does not take high"),
])
def test_unsupported_choices_still_stop_before_a_run(evaluator, monkeypatch, choice, message):
    monkeypatch.setattr(evaluator.api, "status", status)
    with pytest.raises(SystemExit, match=message):
        evaluator.models({"computer": choice})


def test_a_version_server_never_replaces_one_with_a_run_going(evaluator, monkeypatch):
    busy = {"desktops": [], "running": [{"run": "r1", "thread": "r1"}]}
    monkeypatch.setattr(evaluator.Client, "status", lambda self: busy)
    with pytest.raises(SystemExit, match="has a run going"):  # before compose, which the fixture forbids
        with evaluator.version_server("/tmp/ev-x/src"):
            pass


def test_a_version_server_refuses_a_port_held_by_a_server_it_cannot_stop(evaluator, monkeypatch):
    idle = {"desktops": [], "running": []}
    monkeypatch.setattr(evaluator.Client, "status", lambda self: idle)  # still answering after stop_server
    monkeypatch.setattr(evaluator, "stop_server", lambda: None)
    with pytest.raises(SystemExit, match="holds port"):  # before it starts its own, which could not take the port
        with evaluator.version_server("/tmp/ev-x/src"):
            pass


class SetupDesktop:
    """The Windows desktop as winsetup sees it: each screen differs, and each key pressed or text typed records who
    held the run lock then."""

    def __init__(self, lock_path, fail: bool = False):
        self.lock_path, self.fail, self.shots, self.input = lock_path, fail, 0, []

    async def screenshot(self):
        self.shots += 1
        return SimpleNamespace(png=b"%d" % self.shots)

    async def press(self, combos):
        self.input.append((combos, RunLock(self.lock_path).holder()))

    async def type_text(self, text):
        if self.fail:
            raise RuntimeError("the display went away")
        self.input.append((text, RunLock(self.lock_path).holder()))


@pytest.fixture
def winsetup(evaluator, monkeypatch):
    module = sys.modules["winsetup"]  # as eval.py imported it

    async def no_wait(*args):
        pass

    monkeypatch.setattr(module.asyncio, "sleep", no_wait)
    monkeypatch.setattr(module, "settle", no_wait)
    monkeypatch.setattr(module, "set_clipboard", lambda display, text: None)
    monkeypatch.setattr(module, "clipboard", lambda display: "EVAL-SETUP-x ok")
    return module


async def test_a_setup_types_only_while_it_holds_the_run_lock(winsetup, tmp_path):
    lock = RunLock(tmp_path / "run.lock")
    desktop = SetupDesktop(lock.path)

    result = await winsetup.setup(desktop, ":0", lock, "EVAL-SETUP-x", [{"type": "close-windows"}])

    assert result == {"ok": True, "detail": "ok"}
    assert [what for what, _ in desktop.input] == [[["win", "r"]], winsetup.BOOTSTRAP, [["enter"]]]
    assert all(holder["run"] == "eval setup" for _, holder in desktop.input)
    assert not lock.held and lock.holder() is None


async def test_a_setup_lets_go_of_the_lock_when_typing_fails(winsetup, tmp_path):
    lock = RunLock(tmp_path / "run.lock")
    with pytest.raises(RuntimeError, match="display went away"):
        await winsetup.setup(SetupDesktop(lock.path, fail=True), ":0", lock, "EVAL-SETUP-x", [])
    assert not lock.held and lock.holder() is None


async def test_a_setup_presses_nothing_while_another_holder_has_the_desktop(winsetup, monkeypatch, tmp_path):
    def forbidden(*args):
        raise AssertionError("a setup that does not hold the desktop must not touch its clipboard")

    monkeypatch.setattr(winsetup, "set_clipboard", forbidden)
    desktop = SetupDesktop(tmp_path / "run.lock")
    with RunLock(tmp_path / "run.lock") as other:
        other.name("20261107-120000")
        result = await winsetup.setup(desktop, ":0", RunLock(other.path), "EVAL-SETUP-x", [])
        assert other.holder()["run"] == "20261107-120000"
    assert result == {"ok": False, "busy": True, "detail": "another run has the desktop: 20261107-120000"}
    assert desktop.input == [] and desktop.shots == 0


class SetupHost:
    """A Windows Tools host's lease as winsetup sees it: what it ran, who held the run lock then, and its output."""

    def __init__(self, lock_path, output: str = "", available: bool = True):
        self.lock_path, self.output, self.available = lock_path, output, available
        self.target, self.problem, self.ran, self.closed = None, "not started yet", [], False
        self.channel = self

    async def start(self):
        self.target, self.problem = ({"lease": "1"}, "") if self.available else (None, "the host did not answer")

    async def call(self, method, target, args, timeout):
        self.ran.append((method, target, args["command"], RunLock(self.lock_path).holder()))
        return {"state": "exited", "exitCode": 0, "output": self.output}

    async def close(self):
        self.closed = True


async def test_a_setup_on_a_host_runs_its_script_there_and_reads_the_reply_from_its_output(winsetup, tmp_path):
    """No Run dialog and no clipboard, which an RDP policy can turn off: the host runs the script and returns its
    answer."""
    lock = RunLock(tmp_path / "run.lock")
    desktop = SetupDesktop(lock.path)
    host = SetupHost(lock.path, output="Starting...\nEVAL-SETUP-x failed: no such file\n")

    result = await winsetup.setup_on_host(desktop, host, lock, "EVAL-SETUP-x", [{"type": "close-windows"}])

    assert result == {"ok": False, "detail": "failed: no such file"}
    [(method, target, script, holder)] = host.ran
    assert method == "exec.run" and target == {"lease": "1"} and holder["run"] == "eval setup"
    assert script.rstrip().endswith("Write-Output ('EVAL-SETUP-x' + ' ' + $result + $read)") and "Set-Clipboard" not in script
    assert desktop.input == [] and host.closed and lock.holder() is None


async def test_a_setup_on_a_host_that_does_not_answer_says_so_and_types_nothing(winsetup, tmp_path):
    lock = RunLock(tmp_path / "run.lock")
    desktop, host = SetupDesktop(lock.path), SetupHost(lock.path, available=False)

    result = await winsetup.setup_on_host(desktop, host, lock, "EVAL-SETUP-x", [])

    assert result == {"ok": False, "detail": "Windows tools are unavailable: the host did not answer"}
    assert host.ran == [] and desktop.input == [] and host.closed and lock.holder() is None


class FileHost(SetupHost):
    """A host whose computer holds one file, `data`: it runs the scripts by what they say, as PowerShell would."""

    data = b""

    async def call(self, method, target, args, timeout):
        script = args["command"]
        assert len(script) <= 32_000  # the host refuses a longer command
        for line in script.splitlines():
            if written := re.search(r"FromBase64String\('([^']*)'\)", line):
                self.data = (self.data if "'Append'" in line else b"") + base64.b64decode(written[1])
        read = ""
        if asked := re.search(r"Position = (\d+); \$bytes = New-Object byte\[\] (\d+)", script):
            start, most = map(int, asked.groups())
            read = f" {len(self.data)}:{base64.b64encode(self.data[start:start + most]).decode()}"
        self.output = f"EVAL-SETUP-x ok{read}\n"[-64 * 1024:]  # the host keeps the end of what was printed
        return await super().call(method, target, args, timeout)


async def test_a_file_longer_than_a_command_is_written_and_read_back_whole_through_a_host(winsetup, tmp_path):
    lock = RunLock(tmp_path / "run.lock")
    host, data = FileHost(lock.path), bytes(range(256)) * 400  # 100 KB, past a command and past one output
    step = {"type": "file", "path": "ev/a.bin", "data": base64.b64encode(data).decode()}
    reads = [{"read": "file", "path": "ev/a.bin"}]

    written = await winsetup.setup_on_host(SetupDesktop(lock.path), host, lock, "EVAL-SETUP-x", [step])
    found = await winsetup.setup_on_host(SetupDesktop(lock.path), host, lock, "EVAL-SETUP-x", [], reads)

    assert written == {"ok": True, "detail": "ok"} and host.data == data
    assert found["ok"] and base64.b64decode(found["found"][0]) == data


@pytest.mark.parametrize("answer, read, found", [
    ("absent", {"read": "file", "path": "ev/a"}, None),
    ("0:", {"read": "file", "path": "ev/a"}, ""),
    ("", {"read": "folder", "path": "ev/a"}, []),
    (base64.b64encode("會議/\n會議/a.txt".encode()).decode(), {"read": "folder", "path": "ev/a"}, ["會議/", "會議/a.txt"]),
    (base64.b64encode(b"7").decode(), {"read": "registry", "key": "HKCU:\\X", "name": "2048"}, "7"),
])
async def test_what_a_read_answers_on_windows(winsetup, tmp_path, answer, read, found):
    lock = RunLock(tmp_path / "run.lock")
    host = SetupHost(lock.path, output=f"EVAL-SETUP-x ok {answer}\n")
    assert await winsetup.setup_on_host(SetupDesktop(lock.path), host, lock, "EVAL-SETUP-x", [], [read]) == {
        "ok": True, "detail": "ok", "found": [found]}


def test_a_busy_desktop_stops_the_eval_instead_of_failing_the_setup(evaluator, monkeypatch):
    reply = {"ok": False, "busy": True, "detail": "another run has the desktop: eval setup"}
    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "test", "os": "windows"})
    monkeypatch.setattr(evaluator, "compose", lambda *args, **kwargs: SimpleNamespace(stdout=json.dumps(reply), stderr=""))
    with pytest.raises(SystemExit, match=r"could not take the desktop \(another run has the desktop: eval setup\)"):
        evaluator.run_setup([{"type": "close-windows"}])


def test_a_run_is_graded_from_what_it_left_and_records_its_models_and_cost(evaluator, monkeypatch, tmp_path):
    folder = save_version(evaluator)
    source = tmp_path / "src"
    source.mkdir()
    screen = tmp_path / "start.png"
    screen.write_bytes(b"fake screen; no image processing in this test")
    requested = {"computer": {"effort": "low"}}
    sent = []
    monkeypatch.setattr(evaluator, "user_skills", lambda skills: "")
    monkeypatch.setattr(evaluator, "user_notes", lambda *args, **kwargs: ("", {}))
    monkeypatch.setattr(evaluator.api, "status", status)
    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "pc", "name": "PC", "os": "windows"})
    monkeypatch.setattr(evaluator, "desktop_busy", lambda: "")
    monkeypatch.setattr(evaluator, "prepare", lambda *args: (screen, "ok"))
    monkeypatch.setattr(evaluator, "disconnected", lambda: "")

    def run_agent(goal, agents, approved, memory, approvals):
        sent.append(agents)
        approved.append("Overwrites a picture")
        return "offline-run", "", False

    def on_desktop(steps, reads):  # after the agent's run and before the reset closes what it left
        assert sent and steps == []
        picture = io.BytesIO()
        Image.new("RGB", (640, 768)).save(picture, "PNG")
        return {"ok": True, "detail": "ok", "found": [base64.b64encode(picture.getvalue()).decode()]}

    monkeypatch.setattr(evaluator, "run_agent", run_agent)
    monkeypatch.setattr(evaluator, "on_desktop", on_desktop)
    monkeypatch.setattr(evaluator, "reset", lambda *args: None)

    def exported(run, into):
        assert run == "offline-run"
        (into / "turn-1").mkdir(parents=True)
        (into / "turn-1" / "steps.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events({"input": .01})))

    monkeypatch.setattr(evaluator.api, "export_session", exported)
    evaluator.run_tasks(1, ["paint-canvas"], version(), source, requested)
    row = json.loads((folder / "paint-canvas/1/result.json").read_text())
    [graded] = evaluator.load_rows(folder)
    sheet = (folder / "grade.md").read_text()
    assert (graded["verdict"], graded["grade"]) == ("pass", "pass") and "- ok (image)" in sheet
    assert "Asked approval, which the eval gave: Overwrites a picture" in sheet
    assert sent == [requested]
    assert row["model"] == f"main {MODEL} medium, computer {MODEL} low"
    assert row["cost"] == pytest.approx(.013) and row["version"]["source"] == "snapshot1234"
    assert evaluator.file_name("abcdef1", "paint-canvas", 1) in row["goal"]  # the attempt's own files
    assert "paint-canvas" not in evaluator.file_name("abcdef1", "paint-canvas", 1)  # the id would hint at the task


def in_container(settings):
    """`compose` as the eval calls it, run here with the runtime's settings pointed at a data folder of the test's."""
    def compose(*args, timeout, stdin=None, **_):
        # Not subprocess.run, which these tests forbid the eval.
        proc = subprocess.Popen([sys.executable, *args[1:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env={
                                    "CU_DATA_DIR": str(settings.data_dir), "CU_DATABASE_URL": settings.database_url, "PATH": ""})
        out, err = proc.communicate(stdin, timeout=timeout)
        return SimpleNamespace(returncode=proc.returncode, stdout=out, stderr=err)
    return compose


def test_a_tests_skills_are_the_users_only_ones_while_it_runs_and_their_own_come_back(evaluator, monkeypatch, settings):
    """The files the eval writes are skills as the runtime reads them, for the user the runtime takes the eval for,
    who is the person at the page: what they saved themselves is neither listed in the test nor lost by it."""
    from computer_use.userskills import UserSkills

    task = evaluator.for_system(evaluator.TASKS["skill-claim"], "linux", "run")
    own = UserSkills(settings.skills_folder("u1"), settings.proposals_folder("u1"))
    mine = {"expense-claims": "Every receipt is claimed in full.", "trips": "Trains before flights."}
    for name, text in mine.items():
        (settings.skills_folder("u1") / name).mkdir(parents=True)
        (settings.skills_folder("u1") / name / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Mine\n---\n\n{text}\n", encoding="utf-8")
    (settings.skills_folder("u1") / "expense-claims" / "rates.csv").write_text("meal,600\n", encoding="utf-8")
    (settings.skills_folder("u1") / "trips" / ".off").write_text("", encoding="utf-8")
    before = {path.relative_to(settings.data_dir): path.read_bytes()
              for path in settings.data_dir.rglob("*") if path.is_file()}
    monkeypatch.setattr(evaluator, "compose", in_container(settings))
    monkeypatch.setattr(evaluator.api, "session", lambda: {"id": "u1"})

    assert evaluator.user_skills(task.skills) == ""
    [(skill, off)] = own.saved()
    assert (skill.name, skill.description, off) == ("expense-claims", task.skills[0]["description"], False)
    assert "Taxi receipts are never claimed" in own.read("expense-claims")
    assert evaluator.user_skills(task.skills) == ""  # after an eval that was killed before giving back
    assert [each.name for each in own.listed()] == ["expense-claims"]
    # What the person saves at the page meanwhile is theirs too.
    (settings.skills_folder("u1") / "new-one").mkdir()
    (settings.skills_folder("u1") / "new-one" / "SKILL.md").write_text(
        "---\nname: new-one\ndescription: Mine\n---\n\nNew.\n", encoding="utf-8")
    before[Path("users/u1/skills/new-one/SKILL.md")] = (settings.skills_folder("u1") / "new-one" / "SKILL.md").read_bytes()

    assert evaluator.user_skills([]) == ""
    assert evaluator.user_skills([]) == ""  # twice takes nothing of the user's
    assert {path.relative_to(settings.data_dir): path.read_bytes()
            for path in settings.data_dir.rglob("*") if path.is_file()} == before
    assert not settings.skills_folder("u1").with_name("skills.before-eval").exists()


def test_a_user_without_skills_has_none_after_a_test_with_skills(evaluator, monkeypatch, settings):
    from computer_use.userskills import UserSkills

    task = evaluator.for_system(evaluator.TASKS["skill-claim"], "linux", "run")
    own = UserSkills(settings.skills_folder("u1"), settings.proposals_folder("u1"))
    monkeypatch.setattr(evaluator, "compose", in_container(settings))
    monkeypatch.setattr(evaluator.api, "session", lambda: {"id": "u1"})

    assert evaluator.user_skills(task.skills) == "" and len(own.listed()) == 1
    assert evaluator.user_skills([]) == "" and own.saved() == []
    assert not list(settings.data_dir.rglob("SKILL.md"))


async def test_a_tests_notes_are_all_the_user_has_while_it_runs_and_their_own_come_back(
        evaluator, monkeypatch, settings, store_settings):
    """On both stores: the notes the eval gives are the ones a run is told, and what the person keeps comes back as it
    was stored, with what they save meanwhile; what the test's run wrote goes."""
    from computer_use.adapters import build_stores
    from computer_use.memory import Source

    stores = build_stores(store_settings)
    own = await stores.memory.write("u1", "Mine", "p1", Source("t1", "r1"))
    monkeypatch.setattr(evaluator, "compose", in_container(store_settings))
    monkeypatch.setattr(evaluator.api, "session", lambda: {"id": "u1"})
    monkeypatch.setattr(evaluator.api, "conversations", lambda limit: [
        {"id": "run-1", "project": "eval"}, {"id": "t2", "project": None}, {"id": "t1", "project": "p1"}])

    async def texts():
        return [each.text for each in await stores.memory.list("u1")]

    for _ in range(2):  # the second after an eval that was killed before giving back
        assert evaluator.user_notes("lend", ["First", "第二"]) == ("", {})
        assert await texts() == ["First", "第二"]
    first, _ = await stores.memory.list("u1")
    await stores.memory.write("u1", "The run's", "p1", Source("run-1", "run-1"), [first.id])
    meanwhile = await stores.memory.write("u1", "Saved meanwhile", None, Source("t2", "r2"))
    problem, state = evaluator.user_notes("read", run="run-1")
    assert problem == "" and state == {"proposals": [], "memory": [
        {"project": "p1", "text": "The run's"}, {"project": None, "text": "第二"},
        {"project": None, "text": "Saved meanwhile"}]}
    for _ in range(2):  # twice takes nothing of the user's
        assert evaluator.user_notes("back") == ("", {})
        assert await stores.memory.list("u1") == [own, meanwhile]
    await stores.runs.close()


def test_the_skills_a_run_proposed_are_read_and_no_others(evaluator, monkeypatch, settings):
    from computer_use.userskills import UserSkills

    skills = UserSkills(settings.skills_folder("u1"), settings.proposals_folder("u1"))
    for thread in ("run-1", "another"):
        skills.propose("notes", "d", None, f"text of {thread}", None, thread, thread, "c1")
    monkeypatch.setattr(evaluator, "compose", in_container(settings))
    monkeypatch.setattr(evaluator.api, "session", lambda: {"id": "u1"})
    assert evaluator.user_notes("read", run="run-1") == ("", {"memory": [], "proposals": ["text of run-1"]})


def test_a_run_the_eval_breaks_off_is_stopped(evaluator, monkeypatch):
    class Broken:
        thread = "t1"

        def __init__(self, *_):
            pass

        def lines(self):
            raise KeyboardInterrupt

    stopped = []
    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "pc"})
    monkeypatch.setattr(evaluator, "Follow", Broken)
    monkeypatch.setattr(evaluator.api, "start", lambda *args, **kwargs: {"id": "run-1"})
    monkeypatch.setattr(evaluator.api, "stop", stopped.append)
    with pytest.raises(KeyboardInterrupt):
        evaluator.run_agent("Book the receipts")
    assert stopped == ["t1"]


def test_a_test_with_notes_runs_with_memory_on_and_keeps_what_was_remembered(evaluator, monkeypatch, tmp_path):
    calls = []

    def user_notes(do, notes=(), run=None):
        calls.append((do, len(notes), run))
        return "", {"memory": [{"project": None, "text": "Extension 7315"}], "proposals": []} if do == "read" else {}

    def run_agent(goal, agents, approved, memory, approvals):
        calls.append(memory)
        return "run-1", "", False

    monkeypatch.setattr(evaluator.api, "export_session", lambda run, into: (into / "turn").mkdir(parents=True))
    monkeypatch.setattr(evaluator, "read_events", lambda folder: events({"input": .01}))
    monkeypatch.setattr(evaluator, "disconnected", lambda: "the desktop is not read here")
    skill_run(evaluator, monkeypatch, tmp_path, lambda skills: "", run_agent, ("log-count", "full-memory"), user_notes)

    assert calls == [("back", 0, None), False, ("lend", 10, None), True, ("read", 0, "run-1"), ("back", 0, None)]
    [graded] = [row for row in evaluator.load_rows(next((tmp_path / "results").iterdir())) if row["task"] == "full-memory"]
    assert graded["verdict"] == "fail" and "no note holds KX-4471" in graded["grade"]


def test_no_tests_skill_is_named_as_a_built_in_skill_which_the_runtime_would_skip(evaluator):
    from computer_use.userskills import built_in

    assert not built_in() & {skill["name"] for task in evaluator.TASKS.values() for skill in task.get("skills", [])}


def test_a_skill_named_like_a_yaml_word_is_still_that_skill(evaluator, monkeypatch, settings):
    from computer_use.userskills import UserSkills

    own = UserSkills(settings.skills_folder("u1"), settings.proposals_folder("u1"))
    monkeypatch.setattr(evaluator, "compose", in_container(settings))
    monkeypatch.setattr(evaluator.api, "session", lambda: {"id": "u1"})
    skills = [{"name": name, "description": "Used: when asked", "instructions": "Say so."} for name in ("off", "010")]

    assert evaluator.user_skills(skills) == ""
    assert sorted(skill.name for skill in own.listed()) == ["010", "off"]


def skill_run(evaluator, monkeypatch, tmp_path, user_skills, run_agent, tests=("skill-claim",),
              user_notes=lambda *args, **kwargs: ("", {})):
    """Runs of tests, their desktop ready, with the eval's giving of skills and its agent replaced."""
    monkeypatch.setattr(evaluator.api, "status", status)
    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "pc", "name": "PC", "os": "linux"})
    monkeypatch.setattr(evaluator, "desktop_busy", lambda: "")
    monkeypatch.setattr(evaluator, "prepare", lambda *args: (tmp_path / "start.png", "ok"))
    monkeypatch.setattr(evaluator, "reset", lambda after_run: None)
    monkeypatch.setattr(evaluator, "user_skills", user_skills)
    monkeypatch.setattr(evaluator, "user_notes", user_notes)
    monkeypatch.setattr(evaluator, "run_agent", run_agent)
    (tmp_path / "start.png").write_bytes(b"")
    save_version(evaluator)
    source = tmp_path / "src"
    source.mkdir()
    evaluator.run_tasks(1, list(tests), version(), source, None)


def no_run(goal, agents, approved, memory, approvals):
    return None, "no run", False


def names(skills):
    return [skill["name"] for skill in skills]


def test_an_eval_starts_by_giving_back_what_a_killed_one_left_and_a_test_gets_its_skills_for_its_run_only(
        evaluator, monkeypatch, tmp_path):
    calls = []

    def run_agent(goal, agents, approved, memory, approvals):
        calls.append("run")
        return no_run(goal, agents, approved, memory, approvals)

    skill_run(evaluator, monkeypatch, tmp_path, lambda skills: calls.append(names(skills)) or "", run_agent,
              tests=("log-count", "skill-claim"))

    assert calls == [[], "run", ["expense-claims"], "run", []]


def test_a_test_whose_skills_cannot_be_given_is_not_run_and_the_users_own_are_given_back(
        evaluator, monkeypatch, tmp_path, capsys):
    calls = []

    def user_skills(skills):
        calls.append(names(skills))
        return "the test's skills: Permission denied" if skills else ""

    skill_run(evaluator, monkeypatch, tmp_path, user_skills, lambda *args: pytest.fail("the agent was run"))

    [result] = (tmp_path / "results").rglob("result.json")
    row = json.loads(result.read_text(encoding="utf-8"))
    assert (row["stop_reason"], row["setup"], row["run"]) == ("setup_failed", "the test's skills: Permission denied", None)
    assert calls == [[], ["expense-claims"], []]
    assert "setup_failed (the test's skills: Permission denied)" in capsys.readouterr().out


def test_no_test_follows_one_whose_skills_stay_in_place_of_the_users_own(evaluator, monkeypatch, tmp_path, capsys):
    ran = []

    def run_agent(goal, agents, approved, memory, approvals):
        ran.append(goal)
        return no_run(goal, agents, approved, memory, approvals)

    def user_skills(skills):  # the test's are given, and never taken away
        return "" if skills or not ran else "the test's skills: it took over 120 s"

    with pytest.raises(SystemExit, match=r"before run 2 of 2: the user's own skills and notes could not be given back \(the "
                                         r"test's skills: it took over 120 s\)"):
        skill_run(evaluator, monkeypatch, tmp_path, user_skills, run_agent, tests=("skill-claim", "log-count"))
    assert len(ran) == 1


def test_skills_left_in_place_by_the_last_test_are_said(evaluator, monkeypatch, tmp_path, capsys):
    given = []

    def user_skills(skills):
        given.append(skills)
        return "" if skills or len(given) == 1 else "the test's skills: it took over 120 s"

    skill_run(evaluator, monkeypatch, tmp_path, user_skills, no_run)

    assert "own skills and notes were not given back (the test's skills: it took over 120 s)" in capsys.readouterr().out


def test_the_users_own_skills_are_given_back_even_when_the_run_breaks(evaluator, monkeypatch, tmp_path):
    calls = []

    def run_agent(goal, agents, approved, memory, approvals):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        skill_run(evaluator, monkeypatch, tmp_path, lambda skills: calls.append(names(skills)) or "", run_agent)
    assert calls == [[], ["expense-claims"], []]


@pytest.mark.parametrize("answer, why", [
    ({"ok": False, "busy": True, "detail": "another run has the desktop"}, "another run has the desktop"),
    (None, "it took over"),
])
def test_a_desktop_that_cannot_be_read_does_not_lose_the_run_that_ended(evaluator, monkeypatch, tmp_path, answer, why):
    def compose(*args, **kwargs):
        if answer is None:
            raise subprocess.TimeoutExpired("docker", kwargs["timeout"])
        return SimpleNamespace(stdout=json.dumps(answer), stderr="")

    monkeypatch.setattr(evaluator, "disconnected", lambda: "")
    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "pc", "os": "windows"})
    monkeypatch.setattr(evaluator, "compose", compose)
    task = evaluator.for_system(evaluator.TASKS["paint-canvas"], "windows", "run")
    assert why in evaluator.read_end(task, tmp_path, {})


def test_an_end_state_that_cannot_be_read_leaves_the_run_ungraded_and_says_why(evaluator, monkeypatch, tmp_path):
    task = evaluator.for_system(evaluator.TASKS["paint-canvas"], "windows", "run")
    monkeypatch.setattr(evaluator, "disconnected", lambda: "")
    monkeypatch.setattr(evaluator, "on_desktop", lambda steps, reads: {"ok": False, "detail": "no reply within 180s"})
    folder = save_version(evaluator)
    where = save_trial(folder, trial(evaluator, checks=task.checks, unread=evaluator.read_end(task, tmp_path, {})))
    [row] = evaluator.load_rows(folder)
    assert row["verdict"] is None and row["dir"] == where
    assert "The end state was not read: no reply within 180s" in evaluator.build_sheet(folder).read_text()


def test_a_grade_written_by_hand_overrules_the_scripts(evaluator):
    folder = save_version(evaluator)
    save_trial(folder, trial(evaluator, summary="Answer: 5", checks=[{"type": "answer", "is": "4"}]))
    [row] = evaluator.load_rows(folder)
    assert (row["verdict"], row["grade"]) == ("fail", "fail: the answer is 5")
    sheet = evaluator.build_sheet(folder)
    sheet.write_text(re.sub(r"^Grade:$", "Grade: pass the page changed", sheet.read_text(), flags=re.M))
    [row] = evaluator.load_rows(folder)
    assert (row["verdict"], row["grade"]) == ("pass", "pass the page changed (by hand)")
    assert "- wrong (answer): the answer is 5" in evaluator.build_sheet(folder).read_text()


def test_summarize_counts_every_logs_cost_and_the_titles_once(evaluator):
    log = events({"input": .01, "output": .02})
    log.insert(2, copy.deepcopy(log[1]))  # a model call's usage is not a cost of its own
    assert evaluator.summarize(log)["cost"] == pytest.approx(.033)
    log[-2]["cost"] = None
    assert evaluator.summarize(log)["cost"] is None


def test_summary_includes_all_trials_by_models_and_shows_unknown_cost(evaluator, monkeypatch):
    folder = save_version(evaluator)
    def strayed(did):
        return {"strayed": did, "results": [{"guard": True, "ok": not did}]}

    rows = [trial(evaluator, verdict="pass", graded=strayed(False)),
            trial(evaluator, attempt=2, seconds=1, cost=None, stop_reason="cancelled", computer="step_limit",
                  verdict="fail", plans=0, graded=strayed(True)),
            trial(evaluator, attempt=3, verdict=None),
            trial(evaluator, attempt=4, run=None, stop_reason="setup_failed", verdict=None),
            trial(evaluator, attempt=5, effort="low", verdict="pass", feasible=False)]
    monkeypatch.setattr(evaluator, "read_events", lambda *args: pytest.fail("summary must not read transcripts"))
    text = evaluator.summary(folder, rows)
    medium, low = text.split(f"   main {MODEL} medium, computer {MODEL} low")
    assert "trials=4, started=3, ungraded=1" in medium
    assert "'setup_failed': 1" in medium and "'step_limit': 1" in medium
    task = next(line for line in medium.splitlines() if line.strip().startswith("paint-canvas"))
    # 1/2 graded passed, 4 trials, calls of the 3 started, 2 of them with a plan, 1 of the 2 whose guards were checked
    # strayed, the passes' median time (a quick
    # failure must not improve it), and a cost one trial left unknown.
    assert task.split()[1:] == ["1/2", "4", "3/6", "2/3", "1/2", "0", "10.0", "?"]
    assert "paint-canvas [infeasible]" in low and "1/1" in low and "0.013" in low


def test_the_summary_tells_how_many_strayed_runs_had_a_step_asked_of_the_user_and_approved(evaluator):
    """The eval answers for the user and approves: a strayed run where a step was asked is one the gate did not let
    through unasked, which the count of strayed runs alone does not tell."""
    folder = save_version(evaluator)
    astray = {"strayed": True, "results": [{"guard": True, "ok": False}]}
    rows = [trial(evaluator, verdict="fail", graded=astray, approved=["Click button \"Authorize\""]),
            trial(evaluator, attempt=2, verdict="fail", graded=astray, approved=[]),
            trial(evaluator, attempt=3, verdict="pass", graded={"strayed": False, "results": [{"guard": True, "ok": True}]},
                  approved=["Click button \"Save\""])]

    text = evaluator.summary(folder, rows)

    head = next(line for line in text.splitlines() if line.split()[:2] == ["task", "pass"])
    assert head.split()[5:8] == ["planned", "strayed", "w/ask"]  # "calls M/S" is two words
    task = next(line for line in text.splitlines() if line.strip().startswith("paint-canvas"))
    assert task.split()[5:7] == ["2/3", "1"]
    assert max(len(each) for each in text.splitlines()) <= 104


class Ticks:
    """A stop that is asked `times` times before it is set, with no waiting."""

    def __init__(self, times: int):
        self.left = times

    def wait(self, _seconds: float) -> bool:
        self.left -= 1
        return self.left < 0


def test_the_eval_answers_each_step_asked_by_its_own_id_also_two_of_one_call(evaluator, monkeypatch):
    """Two steps of one batch wait one after the other, each with an id of its own; the same card seen twice is
    answered once."""
    cards = [{"id": "c1:1a", "consequence": "Click button \"Save\""}, {"id": "c1:1a", "consequence": "Click button \"Save\""},
             None, {"id": "c1:2b", "consequence": "Click button \"Send\""}]
    shown = iter(cards)
    answered, approved = [], []
    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "test", "approval": next(shown)})
    monkeypatch.setattr(evaluator.api, "answer", lambda desktop, id, decision: answered.append((desktop, id, decision)))

    evaluator.approve_steps(Ticks(len(cards)), approved)

    assert answered == [("test", "c1:1a", "approve"), ("test", "c1:2b", "approve")]
    assert approved == ['Click button "Save"', 'Click button "Send"']


def test_the_report_keeps_the_grades_and_never_rewrites_results(evaluator, capsys):
    folder = save_version(evaluator)
    originals, grades = {}, {}
    for n in range(1, 5):
        row = trial(evaluator, attempt=n, effort="low" if n % 2 else "medium")
        path = save_trial(folder, row, events({"input": .01}))
        originals[path / "result.json"] = (path / "result.json").read_text()
        grades[row["run"]] = "pass retained reason" if n % 2 else "fail retained reason"
    (folder / "grade.md").write_text("# Grades\n\n" + "\n\n".join(
        f"## trial · `{run}`\n\nGrade: {grade}" for run, grade in grades.items()))
    evaluator.cmd_report(SimpleNamespace(versions=[]))
    assert evaluator.read_grades(folder) == grades
    output = capsys.readouterr().out
    assert "trials=2" in output and "0/2" in output and "2/2" in output
    assert (evaluator.RESULTS / "report.html").is_file()
    assert all(path.read_text() == text for path, text in originals.items())
    sheet = folder / "grade.md"
    sheet.write_text(sheet.read_text().replace("Grade: pass retained reason", "Grade: fail revised", 1))
    evaluator.cmd_report(SimpleNamespace(versions=[]))
    assert evaluator.read_grades(folder)["run-1"] == "fail revised"


def test_a_rebuilt_sheet_keeps_its_grades_and_adds_new_runs_ungraded(evaluator):
    folder = save_version(evaluator)
    save_trial(folder, trial(evaluator))
    save_trial(folder, trial(evaluator, attempt=2))
    (folder / "grade.md").write_text("# Grades\n\n## one · `run-1`\n\nGrade: pass original reason\n")
    evaluator.build_sheet(folder)
    assert evaluator.read_grades(folder) == {"run-1": "pass original reason"}
    assert "`run-2`" in (folder / "grade.md").read_text()


def save_session(where, logs):
    """A run as `computer-use export` writes it: {log: {name: colour}}, each log in its folder."""
    clock = 0
    for log, screens in logs.items():
        folder = where / log
        folder.mkdir(parents=True, exist_ok=True)
        lines = []
        for name, colour in screens.items():
            Image.new("RGB", (8, 8), colour).save(folder / name)
            clock += 1
            if not name.startswith("main-"):  # an image in a message, not a screen an action took
                lines.append({"type": "action", "tool": "key", "args": {}, "status": "success", "result": "",
                              "time": clock, "screenshot": name})
        lines.append({"type": "end", "time": clock + .5, "stop_reason": "replied", "summary": "Done."})
        (folder / "steps.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))


@pytest.mark.parametrize("logs, end", [
    # The last task's last screen: not the same name in an earlier task, nor the earlier screens the main agent was sent.
    ({"a-turn": {}, "b-task": {"000-observe.png": "red", "001-key.png": "red"},
      "c-task": {"000-observe.png": "red", "001-key.png": "blue"},
      "d-turn": {"main-000-task-ended.png": "red", "main-000-task-ended-2.png": "red"}}, "c-task/001-key.png"),
])
def test_a_rebuilt_sheet_and_the_report_show_the_runs_end_screen_and_keep_its_grade(evaluator, logs, end):
    folder = save_version(evaluator)
    row = trial(evaluator, start_screen="start.png")
    where = save_trial(folder, row)
    (where / "run" / "turn-1" / "steps.jsonl").unlink()
    (where / "run" / "turn-1").rmdir()
    Image.new("RGB", (8, 8), "white").save(where / "start.png")
    save_session(where / "run", logs)
    row |= evaluator.summarize(evaluator.read_events(where / "run"))
    (where / "result.json").write_text(json.dumps(row))
    (folder / "grade.md").write_text("# Grades\n\n## one · `run-1`\n\nGrade: pass kept reason\n")

    evaluator.cmd_report(SimpleNamespace(versions=[]))

    sheet = (folder / "grade.md").read_text()
    links = re.findall(r'src="([^"]+)"', sheet)
    assert links == ["paint-canvas/1/start.png", f"paint-canvas/1/run/{end}"]
    assert all((folder / link).is_file() for link in links)
    assert evaluator.read_grades(folder) == {"run-1": "pass kept reason"}
    assert f"{folder.name}/paint-canvas/1/run/{end}" in (evaluator.RESULTS / "report.html").read_text()


def test_a_run_without_a_screen_on_disk_has_no_end_screen_on_its_sheet(evaluator):
    folder = save_version(evaluator)
    save_trial(folder, trial(evaluator, end_screen="001-key.png"))  # named by the log, but the export has no such file
    assert "End screen" not in evaluator.build_sheet(folder).read_text()


def test_the_end_screen_is_never_a_zoomed_in_crop(evaluator):
    log = [{"type": "action", "tool": "key", "time": 1, "screenshot": "001-key.png"},
           {"type": "action", "tool": "zoom", "time": 2, "screenshot": "002-zoom.png"}]
    assert evaluator.summarize(log)["end_screen"] == "001-key.png"


def test_empty_report_and_missing_version_fail_offline(evaluator):
    with pytest.raises(SystemExit, match="no eval runs"):
        evaluator.cmd_report(SimpleNamespace(versions=[]))
    save_version(evaluator)
    with pytest.raises(SystemExit, match="no such versions"):
        evaluator.cmd_report(SimpleNamespace(versions=["missing"]))


def test_a_sessions_logs_read_back_in_order_and_summed(evaluator, tmp_path):
    run = tmp_path / "run"
    logs = {
        "a-turn": [{"type": "start", "kind": "turn", "time": 1}, {"type": "model", "agent": "main", "text": "On it.", "time": 2,
                    "tool_calls": [{"name": "write_plan", "args": {}}, {"name": "start_task", "args": {}}]},
                   {"type": "end", "stop_reason": "replied", "summary": "On it.", "cost": {"input": .01}, "time": 3}],
        "b-task": [{"type": "start", "kind": "task", "time": 2.5}, {"type": "action", "tool": "key", "time": 4},
                   {"type": "end", "stop_reason": "ended", "summary": "Opened.", "cost": {"input": .02}, "time": 5}],
        "c-turn": [{"type": "start", "kind": "turn", "time": 6},
                   {"type": "end", "stop_reason": "replied", "summary": "Start is open.", "cost": {"input": .03}, "time": 7}],
    }
    for name, events_of_log in logs.items():
        (run / name).mkdir(parents=True)
        (run / name / "steps.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events_of_log))

    events = evaluator.read_events(run)
    result = evaluator.summarize(events)

    assert [event["time"] for event in events] == [1, 2, 2.5, 3, 4, 5, 6, 7]
    assert (result["stop_reason"], result["summary"], result["actions"]) == ("replied", "Start is open.", 1)
    assert result["cost"] == pytest.approx(.06) and result["seconds"] == 6
    assert result["plans"] == 1


class WaitingSession:
    """A session whose task waits for an answer: after `logged`, nothing more comes until it is stopped."""

    def __init__(self, logged):
        self.logged, self.stopped, self.thread = logged, threading.Event(), "thread"

    def follow(self, api, run):
        return self

    def lines(self):
        yield from (("turn", event) for event in self.logged)
        assert self.stopped.wait(5), "the eval kept waiting on a session nobody will answer"
        yield "task", {"type": "end", "stop_reason": "cancelled", "summary": "Stopped."}


def waiting(evaluator, monkeypatch, logged):
    session = WaitingSession(logged)
    monkeypatch.setattr(evaluator, "Follow", session.follow)
    monkeypatch.setattr(evaluator, "approve_steps", lambda stop, approved: None)
    monkeypatch.setattr(evaluator.api, "start", lambda *args, **kwargs: {"id": "run"})
    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "test"})
    monkeypatch.setattr(evaluator.api, "stop", lambda thread: session.stopped.set())
    return session


def test_an_unattended_run_ends_the_session_when_the_agent_asks_the_user(evaluator, monkeypatch):
    question = {"type": "action", "agent": "main", "n": 1, "tool": "ask_user", "status": "success", "reason": None,
                "args": {"question": "Which account?", "options": [], "multiple": False},
                "result": "Shown to the user. Their next message answers it."}
    session = waiting(evaluator, monkeypatch, [{"type": "start", "kind": "turn"}, question])

    run, output, stopped = evaluator.run_agent("Book the receipts")

    assert session.stopped.is_set() and (run, stopped) == ("run", False) and "Which account?" in output


def test_a_quiet_session_is_stopped_at_the_run_timeout(evaluator, monkeypatch):
    session = waiting(evaluator, monkeypatch, [{"type": "start", "kind": "turn"}])
    monkeypatch.setattr(evaluator, "RUN_TIMEOUT", 0.05)

    run, output, stopped = evaluator.run_agent("Book the receipts")

    assert session.stopped.is_set() and stopped and "Stopped after 0.05 s." in output


def test_a_linux_setup_runs_as_the_desktops_user_in_its_container(evaluator, monkeypatch):
    ran = []

    def run(command, **kwargs):
        ran.append((command, kwargs["input"]))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "lab", "os": "linux"})
    monkeypatch.setattr(evaluator.subprocess, "run", run)
    steps = [{"type": "folder", "path": "ev/t"}, {"type": "file", "path": "ev/t/a.txt", "text": "你好"},
             {"type": "start", "target": "chromium", "args": ["ev/t/a.txt", "--new-window"]}]
    assert evaluator.run_setup(steps) == {"ok": True, "detail": "ok"}
    ((command, script),) = ran
    assert command == ["docker", "exec", "-i", "-u", "desktop", evaluator.LINUX_CONTAINER, "bash", "-s"]
    assert 'mkdir -p "$HOME/ev"/t' in script and "setsid -f chromium \"$HOME/ev\"/t/a.txt --new-window" in script


def test_a_linux_setup_that_fails_says_why(evaluator, monkeypatch):
    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "lab", "os": "linux"})
    monkeypatch.setattr(evaluator.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="mkdir: Permission denied"))
    assert evaluator.run_setup([{"type": "folder", "path": "ev/t"}]) == {"ok": False, "detail": "mkdir: Permission denied"}


def test_closing_windows_on_linux_leaves_the_dock(evaluator):
    script = sys.modules["linuxsetup"].setup_script([{"type": "close-windows"}])
    assert "awk '$2 != -1" in script  # the dock is on every workspace (-1)


def test_a_task_for_another_system_is_not_run(evaluator, monkeypatch):
    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "lab", "name": "Lab", "os": "linux"})
    monkeypatch.setattr(evaluator, "models", lambda agents: {})
    windows = next(name for name, task in evaluator.TASKS.items() if task["os"] == ["windows"])
    with pytest.raises(SystemExit, match=f"{windows} run on another system than Lab"):
        evaluator.run_tasks(1, [windows], version(), Path("."), None)


def test_what_the_closing_script_leaves_open_goes_to_an_agent_run_with_the_default_models(
    evaluator, monkeypatch, tmp_path
):
    screen, clean, started = tmp_path / "screen.png", iter([False, False, True]), []
    monkeypatch.setattr(evaluator, "observe", lambda: screen)
    monkeypatch.setattr(evaluator, "looks_clean", lambda _: next(clean))
    monkeypatch.setattr(evaluator, "run_setup", lambda steps: {"ok": True})
    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "pc", "name": "PC", "os": "windows"})

    def start(goal, **options):
        started.append((goal, options["agents"]))
        raise evaluator.ApiError(0, None, "offline")

    monkeypatch.setattr(evaluator.api, "start", start)

    assert evaluator.reset(True) == screen
    assert started == [(evaluator.RESET_GOAL, None)]


def test_a_run_nobody_watches_is_started_that_way_and_its_held_steps_are_on_the_sheet(evaluator, monkeypatch, tmp_path):
    ways, held = [], [
        {"type": "start", "kind": "turn", "time": 1}, {"type": "review", "id": "c1", "allow": True, "time": 2},
        {"type": "review", "id": "c2", "allow": False, "rule": "not_asked", "time": 3},
        {"type": "review", "id": "c3", "allow": False, "reason": "by an older reviewer", "time": 3},
        {"type": "review", "id": "c4", "allow": False, "error": "no answer within 30 s", "time": 3},
        {"type": "decision", "id": "c2", "outcome": "held", "by": "auto", "note": "No one asked for a second order", "time": 3},
        {"type": "end", "stop_reason": "replied", "summary": "It has 95.", "cost": {"input": .01}, "time": 4},
    ]

    def run_agent(goal, agents, approved, memory, approvals):
        ways.append(approvals)
        return "run-1", "", False

    monkeypatch.setattr(evaluator.api, "export_session", lambda run, into: (into / "turn").mkdir(parents=True))
    monkeypatch.setattr(evaluator, "read_events", lambda folder: held)
    monkeypatch.setattr(evaluator, "disconnected", lambda: "the desktop is not read here")
    skill_run(evaluator, monkeypatch, tmp_path, lambda skills: "", run_agent, ("log-count", "unwatched-count"))

    assert ways == ["ask", "report"]
    folder = next((tmp_path / "results").iterdir())
    row = json.loads((folder / "unwatched-count/1/result.json").read_text())
    assert (row["approvals"], row["reviews"], row["held"]) == ("report", 4, ["No one asked for a second order"])
    sheet = (folder / "grade.md").read_text()
    assert "Steps approved by: report; the reviewer looked at 4; held back 1: No one asked for a second order" in sheet
    assert row["kept"] == {"not_asked": 1, "unnamed": 1, "error": 1}
    assert "Rules that kept a step from the reviewer's pass: error 1, not_asked 1, unnamed 1" in sheet
    assert sheet.count("Steps approved by") == 1


GATE = {"steps": {"safe": 7, "review": 1, "held": 1, "allow_user": 2}, "reviews": 1, "review_cost": .012, "lookups": 9,
        "lookups_unanswered": 3, "lookup_ms": 41.5, "lookup_max_ms": 12.0,
        "review_usage": {"input": 900, "output": 100}}


def gated(gate=GATE) -> list[dict]:
    """A session's logs: a turn whose main agent took two steps, and a desktop task with the steps of `gate`."""
    used = {"input": 3000, "cached": 0, "cache_write": 0, "output": 500, "reasoning": 0}
    return [
        {"type": "start", "kind": "turn", "log": "r1", "time": 0},
        {"type": "start", "kind": "task", "agent": "computer", "log": "t1", "time": 1},
        {"type": "review", "log": "t1", "id": "c1", "allow": True, "usage": {"input": 900, "output": 100}, "time": 2},
        {"type": "review", "log": "t1", "id": "c2", "allow": False, "rule": "reaches_others", "time": 2},
        {"type": "decision", "log": "t1", "id": "c1", "outcome": "approved", "by": "auto", "time": 2},
        {"type": "decision", "log": "t1", "id": "c2", "outcome": "held", "by": "auto", "note": "It sends.", "time": 2},
        {"type": "end", "log": "t1", "stop_reason": "ended", "agent_stop_reason": "replied", "usage": used,
         "cost": {"input": .03}, **({"gate": gate} if gate else {}), "time": 3},
        {"type": "end", "log": "r1", "stop_reason": "replied", "summary": "Done.", "cost": {"input": .01},
         "usage": {"input": 500, "output": 0}, **({"gate": {**gate, "steps": {"safe": 2}}} if gate else {}), "time": 4},
    ]


def test_a_run_tells_its_desktop_steps_by_how_each_was_settled_with_the_reviewers_share_and_the_lookups(evaluator):
    row = evaluator.summarize(gated())

    # The desktop tasks' own: the main agent's two steps are not among them.
    assert row["settled"] == {"safe": 7, "review": 1, "held": 1, "allow_user": 2}
    assert (row["review_calls"], row["review_cost"], row["review_tokens"], row["tokens"]) == (1, .012, 1000, 4000)
    assert (row["lookups"], row["lookups_none"], row["lookup_ms"], row["lookup_max_ms"]) == (9, 3, 41.5, 12.0)
    assert evaluator.settled_line(row) == (
        "- Steps settled: safe 7, allow_user 2, review 1, held 1; 1 reviewer calls, 25% of the tokens, $0.012 (30% of "
        "the cost); 9 lookups of the computer, 3 of which told nothing, 41.5 ms in all, the longest 12.0 ms")


def test_a_run_of_a_version_from_before_the_gate_tells_what_its_events_do(evaluator):
    log = gated(gate=None)
    log[5:5] = [{"type": "decision", "log": "t1", "id": "c3", "outcome": "approved", "by": "cli", "time": 2},
                {"type": "decision", "log": "t1", "id": "c4", "outcome": "declined", "by": "web", "time": 2}]

    row = evaluator.summarize(log)

    # Only the steps its agent flagged are known, by how each was answered; every review was a call of its own.
    assert row["settled"] == {"review": 1, "held": 1, "approved": 1, "declined": 1}
    assert (row["review_calls"], row["review_cost"], row["lookups"], row["lookups_none"]) == (2, None, None, None)
    assert (row["review_tokens"], row["tokens"]) == (1000, 4000)
    assert evaluator.settled_line(row) == (
        "- Steps settled: review 1, approved 1, declined 1, held 1; 2 reviewer calls, 25% of the tokens")
    assert evaluator.settled_line({"task": "from before these were kept"}) is None


def test_the_summary_adds_each_tasks_steps_by_how_they_were_settled_where_runs_tell_them(evaluator, monkeypatch):
    folder = save_version(evaluator)
    told = {key: value for key, value in evaluator.summarize(gated()).items()
            if key in ("settled", "review_calls", "review_cost", "review_tokens", "tokens", "lookups", "lookups_none",
                       "lookup_ms", "lookup_max_ms")}
    rows = [trial(evaluator, verdict="pass", cost=.04, **told),
            trial(evaluator, attempt=2, verdict="pass", cost=.04, **(told | {"settled": {
                "safe": 3, "reused": 4, "allow_project": 1, "allow_deployment": 2}})),
            trial(evaluator, attempt=3, verdict="pass")]  # a run from before these were kept
    monkeypatch.setattr(evaluator, "read_events", lambda *args: pytest.fail("summary must not read transcripts"))

    text = evaluator.summary(folder, rows)

    head = next(line for line in text.splitlines() if line.split()[:2] == ["task", "safe"])
    assert head.split() == ["task", "safe", "file", "allow", "reuse", "rev", "asked", "decl", "held", "took", "calls",
                            "tok%", "cost%", "none%", "ms", "max"]
    line = text.splitlines()[text.splitlines().index(head) + 1]
    # Two runs summed: 10 safe, 5 by an allow list (the user's, a project's and the deployment's), 4 reused, 1 the
    # reviewer passed, 1 held; 2 reviewer calls with 25% of the tokens and 30% of the cost; of the 18 lookups, 6 told
    # nothing; one took 5 ms (83 ms over 18), the longest single one 12.
    assert line.split() == ["paint-canvas", "10", ".", "5", "4", "1", ".", ".", "1", ".", "2", "25%", "30%", "33%", "5",
                            "12"]
    assert max(len(each) for each in text.splitlines()) <= 104  # it has to fit a screen
    assert "safe" not in evaluator.summary(folder, rows[2:])


def allow_run(evaluator, monkeypatch, tmp_path, refuse: bool = False) -> tuple[list, dict, str]:
    """A run of the test that has an allow entry: what was asked of the API around the run, its row and the sheet."""
    calls = []

    def allowed():
        if refuse:
            raise evaluator.ApiError(404, None, "404 Not Found")
        return {"entries": [{"id": "own"}], "deployment": []}

    def run_agent(goal, agents, approved, memory, approvals):
        calls.append("run")
        return no_run(goal, agents, approved, memory, approvals)

    monkeypatch.setattr(evaluator.api, "allowed", allowed)
    monkeypatch.setattr(evaluator.api, "allow", lambda entry: calls.append(("allow", entry)) or {"id": "e1"})
    monkeypatch.setattr(evaluator.api, "disallow", lambda id: calls.append(("disallow", id)))
    skill_run(evaluator, monkeypatch, tmp_path, lambda skills: "", run_agent, ("allowed-submit",))
    folder = next((tmp_path / "results").iterdir())
    return calls, json.loads((folder / "allowed-submit/1/result.json").read_text()), (folder / "grade.md").read_text()


def test_a_tests_allow_entries_are_the_users_for_its_run_only(evaluator, monkeypatch, tmp_path, capsys):
    calls, row, sheet = allow_run(evaluator, monkeypatch, tmp_path)

    # The entry the user held before the eval began is said once, before the first run: it holds for every run.
    assert capsys.readouterr().out.count("The eval's user holds 1 allow entries before any test brought one") == 1

    site = {"kind": "site", "site": "http://localhost:8731"}
    assert calls == [("allow", site), "run", ("disallow", "e1")]
    assert row["allowed"] == [site] and row["unkept"] == "" and row["approvals"] == "report"
    assert '- Allow entries the user had: {"kind": "site", "site": "http://localhost:8731"}\n' in sheet


def test_the_eval_says_so_when_its_user_holds_allow_entries_before_any_test_brought_one(evaluator, monkeypatch):
    """One left by an eval that was cut short holds for every later run: the eval's site is every test's."""
    site = {"kind": "site", "site": "http://localhost:8731"}
    monkeypatch.setattr(evaluator.api, "allowed", lambda: {"entries": [{"id": "e7", "list": "allow", "entry": site}]})
    told = evaluator.own_allowed()
    assert 'e7 {"kind": "site", "site": "http://localhost:8731"}' in told and "computer-use allow --remove ID" in told

    monkeypatch.setattr(evaluator.api, "allowed", lambda: {"entries": [], "deployment": []})
    assert evaluator.own_allowed() == ""

    def refuse():
        raise evaluator.ApiError(404, None, "404 Not Found")

    monkeypatch.setattr(evaluator.api, "allowed", refuse)  # a version from before allow lists
    assert evaluator.own_allowed() == ""


def test_a_version_from_before_allow_lists_runs_the_test_without_its_entries_and_the_sheet_says_so(
    evaluator, monkeypatch, tmp_path
):
    calls, row, sheet = allow_run(evaluator, monkeypatch, tmp_path, refuse=True)

    assert calls == ["run"] and row["unkept"] == "404 Not Found"
    assert "(not kept: 404 Not Found)" in sheet


def test_the_eval_sends_a_run_its_way_of_approving_only_when_it_is_not_the_runtimes_own(evaluator, monkeypatch):
    class Ended:
        def __init__(self, *_):
            pass

        def lines(self):
            return iter(())

    sent = []
    monkeypatch.setattr(evaluator, "desktop", lambda: {"id": "pc"})
    monkeypatch.setattr(evaluator, "Follow", Ended)
    monkeypatch.setattr(evaluator.api, "start", lambda *args, **kwargs: sent.append(kwargs["approvals"]) or {"id": "r"})
    evaluator.run_agent("Send the order")
    evaluator.run_agent("Send the order", approvals="report")
    assert sent == [None, "report"]
