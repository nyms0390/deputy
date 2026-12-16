"""Saved desktops, several connected at once and shared by every process: with fake computers and a fake launcher; no
display or network is opened."""

import asyncio
import base64
import contextlib
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage

from computer_use import adapters
from computer_use.adapters import build_stores
from computer_use.agent.background import OWNER, Background
from computer_use.agent.computer_agent import DesktopPicker, DesktopResource
from computer_use.agent.inbox import Inbox
from computer_use.computers import ComputerError, Status
from computer_use.desktop.control import HOLD_IDLE_SECONDS, RELEASING, ControlFile
from computer_use.native import HostError
from computer_use.native.lease import Lease
from computer_use import desktops as desktops_module
from computer_use.desktops import RESET_LEFT, Desktops, wait_connected
from computer_use.prompts.computer import computers_named, desktop_busy, desktop_held
from computer_use.runner import Runner
from computer_use.server import create_app
from computer_use.storage import MAIN
from computer_use.storage.desktops import DesktopSpec, SealError, Secrets
from conftest import FakeComputer, computer_use_result, logged, read_events, run_turn, task_folder, tool_call
from conftest import use_script

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="sessions run in Linux containers")
KEY = base64.urlsafe_b64encode(os.urandom(32)).decode()
LINUX = DesktopSpec("lab", "Lab", "x11", ":7")
OTHER_LINUX = DesktopSpec("lab2", "Lab two", "x11", ":8")
OFFICE = DesktopSpec("office", "Office PC", "rdp", "pc.example.test", username="sample-user")

# A launcher that does what rdp-session.sh does for others to see: holds the lock, names a display, keeps the password.
LAUNCHER = """#!/usr/bin/env python3
import fcntl, sys, time
folder, host, user, domain = sys.argv[1:5]
password = sys.stdin.readline().rstrip("\\n")
lock = open(f"{folder}/session.lock", "w")
fcntl.flock(lock, fcntl.LOCK_EX)
open(f"{folder}/heard", "w").write("|".join([host, user, domain, password]))
open(f"{folder}/display", "w").write(":42")
time.sleep(60)
"""


@pytest.fixture
def made():
    """The computers the desktops built, by display."""
    return {}


@pytest.fixture
def launcher(tmp_path) -> Path:
    path = tmp_path / "rdp-session"
    path.write_text(LAUNCHER)
    path.chmod(0o755)
    return path


def keyed(settings):
    return settings.model_copy(update={"secret_key": type(settings)(_env_file=None, secret_key=KEY).secret_key})


@pytest.fixture
async def desktops(settings, made, launcher):
    def build(spec, folder):
        display = (folder / "display").read_text().strip()
        return made.setdefault(display, FakeComputer())

    built = Desktops(settings.sessions_dir, settings.data_dir / "desktops", build_stores(keyed(settings)).desktops, build,
                     lambda secrets, control: secrets.tools_url or None, launcher=[str(launcher)])
    yield built
    for each in await built.connected():
        await built.disconnect(each.spec.id)
    await built.close()


def other_process(desktops: Desktops) -> Desktops:
    """Another server of the same deployment, as the eval's: it finds what the first connected."""
    return Desktops(desktops.folder, desktops.state, desktops.store, desktops.build_computer, desktops.build_tools)


def ids(desktops: list) -> list[str]:
    return [each.spec.id for each in desktops]


async def test_with_nothing_connected_there_is_no_desktop(desktops):
    assert await desktops.connected() == [] and await desktops.get("lab") is None


async def test_a_linux_desktop_connects_by_its_display_and_every_process_finds_it(desktops, made):
    await desktops.store.save("local", LINUX)
    desktop = await desktops.connect("local", "lab")
    assert (desktop.spec.id, desktop.os) == ("lab", "linux")
    await desktop.computer.press([["enter"]])
    assert made[":7"].calls == [("press", [["enter"]])]
    assert ids(await other_process(desktops).connected()) == ["lab"]


async def test_an_rdp_desktop_gets_its_password_on_stdin_and_others_find_the_session(settings, desktops):
    await desktops.store.save("local", OFFICE, Secrets(password="sample pass", tools_url="https://host"))
    desktop = await desktops.connect("local", "office")
    folder = settings.sessions_dir / "office"
    assert (folder / "heard").read_text() == "pc.example.test|sample-user||sample pass"
    assert "sample pass" not in (folder / "desktop.json").read_text()
    assert (desktop.os, desktop.tools) == ("windows", "https://host")
    assert ids(await other_process(desktops).connected()) == ["office"]


async def test_desktops_stay_connected_side_by_side_until_each_is_disconnected(settings, desktops):
    await desktops.store.save("local", OFFICE, Secrets(password="sample-pass"))
    await desktops.store.save("local", LINUX)
    await desktops.connect("local", "office")
    await desktops.connect("local", "lab")
    assert ids(await desktops.connected()) == ["lab", "office"]
    await desktops.disconnect("office")
    assert not (settings.sessions_dir / "office").exists()
    assert ids(await desktops.connected()) == ["lab"]


async def test_two_desktops_on_one_display_are_not_connected_together(desktops):
    await desktops.store.save("local", LINUX)
    await desktops.store.save("local", DesktopSpec("same", "Same screen", "x11", ":7"))
    await desktops.connect("local", "lab")
    with pytest.raises(ComputerError, match="Lab is connected to display :7"):
        await desktops.connect("local", "same")


async def test_a_desktop_keeps_its_control_across_its_sessions(desktops):
    await desktops.store.save("local", LINUX)
    (await desktops.connect("local", "lab")).control.write("user", "taken over from web")
    await desktops.disconnect("lab")
    assert (await desktops.connect("local", "lab")).control.read().owner == "user"


async def test_a_session_whose_launcher_died_is_not_connected(settings, desktops):
    await desktops.store.save("local", OFFICE, Secrets(password="sample-pass"))
    await desktops.connect("local", "office")
    os.killpg(int((settings.sessions_dir / "office" / "pid").read_text()), 9)
    await asyncio.sleep(0.2)
    assert await other_process(desktops).connected() == []


async def test_a_desktop_task_connects_the_only_saved_desktop_as_it_starts(settings, desktops, monkeypatch):
    await desktops.store.save("local", LINUX)
    use_script(monkeypatch, [AIMessage(content="Opened.")])
    result = await run_turn(settings, "open the terminal", max_steps=5, desktops=desktops, computers=["lab"])
    assert result.reply == "Done."
    assert ids(await desktops.connected()) == ["lab"]
    assert desktops.lock("lab").holder() is None


async def test_a_hand_over_naming_no_such_desktop_is_refused_with_the_fact(desktops):
    refused = await DesktopPicker(desktops, "local").pick("nowhere")
    assert refused[1] == "disconnected" and "no saved computer 'nowhere'" in refused[0]
    assert desktops.lock("nowhere").holder() is None


async def test_with_no_computer_saved_a_desktop_task_is_told_so(settings, desktops, monkeypatch):
    use_script(monkeypatch, [AIMessage(content="never asked")])
    result = await run_turn(settings, "open the terminal", max_steps=5, desktops=desktops)
    handed = computer_use_result(result)
    assert handed["reason"] == "disconnected" and "the user has saved no computer" in handed["result"]


@pytest.mark.parametrize("connected", [(), ("lab",), ("lab", "lab2")])
async def test_with_several_saved_and_none_named_a_desktop_task_is_told_which_there_are(
    settings, desktops, monkeypatch, connected,
):
    # The runtime does not pick one, not even the only one connected: the agent names it.
    for spec in (LINUX, OTHER_LINUX):
        await desktops.store.save("local", spec)
    for id in connected:
        await desktops.connect("local", id)
    use_script(monkeypatch, [AIMessage(content="never asked")])
    result = await run_turn(settings, "open the terminal", max_steps=5, desktops=desktops)
    handed = computer_use_result(result)
    assert handed["reason"] == "disconnected"
    assert "the user has saved several computers (Lab (id lab), Lab two (id lab2))" in handed["result"]


@pytest.fixture
async def api(settings, monkeypatch, made):
    """The server, its desktops building fake computers; secrets sealed with a test key."""
    async with served(settings, monkeypatch, made) as client:
        yield client
        for id in (await client.get("/api/desktops")).json()["connected"]:
            await client.post(f"/api/desktops/{id}/disconnect")


@contextlib.asynccontextmanager
async def served(settings, monkeypatch, made):
    monkeypatch.setattr(adapters, "build_computer", lambda spec, folder: made.setdefault(
        (folder / "display").read_text().strip(), FakeComputer()))
    app = create_app(keyed(settings), max_steps=10)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost",
    ) as client:
        yield client


async def test_the_api_saves_a_desktop_whose_password_never_comes_back(api):
    saved = await api.put("/api/desktops/office", json={
        "name": "Office PC", "kind": "rdp", "address": "pc.example.test", "username": "sample-user",
        "password": "sample-pass",
    })
    assert saved.status_code == 200 and saved.json()["has_password"] is True
    listed = (await api.get("/api/desktops")).json()
    assert [each["id"] for each in listed["items"]] == ["office"] and listed["connected"] == []
    assert "sample-pass" not in (await api.get("/api/desktops")).text
    bad = await api.put("/api/desktops/office", json={"name": "Office PC", "kind": "vnc", "address": "x"})
    assert bad.status_code == 400 and "kind" in bad.json()["error"]
    no_url = await api.put("/api/desktops/office", json={
        "name": "Office PC", "kind": "rdp", "address": "pc.example.test", "tools_url": "https://sample-token@host",
    })
    assert no_url.status_code == 400 and "sample-token" not in no_url.text


async def test_the_api_connects_desktops_side_by_side_and_status_lists_each(api, made):
    for id, display in (("lab", ":7"), ("lab2", ":8")):
        await api.put(f"/api/desktops/{id}", json={"name": id.title(), "kind": "x11", "address": display})
        connected = await api.post(f"/api/desktops/{id}/connect")
        assert connected.status_code == 200 and connected.json()["status"]["connected"] is True
    made[":8"].connected = False
    listed = (await api.get("/api/status")).json()["desktops"]
    assert [(each["id"], each["computer"]["connected"], each["control"]["owner"], each["active"]) for each in listed] \
        == [("lab", True, "agent", None), ("lab2", False, "agent", None)]
    assert (await api.post("/api/desktops/lab/control", json={"owner": "user"})).json()["owner"] == "user"
    assert (await api.get("/api/desktops/lab/screen")).headers["content-type"] == "image/png"
    assert (await api.delete("/api/desktops/lab")).status_code == 409  # connected: disconnect first
    assert (await api.post("/api/desktops/lab/disconnect")).json() == {"disconnected": "lab"}
    assert [each["id"] for each in (await api.get("/api/status")).json()["desktops"]] == ["lab2"]
    assert (await api.get("/api/desktops/lab/screen")).status_code == 404
    assert (await api.delete("/api/desktops/lab")).status_code == 200


async def test_a_connected_desktop_is_its_owners_alone(settings, monkeypatch, made):
    alice, bob = {"X-Forwarded-User": "alice@example.com"}, {"X-Forwarded-User": "bob@example.com"}
    async with served(settings.model_copy(update={"auth": "proxy"}), monkeypatch, made) as api:
        await api.put("/api/desktops/lab", json={"name": "Lab", "kind": "x11", "address": ":7"}, headers=alice)
        assert (await api.post("/api/desktops/lab/connect", headers=alice)).status_code == 200

        assert (await api.get("/api/desktops", headers=bob)).json()["connected"] == []
        assert (await api.get("/api/status", headers=bob)).json()["desktops"] == []
        assert (await api.get("/api/desktops/lab/screen", headers=bob)).status_code == 404
        assert (await api.post("/api/desktops/lab/control", json={"owner": "user"}, headers=bob)).status_code == 404
        assert (await api.post("/api/desktops/lab/disconnect", headers=bob)).status_code == 404

        mine, = (await api.get("/api/status", headers=alice)).json()["desktops"]
        assert (mine["id"], mine["control"]["owner"]) == ("lab", "agent")
        assert (await api.post("/api/desktops/lab/disconnect", headers=alice)).status_code == 200


async def test_a_shared_desktop_is_one_users_until_they_leave_it_idle(desktops, monkeypatch):
    await desktops.store.save("alice", replace(LINUX, shared=True))
    hers, his = DesktopResource(desktops, "alice", "lab"), DesktopResource(desktops, "bob", "lab")
    now = time.time()

    def later(seconds: float) -> None:
        nonlocal now
        now += seconds
        monkeypatch.setattr(time, "time", lambda: now)

    assert await hers.acquire("r1") is None
    hers.release()
    refused = await his.acquire("r2")
    assert refused == (desktop_held(HOLD_IDLE_SECONDS), "desktopBusy") and desktops.lock("lab").holder() is None

    assert await hers.acquire("r3") is None
    later(HOLD_IDLE_SECONDS + 1)  # a task longer than the idle time: hers while it runs
    assert (await his.acquire("r4"))[1] == "desktopBusy"
    hers.release()
    later(HOLD_IDLE_SECONDS - 1)  # idle counts from the task's end
    assert (await his.acquire("r5"))[1] == "desktopBusy"
    later(2)
    assert await his.acquire("r6") is None
    his.release()
    assert (await hers.acquire("r7"))[1] == "desktopBusy"


async def test_a_shared_desktop_left_idle_is_disconnected_for_the_next_user(desktops, monkeypatch):
    await desktops.store.save("alice", replace(LINUX, shared=True))
    hers = DesktopResource(desktops, "alice", "lab")
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    assert await hers.acquire("r1") is None
    hers.release()
    assert await desktops.release_all() == 0 and await desktops.get("lab") is not None  # still hers

    now += HOLD_IDLE_SECONDS + 1
    assert desktops.hold("lab").take("alice").user == RELEASING  # an ended hold is not taken up again
    assert await desktops.release_all() == 1
    assert await desktops.get("lab") is None and desktops.hold("lab").stored() is None
    assert await desktops.release_all() == 0


class ResetHost:
    """A Windows Tools host that answers as the real one does and keeps the commands it ran. Its session is locked,
    which it runs commands in all the same; an older host (`old`) refused the lease then."""

    def __init__(self, desktops: Desktops):
        self.desktops = desktops
        self.ran: list[str] = []
        self.answer: dict | HostError = {"state": "completed", "exitCode": 0, "durationMs": 10, "output": ""}
        self.old = False

    async def call(self, method, target=None, args=None, *, timeout=5):
        if method == "control.resume" and self.old:
            raise HostError("desktop_unavailable", "Reconnect and unlock the Windows session before resuming.")
        if method == "exec.run":
            self.ran.append(args["command"])
            if isinstance(self.answer, HostError):
                raise self.answer
            return self.answer
        return {"target": {"session": 1, "lease": "x"}, "capabilities": ["describe", "exec.run"],
                "interactiveDesktop": False}


async def test_the_reset_script_runs_when_another_user_takes_a_released_desktop(desktops, monkeypatch, caplog,
                                                                                tmp_path):
    host = ResetHost(desktops)
    script = "Remove-Item $HOME\\Downloads\\* -Recurse"
    desktops.reset_script = tmp_path / "reset.ps1"
    desktops.reset_script.write_text(script, encoding="utf-8")
    desktops.build_tools = lambda secrets, control: Lease(host, control) if secrets.tools_url else None
    tools = "https://" + "ab" * 32 + "@127.0.0.1:8767/" + "CD" * 32
    await desktops.store.save("alice", replace(LINUX, shared=True), Secrets(tools_url=tools))
    hers, his = DesktopResource(desktops, "alice", "lab"), DesktopResource(desktops, "bob", "lab")
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)

    async def released() -> None:
        nonlocal now
        now += HOLD_IDLE_SECONDS + 1
        assert await desktops.release_all() == 1

    assert await hers.acquire("r1") is None
    hers.release()
    ControlFile(desktops.state / "lab" / "control.json").write("user", "taken over from web")
    await released()
    # Released without running it, as who comes next is not known yet; disconnected, control back with the agent.
    assert host.ran == [] and await desktops.get("lab") is None
    assert ControlFile(desktops.state / "lab" / "control.json").read().owner == "agent"

    # She comes back: her own files stay.
    assert await hers.acquire("r2") is None
    hers.release()
    assert host.ran == []
    await released()

    # He takes it next: run first, before he connects and with its session locked; once per release.
    assert await his.acquire("r3") is None
    assert host.ran == [script]
    his.release()
    assert await his.acquire("r4") is None and host.ran == [script]
    his.release()

    # A script that fails refuses the computer, naming why, and stays due: the next try runs it again. The script is
    # read at each run.
    host.answer = {"state": "completed", "exitCode": 1, "durationMs": 10, "output": "Access denied"}
    desktops.reset_script.write_text("Clear-RecycleBin -Force", encoding="utf-8")
    await released()
    with caplog.at_level("WARNING"):
        refused = await hers.acquire("r5")
    assert refused is not None and refused[1] == "desktopNotReset"
    assert "could not be cleared of the last user's work" in refused[0] and "Access denied" in refused[0]
    assert "not reset: the reset script ended completed, exit code 1: Access denied" in caplog.text
    assert desktops.hold("lab").stored() is None and await desktops.get("lab") is None  # not hers, not connected
    host.answer = {"state": "completed", "exitCode": 0, "durationMs": 10, "output": ""}
    assert await hers.acquire("r6") is None
    assert host.ran[-2:] == ["Clear-RecycleBin -Force"] * 2
    hers.release()

    # An older host refuses a locked session: refused, and the log says why.
    host.old = True
    await released()
    with caplog.at_level("WARNING"):
        refused = await his.acquire("r7")
    assert refused is not None and "Reconnect and unlock the Windows session" in refused[0]
    assert "not reset: its Windows Tools host: Reconnect and unlock" in caplog.text and len(host.ran) == 3


async def test_the_reset_command_resets_a_released_desktop_from_outside_it(desktops, monkeypatch, tmp_path):
    host = ResetHost(desktops)
    ran = tmp_path / "ran"
    command = tmp_path / "reset-vm"
    command.write_text(f'#!/bin/sh\necho "$@" >>{ran}\necho disk busy\nexit $(cat {tmp_path}/code)\n', encoding="utf-8")
    command.chmod(0o755)
    code = tmp_path / "code"
    code.write_text("0")
    desktops.reset_command = command
    desktops.build_tools = lambda secrets, control: Lease(host, control) if secrets.tools_url else None
    tools = "https://" + "ab" * 32 + "@127.0.0.1:8767/" + "CD" * 32
    await desktops.store.save("alice", replace(LINUX, shared=True), Secrets(tools_url=tools))
    hers, his = DesktopResource(desktops, "alice", "lab"), DesktopResource(desktops, "bob", "lab")
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)

    async def released(user: DesktopResource) -> None:
        nonlocal now
        assert await user.acquire("r") is None
        user.release()
        now += HOLD_IDLE_SECONDS + 1
        assert await desktops.release_all() == 1

    # Due with the command alone, and run for another user only, with the computer's id, address and name.
    await released(hers)
    assert await hers.acquire("r1") is None and not ran.exists()
    hers.release()
    await released(hers)
    assert await his.acquire("r2") is None
    his.release()
    assert ran.read_text() == "lab :7 Lab\n"

    # It reset the computer, so the script is not run on it: a computer started afresh has no host to run one yet.
    desktops.reset_script = tmp_path / "reset.ps1"
    desktops.reset_script.write_text("Clear-RecycleBin -Force", encoding="utf-8")
    await released(his)
    assert await hers.acquire("r3") is None and host.ran == []
    hers.release()

    # A computer it leaves alone gets the script, as one with no command does.
    code.write_text(str(RESET_LEFT))
    await released(hers)
    assert await his.acquire("r4") is None and host.ran == ["Clear-RecycleBin -Force"]
    his.release()

    # A command that fails refuses the computer with what it said, and the reset stays due.
    code.write_text("1")
    await released(his)
    refused = await hers.acquire("r5")
    assert refused is not None and refused[1] == "desktopNotReset"
    assert "the reset command ended with exit code 1: disk busy" in refused[0] and len(host.ran) == 1
    code.write_text("0")
    assert await hers.acquire("r6") is None and len(ran.read_text().splitlines()) == 5
    hers.release()

    # One that is not there says so.
    desktops.reset_command = tmp_path / "missing"
    await released(hers)
    refused = await his.acquire("r7")
    assert refused is not None and "the reset command did not start" in refused[0]


async def test_a_shared_desktop_is_released_once_its_users_time_runs_out_task_or_not(desktops, monkeypatch):
    desktops.hold_limit = 3600
    await desktops.store.save("alice", replace(LINUX, shared=True))
    hers, his = DesktopResource(desktops, "alice", "lab"), DesktopResource(desktops, "bob", "lab")
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    assert await hers.acquire("r1") is None
    assert await his.acquire("r2") == (desktop_held(HOLD_IDLE_SECONDS, 3600), "desktopBusy")
    assert "once they have had it for 60 min" in desktop_held(HOLD_IDLE_SECONDS, 3600)

    now += 3601  # her task still runs: not stopped from here, so nobody takes it meanwhile
    assert await his.acquire("r3") == (desktop_busy(None), "desktopBusy")
    assert await desktops.release_all() == 0
    stopped = []

    def stop(run: str):
        async def stopping() -> bool:
            stopped.append(run)
            hers.release()  # as the stopped task lets go of it
            return True
        return stopping

    assert await desktops.release_all(stop) == 1 and stopped == ["r1"]
    assert await desktops.get("lab") is None
    assert await his.acquire("r4") is None
    his.release()


async def test_a_shared_desktop_is_watched_and_disconnected_only_by_the_user_who_has_it(settings, monkeypatch, made):
    alice, bob = {"X-Forwarded-User": "alice@example.com"}, {"X-Forwarded-User": "bob@example.com"}
    lab = {"name": "Lab", "kind": "x11", "address": ":7"}
    reset = []

    async def reset_due(self, id: str, user: str) -> str | None:
        reset.append((id, user))
        return problem

    problem = None

    monkeypatch.setattr(Desktops, "reset_due", reset_due)
    async with served(settings.model_copy(update={"auth": "proxy"}), monkeypatch, made) as api:
        await api.put("/api/desktops/lab", json={**lab, "shared": True}, headers=alice)
        listed = (await api.get("/api/desktops", headers=bob)).json()
        assert [each["id"] for each in listed["items"]] == ["lab"] and listed["in_use"] == []
        assert listed["theirs"] == ["lab"] and (await api.get("/api/desktops", headers=alice)).json()["theirs"] == []
        assert (await api.put("/api/desktops/lab", json=lab, headers=bob)).status_code == 400  # hers to change
        assert (await api.put("/api/desktops/lab", json=lab, headers=alice)).json()["shared"] is True  # kept

        assert (await api.post("/api/desktops/lab/connect", headers=alice)).status_code == 200
        assert (await api.get("/api/desktops", headers=bob)).json()["in_use"] == ["lab"]
        assert (await api.get("/api/desktops", headers=alice)).json()["in_use"] == []
        for refused in (await api.get("/api/desktops/lab/screen", headers=bob),
                        await api.post("/api/desktops/lab/control", json={"owner": "user"}, headers=bob),
                        await api.post("/api/desktops/lab/connect", headers=bob),
                        await api.post("/api/desktops/lab/disconnect", headers=bob)):
            assert refused.status_code == 409 and "another user" in refused.json()["error"]

        assert (await api.post("/api/desktops/lab/disconnect", headers=alice)).status_code == 200  # gives it up
        assert (await api.post("/api/desktops/lab/connect", headers=bob)).status_code == 200
        # Each connect runs one that is due, for who connects: her, then him.
        assert [id for id, _ in reset] == ["lab", "lab"] and reset[0][1] != reset[1][1]
        assert (await api.get("/api/desktops/lab/screen", headers=alice)).status_code == 409
        assert (await api.post("/api/desktops/lab/disconnect", headers=bob)).status_code == 200

        problem = "its Windows Tools host: the host did not answer"  # the clean-up cannot run: refused, and nobody's
        refused = await api.post("/api/desktops/lab/connect", headers=alice)
        assert refused.status_code == 503 and refused.json()["reason"] == "not_reset"
        assert "the host did not answer" in refused.json()["error"]
        assert (await api.get("/api/desktops", headers=bob)).json()["in_use"] == []


async def test_the_user_who_saved_a_shared_desktop_takes_it_back(settings, monkeypatch, made, caplog):
    alice, bob = {"X-Forwarded-User": "alice@example.com"}, {"X-Forwarded-User": "bob@example.com"}
    stopped = []

    def stopper(runner, run: str, by: str):
        async def stop() -> bool:
            stopped.append((run, by))
            lock.release()  # as the stopped task lets go of it
            return True
        return stop if run == "20261215-120000" else None

    monkeypatch.setattr(Runner, "stopper", stopper)
    lock = Desktops(settings.sessions_dir, settings.data_dir / "desktops", None, None, None).lock("lab")
    async with served(settings.model_copy(update={"auth": "proxy"}), monkeypatch, made) as api:
        await api.put("/api/desktops/lab", json={"name": "Lab", "kind": "x11", "address": ":7", "shared": True},
                      headers=alice)
        assert (await api.post("/api/desktops/lab/connect", headers=bob)).status_code == 200
        assert (await api.get("/api/desktops", headers=alice)).json()["held_by"] == {"lab": "bob@example.com"}
        assert (await api.get("/api/desktops", headers=bob)).json()["held_by"] == {}
        # Her status says only that it is in use; his is the computer's.
        assert [each["in_use"] for each in (await api.get("/api/status", headers=alice)).json()["desktops"]] == [True]
        assert [each["in_use"] for each in (await api.get("/api/status", headers=bob)).json()["desktops"]] == [False]
        refused = await api.post("/api/desktops/lab/take-back", json={}, headers=bob)
        assert refused.status_code == 403  # only the user who saved it

        # Idle: taken at once, and the screen is hers.
        taken = await api.post("/api/desktops/lab/take-back", json={}, headers=alice)
        assert taken.json() == {"taken": "lab", "stopped": False}
        assert (await api.get("/api/desktops/lab/screen", headers=alice)).status_code == 200
        assert (await api.get("/api/desktops/lab/screen", headers=bob)).status_code == 409
        assert (await api.post("/api/desktops/lab/disconnect", headers=alice)).status_code == 200

        # A task of his runs on it: asked first, then stopped, and on record.
        assert (await api.post("/api/desktops/lab/connect", headers=bob)).status_code == 200
        lock.acquire("20261215-130000")  # not this process's: it can't be stopped from here
        assert (await api.post("/api/desktops/lab/take-back", json={}, headers=alice)).json()["reason"] == "desktop"
        refused = await api.post("/api/desktops/lab/take-back", json={"stop": True}, headers=alice)
        assert refused.status_code == 409 and stopped == []
        assert (await api.get("/api/desktops", headers=alice)).json()["held_by"] == {"lab": "bob@example.com"}
        lock.name("20261215-120000")
        with caplog.at_level("WARNING"):
            taken = await api.post("/api/desktops/lab/take-back", json={"stop": True}, headers=alice)
        assert taken.json() == {"taken": "lab", "stopped": True} and stopped == [("20261215-120000", OWNER)]
        assert "alice@example.com took shared computer lab back from bob@example.com" in caplog.text
        assert (await api.get("/api/desktops", headers=bob)).json()["in_use"] == ["lab"]
        assert (await api.get("/api/desktops", headers=alice)).json()["in_use"] == []
        await api.post("/api/desktops/lab/disconnect", headers=alice)


async def test_the_api_does_not_connect_disconnect_or_delete_a_desktop_under_a_run(api, settings):
    await api.put("/api/desktops/lab", json={"name": "Lab", "kind": "x11", "address": ":7"})
    lock = Desktops(settings.sessions_dir, settings.data_dir / "desktops", None, None, None).lock("lab")
    with lock as run:
        run.name("20261121-120000")
        refused = await api.post("/api/desktops/lab/connect")
        assert (refused.status_code, refused.json()["run"]) == (409, "20261121-120000")
        assert (await api.post("/api/desktops/lab/disconnect")).status_code == 409
        deleted = await api.delete("/api/desktops/lab")
        assert (deleted.status_code, deleted.json()["run"]) == (409, "20261121-120000")
    assert [row["id"] for row in (await api.get("/api/desktops")).json()["items"]] == ["lab"]


async def test_a_message_may_name_saved_desktops_only(api):
    refused = await api.post("/api/runs", json={"goal": "hi", "computers": ["../lab"]})
    assert refused.status_code == 400 and "no saved computer ../lab" in refused.json()["error"]


@pytest.mark.parametrize(("first", "second", "visible"), [
    ("Lab", " Lab ", "Lab"),
    ("桌" * 80 + "甲", "桌" * 80 + "乙", "桌" * 80),
    ("A" * 79, "A" * 79 + " West", "A" * 79),
], ids=["spaces", "truncation", "space-at-cutoff"])
async def test_two_desktops_may_not_share_a_name(api, first, second, visible):
    def spec(name, address):
        return {"name": name, "kind": "x11", "address": address}

    created = await api.put("/api/desktops/lab", json=spec(first, ":7"))
    assert created.status_code == 200 and created.json()["name"] == visible
    refused = await api.put("/api/desktops/lab2", json=spec(second, ":8"))
    assert (refused.status_code, refused.json()) == (400, {"error": f"a computer named {visible} is saved already"})
    # Saving the same desktop still works with the displayed name or the original long input.
    for name in (visible, first):
        assert (await api.put("/api/desktops/lab", json=spec(name, ":9"))).status_code == 200


async def test_connecting_again_starts_a_new_session_with_the_password_saved_since(settings, desktops):
    await desktops.store.save("local", OFFICE, Secrets(password="wrong"))
    await desktops.connect("local", "office")
    await desktops.store.save("local", OFFICE, Secrets(password="right"))  # the same desktop, as saved
    await desktops.connect("local", "office")
    assert (settings.sessions_dir / "office" / "heard").read_text().endswith("|right")


async def test_a_password_that_does_not_open_leaves_the_desktop_connected(settings, desktops):
    await desktops.store.save("local", OFFICE, Secrets(password="sample-pass"))
    await desktops.connect("local", "office")
    rekeyed = Desktops(desktops.folder, desktops.state, build_stores(settings.model_copy(update={
        "secret_key": type(settings)(_env_file=None, secret_key=base64.urlsafe_b64encode(os.urandom(32)).decode())
        .secret_key})).desktops, desktops.build_computer, desktops.build_tools)
    with pytest.raises(SealError):
        await rekeyed.connect("local", "office")
    assert ids(await desktops.connected()) == ["office"]


async def test_a_windows_tools_url_that_no_longer_opens_leaves_the_desktop_without_tools(desktops):
    await desktops.store.save("local", LINUX, Secrets(tools_url="https://host"))

    def broken(secrets, control):
        raise ValueError("not a Windows Tools URL")

    desktops.build_tools = broken
    desktop = await desktops.connect("local", "lab")
    assert desktop.tools is None and (await desktop.computer.status()).connected


async def test_a_hand_over_stopped_while_the_desktop_comes_up_lets_go_of_its_lock(desktops, monkeypatch):
    await desktops.store.save("local", LINUX)

    async def stopped(desktop, seconds=0):
        raise asyncio.CancelledError

    monkeypatch.setattr("computer_use.agent.computer_agent.wait_connected", stopped)
    resource = DesktopResource(desktops, "local", "lab")
    with pytest.raises(asyncio.CancelledError):
        await resource.acquire("20261121-120000")
    assert desktops.lock("lab").holder() is None


def test_a_session_outlives_the_event_loop_that_started_it(settings, launcher):
    store = build_stores(keyed(settings)).desktops

    async def connect_and_end():
        desktops = Desktops(settings.sessions_dir, settings.data_dir / "desktops", store,
                            lambda spec, folder: FakeComputer(), lambda secrets, control: None,
                            launcher=[str(launcher)])
        await store.save("local", OFFICE, Secrets(password="sample-pass"))
        await desktops.connect("local", "office")
        await desktops.close()

    asyncio.run(connect_and_end())  # as a process that connected a desktop, then ended
    pid = int((settings.sessions_dir / "office" / "pid").read_text())
    time.sleep(0.3)
    try:
        os.kill(pid, 0)  # still running
    finally:
        os.killpg(pid, 9)


@pytest.mark.parametrize("wanted", [None, "lab"])
async def test_a_hand_over_to_a_connected_desktop_that_is_down_is_refused_at_once_naming_it(desktops, made, wanted):
    await desktops.store.save("local", LINUX)
    await desktops.connect("local", "lab")
    made[":7"].connected = False
    resource = await DesktopPicker(desktops, "local").pick(wanted)
    started = time.monotonic()
    refused = await resource.acquire("20261121-120000")
    assert time.monotonic() - started < 1
    assert refused[1] == "disconnected" and "Lab: Test session: DISCONNECTED" in refused[0]
    assert desktops.lock("lab").holder() is None


async def test_an_rdp_desktop_without_a_password_is_not_connected(settings, desktops):
    await desktops.store.save("local", OFFICE)
    with pytest.raises(ComputerError, match="no saved password"):
        await desktops.connect("local", "office")
    assert not (settings.sessions_dir / "office").exists()


async def test_waiting_for_a_desktop_ends_at_once_when_waiting_will_not_help(desktops, made, monkeypatch):
    await desktops.store.save("local", LINUX)
    desktop = await desktops.connect("local", "lab")

    async def gone():
        return Status(False, "X display :7: unreachable", final=True)

    monkeypatch.setattr(made[":7"], "status", gone)
    started = time.monotonic()
    status = await wait_connected(desktop)
    assert time.monotonic() - started < 1 and status.detail == "X display :7: unreachable"


async def test_a_desktop_that_comes_up_is_given_time_to_draw(desktops, made, monkeypatch):
    await desktops.store.save("local", LINUX)
    desktop = await desktops.connect("local", "lab")
    made[":7"].connected = False
    monkeypatch.setattr("computer_use.desktops.RECONNECT_SIGN_IN_SECONDS", 0.3)
    monkeypatch.setattr("computer_use.desktops.CONNECT_POLL_SECONDS", 0.05)

    async def comes_up():
        await asyncio.sleep(0.1)
        made[":7"].connected = True

    asyncio.get_running_loop().create_task(comes_up())
    started = time.monotonic()
    assert (await wait_connected(desktop)).connected
    assert time.monotonic() - started >= 0.4  # up after 0.1 s, then 0.3 s to draw


async def test_a_path_that_is_no_computers_id_reaches_no_folder(api, settings):
    keep = settings.sessions_dir.parent / "keep"
    keep.mkdir(parents=True, exist_ok=True)
    for path in ("/api/desktops/%2e%2e/disconnect", "/api/desktops/%2e/disconnect", "/api/desktops/%2e%2e/connect"):
        assert (await api.post(path)).status_code == 404
    assert keep.exists() and settings.sessions_dir.parent.exists()


async def test_a_task_stopped_before_it_ever_ran_still_frees_its_desktop(settings, desktops, monkeypatch):
    await desktops.store.save("local", LINUX)
    started = Background.start

    def start_then_stop(self, *args, **kwargs):
        id = started(self, *args, **kwargs)
        self.jobs[id].task.cancel()  # before its first step
        return id

    monkeypatch.setattr(Background, "start", start_then_stop)
    use_script(monkeypatch, [AIMessage(content="never asked")])
    await run_turn(settings, "open the terminal", max_steps=5, desktops=desktops, computers=["lab"])
    assert desktops.lock("lab").holder() is None


def handing(*calls: tuple[str, str]) -> AIMessage:
    """The main agent's reply that hands tasks over, each (call id, the computer it names)."""
    return AIMessage(content="", tool_calls=[
        tool_call(call_id, "start_task", agent="computer", title="Task", task="Do it.", computer=computer)
        for call_id, computer in calls
    ])


def told_computers(main_model) -> list[str]:
    """The runtime's lists of the user's computers the main agent was given, once each, in order."""
    lists = []
    for messages in main_model.received:
        for message in messages:
            runtime = message.additional_kwargs.get("runtime", {})
            if runtime.get("event") == "computers" and runtime["listed"] not in lists:
                lists.append(runtime["listed"])
    return lists


async def test_with_several_saved_the_main_agent_hears_them_and_a_task_connects_the_one_it_names(
    settings, desktops, monkeypatch,
):
    for spec in (LINUX, OTHER_LINUX):
        await desktops.store.save("local", spec)
    _, main_model = use_script(monkeypatch, [AIMessage(content="Opened.")],
                               main=[handing(("m1", "lab2")), AIMessage("Done.")])
    await run_turn(settings, "open the terminal on lab two", max_steps=5, desktops=desktops)

    assert ids(await desktops.connected()) == ["lab2"]
    # Told once: connecting one changes nothing the list says.
    (told,) = told_computers(main_model)
    assert "- Lab: id lab, linux" in told and "- Lab two: id lab2, linux" in told
    offered = next(tool for tool in main_model.bindings[0]["tools"] if tool.name == "start_task")
    assert "computer" in offered.tool_call_schema.model_json_schema()["properties"]


async def test_tasks_on_different_desktops_run_side_by_side_and_one_desktop_runs_one(settings, desktops, monkeypatch):
    for spec in (LINUX, OTHER_LINUX):
        await desktops.store.save("local", spec)
        await desktops.connect("local", spec.id)
    use_script(monkeypatch, [AIMessage(content="A"), AIMessage(content="B")],
               main=[handing(("m1", "lab"), ("m2", "lab2"), ("m3", "lab")), *[AIMessage("Done.")] * 3])
    result = await run_turn(settings, "open the terminal on both", max_steps=5, desktops=desktops)

    holds = sorted(read_events(task_folder(settings, result.run, id))[0]["holds"] for id in ("t1", "t2"))
    assert holds == ["lab", "lab2"]
    refused = [event for event in logged(result, "action", MAIN) if event.get("reason") == "computerInUse"]
    assert len(refused) == 1  # the second task for lab, while the first held it
    assert desktops.lock("lab").holder() is None and desktops.lock("lab2").holder() is None


@pytest.mark.parametrize("named", ["nowhere", "Lab two"])  # no such id; a saved computer's name, which is not its id
async def test_a_task_naming_no_saved_computer_is_refused_with_the_fact(settings, desktops, monkeypatch, named):
    for spec in (LINUX, OTHER_LINUX):
        await desktops.store.save("local", spec)
    use_script(monkeypatch, [AIMessage(content="never asked")], main=[handing(("m1", named)), AIMessage("Done.")])
    result = await run_turn(settings, "open the terminal", max_steps=5, desktops=desktops)
    handed = computer_use_result(result)
    assert handed["reason"] == "disconnected" and f"no saved computer {named!r}" in handed["result"]


async def test_a_message_sent_while_the_run_works_says_which_desktops_it_names(settings, desktops, monkeypatch):
    for spec in (LINUX, OTHER_LINUX):
        await desktops.store.save("local", spec)
    inbox = Inbox()
    inbox.put("@Lab two too", computers=["lab2", "gone"])  # sent as the run starts; "gone" was deleted since
    _, main_model = use_script(monkeypatch, [], main=[AIMessage("Sure.")])
    await run_turn(settings, "@Lab open the terminal", max_steps=5, desktops=desktops, computers=["lab"], inbox=inbox)
    told = "\n".join(message.text for message in main_model.received[0])
    assert computers_named([("Lab", "lab")]) in told and computers_named([("Lab two", "lab2")]) in told
    assert ids(await desktops.connected()) == []  # named, not handed over: the main agent judged it needed none


async def test_deletion_checks_for_a_connection_created_since_the_last_poll(desktops):
    await desktops.store.save("local", LINUX)
    observer = other_process(desktops)
    assert await observer.connected() == []
    await desktops.connect("local", LINUX.id)
    with pytest.raises(ComputerError, match="disconnect it first"):
        await observer.delete("local", LINUX.id)
    assert await desktops.store.get("local", LINUX.id) == LINUX


async def test_a_deleted_computer_leaves_no_state_for_one_saved_later_with_its_id(desktops):
    await desktops.store.save("local", LINUX)
    desktop = await desktops.connect("local", "lab")
    desktop.control.write("user", "taken over by web")
    await desktops.disconnect("lab")
    assert await desktops.delete("local", "lab")
    await desktops.store.save("local", LINUX)
    assert (await desktops.connect("local", "lab")).control.read().owner == "agent"



async def test_a_session_that_ignores_a_stop_is_killed_before_its_folder_goes(settings, desktops, launcher, monkeypatch):
    launcher.write_text(LAUNCHER.replace("import fcntl, sys, time", "import fcntl, signal, sys, time\n"
                                         "signal.signal(signal.SIGTERM, signal.SIG_IGN)"))
    monkeypatch.setattr(desktops_module, "STOP_SECONDS", 0.3)
    await desktops.store.save("local", OFFICE, Secrets(password="pw"))
    await desktops.connect("local", "office")
    folder = settings.sessions_dir / "office"
    pid = int((folder / "pid").read_text())

    await desktops.disconnect("office")

    assert not folder.exists()
    with pytest.raises(ProcessLookupError):  # killed and reaped, not left running with nothing to find it by
        os.kill(pid, 0)


async def test_a_desktop_connected_while_another_look_is_under_way_is_found(settings, desktops):
    await desktops.store.save("local", OFFICE, Secrets(password="pw"))
    async with desktops._looking:  # a look under way, which read the folder before this session started
        connecting = asyncio.create_task(desktops.connect("local", "office"))
        deadline = time.monotonic() + 1
        while not (settings.sessions_dir / "office" / "display").exists() and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.3)
        desktops._looked = time.monotonic()  # as that look ends, its findings fresh but without the new session
    assert (await connecting).spec.id == "office"
