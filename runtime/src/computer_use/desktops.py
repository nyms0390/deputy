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
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from computer_use.computers import OS, Computer, ComputerError, Status
from computer_use.computers.x11 import start_afresh
from computer_use.desktop.control import ApprovalFile, Control, ControlFile, DesktopBusy, HoldFile, RunLock
from computer_use.desktop.executor import RECONNECT_SIGN_IN_SECONDS
from computer_use.files.local import atomic_write
from computer_use.native import HostError
from computer_use.native.lease import Lease
from computer_use.storage.desktops import DESKTOP_ID, DesktopSpec, DesktopStore, Secrets
from computer_use.vms import VmPool

logger = logging.getLogger(__name__)
# Long enough for an RDP sign-in, which usually takes under 15 s.
CONNECT_SECONDS = 60
CONNECT_POLL_SECONDS = 0.25
# How long a look at the sessions folder stands for: the live view asks many times a second.
LOOK_SECONDS = 1.0
STOP_SECONDS = 5
# The longest the reset script may run on a computer shared between users.
RESET_SECONDS = 300
# In a shared computer's state folder: the user whose work is on it. Written as a user gets onto it (Desktops.enter)
# and by nothing else, so it says who was on the computer, not who last had it; "reset-due" is the same from the
# versions that wrote it at release, read until the next user gets on. Like the hold, it lives only in the runtime's
# data folder: no agent's tool reaches it, and nothing of it is kept on the computer itself.
OCCUPANT = "occupant"
RESET_DUE = "reset-due"
# How long the reset waits for a computer's Windows Tools host after signing in to start it, and how often it asks.
HOST_SECONDS = 60
HOST_POLL_SECONDS = 1.0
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
# How to stop the task logging to a run, when a hold's limit ends it, if it runs in this process.
Stopper = Callable[[str], Callable[[], Awaitable[bool]] | None]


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


class NotReset(ComputerError):
    """The shared computer could not be cleared of another user's work, so it is not connected for this one."""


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
                 build_tools: BuildTools, launcher: Sequence[str] = ("rdp-session",), hold_limit: float = 0,
                 reset_script: Path | None = None, vms: VmPool | None = None):
        self.folder = folder  # a folder per live session, removed as it ends
        self.state = state  # a folder per desktop, kept until the user deletes it
        self.store = store
        self.build_computer = build_computer
        self.build_tools = build_tools
        self.launcher = tuple(launcher)
        self.hold_limit = hold_limit  # how long one user may keep a shared desktop, in seconds; 0 for no limit
        self.reset_script = reset_script  # PowerShell run on a shared desktop before another user gets on, read each time
        self.vms = vms  # the deployment's virtual machines, started afresh as each is released; None for none
        self._starting: dict[str, asyncio.Task] = {}  # by id: the machines this process is starting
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
        return HoldFile(self.state / _checked(id) / "hold.json", self.lock(id), self.hold_limit)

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
        The caller holds its lock. One shared between users goes through `enter` first, and nothing else connects
        one: NotReset if another user's work could not be cleared. Returns once its display is up, before an RDP
        sign-in is through. LookupError if there is no such desktop; SealError if its password does not open, its
        session then left as it was."""
        spec = await self.store.get(user, id)
        if spec is None:
            raise LookupError(f"no saved computer {id!r}")
        password = (await self.store.secrets(user, id)).password if spec.kind == "rdp" else ""
        if (problem := self.not_started(spec)) is not None:
            raise ComputerError(problem)
        if spec.kind == "rdp" and not password:  # Windows refuses it, and each try counts toward a lockout
            raise ComputerError(f"{spec.name} has no saved password: save its password first")
        if spec.kind == "x11" and (same := next((each for each in await self.connected() if each.spec.id != id
                                                and each.spec.kind == "x11" and each.spec.address == spec.address), None)):
            raise ComputerError(f"{same.spec.name} is connected to display {spec.address} already")
        if (problem := await self.enter(user, id)) is not None:
            raise NotReset(problem)
        return await self._open(user, spec, password)

    async def _open(self, user: str, spec: DesktopSpec, password: str) -> Desktop:
        id = spec.id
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

    # --- releasing a shared desktop ---

    async def release(self, id: str, stop: Stopper = lambda run: None) -> bool:
        """Release shared desktop `id` once its hold ended: stop the task still on it if its time is up (`stop`),
        disconnect it, and only then let the next user take it. Who was on it stays on record, for `enter`; a
        virtual machine of the pool that a user was on is started afresh instead, and not connected to until it has
        been. Whether it was released; False when no hold ended, or a task still runs on it that `stop` cannot stop
        here (it is tried again later)."""
        hold = self.hold(id)
        if (ended := hold.ended()) is None:
            return False
        holder = self.lock(id).holder()
        if holder is not None:  # only a hold whose limit ran out ends with a task on it
            stopping = stop(holder["run"]) if holder.get("run") else None
            if stopping is None or not await stopping():
                return False
        try:
            with self.lock(id):
                if hold.stored() != ended:  # released or given meanwhile, by another server or request
                    return False
                await self.vacate(id)
                if self.vms is not None and self.vms.has(id) and self.occupant(id) is not None:
                    self.vms.forget(id)
                hold.clear()
        except DesktopBusy:  # a task started first, or another server is releasing it
            return False
        logger.info("shared computer %s released", id)
        self.start_vms()
        return True

    async def offered(self, user: str) -> list[DesktopSpec]:
        """The computers `user`'s agents choose among: the ones saved, with the pool's virtual machines as one
        (VmPool.entry), since they are alike and which one a task gets is not the agent's to choose (`vm_for`)."""
        saved = await self.store.list(user)
        if self.vms is None:
            return saved
        return [each for each in saved if not self.vms.has(each.id)] + [self.vms.entry()]

    def vm_for(self, user: str) -> str | None:
        """The pool's machine a task of `user` works on: the one they have, so their work goes on where it is, else
        one that is started and nobody's, which is taken for them here: of two users who reach for a machine at once,
        each gets their own while there are two. None when every machine is another user's or not started."""
        for id in self.vms.ids():
            if (has := self.hold(id).read()) is not None and has.user == user:
                return id
        for id in self.vms.ids():
            hold = self.hold(id)
            if hold.stored() is None and self.vms.started(id) and hold.take(user).user == user:
                return id
        return None

    def not_started(self, spec: DesktopSpec) -> str | None:
        """Why `spec` is not to be had now, if it is a virtual machine of the pool that is not started: it is being
        started, or its last start failed and is tried again. Asked before a user takes it, so that it stays
        nobody's."""
        if spec.shared and self.vms is not None and self.vms.has(spec.id) and not self.vms.started(spec.id):
            return f"{spec.name} is not started yet from its clean disk"
        return None

    def start_vms(self) -> None:
        """Start each virtual machine of the pool that is not started: one never started, one just released, one
        whose last start failed. In the background, as a start takes minutes; meanwhile it is not connected to."""
        for id in self.vms.ids() if self.vms is not None else ():
            if not self.vms.started(id) and (id not in self._starting or self._starting[id].done()):
                self._starting[id] = asyncio.create_task(self._start_vm(id), name=f"start-{id}")

    async def _start_vm(self, id: str) -> None:
        folder = self.state / id
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "start.lock").open("wb") as lock:
            try:  # one start at a time, whichever process releases it or looks for machines to start
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            if self.vms.started(id):
                return
            # A clean disk holds nobody's work. Forgotten before the machine can be taken again, so that whoever
            # gets onto it first is not forgotten in their place.
            self._occupied(id, None)
            if (problem := await self.vms.start(id)) is not None:
                logger.warning("virtual machine %s did not start: %s", id, problem)
            else:
                logger.info("virtual machine %s started", id)

    async def vacate(self, id: str) -> None:
        """Disconnect shared desktop `id` and give control back to the agent: no session and no takeover outlive the
        user who had it, so whoever has it next gets onto it through `enter`. The caller holds its lock."""
        ControlFile(self.state / id / CONTROL_FILE).write("agent", "released")
        if any(spec.id == id for _, _, spec in self._find()):
            await self.disconnect(id)

    # --- who is on a shared desktop ---

    def occupant(self, id: str) -> str | None:
        """The user whose work is on shared desktop `id`; None when nobody's is, as far as is known."""
        for name in (OCCUPANT, RESET_DUE):
            with contextlib.suppress(FileNotFoundError):
                return (self.state / _checked(id) / name).read_text(encoding="utf-8")
        return None

    def _occupied(self, id: str, user: str | None) -> None:
        folder = self.state / id
        (folder / RESET_DUE).unlink(missing_ok=True)
        if user is None:
            (folder / OCCUPANT).unlink(missing_ok=True)
        else:
            atomic_write(folder / OCCUPANT, user.encode())

    async def enter(self, user: str, id: str) -> str | None:
        """`user` gets onto their desktop `id`, the one way onto one shared between users: if another user's work is
        on it, the reset script runs first, so it is not left to `user`, while a user who comes back finds their own.
        Then `user` is the one on it. Why it could not be reset, if it could not: nothing changed, the desktop is not
        to be used, and the next try runs the reset again. The caller holds its lock."""
        spec = await self.store.get(user, id)
        if spec is None or not spec.shared:
            return None
        if self.vms is not None and self.vms.has(id) and not self.vms.started(id):
            return None  # not started: nothing to get onto yet, as connecting it says
        if self.occupant(id) not in (None, user) and (problem := await self._reset(user, spec)) is not None:
            return problem
        self._occupied(id, user)
        return None

    async def share(self, user: str, id: str) -> None:
        """`user` began to share their desktop `id`: what is on it is theirs, and so is a session it has, until they
        leave it."""
        self._occupied(id, user)
        if any(spec.id == id for _, _, spec in self._find()):
            self.hold(id).give(user)

    def unshare(self, id: str) -> None:
        """Desktop `id` is no longer shared: it is its user's alone, with nobody to keep apart on it."""
        self._occupied(id, None)
        self.hold(id).clear()

    async def _reset(self, user: str, spec: DesktopSpec) -> str | None:
        """Run the reset script on shared desktop `spec`, which `user` is getting onto, through its Windows Tools
        host, as the user signed in there, or have a Linux desktop start afresh; why it did not run to its end, if it
        did not, also logged. A virtual
        machine of the pool is started afresh instead: one that was not when its last user left it."""
        if self.vms is not None and self.vms.has(spec.id):
            self.vms.forget(spec.id)
            self.start_vms()
            return self.not_started(spec)
        problem = await self._run_reset(user, spec)
        if problem is not None:
            logger.warning("shared computer %s not reset: %s", spec.id, problem)
        else:
            logger.info("shared computer %s reset", spec.id)
        return problem

    async def _run_reset(self, user: str, spec: DesktopSpec) -> str | None:
        if spec.kind == "x11":  # a Linux desktop puts itself back as its image has it, with no script to run
            return await start_afresh(spec.address)
        if self.reset_script is None:
            return None
        try:
            script = self.reset_script.read_text(encoding="utf-8-sig")
        except OSError as error:
            return f"the reset script cannot be read: {error}"
        if not spec.has_tools:
            return "it has no Windows Tools URL"
        lease = await self._tools(user, spec, ControlFile(self.state / spec.id / CONTROL_FILE))
        if lease is None:
            return "its Windows Tools URL cannot be used"
        signed_in = False
        try:
            await lease.start()  # its session may be locked or disconnected: the host runs commands all the same
            if lease.target is None and spec.kind == "rdp" and not any(each.id == spec.id for _, _, each in self._find()):
                # The host starts as its user signs in to Windows: after a restart nobody has. `user` has the desktop
                # but is not yet the one on it, so no page shows them this session.
                signed_in = True
                await self._sign_in(user, spec, lease)
            if lease.target is None:
                return f"its Windows Tools host: {lease.problem}"
            args = {"command": script, "timeoutMs": RESET_SECONDS * 1000}
            try:
                result = await lease.channel.call("exec.run", lease.target, args, timeout=RESET_SECONDS + 15)
            except HostError as error:
                return f"the reset script got no answer: {error}"
            if result.get("state") in ("timed_out", "cancelled") or result.get("exitCode") or result.get("error"):
                said = (result.get("error") or result.get("output") or "").strip()[-500:]
                return f"the reset script ended {result.get('state')}, exit code {result.get('exitCode')}: {said}"
            return None
        finally:
            await lease.close()
            if signed_in:
                await self.disconnect(spec.id)

    async def _sign_in(self, user: str, spec: DesktopSpec, lease: Lease) -> None:
        """Sign in to `spec` and wait for its Windows Tools host to take the lease, HOST_SECONDS at most."""
        with contextlib.suppress(ComputerError, OSError):
            desktop = await self._open(user, spec, (await self.store.secrets(user, spec.id)).password)
            if not (await wait_connected(desktop)).connected:
                return
            deadline = time.monotonic() + HOST_SECONDS
            while lease.target is None and time.monotonic() < deadline:
                await asyncio.sleep(HOST_POLL_SECONDS)
                await lease.step()

    async def release_all(self, stop: Stopper = lambda run: None) -> int:
        """Release each shared desktop whose hold ended; how many. One left connected that its user is not on, as
        when its lock was busy while it changed hands, is disconnected too."""
        released = 0
        for _, spec in await self.store.shared():
            try:
                released += await self.release(spec.id, stop)
                hold = self.hold(spec.id).stored()
                if (hold is None or self.occupant(spec.id) not in (None, hold.user)) \
                        and any(each.id == spec.id for _, _, each in self._find()):
                    with contextlib.suppress(DesktopBusy), self.lock(spec.id):
                        await self.vacate(spec.id)
            except Exception:  # one desktop's fault must not keep the others held
                logger.warning("could not release shared computer %s", spec.id, exc_info=True)
        self.start_vms()
        return released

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
        for starting in self._starting.values():
            starting.cancel()
        await asyncio.gather(*self._starting.values(), return_exceptions=True)
        for id in list(self._desktops):
            await self._drop(id)
