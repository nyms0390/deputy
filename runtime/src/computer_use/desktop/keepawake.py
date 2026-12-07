"""Keeps Windows from locking an idle session: a one-pixel pointer nudge, there and back, every so often.

Windows locks after a while without input, and the agent will not type the password back (prompts: passwords are the
user's). Input over RDP counts as activity, so a nudge while the desktop sits idle keeps the session open, the way
RPA tools keep their robots' machines awake. A pointer nudge, not a key: on a Chinese Windows, Shift alone switches
the input method, and any key may reach whatever has focus.

It stays out of the way: no nudge while a run has the desktop (its own input keeps the session awake), while the user
has taken over, or while the RDP session is down."""

import asyncio
import contextlib
import logging
from collections.abc import Callable

from computer_use.computers import Computer, ComputerError
from computer_use.desktop.control import Control

logger = logging.getLogger(__name__)


class KeepAwake:
    def __init__(self, computer: Computer, control: Control, seconds: float, busy: Callable[[], bool]):
        self.computer = computer
        self.control = control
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
                await self.nudge()
            except Exception:  # a failed nudge is retried next time; it must not end the loop
                logger.warning("Keep-awake nudge failed", exc_info=True)

    async def nudge(self) -> bool:
        """Move the pointer one pixel and back, if the desktop is idle and the agent's; whether it did."""
        if self.busy() or not (await self.computer.status()).connected:
            return False
        # Held across the nudge, so a handover waits for it and a run's action cannot land in between.
        async with self.control.locked() as state:
            if not state.allows_input("agent"):
                return False
            try:
                x, y = await self.computer.cursor_position()
                await self.computer.move((x + 1 if x == 0 else x - 1, y), settle=False)
                await self.computer.move((x, y), settle=False)
            except ComputerError as error:
                logger.info("Keep-awake nudge not sent: %s", error)
                return False
        return True
