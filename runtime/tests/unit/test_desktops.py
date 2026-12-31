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
from pydantic import SecretStr

from computer_use import adapters
from computer_use.adapters import build_stores, build_vms
from computer_use.agent.background import OWNER, Background
from computer_use.agent.computer_agent import DesktopPicker, DesktopResource
from computer_use.agent.inbox import Inbox
from computer_use.auth.base import identity
from computer_use.computers import ComputerError, Status
from computer_use.computers import x11
from computer_use.desktop.control import HOLD_IDLE_SECONDS, RELEASING, ControlFile
from computer_use.native import HostError
from computer_use.native.lease import Lease
from computer_use import desktops as desktops_module
from computer_use.desktops import Desktops, wait_connected
from computer_use.prompts.computer import computers_named, desktop_busy, desktop_held, desktop_offline, no_vm_free
from computer_use.prompts.computer import several_computers
from computer_use.runner import Runner
from computer_use.server import create_app
from computer_use.storage import MAIN
from computer_use.storage.desktops import DesktopSpec, SealError, Secrets
from computer_use.vms import POOL_ID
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


@pytest.fixture(autouse=True)
async def afresh(monkeypatch, tmp_path):
    """Linux desktops that start afresh when asked, as runtime/linux-desktop/start.sh does: the displays asked, in order.
    A display in `asleep` does not answer."""
    sockets = tmp_path / "x11"
    sockets.mkdir()
    monkeypatch.setattr(x11, "SOCKETS", sockets)
    monkeypatch.setattr(x11, "AFRESH_POLL_SECONDS", 0.01)
    asked: list[str] = []
    asleep: set[str] = set()

    async def answer() -> None:
        while True:
            for want in sockets.glob("fresh-*.want"):
                number = want.name.removeprefix("fresh-").removesuffix(".want")
                done = sockets / f"fresh-{number}.done"
                token = want.read_text()
                if f":{number}" not in asleep and (not done.exists() or done.read_text() != token):
                    asked.append(f":{number}")
                    done.write_text(token)
            await asyncio.sleep(0.005)

    task = asyncio.create_task(answer())
    answer.asked, answer.asleep = asked, asleep
    yield answer
    task.cancel()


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
    await desktops.store.save("alice", replace(OFFICE, id="lab", shared=True), Secrets("sample pass", tools))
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

    # An older host refuses a locked session: refused, and the log says why, after signing in did not help.
    monkeypatch.setattr(desktops_module, "HOST_SECONDS", 0)
    host.old = True
    await released()
    with caplog.at_level("WARNING"):
        refused = await his.acquire("r7")
    assert refused is not None and "Reconnect and unlock the Windows session" in refused[0]
    assert "not reset: its Windows Tools host: Reconnect and unlock" in caplog.text and len(host.ran) == 3


async def reset_host(desktops: Desktops, tmp_path) -> ResetHost:
    """Shared `lab`, saved by alice with a Windows Tools host, and a reset script set."""
    host = ResetHost(desktops)
    desktops.reset_script = tmp_path / "reset.ps1"
    desktops.reset_script.write_text("Remove-Item $HOME\\Downloads\\*", encoding="utf-8")
    desktops.build_tools = lambda secrets, control: Lease(host, control) if secrets.tools_url else None
    tools = "https://" + "ab" * 32 + "@127.0.0.1:8767/" + "CD" * 32
    await desktops.store.save("alice", replace(OFFICE, id="lab", shared=True), Secrets("sample pass", tools))
    return host


async def test_who_is_on_a_shared_desktop_is_who_got_onto_it_not_who_had_it_last(desktops, monkeypatch, tmp_path):
    host = await reset_host(desktops, tmp_path)
    hers, his = DesktopResource(desktops, "alice", "lab"), DesktopResource(desktops, "bob", "lab")
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    assert await hers.acquire("r1") is None and desktops.occupant("lab") == "alice"  # on record as she gets on
    hers.release()
    now += HOLD_IDLE_SECONDS + 1
    assert await desktops.release_all() == 1 and desktops.occupant("lab") == "alice"  # her work is left there

    # He has it without getting onto it (he took it back, free) and lets it go: a release changes nothing of it.
    desktops.hold("lab").take("bob")
    now += HOLD_IDLE_SECONDS + 1
    assert await desktops.release_all() == 1 and host.ran == [] and desktops.occupant("lab") == "alice"
    # Her work is still there for him: his task runs the reset first.
    assert await his.acquire("r2") is None and len(host.ran) == 1 and desktops.occupant("lab") == "bob"
    his.release()

    # A mark left by a version that wrote it at release reads the same, until the next user gets on.
    (desktops.state / "lab" / "occupant").rename(desktops.state / "lab" / "reset-due")
    assert desktops.occupant("lab") == "bob"
    now += HOLD_IDLE_SECONDS + 1
    assert await desktops.release_all() == 1
    assert await hers.acquire("r3") is None and len(host.ran) == 2
    assert desktops.occupant("lab") == "alice" and not (desktops.state / "lab" / "reset-due").exists()
    hers.release()


async def test_a_shared_linux_desktop_starts_afresh_for_the_next_user_with_no_script(desktops, afresh, monkeypatch,
                                                                                     caplog):
    await desktops.store.save("alice", replace(LINUX, shared=True))
    hers, his = DesktopResource(desktops, "alice", "lab"), DesktopResource(desktops, "bob", "lab")
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)

    async def released() -> None:
        nonlocal now
        now += HOLD_IDLE_SECONDS + 1
        assert await desktops.release_all() == 1

    # Her own work stays for her; before he gets on, the desktop is asked to start afresh and answers.
    assert await hers.acquire("r1") is None
    hers.release()
    await released()
    assert await hers.acquire("r2") is None and afresh.asked == []
    hers.release()
    await released()
    assert await his.acquire("r3") is None and afresh.asked == [":7"] and desktops.occupant("lab") == "bob"
    his.release()
    await released()

    # A desktop that does not answer, such as one from an older image, refuses the next user and is asked again.
    monkeypatch.setattr(x11, "AFRESH_SECONDS", 0.2)
    afresh.asleep.add(":7")
    with caplog.at_level("WARNING"):
        refused = await hers.acquire("r4")
    assert refused is not None and refused[1] == "desktopNotReset"
    assert "did not answer within 0.2 s that it started afresh" in refused[0]
    assert desktops.occupant("lab") == "bob" and await desktops.get("lab") is None
    afresh.asleep.clear()
    assert await hers.acquire("r5") is None and afresh.asked == [":7", ":7"]
    hers.release()


async def test_only_the_runtimes_own_user_answers_for_a_linux_desktop(monkeypatch, tmp_path):
    """The desktop's own user can write to the socket folder too: an answer of theirs, or a link, is not one."""
    monkeypatch.setattr(x11, "SOCKETS", tmp_path)
    monkeypatch.setattr(x11, "AFRESH_POLL_SECONDS", 0.01)

    async def answered(how) -> str | None:
        (tmp_path / "fresh-5.want").unlink(missing_ok=True)
        return await answered_after_asking(how)

    async def answered_after_asking(how) -> str | None:
        task = asyncio.create_task(x11.start_afresh(":5", seconds=0.3))
        while not (tmp_path / "fresh-5.want").is_file():
            await asyncio.sleep(0.01)
        how((tmp_path / "fresh-5.want").read_text())
        return await task

    def by_the_desktop_user(token: str) -> None:
        (tmp_path / "fresh-5.done").unlink(missing_ok=True)
        (tmp_path / "fresh-5.done").write_text(token)
        monkeypatch.setattr(x11.os, "getuid", lambda: real_uid + 1000)  # the runtime runs as another user than this

    real_uid = os.getuid()

    def as_a_link(token: str) -> None:
        (tmp_path / "token").write_text(token)
        (tmp_path / "fresh-5.done").unlink(missing_ok=True)
        (tmp_path / "fresh-5.done").symlink_to(tmp_path / "token")

    def by_the_desktop(token: str) -> None:
        (tmp_path / "fresh-5.done").unlink(missing_ok=True)
        (tmp_path / "fresh-5.done").write_text(token)

    assert "did not answer" in await answered(by_the_desktop_user)
    monkeypatch.setattr(x11.os, "getuid", lambda: real_uid)
    assert "did not answer" in await answered(as_a_link)
    # Whatever stands in the way of asking is put aside, or the desktop is refused, not the task failed.
    (tmp_path / "fresh-5.want").unlink()
    (tmp_path / "fresh-5.want").mkdir()
    assert await answered_after_asking(by_the_desktop) is None
    monkeypatch.setattr(x11, "SOCKETS", tmp_path / "none")
    assert "could not be asked to start afresh" in await x11.start_afresh(":5", seconds=0.1)
    monkeypatch.setattr(x11, "SOCKETS", tmp_path)
    assert await answered(by_the_desktop) is None
    assert await x11.start_afresh("pc.example.test:3389") == "pc.example.test:3389 is not a display of this machine"


async def test_a_reset_signs_in_first_when_nobody_has_since_the_computer_restarted(desktops, monkeypatch, tmp_path):
    host = await reset_host(desktops, tmp_path)
    tools = "https://" + "ab" * 32 + "@127.0.0.1:8767/" + "CD" * 32
    await desktops.store.save("alice", replace(OFFICE, id="lab", shared=True), Secrets("sample pass", tools))
    monkeypatch.setattr(desktops_module, "HOST_POLL_SECONDS", 0)
    desktops._occupied("lab", "alice")
    answer, seen = host.call, []

    async def call(method, target=None, args=None, *, timeout=5):
        """The host starts as its user signs in: until then nothing answers."""
        if await desktops.get("lab") is None:
            raise HostError("unreachable", "Connection refused")
        if method == "exec.run":  # while it runs he has the computer and is not yet the one on it
            seen.append((desktops.hold("lab").read().user, desktops.occupant("lab")))
        return await answer(method, target, args, timeout=timeout)

    host.call = call
    his = DesktopResource(desktops, "bob", "lab")
    assert await his.acquire("r1") is None
    assert len(host.ran) == 1 and seen == [("bob", "alice")] and desktops.occupant("lab") == "bob"
    his.release()

    # A host that stays down after the sign-in: refused, disconnected again, and still her work's.
    monkeypatch.setattr(desktops_module, "HOST_SECONDS", 0)
    desktops._occupied("lab", "alice")
    await desktops.disconnect("lab")
    desktops.hold("lab").clear()

    async def down(method, target=None, args=None, *, timeout=5):
        raise HostError("unreachable", "Connection refused")

    host.call = down
    refused = await DesktopResource(desktops, "bob", "lab").acquire("r2")
    assert refused is not None and refused[1] == "desktopNotReset" and "Connection refused" in refused[0]
    assert await desktops.get("lab") is None and desktops.occupant("lab") == "alice"


async def test_a_shared_desktop_left_connected_that_its_user_is_not_on_is_disconnected(desktops):
    await desktops.store.save("alice", replace(LINUX, shared=True))
    hers = DesktopResource(desktops, "alice", "lab")
    assert await hers.acquire("r1") is None
    hers.release()
    assert await desktops.release_all() == 0 and await desktops.get("lab") is not None  # hers, and she is on it
    desktops.hold("lab").give("bob")  # it changed hands while its lock was busy
    with desktops.lock("lab"):
        assert await desktops.release_all() == 0 and await desktops.get("lab") is not None  # not under a task
    assert await desktops.release_all() == 0 and await desktops.get("lab") is None
    assert desktops.hold("lab").read().user == "bob" and desktops.occupant("lab") == "alice"


def test_no_agent_reaches_the_record_of_who_has_a_shared_desktop_or_is_on_it():
    """It decides whose work a user lands on, so it is the runtime's alone: in its data folder, which the code runner
    does not mount and has no network to reach, and behind no tool, which would let an agent read or change it."""
    runtime = Path(__file__).parents[2]
    runner = (runtime / "compose.yaml").read_text(encoding="utf-8").split("\n  code-runner:\n")[1].split("\n\n")[0]
    mounted = [line.split("- ")[1] for line in runner.split("volumes:\n")[1].splitlines()
               if line.strip().startswith("- ")]
    assert mounted == ["code-runner:/run/code-runner", "workspace:/workspace",
                       "${CU_PROJECTS_DIR:-projects}:/projects:ro"]  # the deployment's choice of folder, never written
    assert "network_mode: none" in runner
    source = runtime / "src" / "computer_use"
    for module in [*(source / "tools").glob("*.py"), *(source / "middleware").glob("*.py")]:
        text = module.read_text(encoding="utf-8")
        assert not any(word in text for word in ("occupant", "HoldFile", ".hold(", "data_dir")), module.name


# A program that starts a virtual machine as the real one does for others to see: it notes its number and prints
# where the machine is reached, or fails as its `code` file says.
VM_COMMAND = """#!/bin/sh
echo "$1" >>{folder}/started
echo copying the clean disk
[ -s {folder}/code ] && {{ echo no such container; exit "$(cat {folder}/code)"; }}
echo "vm-host.example.test:1338$1 https://{token}@vm-host.example.test:1876$1/{pin}"
"""


async def test_the_pools_virtual_machines_are_shared_computers_started_afresh_at_each_release(
        settings, made, launcher, monkeypatch, caplog, tmp_path):
    command = tmp_path / "start-vm"
    command.write_text(VM_COMMAND.format(folder=tmp_path, token="ab" * 32, pin="CD" * 32), encoding="utf-8")
    command.chmod(0o755)
    settings = keyed(settings).model_copy(update={
        "vm_count": 2, "vm_command": command, "vm_username": "agent", "vm_password": SecretStr("clean-disk-pw")})
    desktops = Desktops(settings.sessions_dir, settings.data_dir / "desktops", build_stores(settings).desktops,
                        lambda spec, folder: made.setdefault((folder / "display").read_text().strip(), FakeComputer()),
                        lambda secrets, control: secrets.tools_url or None, launcher=[str(launcher)],
                        vms=build_vms(settings))
    started = tmp_path / "started"

    async def starts() -> None:
        desktops.start_vms()
        await asyncio.gather(*desktops._starting.values())

    try:
        # Listed to every user before they are started, with nothing to connect to yet: a task is told so.
        assert [(each.id, each.name, each.address, each.shared) for each in await desktops.store.list("alice")] == [
            ("vm-1", "VM 1", "", True), ("vm-2", "VM 2", "", True)]
        hers, his = DesktopResource(desktops, "alice", "vm-1"), DesktopResource(desktops, "bob", "vm-1")
        refused = await hers.acquire("r1")
        assert refused == (desktop_offline("VM 1 is not started yet from its clean disk"), "disconnected")
        assert desktops.hold("vm-1").stored() is None  # and it stays nobody's

        # Started once each, by number; what the program printed last is where each is reached, its Windows Tools
        # URL sealed on disk.
        await starts()
        await starts()
        assert sorted(started.read_text().split()) == ["1", "2"]
        spec = await desktops.store.get("bob", "vm-2")
        assert (spec.address, spec.username, spec.has_password, spec.has_tools) == (
            "vm-host.example.test:13382", "agent", True, True)
        assert await desktops.store.secrets("bob", "vm-2") == Secrets(
            "clean-disk-pw", "https://" + "ab" * 32 + "@vm-host.example.test:18762/" + "CD" * 32)
        assert "ab" * 32 not in (desktops.state / "vm-2" / "vm.json").read_text()

        # Nobody's to change, and no user's computer takes a machine's id.
        with pytest.raises(ValueError, match="another user shared"):
            await desktops.store.save("alice", replace(OFFICE, id="vm-1"))
        assert not await desktops.store.delete("alice", "vm-1")

        # One user at a time, signed in with the clean disk's account.
        assert await hers.acquire("r2") is None
        assert (await his.acquire("r3"))[1] == "desktopBusy"
        assert (desktops.folder / "vm-1" / "heard").read_text() == "vm-host.example.test:13381|agent||clean-disk-pw"
        hers.release()

        # Released, it is disconnected and started afresh at once, whoever comes next: meanwhile it is not connected
        # to, and the other machine is untouched.
        now = time.time() + HOLD_IDLE_SECONDS + 1
        monkeypatch.setattr(time, "time", lambda: now)
        (tmp_path / "code").write_text("7")
        assert await desktops.release_all() == 1 and await desktops.get("vm-1") is None
        assert (await desktops.store.get("bob", "vm-1")).address == ""
        assert (await desktops.store.get("bob", "vm-2")).address == "vm-host.example.test:13382"

        # A start that fails is logged with what the program said, and tried again later.
        with caplog.at_level("WARNING"):
            await asyncio.gather(*desktops._starting.values())
        assert "virtual machine vm-1 did not start" in caplog.text and "exit code 7: " in caplog.text
        assert "no such container" in caplog.text
        assert (await his.acquire("r4"))[1] == "disconnected" and desktops.hold("vm-1").stored() is None
        (tmp_path / "code").write_text("")
        await starts()
        assert started.read_text().split().count("1") == 3 and started.read_text().split().count("2") == 1
        assert await his.acquire("r5") is None
        his.release()

        # A user who had it and never got onto it leaves it as it was: there is nothing to start afresh.
        now += HOLD_IDLE_SECONDS + 1
        assert await desktops.release_all() == 1
        await starts()
        assert started.read_text().split().count("1") == 4 and desktops.occupant("vm-1") is None
        desktops.hold("vm-1").take("alice")
        now += HOLD_IDLE_SECONDS + 1
        assert await desktops.release_all() == 1 and (await desktops.store.get("bob", "vm-1")).address
        assert started.read_text().split().count("1") == 4

        # One a user was on that was not started afresh as they left it (its hold was lost) is, before the next
        # user gets on.
        assert await his.acquire("r6") is None
        his.release()
        await desktops.disconnect("vm-1")
        desktops.hold("vm-1").clear()
        refused = await hers.acquire("r7")
        assert refused[1] == "desktopNotReset" and "VM 1 is not started yet from its clean disk" in refused[0]
        await starts()
        assert started.read_text().split().count("1") == 5
        assert await hers.acquire("r8") is None and desktops.occupant("vm-1") == "alice"
        hers.release()
    finally:
        for each in await desktops.connected():
            await desktops.disconnect(each.spec.id)
        await desktops.close()



async def test_a_pool_without_a_windows_account_is_one_of_linux_desktops_started_afresh(settings, made, afresh,
                                                                                       monkeypatch, tmp_path):
    command = tmp_path / "start-vm"
    command.write_text('#!/bin/sh\necho "$1" >>%s/started\necho ":9$1"\n' % tmp_path, encoding="utf-8")
    command.chmod(0o755)
    settings = settings.model_copy(update={"vm_count": 2, "vm_command": command})
    desktops = Desktops(settings.sessions_dir, settings.data_dir / "desktops", build_stores(settings).desktops,
                        lambda spec, folder: made.setdefault((folder / "display").read_text().strip(), FakeComputer()),
                        lambda secrets, control: None, vms=build_vms(settings))
    try:
        # Started once each: the program names the display, and each desktop is asked to start afresh.
        desktops.start_vms()
        await asyncio.gather(*desktops._starting.values())
        assert sorted(afresh.asked) == [":91", ":92"]
        assert [(each.id, each.kind, each.address, each.has_password) for each in await desktops.store.list("bob")] \
            == [("vm-1", "x11", ":91", False), ("vm-2", "x11", ":92", False)]
        assert [(each.id, desktops_module.system_of(each)) for each in await desktops.offered("bob")] == [
            (POOL_ID, "linux")]

        # A task gets one and drives its display; released, it is started afresh before anyone has it again.
        mine = await DesktopPicker(desktops, "bob").pick(POOL_ID)
        assert await mine.acquire("r1") is None
        assert (await desktops.get(desktops.vm_for("bob"))).os == "linux"
        mine.release()
        now = time.time() + HOLD_IDLE_SECONDS + 1
        monkeypatch.setattr(time, "time", lambda: now)
        assert await desktops.release_all() == 1
        await asyncio.gather(*desktops._starting.values())
        assert len(afresh.asked) == 3 and (tmp_path / "started").read_text().count("\n") == 3
    finally:
        for each in await desktops.connected():
            await desktops.disconnect(each.spec.id)
        await desktops.close()


async def test_a_task_that_names_the_pool_gets_the_machine_the_runtime_gives(
        settings, made, launcher, monkeypatch, tmp_path):
    command = tmp_path / "start-vm"
    command.write_text(VM_COMMAND.format(folder=tmp_path, token="ab" * 32, pin="CD" * 32), encoding="utf-8")
    command.chmod(0o755)
    settings = keyed(settings).model_copy(update={
        "vm_count": 2, "vm_command": command, "vm_username": "agent", "vm_password": SecretStr("clean-disk-pw")})
    desktops = Desktops(settings.sessions_dir, settings.data_dir / "desktops", build_stores(settings).desktops,
                        lambda spec, folder: made.setdefault((folder / "display").read_text().strip(), FakeComputer()),
                        lambda secrets, control: secrets.tools_url or None, launcher=[str(launcher)],
                        vms=build_vms(settings))
    await desktops.store.save("alice", OFFICE, Secrets(password="pw"))

    async def task(user: str, named: str | None, run: str) -> DesktopResource | tuple[str, str]:
        picked = await DesktopPicker(desktops, user).pick(named)
        if isinstance(picked, DesktopResource):
            assert await picked.acquire(run) is None
            picked.release()
        return picked

    try:
        # The agents are offered the pool as one computer beside the saved ones, however many machines it has; the
        # store, which the page lists, still has each machine.
        assert [each.id for each in await desktops.offered("alice")] == ["office", POOL_ID]
        assert [each.id for each in await desktops.offered("bob")] == [POOL_ID]
        assert [each.id for each in await desktops.store.list("bob")] == ["vm-1", "vm-2"]
        with pytest.raises(ValueError, match="names the deployment's virtual machines"):
            await desktops.store.save("alice", replace(OFFICE, id=POOL_ID))

        # None is started yet: there is none to give, and the agent hears that, not a machine's name.
        assert await task("bob", POOL_ID, "r1") == (no_vm_free(2), "desktopBusy")
        desktops.start_vms()
        await asyncio.gather(*desktops._starting.values())

        # Two users who reach for a machine at once each get their own: the choice takes it for them.
        his, hers = await DesktopPicker(desktops, "bob").pick(POOL_ID), await DesktopPicker(desktops, "alice").pick(POOL_ID)
        assert (his.id, hers.id) == ("vm-1", "vm-2")
        assert await hers.acquire("r2a") is None and await his.acquire("r2b") is None
        hers.release()
        his.release()

        # The pool is all bob has, so a task that names nothing gets a machine too: a free one. His next task goes on
        # where his work is, and alice gets the other one.
        assert (await task("bob", None, "r2")).id == "vm-1"
        assert (await task("bob", POOL_ID, "r3")).id == "vm-1"
        assert (await task("alice", POOL_ID, "r4")).id == "vm-2"
        assert await task("carol", POOL_ID, "r5") == (no_vm_free(2), "desktopBusy")

        # With several computers and none named, the agent hears the pool as one of them; a machine the user's
        # message names is still had by its own id, and an id that is nothing's is said so.
        refused = await task("alice", None, "r6")
        assert refused == (several_computers([("Office PC", "office"), ("Virtual machine", POOL_ID)]), "disconnected")
        assert (await DesktopPicker(desktops, "alice").pick("vm-2")).id == "vm-2"
        assert (await DesktopPicker(desktops, "alice").pick("vm-9"))[1] == "disconnected"

        # A machine whose user's time ran out is nobody's to give until it is released, and is then started afresh
        # for whoever is given it next.
        now = time.time() + HOLD_IDLE_SECONDS + 1
        monkeypatch.setattr(time, "time", lambda: now)
        assert desktops.vm_for("carol") is None
        assert await desktops.release_all() == 2
        await asyncio.gather(*desktops._starting.values())
        assert (tmp_path / "started").read_text().split().count("1") == 2
        assert (await task("carol", POOL_ID, "r7")).id == "vm-1" and desktops.occupant("vm-1") == "carol"
    finally:
        for each in await desktops.connected():
            await desktops.disconnect(each.spec.id)
        await desktops.close()


async def test_a_virtual_machine_that_is_not_started_stays_nobodys_when_a_user_connects_it(
        settings, monkeypatch, made, tmp_path):
    alice, bob = {"X-Forwarded-User": "alice@example.com"}, {"X-Forwarded-User": "bob@example.com"}
    command = tmp_path / "start-vm"
    command.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    command.chmod(0o755)
    settings = keyed(settings).model_copy(update={
        "auth": "proxy", "vm_count": 1, "vm_command": command, "vm_username": "agent",
        "vm_password": SecretStr("clean-disk-pw")})
    async with served(settings, monkeypatch, made) as api:
        refused = await api.post("/api/desktops/vm-1/connect", headers=bob)
        assert refused.status_code == 503 and refused.json() == {"error": "VM 1 is not started yet from its clean disk"}
        assert (await api.get("/api/desktops", headers=alice)).json()["in_use"] == []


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


async def test_a_shared_desktop_is_watched_and_disconnected_only_by_the_user_who_has_it(settings, monkeypatch, made,
                                                                                        tmp_path):
    alice, bob = {"X-Forwarded-User": "alice@example.com"}, {"X-Forwarded-User": "bob@example.com"}
    lab = {"name": "Lab", "kind": "x11", "address": ":7"}
    reset = []

    async def _reset(self, user: str, spec: DesktopSpec) -> str | None:
        reset.append(user)
        return problem

    async def in_use(headers: dict) -> list[str]:
        return (await api.get("/api/desktops", headers=headers)).json()["in_use"]

    problem = None
    monkeypatch.setattr(Desktops, "_reset", _reset)
    (tmp_path / "reset.ps1").write_text("Clear-RecycleBin -Force", encoding="utf-8")
    settings = settings.model_copy(update={"auth": "proxy", "reset_script": tmp_path / "reset.ps1"})
    async with served(settings, monkeypatch, made) as api:
        await api.put("/api/desktops/lab", json={**lab, "shared": True}, headers=alice)
        listed = (await api.get("/api/desktops", headers=bob)).json()
        assert [each["id"] for each in listed["items"]] == ["lab"] and listed["in_use"] == []
        assert listed["theirs"] == ["lab"] and (await api.get("/api/desktops", headers=alice)).json()["theirs"] == []
        assert listed["user"] == identity("proxy", "bob@example.com").id
        assert (await api.put("/api/desktops/lab", json=lab, headers=bob)).status_code == 400  # hers to change
        assert (await api.put("/api/desktops/lab", json=lab, headers=alice)).json()["shared"] is True  # kept

        # What is on a computer as it is shared is its owner's: she gets on with no reset.
        assert (await api.post("/api/desktops/lab/connect", headers=alice)).status_code == 200 and reset == []
        assert await in_use(bob) == ["lab"] and await in_use(alice) == []
        for refused in (await api.get("/api/desktops/lab/screen", headers=bob),
                        await api.post("/api/desktops/lab/control", json={"owner": "user"}, headers=bob),
                        await api.post("/api/desktops/lab/connect", headers=bob),
                        await api.post("/api/desktops/lab/disconnect", headers=bob)):
            assert refused.status_code == 409 and "another user" in refused.json()["error"]

        assert (await api.post("/api/desktops/lab/disconnect", headers=alice)).status_code == 200  # gives it up
        # Free: looking at it, or disconnecting what he does not have, takes it for nobody.
        assert (await api.get("/api/desktops/lab/screen", headers=bob)).status_code == 404
        assert (await api.post("/api/desktops/lab/disconnect", headers=bob)).status_code == 200
        assert await in_use(alice) == [] and reset == []
        # He gets on: her work is cleared first, once, and not again while he is the one on it.
        assert (await api.post("/api/desktops/lab/connect", headers=bob)).status_code == 200 and len(reset) == 1
        assert (await api.get("/api/desktops/lab/screen", headers=alice)).status_code == 409
        assert (await api.post("/api/desktops/lab/disconnect", headers=bob)).status_code == 200
        assert (await api.post("/api/desktops/lab/connect", headers=bob)).status_code == 200 and len(reset) == 1
        assert (await api.post("/api/desktops/lab/disconnect", headers=bob)).status_code == 200

        problem = "its Windows Tools host: the host did not answer"  # the clean-up cannot run: refused, and nobody's
        refused = await api.post("/api/desktops/lab/connect", headers=alice)
        assert refused.status_code == 503 and refused.json()["reason"] == "not_reset"
        assert "the host did not answer" in refused.json()["error"]
        assert await in_use(bob) == [] and reset[1] != reset[0]

        # Unshared while he has it, he would drive it beside her: refused until she takes it back.
        problem = None
        assert (await api.post("/api/desktops/lab/connect", headers=bob)).status_code == 200 and len(reset) == 2
        refused = await api.put("/api/desktops/lab", json={**lab, "shared": False}, headers=alice)
        assert refused.status_code == 409 and "another user" in refused.json()["error"]
        assert (await api.get("/api/desktops/lab/screen", headers=bob)).status_code == 200
        assert (await api.post("/api/desktops/lab/disconnect", headers=bob)).status_code == 200
        # Unshared with his work on it, nothing would clear it for her: she connects it once first.
        refused = await api.put("/api/desktops/lab", json={**lab, "shared": False}, headers=alice)
        assert refused.status_code == 409 and refused.json()["reason"] == "occupied"
        assert (await api.post("/api/desktops/lab/connect", headers=alice)).status_code == 200 and len(reset) == 3
        assert (await api.put("/api/desktops/lab", json={**lab, "shared": False}, headers=alice)).status_code == 200
        # Hers alone, connected as it was. Shared again while she is on it, it stays hers until she leaves it, and
        # what she did meanwhile is cleared before he gets on.
        assert (await api.get("/api/desktops/lab/screen", headers=alice)).status_code == 200
        assert (await api.put("/api/desktops/lab", json={**lab, "shared": True}, headers=alice)).status_code == 200
        assert await in_use(bob) == ["lab"]
        assert (await api.get("/api/desktops/lab/screen", headers=bob)).status_code == 409
        assert (await api.post("/api/desktops/lab/disconnect", headers=alice)).status_code == 200
        assert (await api.post("/api/desktops/lab/connect", headers=bob)).status_code == 200
        assert len(reset) == 4 and reset[3] == reset[0]
        await api.post("/api/desktops/lab/disconnect", headers=bob)


async def test_the_user_who_saved_a_shared_desktop_takes_it_back(settings, monkeypatch, made, caplog):
    alice, bob = {"X-Forwarded-User": "alice@example.com"}, {"X-Forwarded-User": "bob@example.com"}
    stopped, reset = [], []

    def stopper(runner, run: str, by: str):
        async def stop() -> bool:
            stopped.append((run, by))
            lock.release()  # as the stopped task lets go of it
            return True
        return stop if run == "20261215-120000" else None

    async def _reset(self, user: str, spec: DesktopSpec) -> str | None:
        reset.append(user)

    monkeypatch.setattr(Runner, "stopper", stopper)
    monkeypatch.setattr(Desktops, "_reset", _reset)
    lock = Desktops(settings.sessions_dir, settings.data_dir / "desktops", None, None, None).lock("lab")
    async with served(settings.model_copy(update={"auth": "proxy"}), monkeypatch, made) as api:
        await api.put("/api/desktops/lab", json={"name": "Lab", "kind": "x11", "address": ":7", "shared": True},
                      headers=alice)
        assert (await api.post("/api/desktops/lab/connect", headers=bob)).status_code == 200 and len(reset) == 1
        assert (await api.get("/api/desktops", headers=alice)).json()["held_by"] == {"lab": "bob@example.com"}
        assert (await api.get("/api/desktops", headers=bob)).json()["held_by"] == {}
        # Her status says only that it is in use; his is the computer's.
        assert [each["in_use"] for each in (await api.get("/api/status", headers=alice)).json()["desktops"]] == [True]
        assert [each["in_use"] for each in (await api.get("/api/status", headers=bob)).json()["desktops"]] == [False]
        refused = await api.post("/api/desktops/lab/take-back", json={}, headers=bob)
        assert refused.status_code == 403  # only the user who saved it

        # Idle: taken at once and disconnected, so his session is not handed to her: she gets on as anyone does,
        # his work cleared first.
        taken = await api.post("/api/desktops/lab/take-back", json={}, headers=alice)
        assert taken.json() == {"taken": "lab", "stopped": False}
        assert (await api.get("/api/desktops/lab/screen", headers=alice)).status_code == 404
        assert (await api.post("/api/desktops/lab/connect", headers=bob)).status_code == 409
        assert (await api.post("/api/desktops/lab/connect", headers=alice)).status_code == 200
        assert len(reset) == 2 and reset[1] != reset[0]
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
        assert (await api.get("/api/status", headers=alice)).json()["desktops"] == []  # disconnected with the task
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
