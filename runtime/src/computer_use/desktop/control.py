"""Cross-process desktop ownership, run locks and pending approvals.

Agent and live-view input obey the same control file. Ownership changes between
actions under ControlFile.locked, then releases held keys and buttons. Only the
user returns control to the agent.

Each desktop has its own (desktops.py). Its RunLock allows one task on it across
all processes, such as the web page's server and the eval's (eval/README.md). Its
ApprovalFile holds one pending step for the user to answer, from the web page or
the command line. A desktop shared between users also has a HoldFile: the user who
has it between their tasks, until they leave it idle."""

import asyncio
import contextlib
import fcntl
import json
import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Literal, Protocol, TextIO

from computer_use.computers import Computer, ComputerError
from computer_use.files.local import atomic_write

Owner = Literal["agent", "user"]
Decision = Literal["approve", "reject"]
POLL_SECONDS = 1.0
# How often a wait for the user's approval looks for their answer: the approved step goes out this soon after.
APPROVAL_POLL_SECONDS = 0.25
# How often a wait for the control lock tries again; an action holds it for a second or so, a held key up to 10 s.
LOCK_POLL_SECONDS = 0.01

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ControlState:
    owner: Owner
    since: float
    reason: str = ""

    def allows_input(self, owner: Owner) -> bool:
        return self.owner == owner


class Control(Protocol):
    def read(self) -> ControlState: ...
    def write(self, owner: Owner, reason: str = "") -> ControlState: ...
    def locked(self) -> AbstractAsyncContextManager[ControlState]: ...
    async def wait_for_agent(self) -> float | None: ...


class ControlSyncError(ComputerError):
    """The desktop cannot be observed, so control is not returned to the agent."""


class ControlFile:
    """Who has the desktop, in a file so every server sharing it sees the same owner."""

    def __init__(self, path: Path):
        self.path = path

    def read(self) -> ControlState:
        try:
            return ControlState(**json.loads(self.path.read_text()))
        except FileNotFoundError:  # never switched: the agent's since the start of time
            return ControlState("agent", 0.0)

    def write(self, owner: Owner, reason: str = "") -> ControlState:
        state = ControlState(owner, time.time(), reason)
        atomic_write(self.path, json.dumps({"owner": owner, "since": state.since, "reason": reason}).encode())
        return state

    @contextlib.asynccontextmanager
    async def locked(self) -> AsyncIterator[ControlState]:
        """Who has control, kept so until the block ends, across processes: the agent sends an action inside it,
        and a handover waits until that action is sent."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as file:  # closing it lets go of the lock
            while True:
                try:
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:  # waited for here, so the event loop keeps running and a stop gets through
                    await asyncio.sleep(LOCK_POLL_SECONDS)
            yield self.read()

    async def wait_for_agent(self) -> float | None:
        """Wait until the agent has the desktop; how long since the user took it, or None if the agent had it."""
        state = self.read()
        if state.allows_input("agent"):
            return None
        while not self.read().allows_input("agent"):
            await asyncio.sleep(POLL_SECONDS)
        return time.time() - state.since


@dataclass(frozen=True)
class Approval:
    """A step the gate asks the user to approve (middleware.approvals), and their answer once they give it. `id` is
    this one asking's own, so an answer can only ever approve the step it was given for, not another step of the same
    call nor a later one. Nothing in it is the working agent's account of the step, and each thing it tells is a
    field of its own, for a client to word."""

    id: str
    run: str
    tool: str
    consequence: str  # what the step is, in words, from what code gathered
    screenshot: str | None  # the screen as the agent was last given it, the step's target marked: a file of the run
    since: float
    decision: Decision | None = None
    note: str = ""
    by: str = ""  # where they answered: "web" or "cli"
    call: str = ""  # the tool call it is a step of
    part: int | None = None  # its number among a batch's actions
    why: str = ""  # why it waits for them: code's reason, the rule that kept it from the reviewer's pass, or the review's error
    said: str = ""  # the reviewer's sentence on what the step does, when the reviewer read it
    read: str = ""  # what the runtime read off the computer about it
    text: str = ""  # the text the step carries: a command, or what it types or fills in
    entry: dict | None = None  # the allow entry an answer of "always" saves (allow.FIELDS); None when it has none
    keeps: list[str] = field(default_factory=list)  # where "always" can keep `entry`: "user", "project"
    # For a step that removes or replaces files: {"listed", "count", "files": [{"path", "older", "named"}]}.
    files: dict | None = None
    always: str = ""  # with an approval: keep `entry` in the "user"'s allow list or the "project"'s


class ApprovalFile:
    """A desktop's step waiting for the user's approval, at most one: one task has the desktop and runs one tool call at
    a time. A file in the data directory, like control, so every server sharing the desktop sees the same one."""

    def __init__(self, path: Path):
        self.path = path

    def read(self) -> Approval | None:
        try:
            return Approval(**json.loads(self.path.read_text()))
        except (FileNotFoundError, ValueError, TypeError):
            return None

    def ask(self, approval: Approval) -> None:
        atomic_write(self.path, json.dumps(asdict(approval)).encode())

    def pending(self, run: str | None) -> Approval | None:
        """The step awaiting an answer, if it belongs to `run`, the one that has the desktop: a run that crashed while
        asking leaves its file behind, and no answer can reach it."""
        approval = self.read()
        if approval is None or approval.decision is not None or approval.run != run:
            return None
        return approval

    def decide(self, id: str, decision: Decision, note: str = "", by: str = "", always: str = "") -> bool:
        """Answer the step `id` once; False when it is not the one awaiting an answer, or already has one."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as file:  # the web page and the command line may answer at once
            fcntl.flock(file, fcntl.LOCK_EX)
            approval = self.read()
            if approval is None or approval.id != id or approval.decision is not None:
                return False
            self.ask(replace(approval, decision=decision, note=note, by=by, always=always))
            return True

    def clear(self, id: str) -> None:
        approval = self.read()
        if approval is not None and approval.id == id:
            self.path.unlink(missing_ok=True)

    async def wait(self, id: str, control: Control) -> Approval | None:
        """Block until the user answers the step `id`; None if they take the desktop instead, which answers it too.
        Nothing but an answer approves: no answer waits for ever, and a request gone missing reads as a rejection."""
        while True:
            if control.read().owner == "user":
                return None
            approval = self.read()
            if approval is None or approval.id != id:
                return Approval(id, "", "", "", None, time.time(), "reject")
            if approval.decision is not None:
                return approval
            await asyncio.sleep(APPROVAL_POLL_SECONDS)


# How long a shared desktop stays its user's after they last used it. Long enough to read a task's result and send
# the next message; a guess, not yet measured against real use.
HOLD_IDLE_SECONDS = 15 * 60
# A hold this fresh is not written again: the live view asks often.
HOLD_FRESH_SECONDS = 60


@dataclass(frozen=True)
class Hold:
    user: str
    since: float  # when they took the desktop
    active: float  # when they last used it
    name: str = ""  # who they signed in as, once a request of theirs said: what the user who saved it is shown

    @property
    def until(self) -> float:
        return self.active + HOLD_IDLE_SECONDS


# The user an ended hold stands for until the desktop is released: nobody may take it meanwhile.
RELEASING = ""


class HoldFile:
    """Which user has a shared desktop, tasks or none: taken by using it, kept by using it again and while a task
    runs on it (`lock`). It ends once they leave it idle for HOLD_IDLE_SECONDS, or once `limit` seconds have passed
    since they took it (0: no limit), task or not. An ended hold stays in the file until the desktop is released
    (Desktops.release: disconnected), and nobody takes the desktop meanwhile; disconnecting releases it too. Who has
    it says nothing of whose work is on it: that is Desktops.occupant, set as a user gets onto it.
    A file like control, so every server sees the same."""

    def __init__(self, path: Path, lock: "RunLock", limit: float = 0):
        self.path = path
        self.lock = lock
        self.limit = limit

    def stored(self) -> Hold | None:
        """The hold in the file, live or ended."""
        try:
            return Hold(**json.loads(self.path.read_text()))
        except (FileNotFoundError, ValueError, TypeError):
            return None

    def _over(self, hold: Hold, now: float) -> bool:
        return (bool(self.limit) and now >= hold.since + self.limit
                or now >= hold.until and self.lock.holder() is None)

    def read(self) -> Hold | None:
        """Who has the desktop now; None when nobody does, or their hold ended."""
        hold = self.stored()
        return None if hold is None or self._over(hold, time.time()) else hold

    def ended(self) -> Hold | None:
        """The hold that ended and awaits the desktop's release, if one does."""
        hold = self.stored()
        return hold if hold is not None and self._over(hold, time.time()) else None

    def take(self, user: str, name: str = "") -> Hold:
        """`user` uses the desktop: it is theirs from now, or still; `name` is who they signed in as, if known.
        Returns the hold that stands, which is another user's when they have it, or RELEASING's while an ended hold
        awaits release: an ended hold is never taken up again, not even by its own user."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as file:  # two users may reach for a free desktop at once
            fcntl.flock(file, fcntl.LOCK_EX)
            hold, now = self.stored(), time.time()
            if hold is not None and self._over(hold, now):
                return replace(hold, user=RELEASING)
            if hold is not None and (hold.user != user or now - hold.active < HOLD_FRESH_SECONDS
                                     and name in ("", hold.name)):
                return hold
            hold = Hold(user, hold.since if hold else now, now, name or (hold.name if hold else ""))
            atomic_write(self.path, json.dumps(asdict(hold)).encode())
            return hold

    def give(self, user: str, name: str = "") -> Hold:
        """The desktop is `user`'s from now, whoever had it: the user who saved it takes it back."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            now = time.time()
            hold = Hold(user, now, now, name)
            atomic_write(self.path, json.dumps(asdict(hold)).encode())
            return hold

    def end(self) -> None:
        """End the hold now, whoever has it; the desktop is free once released. Its user disconnected it."""
        hold = self.stored()
        if hold is not None:
            atomic_write(self.path, json.dumps(asdict(replace(hold, since=0.0, active=0.0))).encode())

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


async def hand_over(control: Control, computer: Computer, owner: Owner, reason: str) -> ControlState:
    """Give the desktop to owner once the action in flight is sent, then let go of every key and button still down:
    after a takeover the agent sends nothing more, and neither side keeps what the other held down."""
    async with control.locked() as current:
        if owner == "user" and current.owner == "user":
            return current
        if owner == "agent":
            try:
                status = await computer.status()
                if status.connected:
                    await computer.screenshot()
            except ComputerError as error:
                raise ControlSyncError("Observe the desktop successfully before returning desktop control.") from error
            if not status.connected:
                raise ControlSyncError("Reconnect the desktop before returning desktop control.")
        control.write(owner, reason)
        await let_go(computer)
    return control.read()


async def release_input(control: Control, computer: Computer, owner: Owner) -> None:
    """Let go of every key and button still down while owner has the desktop: what a run left down when it ends, or
    what the user held when the live view closed."""
    async with control.locked() as state:
        if state.owner == owner:
            await let_go(computer)


async def let_go(computer: Computer) -> None:
    try:
        await computer.release_all()
    except ComputerError as error:  # e.g. the display is gone: nothing is held there, and control changes anyway
        logger.warning("could not let go of held keys and buttons: %s", error)


class DesktopBusy(RuntimeError):
    """Another run has the desktop: `run` is its id, None while it is starting; `since` when it took it, if known."""

    def __init__(self, run: str | None, since: float | None = None):
        super().__init__(f"another run has the desktop: {run or 'one that is starting'}")
        self.run = run
        self.since = since


class RunLock:
    """Cross-process lock held only while a run uses the desktop.

    The kernel releases it on process exit, including crashes. The file records the
    run and PID so other processes can show which run has the desktop, and tell a crashed holder's file apart."""

    def __init__(self, path: Path):
        self.path = path
        self._file: TextIO | None = None
        self._since = 0.0  # when it was taken

    @property
    def held(self) -> bool:
        return self._file is not None

    def acquire(self, run: str | None = None) -> None:
        """Take the desktop for run (named later, with `name`, when its log does not exist yet), or raise DesktopBusy
        naming the run that has it."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        file = open(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644), "r+", encoding="utf-8")
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            file.close()
            holder = self.holder()
            raise DesktopBusy(*(holder.get("run"), holder.get("since")) if holder else (None,)) from None
        self._file = file
        self._since = time.time()
        self._write({"run": run, "pid": os.getpid(), "since": self._since} if run else
                    {"pid": os.getpid(), "since": self._since})

    def release(self) -> None:
        self._file.truncate(0)
        self._file.close()  # closing it lets go of the lock
        self._file = None

    def __enter__(self) -> "RunLock":
        self.acquire()
        return self

    def __exit__(self, *error) -> None:
        self.release()

    def name(self, run: str) -> None:
        self._write({"run": run, "pid": os.getpid(), "since": self._since})

    def _write(self, holder: dict) -> None:
        self._file.seek(0)
        self._file.truncate()
        self._file.write(json.dumps(holder))
        self._file.flush()

    def holder(self) -> dict | None:
        """The run that has the desktop, as {"run", "pid", "since"} ("run" missing while it starts), or None when it is
        free.
        Reads the file without taking the lock, so asking never makes a run that is starting find the desktop busy.
        A write empties the file before it fills it, so an empty read is tried once more."""
        for _ in range(2):
            try:
                text = self.path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return None
            if text:
                break
        try:
            holder = json.loads(text or "null")
        except ValueError:
            return None
        return holder if isinstance(holder, dict) and _running(holder.get("pid")) else None


def _running(pid) -> bool:
    """Whether a process is still running: the file of a run that crashed still names it."""
    if not isinstance(pid, int):
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:  # another user's process
        return True
    except (OSError, OverflowError):
        return False
    return True
