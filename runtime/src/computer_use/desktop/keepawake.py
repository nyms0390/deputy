"""Keeps Windows from locking an idle session: a one-pixel pointer nudge, there and back, every so often, on each
connected Windows desktop.

Windows locks after a while without input, and the agent will not type the password back (prompts: passwords are the
user's). Input over RDP counts as activity, so a nudge while the desktop sits idle keeps the session open, the way
RPA tools keep their robots' machines awake. A pointer nudge, not a key: on a Chinese Windows, Shift alone switches
the input method, and any key may reach whatever has focus.

It stays out of the way: no nudge on a desktop while a run has it (its own input keeps the session awake), while the
user has taken it over, or while its RDP session is down. A Linux desktop (an X display) does not lock, so it gets
none."""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Sequence

from computer_use.computers import ComputerError
from computer_use.desktops import Desktop

logger = logging.getLogger(__name__)


class KeepAwake:
    def __init__(self, desktops: Callable[[], Awaitable[Sequence[Desktop]]], seconds: float,
                 busy: Callable[[Desktop], bool]):
        self.desktops = desktops  # the connected desktops
        self.seconds = seconds
        self.busy = busy  # whether a run has the desktop, in this server or another sharing it
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="keep-awake")

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.seconds)
            try:
                await self.nudge_all()
            except Exception:  # a failed round is retried next time; it must not end the loop
                logger.warning("Keep-awake nudge failed", exc_info=True)

    async def nudge_all(self) -> int:
        """Nudge each connected Windows desktop that is idle and the agent's, side by side; how many it nudged."""
        windows = [desktop for desktop in await self.desktops() if desktop.os == "windows"]
        return sum(await asyncio.gather(*(self.nudge(desktop) for desktop in windows)))

    async def nudge(self, desktop: Desktop) -> bool:
        """Move the pointer one pixel and back, if the desktop is idle and the agent's; whether it did."""
        computer = desktop.computer
        if self.busy(desktop) or not (await computer.status()).connected:
            return False
        # Held across the nudge, so a handover waits for it and a run's action cannot land in between.
        async with desktop.control.locked() as state:
            if not state.allows_input("agent"):
                return False
            try:
                x, y = await computer.cursor_position()
                await computer.move((x + 1 if x == 0 else x - 1, y), settle=False)
                await computer.move((x, y), settle=False)
            except ComputerError as error:
                logger.info("Keep-awake nudge on %s not sent: %s", desktop.spec.name, error)
                return False
        return True
