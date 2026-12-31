"""Copies of files to and from a Linux desktop and commands on it, through the server its container runs
(linux-desktop/serve.py)."""

import asyncio
import getpass
import importlib.util
import os
import re
import resource
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage

from computer_use.computers import x11
from computer_use.computers.linux_desktop import DesktopSocket, LinuxCommands, LinuxFiles
from computer_use.config import RunChoices
from computer_use.desktop.commands import MAX_OUTPUT_CHARACTERS
from computer_use.desktop.files import CopyFailed
from computer_use.desktops import Desktop
from computer_use.storage.desktops import DesktopSpec
from computer_use.tools.commands import command_tools
from computer_use.tools.files import file_tools

from conftest import OneDesktop, logged, reviews, run_turn, tool_call, use_reviewer, use_script

SERVER = Path(__file__).parents[2] / "linux-desktop" / "serve.py"


@pytest.fixture
def sockets(monkeypatch):
    """The folder the desktops' sockets are in: a short path, as a socket's may be only about 100 characters."""
    folder = Path(tempfile.mkdtemp(prefix="cu-"))
    monkeypatch.setattr(x11, "SOCKETS", folder)
    yield folder
    shutil.rmtree(folder)


@pytest.fixture
def home(tmp_path, sockets):
    """The home folder of the user of the desktop on :5, whose files are served."""
    folder = tmp_path / "home"
    folder.mkdir()
    path = sockets / "desktop-5.sock"
    server = subprocess.Popen([sys.executable, "-I", str(SERVER), str(path), getpass.getuser()],
                              env={**os.environ, "HOME": str(folder)})
    deadline = time.monotonic() + 10
    while not path.exists():
        assert server.poll() is None and time.monotonic() < deadline, "the server did not start"
        time.sleep(0.01)
    yield folder
    server.kill()
    server.wait()


@pytest.fixture
def copy(home, executor, code_runner):
    """Calls a copy tool by its name."""
    tools = {each.name: each for each in file_tools(LinuxFiles(DesktopSocket(":5"), executor), executor, code_runner, "t1", "r1")}

    async def call(name: str, **args):
        return await tools[name].ainvoke({"type": "tool_call", "id": "c1", "name": name,
                                          "args": args})
    return call


async def test_a_file_is_copied_whole_to_the_working_folder_and_back(home, copy, code_runner, executor):
    report = bytes(range(256)) * 40_000  # about 10 MB
    (home / "Downloads").mkdir()
    (home / "Downloads" / "it's 報告 50%&.pdf").write_bytes(report)

    there = await copy("copy_to_folder", paths=["~/Downloads/it's 報告 50%&.pdf"])

    assert there.content == (f"Copied {home}/Downloads/it's 報告 50%&.pdf (9.8 MB) to /workspace/t1/it's 報告 50%&.pdf "
                             "in the working folder.")
    assert code_runner.files == {"it's 報告 50%&.pdf": report} and code_runner.puts == [("it's 報告 50%&.pdf", "r1")]
    assert executor.unshown and not executor.approved  # the screen follows before the next model call

    back = await copy("copy_from_folder", paths=["it's 報告 50%&.pdf"], to="out/new/copy.pdf")

    assert back.content == f"Copied it's 報告 50%&.pdf (9.8 MB) to {home}/out/new/copy.pdf on this computer."
    assert (home / "out" / "new" / "copy.pdf").read_bytes() == report


async def test_several_files_and_a_folder_are_copied_in_one_call_each_way(home, copy, code_runner):
    (home / "Reports" / ".old").mkdir(parents=True)
    (home / "Reports" / "q2.csv").write_bytes(b"two")
    (home / "Reports" / ".old" / "q1.csv").write_bytes(b"one")
    (home / "empty.txt").touch()
    (home / "Reports" / "latest.csv").symlink_to(home / "Reports" / "q2.csv")
    (home / "Reports" / "gone.csv").symlink_to(home / "nowhere")

    there = await copy("copy_to_folder", paths=["Reports", str(home / "empty.txt")], to="in")

    assert there.status == "success", there.content
    assert code_runner.files == {"in/Reports/.old/q1.csv": b"one", "in/Reports/q2.csv": b"two",
                                 "in/Reports/latest.csv": b"two", "in/empty.txt": b""}

    back = await copy("copy_from_folder", paths=["in/Reports", "in/empty.txt"], to="Desktop/")

    assert back.status == "success", back.content
    assert f"\n{home}/Desktop/Reports/.old/q1.csv\n" in back.content
    assert (home / "Desktop" / "Reports" / "latest.csv").read_bytes() == b"two"
    assert (home / "Desktop" / "empty.txt").read_bytes() == b""


async def test_a_copy_that_cannot_be_made_says_why(home, copy, code_runner, monkeypatch):
    monkeypatch.setattr("computer_use.computers.linux_desktop.MAX_COPY_BYTES", 1000)
    monkeypatch.setattr("computer_use.tools.files.MAX_COPY_FILES", 2)
    (home / "many").mkdir()
    for number in range(5):
        (home / "many" / f"{number}.txt").touch()
    (home / "big.bin").write_bytes(b"x" * 2000)
    os.mkfifo(home / "pipe")
    code_runner.files["a.txt"] = b"a"

    async def why(name: str, **args) -> str:
        answer = await copy(name, **args)
        assert answer.status == "error", answer.content
        return answer.content

    assert await why("copy_to_folder", paths=["gone.txt"]) == (
        f"Not copied: the computer answered: there is no file or folder {home}/gone.txt.")
    assert "that is more than 2 files" in await why("copy_to_folder", paths=["many"])
    assert "big.bin is 0.0 MB; a call takes up to" in await why("copy_to_folder", paths=["big.bin"])
    assert "name a folder in it" in await why("copy_to_folder", paths=["/"])
    assert "a path is empty" in await why("copy_to_folder", paths=[""])
    assert "many is a folder: give the file name too." in await why("copy_from_folder", paths=["a.txt"], to="many")
    assert "new is a folder: give the file name too." in await why("copy_from_folder", paths=["a.txt"], to="new/")
    assert "pipe is not a regular file." in await why("copy_from_folder", paths=["a.txt"], to="pipe")
    assert f"{home}/big.bin: File exists." in await why("copy_from_folder", paths=["a.txt"], to="big.bin/a.txt")
    assert code_runner.files == {"a.txt": b"a"}


def test_a_copy_replaces_a_file_whole_or_leaves_it_and_keeps_its_mode_and_links(tmp_path):
    spec = importlib.util.spec_from_file_location("desktop_server", SERVER)
    served = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(served)
    script = tmp_path / "run.sh"
    script.write_bytes(b"old")
    script.chmod(0o755)
    (tmp_path / "link.sh").symlink_to(script)

    assert served.write(str(tmp_path / "link.sh"), b"new") == {"path": str(script)}
    assert script.read_bytes() == b"new" and script.stat().st_mode & 0o777 == 0o755
    assert (tmp_path / "link.sh").is_symlink()
    before = sorted(tmp_path.iterdir())

    limits = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (1000, limits[1]))
    try:  # stands in for a disk that fills: the write fails partway
        with pytest.raises(served.Refused, match="run.sh: File too large"):
            served.write(str(script), b"x" * 5000)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, limits)
    assert script.read_bytes() == b"new" and sorted(tmp_path.iterdir()) == before


async def test_a_file_that_shrank_since_it_was_listed_is_not_passed_off_as_whole(home, executor):
    (home / "log.txt").write_bytes(b"12345")
    files = LinuxFiles(DesktopSocket(":5"), executor)
    [(size, name, full)] = await files.listed(["log.txt"], 5)
    assert (size, name, full) == (5, "log.txt", str(home / "log.txt"))
    (home / "log.txt").write_bytes(b"1234567")  # one that grew is read as it was
    assert await files.fetched(full, size) == b"12345"
    (home / "log.txt").write_bytes(b"123")
    with pytest.raises(CopyFailed, match="changed while it was read"):
        await files.fetched(full, size)


def test_a_copy_the_runtime_gave_up_midway_leaves_the_file_there_as_it_was(home, sockets):
    (home / "notes.txt").write_bytes(b"notes")
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(10)
        client.connect(str(sockets / "desktop-5.sock"))
        client.sendall(b"PUT /files?path=notes.txt HTTP/1.1\r\nContent-Length: 1000\r\n\r\npart")
        client.shutdown(socket.SHUT_WR)
        assert client.recv(100) == b""  # closed once the request has ended
    assert (home / "notes.txt").read_bytes() == b"notes"


async def test_only_a_write_that_gets_no_answer_may_have_run(sockets, executor, monkeypatch):
    monkeypatch.setattr("computer_use.computers.linux_desktop.COPY_SECONDS", 0.1)
    with socket.socket(socket.AF_UNIX) as silent:
        silent.bind(str(sockets / "desktop-6.sock"))
        silent.listen()
        files = LinuxFiles(DesktopSocket(":6"), executor)
        with pytest.raises(CopyFailed, match="^Not copied: the computer did not answer .ReadTimeout.\\.$"):
            await files.listed(["a.txt"], 1)
        with pytest.raises(CopyFailed, match="^Outcome unknown: the copy may have run"):
            await files.stored("a.txt", b"a")


async def test_no_copy_is_made_while_the_user_has_the_desktop(home, copy, code_runner, control):
    (home / "notes.txt").write_bytes(b"notes")
    code_runner.files["a.txt"] = b"a"
    control.write("user", "took over")

    held = [await copy("copy_to_folder", paths=["notes.txt"]), await copy("copy_from_folder", paths=["a.txt"], to="a.txt")]

    assert all(each.status == "error" and "the user has control" in each.content for each in held)
    assert code_runner.files == {"a.txt": b"a"} and not (home / "a.txt").exists()


def test_the_socket_opens_to_its_owner_alone_and_only_the_runtimes_own_counts(home, sockets, monkeypatch):
    assert (sockets / "desktop-5.sock").stat().st_mode & 0o777 == 0o600
    assert DesktopSocket(":5.0").served()
    assert not DesktopSocket(":6").served()  # a display with no server
    (sockets / "desktop-6.sock").touch()
    (sockets / "desktop-7.sock").symlink_to(sockets / "desktop-5.sock")
    assert not DesktopSocket(":6").served() and not DesktopSocket(":7").served()
    monkeypatch.setattr(os, "getuid", lambda: 12345)  # the socket is then another user's
    assert not DesktopSocket(":5").served()


def linux(address: str, computer, settings) -> OneDesktop:
    """One connected Linux desktop on that display."""
    desktops = OneDesktop(computer, settings)
    spec = DesktopSpec(desktops.only.spec.id, "Linux", "x11", address)
    desktops.only = Desktop(spec, computer, None, desktops.only.folder, desktops.only.state)
    desktops.store.spec = spec
    return desktops


async def test_a_task_on_a_linux_desktop_with_a_server_has_the_copy_tools_and_commands_unless_turned_off(
    home, settings, computer, code_runner, monkeypatch,
):
    async def offered(address: str, **more) -> dict:
        desktops = linux(address, computer, settings)
        model, _ = use_script(monkeypatch, [AIMessage(content="Done.")])
        await run_turn(settings, "fetch the report", max_steps=5, computer=desktops, **more)
        return {tool.name: tool for tool in model.bindings[0]["tools"]}

    both = {"copy_to_folder", "copy_from_folder"}
    tools = await offered(":5", code_runner=code_runner)
    assert both <= set(tools) and "100.0 MB in all" in tools["copy_to_folder"].description
    assert "home folder" in tools["copy_to_folder"].tool_call_schema.model_json_schema()["properties"]["paths"]["description"]
    assert "bash command on this Linux computer" in tools["run_command"].description
    alone = set(await offered(":5"))  # no working folder to copy to
    assert not both & alone and "run_command" in alone
    refused = set(await offered(":5", code_runner=code_runner, choices=RunChoices(commands=False)))
    assert both <= refused and "run_command" not in refused
    assert not {*both, "run_command"} & set(await offered(":6", code_runner=code_runner))  # it has no server


@pytest.fixture
def run(home, executor):
    """Runs a command as the agent's tool does."""
    [tool] = command_tools(LinuxCommands(DesktopSocket(":5"), executor), "linux")

    async def call(command: str, **args):
        return await tool.ainvoke({"type": "tool_call", "id": "c1", "name": "run_command",
                                   "args": {"command": command, **args}})
    return call


def told(answer) -> str:
    """The text of a command's result, before the note on the screen that comes with it."""
    return answer.content[0]["text"]


async def test_a_command_runs_in_the_home_folder_and_says_how_it_ended_with_the_screen(home, run, executor):
    executor.approve_next()

    answer = await run("echo 報告 > notes.txt; pwd; cat; echo oops >&2; exit 3")

    assert re.match(rf"Exit code 3 after 0\.\d s\.\n{home}\noops\n", told(answer)), told(answer)
    assert (home / "notes.txt").read_text() == "報告\n"
    assert answer.content[1]["type"] == "image" and not executor.approved
    assert told(await run("true")).startswith("Exit code 0 after") and "(no output)" in told(await run("true"))
    assert told(await run("kill -9 $$")).startswith("Exit code 137 after")


async def test_only_the_end_of_a_long_output_is_shown(run):
    text = told(await run("seq 100000"))
    assert "Only the end of its output is shown." in text and "\n99999\n100000" in text
    assert len(text) < MAX_OUTPUT_CHARACTERS + 500


def lives(marker: str) -> bool:
    return subprocess.run(["pgrep", "-f", f"^{marker}"], stdout=subprocess.DEVNULL).returncode == 0


@pytest.mark.parametrize("started", [
    "sleep 61.25 & sleep 61.25",
    "timeout 90 sleep 61.25; true",  # moves itself to a process group of its own
    "set -m; sleep 61.25 & sleep 50",
    "setsid sleep 61.25 & sleep 50",
    "(setsid sleep 61.25 &); sleep 50",  # nobody's child once its parent has ended
])
async def test_a_command_past_its_timeout_is_stopped_with_what_it_started(run, started):
    text = told(await run(f"echo begun; {started}", timeout=1))
    assert re.match(r"Stopped after 1\.\d s: the command did not finish in time\.\nbegun\n", text), text
    assert not lives("sleep 61.25")


async def test_an_app_left_running_does_not_hold_the_command_and_can_go_on_printing(home, run):
    began = time.monotonic()
    text = told(await run("(sleep 1; for i in $(seq 20000); do echo more; done; touch done.txt) & echo up"))
    assert text.startswith("Exit code 0 after") and "\nup" in text and time.monotonic() - began < 1
    deadline = time.monotonic() + 10
    while not (home / "done.txt").exists():  # more than a pipe holds was printed after the command had ended
        assert time.monotonic() < deadline, "the app was cut off"
        await asyncio.sleep(0.05)


async def test_a_running_command_stops_once_the_user_takes_the_desktop(home, run, control):
    running = asyncio.create_task(run("echo begun; touch up; timeout 90 sleep 62.25; touch late"))
    while not (home / "up").exists():
        await asyncio.sleep(0.01)
    control.write("user", "took over")

    text = told(await asyncio.wait_for(running, 5))

    assert re.match(r"Stopped after \d\.\d s: the desktop changed hands\.\nbegun\n", text), text
    assert not lives("sleep 62.25") and not (home / "late").exists()
    refused = await run("touch late")
    assert refused.status == "error" and "the user has control" in str(refused.content) and not (home / "late").exists()


async def test_a_command_ends_with_the_task_that_ran_it(home, run):
    running = asyncio.create_task(run("touch up; timeout 90 sleep 63.25; true"))
    while not (home / "up").exists():
        await asyncio.sleep(0.01)
    running.cancel()
    deadline = time.monotonic() + 5
    while lives("sleep 63.25"):
        assert time.monotonic() < deadline, "it runs on"
        await asyncio.sleep(0.05)


async def test_a_command_with_no_whole_answer_may_have_run_and_one_not_sent_has_not(home, run, sockets, executor):
    with socket.socket(socket.AF_UNIX) as dying:
        dying.bind(str(sockets / "desktop-6.sock"))
        dying.listen()

        def answer():
            connection, _ = dying.accept()
            connection.recv(65536)
            connection.sendall(b"HTTP/1.0 200 OK\r\n\r\n")  # started, then nothing more
            connection.close()

        served = asyncio.create_task(asyncio.to_thread(answer))
        result = await LinuxCommands(DesktopSocket(":6"), executor).run("true", 5)
        await served
    assert result.text.startswith("Outcome unknown: the command may have run") and result.frame is not None
    result = await LinuxCommands(DesktopSocket(":6"), executor).run("true", 5)  # its socket is left, nobody listens
    assert not result.ok and result.text.startswith("Not executed: the computer could not be reached")
    (sockets / "desktop-6.sock").unlink()
    result = await LinuxCommands(DesktopSocket(":6"), executor).run("true", 5)
    assert result.text == "Not executed: the computer runs no commands right now."
    home.rmdir()  # bash cannot start there
    assert (await run("true")).content == f"Not executed: the computer answered: {home}: No such file or directory."


async def test_a_step_on_a_linux_desktop_is_settled_from_the_elements_its_socket_tells(settings, computer, monkeypatch):
    def box(depth, role, name, left, top, right, bottom):
        return {"depth": depth, "role": role, "name": name, "left": left, "top": top, "right": right, "bottom": bottom,
                "states": []}

    window = {"screen": {"width": 1280, "height": 800}, "cut": None, "elements": [
        box(0, "window", "Files", 0, 0, 1280, 800), box(1, "list", "", 0, 100, 1280, 700),
        box(2, "listitem", "a.txt", 0, 100, 1280, 130), box(1, "button", "Empty trash", 1000, 20, 1200, 60),
    ]}
    asked = []

    def answer(request):
        asked.append(request.url.path)
        return httpx.Response(200, json=window)

    monkeypatch.setattr(DesktopSocket, "served", lambda _self: True)
    monkeypatch.setattr(DesktopSocket, "client", lambda _self, timeout: httpx.AsyncClient(
        transport=httpx.MockTransport(answer), base_url="http://desktop", timeout=timeout))
    reviewer = use_reviewer(monkeypatch, [reviews({"undo": "no", "reason": "Empties the trash."})])
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "left_click", coordinate=[300, 115])]),
        AIMessage(content="", tool_calls=[tool_call("c2", "left_click", coordinate=[1100, 40])]),
        AIMessage(content="Selected it."),
    ])

    result = await run_turn(settings, "select a.txt", max_steps=5, computer=linux(":5", computer, settings),
                            choices=RunChoices(approvals="report", commands=False))

    # The row is one a click only selects; the button is not, and the reviewer's report keeps it.
    assert computer.calls == [("click", (300, 115), "left", 1, [])] and len(reviewer.received) == 1
    assert [each["how"] for action in logged(result, "action") for each in action["gate"]] == ["safe", "held"]
    assert asked == ["/elements", "/elements"]
    assert 'button "Empty trash", in the window "Files"' in reviewer.received[0][1].content[0]["text"]
