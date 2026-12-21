"""A pool of virtual machines the deployment offers every user: a fixed number of them, each a computer shared between
users that nobody saved. One program starts them (`command`): given a machine's number, it puts the machine's clean
disk back, starts it, waits until Remote Desktop answers and prints where it is reached. The runtime runs it for a
machine that was never started and again each time a user is done with one (desktops.Desktops.release), so the next
user finds a clean machine already running. Every machine signs in with the one Windows account of the clean disk.

A pool with no Windows account is one of Linux desktops (runtime/linux-desktop) instead: the program prints the X
display of machine N, and the runtime has that desktop start afresh itself (computers.x11.start_afresh).

What the program printed for a machine is kept in the machine's state folder (vm.json) until it is started again; a
machine without it is being started, or could not be: it is listed, and neither taken nor connected to."""

import asyncio
import contextlib
import json
import logging
import os
import re
import signal
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from computer_use.computers.x11 import start_afresh
from computer_use.storage.desktops import DesktopSpec, DesktopStore, Sealer, Secrets

logger = logging.getLogger(__name__)
# Who the pool's machines are saved by: an empty name is no user's id (users.user_id), so they are nobody's to change.
VM_OWNER = ""
VM_ID = re.compile(r"vm-([1-9][0-9]*)")
# What a task names to have one of the pool's machines, whichever the runtime gives it (Desktops.vm_for): no machine's
# id (VM_ID), and no user saves a computer under it.
POOL_ID = "vm"
# The longest the program may take to start one machine: a clean disk that cannot share blocks is copied in full.
START_SECONDS = 600
STARTED_FILE = "vm.json"


@dataclass(frozen=True)
class VmPool:
    command: Path  # the program that starts a machine afresh
    count: int  # how many machines it has: vm-1 to vm-<count>
    state: Path  # the desktops' state folder: a machine keeps where it is reached in its own
    username: str  # the Windows account every machine signs in with; none for Linux desktops
    password: str = field(repr=False)
    domain: str = ""
    sealer: Sealer | None = None  # seals a machine's Windows Tools URL; without one the URL is not kept

    def ids(self) -> list[str]:
        return [f"vm-{number}" for number in range(1, self.count + 1)]

    @property
    def kind(self) -> str:
        """How the machines are reached: over Remote Desktop, or as X displays when they have no Windows account."""
        return "rdp" if self.username else "x11"

    def has(self, id: str) -> bool:
        match = VM_ID.fullmatch(id)
        return match is not None and int(match[1]) <= self.count

    def entry(self) -> DesktopSpec:
        """The pool as one computer, as the agents are offered it in place of its machines."""
        return DesktopSpec(POOL_ID, "Virtual machine", self.kind, "", self.username, self.domain, shared=True)

    def _started(self, id: str) -> dict:
        """What the program printed when it last started machine `id`; empty while it is not started."""
        try:
            return json.loads((self.state / id / STARTED_FILE).read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}

    def started(self, id: str) -> bool:
        return bool(self._started(id))

    def spec(self, id: str) -> DesktopSpec:
        """Machine `id` as a saved computer; its address is empty while it is not started."""
        started = self._started(id)
        return DesktopSpec(id, f"VM {id.removeprefix('vm-')}", self.kind, started.get("address", ""), self.username,
                           self.domain, has_password=self.kind == "rdp", has_tools=bool(started.get("tools_url")), shared=True)

    def secrets(self, id: str) -> Secrets:
        sealed = self._started(id).get("tools_url", "")
        return Secrets(self.password, self.sealer.open(sealed, VM_OWNER, id, "tools_url") if sealed else "")

    def forget(self, id: str) -> None:
        """Machine `id` is to be started afresh: it is not connected to until it has been."""
        (self.state / id / STARTED_FILE).unlink(missing_ok=True)

    async def start(self, id: str) -> str | None:
        """Start machine `id` afresh with the program, given its number; why it did not start, if it did not. The
        program's last line of output is the machine's Remote Desktop address and, after a space, its Windows Tools
        URL if it has one."""
        try:
            process = await asyncio.create_subprocess_exec(
                str(self.command), id.removeprefix("vm-"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as error:
            return f"the program that starts it did not start: {error}"
        try:
            output, _ = await asyncio.wait_for(process.communicate(), START_SECONDS)
        except TimeoutError:
            return f"the program that starts it did not end within {START_SECONDS} s"
        finally:
            if process.returncode is None:  # out of time, or the runtime is closing
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(process.pid, signal.SIGKILL)
        said = output.decode(errors="replace").strip()
        if process.returncode:
            return f"the program that starts it ended with exit code {process.returncode}: {said[-500:]}"
        address, _, tools_url = (said.splitlines() or [""])[-1].strip().partition(" ")
        if not address or not address.isprintable():
            return "the program that starts it printed no address"
        if self.kind == "x11" and (problem := await start_afresh(address)) is not None:
            return problem
        started = {"address": address}
        if tools_url.strip() and self.sealer is None:
            logger.warning("%s has no Windows Tools: set CU_SECRET_KEY to keep its URL", id)
        elif tools_url.strip():
            started["tools_url"] = self.sealer.seal(tools_url.strip(), VM_OWNER, id, "tools_url")
        folder = self.state / id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{STARTED_FILE}.new").write_text(json.dumps(started), encoding="utf-8")
        (folder / f"{STARTED_FILE}.new").replace(folder / STARTED_FILE)
        return None


class VmDesktops:
    """A store in which the pool's machines are computers shared with every user, beside the ones users saved. They
    are the deployment's: what reaches one comes from the pool, not the store, and as they are shared by nobody who
    signs in, no user changes one or saves a computer under its id (storage.desktops.SharedDesktops)."""

    def __init__(self, store: DesktopStore, pool: VmPool):
        self.store = store
        self.pool = pool

    async def list(self, user: str) -> list[DesktopSpec]:
        return await self.store.list(user)

    async def get(self, user: str, id: str) -> DesktopSpec | None:
        return await self.store.get(user, id)

    async def save(self, user: str, spec: DesktopSpec, secrets: Secrets = Secrets()) -> DesktopSpec:
        if spec.id == POOL_ID:
            raise ValueError(f"the id {POOL_ID} names the deployment's virtual machines: save this computer under another")
        return await self.store.save(user, spec, secrets)

    async def secrets(self, user: str, id: str) -> Secrets:
        if self.pool.has(id) and (user == VM_OWNER or await self.store.get(user, id) is None):
            return self.pool.secrets(id)
        return await self.store.secrets(user, id)

    async def delete(self, user: str, id: str) -> bool:
        return await self.store.delete(user, id)

    async def shared(self) -> list[tuple[str, DesktopSpec]]:
        return await self.store.shared() + [(VM_OWNER, self.pool.spec(id)) for id in self.pool.ids()]

    async def owners(self, id: str) -> list[str]:
        return await self.store.owners(id) + ([VM_OWNER] if self.pool.has(id) else [])
