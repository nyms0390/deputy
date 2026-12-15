"""The desktops the agents work on: the user's saved desktops, connected on demand, several at once, and shared by every
process of the deployment (the page's server, the eval's).

A connected desktop has a folder under the sessions folder: who connected it and how to reach it (desktop.json), and,
for RDP, what rdp-session.sh keeps there: the display, the keyboard pipe and a lock it holds while it lives. Each
desktop also keeps its own state, which outlives its sessions: who has control, the step waiting for approval, the
lock of the run that uses it and, for one shared between users, which user has it. Connecting and disconnecting one are for the holder of its lock, so a desktop is never
pulled from under a task.

A new way to reach a desktop (its `kind`) takes: the kind in storage.desktops.KINDS, the Computer that drives it in
adapters.build_computer, its system in system_of, and how its display comes up in Desktops.connect (a display that
is there already, as for x11, or a launcher that starts one, as rdp-session.sh does)."""

import asyncio
import contextlib
import fcntl
import json
import logging
import os
import shutil
import signal
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from computer_use.computers import OS, Computer, ComputerError, Status
from computer_use.desktop.control import ApprovalFile, Control, ControlFile, HoldFile, RunLock
from computer_use.desktop.executor import RECONNECT_SIGN_IN_SECONDS
from computer_use.native.lease import Lease
from computer_use.storage.desktops import DESKTOP_ID, DesktopSpec, DesktopStore, Secrets

logger = logging.getLogger(__name__)
# Long enough for an RDP sign-in, which usually takes under 15 s.
CONNECT_SECONDS = 60
CONNECT_POLL_SECONDS = 0.25
# How long a look at the sessions folder stands for: the live view asks many times a second.
LOOK_SECONDS = 1.0
STOP_SECONDS = 5
CONTROL_FILE = "control.json"
APPROVAL_FILE = "approval.json"


def system_of(spec: DesktopSpec) -> OS:
    """The system a desktop runs, as the way it is reached tells: Remote Desktop reaches Windows, an X display Linux."""
    return "windows" if spec.kind == "rdp" else "linux"


@dataclass(frozen=True)
class Desktop:
    spec: DesktopSpec
    computer: Computer
    tools: Lease | None  # its Windows Tools host, when it has one
    folder: Path  # its session's, gone once it disconnects
    state: Path  # what it keeps across sessions

    @property
    def os(self) -> OS:
        return system_of(self.spec)

    @property
    def control(self) -> ControlFile:
        return ControlFile(self.state / CONTROL_FILE)

    @property
    def approvals(self) -> ApprovalFile:
        return ApprovalFile(self.state / APPROVAL_FILE)


BuildComputer = Callable[[DesktopSpec, Path], Computer]  # from a spec and its session's folder
BuildTools = Callable[[Secrets, Control], Lease | None]  # its Windows Tools host, from its secrets


@dataclass(frozen=True)
class _Session:
    """A live session as its folder shows it. Connected again, the same desktop is a new session (a new `started`),
    whose display may differ, so what drives it is built anew."""

    folder: Path
    started: int  # when it was connected: desktop.json's modification time, in ns
    display: str


def _alive(lock: Path) -> bool:
    """Whether the process that holds `lock` still runs: the kernel lets go of a lock when its holder ends."""
    try:
        with lock.open("rb") as file:  # shared: probes from other processes do not hold each other off
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        return False
    return False


def _checked(id: str) -> str:
    """`id`, which names folders, as a saved desktop's id can be; ValueError for anything else."""
    if not DESKTOP_ID.fullmatch(id):
        raise ValueError(f"not a computer's id: {id!r}")
    return id


async def wait_connected(desktop: Desktop, seconds: float = CONNECT_SECONDS) -> Status:
    """Wait for a desktop's session to come up and draw, or say why it has not: at once when waiting will not help, as
    for a refused sign-in or a computer it could not connect to."""
    deadline = time.monotonic() + seconds
    waited = False
    while not (status := await desktop.computer.status()).connected:
        if status.final or time.monotonic() >= deadline:
            return status
        waited = True
        await asyncio.sleep(CONNECT_POLL_SECONDS)
    if waited:  # its window is up before the computer has drawn its desktop in it
        await asyncio.sleep(RECONNECT_SIGN_IN_SECONDS)
    return status


class Desktops:
    """The user's saved desktops (`store`) and the connected ones, by id."""

    def __init__(self, folder: Path, state: Path, store: DesktopStore, build_computer: BuildComputer,
                 build_tools: BuildTools, launcher: Sequence[str] = ("rdp-session",)):
        self.folder = folder  # a folder per live session, removed as it ends
        self.state = state  # a folder per desktop, kept until the user deletes it
        self.store = store
        self.build_computer = build_computer
        self.build_tools = build_tools
        self.launcher = tuple(launcher)
        self._desktops: dict[str, tuple[_Session, Desktop]] = {}  # by id: the session it was built for, and it
        self._looked = 0.0  # when the sessions folder was last looked at
        self._looking = asyncio.Lock()  # one look at a time, so callers meanwhile get what it finds
        # This process's launchers, polled so an ended one is not left a zombie. Not asyncio's: it ends its children
        # as it closes, and a session outlives the process that started it.
        self._launched: list[subprocess.Popen] = []

    def lock(self, id: str) -> RunLock:
        """A hold on desktop `id`'s run lock, whether or not it is connected."""
        return RunLock(self.state / _checked(id) / "run.lock")

    def hold(self, id: str) -> HoldFile:
        """Which user has desktop `id`, when it is one shared between users."""
        return HoldFile(self.state / _checked(id) / "hold.json", self.lock(id))

    # --- which desktops are connected ---

    async def connected(self) -> list[Desktop]:
        """The connected desktops, whichever process connected them, in id order; one still starting is left out."""
        if time.monotonic() - self._looked >= LOOK_SECONDS:
            async with self._looking:
                if time.monotonic() - self._looked >= LOOK_SECONDS:
                    await self._look()
        return [desktop for _, desktop in self._desktops.values()]

    async def connected_of(self, user: str) -> list[Desktop]:
        """The connected desktops that are `user`'s: those they saved. A session is kept by its desktop's id alone."""
        connected = await self.connected()
        saved = {each.id for each in await self.store.list(user)} if connected else set()
        return [desktop for desktop in connected if desktop.spec.id in saved]

    async def _refresh(self) -> None:
        """Look again now: after this process connected or disconnected one, a look already under way may have read
        the folder before."""
        async with self._looking:
            await self._look()

    async def get(self, id: str) -> Desktop | None:
        return next((desktop for desktop in await self.connected() if desktop.spec.id == id), None)

    async def _look(self) -> None:
        """Match what this process holds to the live sessions: drop a desktop whose session ended or was replaced,
        build one for each new session."""
        found = {spec.id: (session, user, spec) for session, user, spec in self._find()}
        for id, (session, _) in list(self._desktops.items()):
            if id not in found or found[id][0] != session:
                await self._drop(id)
        for id, (session, user, spec) in found.items():
            if id not in self._desktops:
                state = self.state / id
                tools = await self._tools(user, spec, ControlFile(state / CONTROL_FILE))
                computer = self.build_computer(spec, session.folder)
                self._desktops[id] = (session, Desktop(spec, computer, tools, session.folder, state))
        self._desktops = dict(sorted(self._desktops.items()))
        self._looked = time.monotonic()

    def _find(self):
        """Each live session: (the session, who connected it, its spec)."""
        for folder in sorted(self.folder.glob("*/")) if self.folder.exists() else ():
            try:
                stamp = (folder / "desktop.json").stat().st_mtime_ns
                saved = json.loads((folder / "desktop.json").read_text(encoding="utf-8"))
                display = (folder / "display").read_text(encoding="utf-8").strip()
                spec = DesktopSpec(**saved["spec"])
            except (FileNotFoundError, ValueError, KeyError, TypeError):  # half written, or left by another version
                continue
            # A session that rdp-session.sh runs lives while it holds its lock; a display of its own needs none.
            if (folder / "session.lock").exists() and not _alive(folder / "session.lock"):
                continue
            yield _Session(folder, stamp, display), saved["user"], spec

    async def _tools(self, user: str, spec: DesktopSpec, control: Control) -> Lease | None:
        """Its Windows Tools host; None when it has none, or its URL no longer opens: the desktop still works without."""
        if not spec.has_tools:
            return None
        try:
            return self.build_tools(await self.store.secrets(user, spec.id), control)
        except Exception as error:  # e.g. a key it no longer opens with, or the store is down
            logger.warning("%s: its Windows Tools URL cannot be used (%s)", spec.name, type(error).__name__)
            return None

    async def _drop(self, id: str) -> None:
        _, desktop = self._desktops.pop(id, (None, None))
        if desktop is not None:
            with contextlib.suppress(Exception):
                await desktop.computer.close()

    # --- connecting ---

    async def connect(self, user: str, id: str) -> Desktop:
        """Connect the user's saved desktop `id`, restarting its session if it has one; other desktops are untouched.
        The caller holds its lock. Returns once its display is up, before an RDP sign-in is through. LookupError if
        there is no such desktop; SealError if its password does not open, its session then left as it was."""
        spec = await self.store.get(user, id)
        if spec is None:
            raise LookupError(f"no saved computer {id!r}")
        password = (await self.store.secrets(user, id)).password if spec.kind == "rdp" else ""
        if spec.kind == "rdp" and not password:  # Windows refuses it, and each try counts toward a lockout
            raise ComputerError(f"{spec.name} has no saved password: save its password first")
        if spec.kind == "x11" and (same := next((each for each in await self.connected() if each.spec.id != id
                                                and each.spec.kind == "x11" and each.spec.address == spec.address), None)):
            raise ComputerError(f"{same.spec.name} is connected to display {spec.address} already")
        await self.disconnect(id)
        folder = self.folder / spec.id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "desktop.json").write_text(json.dumps({"user": user, "spec": asdict(spec)}), encoding="utf-8")
        if spec.kind == "x11":
            (folder / "display").write_text(spec.address, encoding="utf-8")
        else:
            try:
                await self._launch(folder, spec, password)
            except OSError as error:
                raise ComputerError(f"{spec.name} did not start: {error}") from None
        await self._refresh()
        if (desktop := self._desktops.get(id, (None, None))[1]) is None:
            raise ComputerError(f"{spec.name} did not start: see {folder / 'session.log'}")
        return desktop

    async def _launch(self, folder: Path, spec: DesktopSpec, password: str) -> None:
        with (folder / "session.log").open("ab") as log:
            process = subprocess.Popen(
                [*self.launcher, str(folder), spec.address, spec.username, spec.domain],
                stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
            )
        self._launched.append(process)
        (folder / "pid").write_text(str(process.pid), encoding="utf-8")
        process.stdin.write(f"{password}\n".encode())
        process.stdin.close()
        deadline = time.monotonic() + CONNECT_SECONDS
        while not (folder / "display").exists() and process.poll() is None and time.monotonic() < deadline:
            await asyncio.sleep(CONNECT_POLL_SECONDS)

    async def disconnect(self, id: str) -> None:
        """Disconnect desktop `id`: its session ends, its state stays. The caller holds its lock."""
        await self._drop(id)
        folder = self.folder / _checked(id)
        for stop in (signal.SIGTERM, signal.SIGKILL):  # a session that will not end on TERM is killed
            if not _alive(folder / "session.lock"):  # else its pid may be another process's by now
                break
            with contextlib.suppress(FileNotFoundError, ValueError, ProcessLookupError, PermissionError):
                os.killpg(int((folder / "pid").read_text()), stop)
            deadline = time.monotonic() + STOP_SECONDS
            while _alive(folder / "session.lock") and time.monotonic() < deadline:
                await asyncio.sleep(0.1)
        shutil.rmtree(folder, ignore_errors=True)
        self._launched = [each for each in self._launched if each.poll() is None]
        await self._refresh()

    async def delete(self, user: str, id: str) -> bool:
        """Delete the saved desktop and its state (its lock, control and pending approval), so a new one saved with
        its id starts afresh. Holds its run lock, so it neither connects nor starts a run meanwhile."""
        if await self.store.get(user, id) is None:
            return False
        with self.lock(id):
            # Another process can have connected it since this one last looked.
            if any(spec.id == id for _, _, spec in self._find()):
                raise ComputerError("this computer is connected: disconnect it first")
            deleted = await self.store.delete(user, id)
        if deleted:
            shutil.rmtree(self.state / id, ignore_errors=True)
        return deleted

    async def close(self) -> None:
        """Let go of this process's connections to the displays; the sessions themselves go on."""
        for id in list(self._desktops):
            await self._drop(id)
