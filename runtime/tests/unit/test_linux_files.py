"""Copies of files to and from a Linux desktop, through the server its container runs (linux-desktop/files.py)."""

import getpass
import importlib.util
import os
import resource
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from computer_use.computers import x11
from computer_use.computers.linux_files import linux_files
from computer_use.desktop.files import CopyFailed
from computer_use.desktops import Desktop
from computer_use.storage.desktops import DesktopSpec
from computer_use.tools.files import file_tools

from conftest import OneDesktop, run_turn, use_script

SERVER = Path(__file__).parents[2] / "linux-desktop" / "files.py"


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
    path = sockets / "files-5.sock"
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
    tools = {each.name: each for each in file_tools(linux_files(":5", executor), executor, code_runner, "t1", "r1")}

    async def call(name: str, **args):
        return await tools[name].ainvoke({"type": "tool_call", "id": "c1", "name": name,
                                          "args": {"needs_confirmation": False, **args}})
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
    monkeypatch.setattr("computer_use.computers.linux_files.MAX_COPY_BYTES", 1000)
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
    spec = importlib.util.spec_from_file_location("desktop_files", SERVER)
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
    files = linux_files(":5", executor)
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
        client.connect(str(sockets / "files-5.sock"))
        client.sendall(b"PUT /files?path=notes.txt HTTP/1.1\r\nContent-Length: 1000\r\n\r\npart")
        client.shutdown(socket.SHUT_WR)
        assert client.recv(100) == b""  # closed once the request has ended
    assert (home / "notes.txt").read_bytes() == b"notes"


async def test_only_a_write_that_gets_no_answer_may_have_run(sockets, executor, monkeypatch):
    monkeypatch.setattr("computer_use.computers.linux_files.COPY_SECONDS", 0.1)
    with socket.socket(socket.AF_UNIX) as silent:
        silent.bind(str(sockets / "files-6.sock"))
        silent.listen()
        files = linux_files(":6", executor)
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


def test_the_socket_opens_to_its_owner_alone_and_only_the_runtimes_own_counts(home, sockets, executor, monkeypatch):
    assert (sockets / "files-5.sock").stat().st_mode & 0o777 == 0o600
    assert linux_files(":5.0", executor) is not None
    assert linux_files(":6", executor) is None  # a display that serves no files
    (sockets / "files-6.sock").touch()
    (sockets / "files-7.sock").symlink_to(sockets / "files-5.sock")
    assert linux_files(":6", executor) is None and linux_files(":7", executor) is None
    monkeypatch.setattr(os, "getuid", lambda: 12345)  # the socket is then another user's
    assert linux_files(":5", executor) is None


async def test_a_task_on_a_linux_desktop_that_serves_its_files_has_the_copy_tools(
    home, settings, computer, code_runner, monkeypatch,
):
    async def offered(address: str, **more) -> dict:
        desktops = OneDesktop(computer, settings)
        spec = DesktopSpec(desktops.only.spec.id, "Linux", "x11", address)
        desktops.only = Desktop(spec, computer, None, desktops.only.folder, desktops.only.state)
        desktops.store.spec = spec
        model, _ = use_script(monkeypatch, [AIMessage(content="Done.")])
        await run_turn(settings, "fetch the report", max_steps=5, computer=desktops, **more)
        return {tool.name: tool for tool in model.bindings[0]["tools"]}

    both = {"copy_to_folder", "copy_from_folder"}
    tools = await offered(":5", code_runner=code_runner)
    assert both <= set(tools) and "100.0 MB in all" in tools["copy_to_folder"].description
    assert "home folder" in tools["copy_to_folder"].tool_call_schema.model_json_schema()["properties"]["paths"]["description"]
    assert not both & set(await offered(":5"))  # no working folder to copy to
    assert not both & set(await offered(":6", code_runner=code_runner))  # it serves no files
