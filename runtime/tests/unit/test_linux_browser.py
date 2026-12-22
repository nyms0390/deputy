"""The browser tools of a Linux desktop, through the server its container runs (linux-desktop/serve.py). Its Chromium
and the browser tools' MCP server are stand-ins here: small programs in their places that speak as the real ones do."""

import asyncio
import getpass
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path
from shutil import rmtree

import pytest
from langchain_core.messages import AIMessage

from computer_use.computers import linux_browser, x11
from computer_use.computers.linux_browser import LinuxBrowser
from computer_use.computers.linux_desktop import DesktopSocket
from computer_use.config import RunChoices
from computer_use.desktops import Desktop
from computer_use.storage.desktops import DesktopSpec
from computer_use.tools.browser import CHROMIUM, browser_tools

from conftest import OneDesktop, run_turn, use_script

SERVER = Path(__file__).parents[2] / "linux-desktop" / "serve.py"
CHROMIUM_PROGRAM = """\
import os, time
with open("chromium.pid", "a") as file:
    print(os.getpid(), file=file)
time.sleep(60)
"""
# serve.py as it is, but for how it tells that Chromium runs: by its DevTools port, and tests use no network.
SERVE = """\
import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("served", sys.argv[1])
served = importlib.util.module_from_spec(spec)
spec.loader.exec_module(served)
def browser_runs():
    try:
        with open(os.path.expanduser("~/chromium.pid")) as file:
            pid = file.read().split()[-1]
        with open(f"/proc/{pid}/stat") as file:
            return file.read().rpartition(")")[2].split()[0] != "Z"
    except (OSError, IndexError):
        return False
served.browser_runs = browser_runs
served.Server(*sys.argv[2:4]).serve_forever()
"""
# Notes its process and each call; what a call does goes by its page id.
NODE_PROGRAM = """\
import json, os, sys, time
with open("node.pid", "a") as file:
    print(os.getpid(), file=file)
form = {"type": "object", "properties": {"pageId": {"type": "number"}}, "required": ["pageId"]}
for line in sys.stdin:
    asked = json.loads(line)
    if "id" not in asked:
        continue
    print(json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {}}), flush=True)
    result = {}
    if asked["method"] == "tools/list":
        result = {"tools": [{"name": name, "description": name, "inputSchema": form}
                            for name in ("list_pages", "click", "take_screenshot")]}
    if asked["method"] == "tools/call":
        called = asked["params"]
        if os.path.exists("dialog"):  # a page holds a server that has not joined it yet
            time.sleep(60)
        if called == {"name": "list_pages", "arguments": {}}:
            print(json.dumps({"jsonrpc": "2.0", "id": asked["id"], "result": {}}), flush=True)
            continue
        with open("calls.txt", "a") as file:
            print(json.dumps([called["name"], called["arguments"]]), file=file)
        match called["arguments"].get("pageId"):
            case 13:
                time.sleep(60)
            case 14:
                sys.exit()
            case 15:
                print(json.dumps({"jsonrpc": "2.0", "id": asked["id"], "error": {"code": -32602, "message": "no such"}}),
                      flush=True)
                continue
        text = "x" * 200_000 if called["arguments"].get("pageId") == 16 else "ok"
        result = {"content": [{"type": "text", "text": text}]}
    print(json.dumps({"jsonrpc": "2.0", "id": asked["id"], "result": result}), flush=True)
time.sleep(60)  # it does not end by itself when its input does
"""


def pids(file: Path) -> list[int]:
    return [int(line) for line in file.read_text().split()] if file.exists() else []


def lives(pid: int) -> bool:
    with suppress(OSError):
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    return False


async def until(true, seconds: float = 5) -> None:
    deadline = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.02)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """The home folder of the user of the desktop on :5, whose browser is served."""
    folder, programs = tmp_path / "home", tmp_path / "bin"
    folder.mkdir()
    programs.mkdir()
    for name, text in {"chromium": CHROMIUM_PROGRAM, "node": NODE_PROGRAM}.items():
        (programs / name).write_text(f"#!{sys.executable}\n{text}")
        (programs / name).chmod(0o755)
    sockets = Path(tempfile.mkdtemp(prefix="cu-"))  # a short path, as a socket's may be only about 100 characters
    monkeypatch.setattr(x11, "SOCKETS", sockets)
    server = subprocess.Popen(
        [sys.executable, "-I", "-c", SERVE, str(SERVER), str(sockets / "desktop-5.sock"), getpass.getuser()],
        env={**os.environ, "HOME": str(folder), "PATH": str(programs), "CHROMIUM_PORT": "9222"},
    )
    deadline = time.monotonic() + 10
    while not (sockets / "desktop-5.sock").exists():
        assert server.poll() is None and time.monotonic() < deadline, "the server did not start"
        time.sleep(0.01)
    yield folder
    server.kill()
    server.wait()
    for pid in pids(folder / "chromium.pid") + pids(folder / "node.pid"):
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
    rmtree(sockets)


@pytest.fixture
async def browser(home, executor):
    browser = LinuxBrowser(DesktopSocket(":5"), executor)
    yield browser
    browser.close()


async def test_a_call_opens_the_desktops_chromium_when_it_is_not_running_and_reaches_the_page(home, browser, executor):
    assert {tool["name"] for tool in await browser.listed()} == {"browser_list_pages", "browser_click", "browser_take_screenshot"}
    assert not pids(home / "chromium.pid")  # listing opens none
    executor.approve_next()

    first = await browser.browse("browser_click", {"pageId": 1})
    second = await browser.browse("browser_list_pages", {"pageId": 2})

    assert first.ok and first.text == "ok" and first.frame is None and second.ok
    assert executor.unshown and not executor.approved  # the screen follows before the next model call
    calls = [json.loads(line) for line in (home / "calls.txt").read_text().splitlines()]
    assert calls == [["click", {"pageId": 1}], ["list_pages", {"pageId": 2}]]
    assert len(pids(home / "chromium.pid")) == len(pids(home / "node.pid")) == 1
    os.kill(pids(home / "chromium.pid")[0], signal.SIGKILL)  # the user closes it
    assert (await browser.browse("browser_list_pages", {})).ok
    assert len(pids(home / "chromium.pid")) == 2 and len(pids(home / "node.pid")) == 1


async def test_a_long_page_and_a_refused_call_are_told(browser):
    long = await browser.browse("browser_click", {"pageId": 16})
    assert long.ok and long.text.endswith("(Only the start is shown.)")
    refused = await browser.browse("browser_click", {"pageId": 15})
    assert not refused.ok and refused.text == "The browser call failed.\nno such"


async def test_the_browser_server_ends_with_the_task_and_chromium_stays_open(home, browser):
    await browser.browse("browser_list_pages", {})
    [server], [chromium] = pids(home / "node.pid"), pids(home / "chromium.pid")
    assert lives(server)
    browser.close()
    await until(lambda: not lives(server))
    assert lives(chromium)


async def test_a_call_stops_once_the_user_takes_the_desktop_and_none_is_made_while_they_have_it(home, browser, control):
    running = asyncio.create_task(browser.browse("browser_click", {"pageId": 13}))
    await until((home / "calls.txt").exists)
    control.write("user", "took over")

    stopped = await asyncio.wait_for(running, 5)

    assert not stopped.ok and "Outcome unknown" in stopped.text and "the desktop changed hands" in stopped.text
    await until(lambda: not lives(pids(home / "node.pid")[0]))
    held = await browser.browse("browser_click", {"pageId": 1})
    assert not held.ok and "the user has control" in held.text
    assert len((home / "calls.txt").read_text().splitlines()) == 1


async def test_a_call_is_not_made_when_the_user_takes_the_desktop_while_chromium_opens(home, browser, control, monkeypatch):
    opening = browser._open

    async def taken_meanwhile():
        await opening()
        control.write("user", "took over")

    monkeypatch.setattr(browser, "_open", taken_meanwhile)
    held = await browser.browse("browser_click", {"pageId": 1})
    assert not held.ok and "the user has control" in held.text and not (home / "calls.txt").exists()


async def test_pages_that_a_dialog_holds_are_told_and_reached_once_it_is_answered(home, browser, monkeypatch):
    monkeypatch.setattr(linux_browser, "PAGES_SECONDS", 0.5)
    (home / "dialog").touch()
    held = await browser.browse("browser_click", {"pageId": 1})
    assert not held.ok and held.text.startswith("Not executed: the browser tools cannot reach the browser's pages.")
    (home / "dialog").unlink()
    assert (await browser.browse("browser_click", {"pageId": 1})).ok
    assert (home / "calls.txt").read_text() == '["click", {"pageId": 1}]\n'


@pytest.mark.parametrize(("page", "why"), [(13, "no answer in 0.5 s"), (14, "the browser server ended")])
async def test_a_call_with_no_answer_may_have_run_and_the_next_one_works(browser, home, monkeypatch, page, why):
    await browser.listed()
    monkeypatch.setattr(linux_browser, "BROWSER_SECONDS", 0.5)
    lost = await browser.browse("browser_click", {"pageId": page})
    assert not lost.ok and lost.text.startswith(f"Outcome unknown: the browser call may have run ({why})")
    assert (await browser.browse("browser_list_pages", {})).ok and len(pids(home / "node.pid")) == 2


async def test_a_desktop_without_the_browser_tools_lists_none(home, executor):
    (home.parent / "bin" / "node").unlink()
    assert await LinuxBrowser(DesktopSocket(":5"), executor).listed() == []
    assert await LinuxBrowser(DesktopSocket(":6"), executor).listed() == []  # nor one that serves nothing
    refused = await LinuxBrowser(DesktopSocket(":6"), executor).browse("browser_click", {"pageId": 1})
    assert refused.text.startswith("Not executed: ")


async def test_a_task_on_a_linux_desktop_has_the_browser_tools_unless_commands_are_turned_off(
    home, settings, computer, monkeypatch,
):
    desktops = OneDesktop(computer, settings)
    spec = DesktopSpec(desktops.only.spec.id, "Linux", "x11", ":5")
    desktops.only = Desktop(spec, computer, None, desktops.only.folder, desktops.only.state)
    desktops.store.spec = spec

    async def offered(**more) -> dict:
        click = {"id": "c1", "name": "browser_list_pages", "type": "tool_call", "args": {"pageId": 1}}
        model, _ = use_script(monkeypatch, [AIMessage(content="", tool_calls=[click]), AIMessage(content="Done.")])
        await run_turn(settings, "read the page", max_steps=5, computer=desktops, **more)
        return {tool.name: tool for tool in model.bindings[0]["tools"]}

    tools = await offered()
    assert {"browser_list_pages", "browser_click", "run_command"} <= set(tools) and "browser_take_screenshot" not in tools
    assert CHROMIUM in tools["browser_list_pages"].description and "Google Chrome" not in tools["browser_list_pages"].description
    assert (home / "calls.txt").read_text() == '["list_pages", {"pageId": 1}]\n'
    await until(lambda: not lives(pids(home / "node.pid")[0]))  # ends with the task
    assert not [name for name in await offered(choices=RunChoices(commands=False)) if name.startswith("browser_")]


def test_the_tools_name_the_browser_of_the_computer():
    listed = [{"name": "browser_new_page", "description": "Open."}]
    [linux], [windows] = browser_tools(listed, None, "linux"), browser_tools(listed, None, "windows")
    assert CHROMIUM in linux.description and CHROMIUM not in windows.description
