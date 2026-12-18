"""Releases the computers shared between users whose hold ended (desktop.control.HoldFile), every so often: a user who
left one idle, or whose time with it ran out, no longer keeps its RDP session, and the next user starts from a
disconnected computer (Desktops.release). It also has the pool's virtual machines started (Desktops.start_vms): at the
start, and again after one failed to."""

import asyncio
import contextlib
import logging

from computer_use.desktops import Desktops, Stopper

logger = logging.getLogger(__name__)
# How often ended holds are looked for: a released computer is free this much later at most.
RELEASE_SECONDS = 30.0


class Releaser:
    def __init__(self, desktops: Desktops, stop: Stopper, seconds: float = RELEASE_SECONDS):
        self.desktops = desktops
        self.stop = stop  # how to stop a task whose user's time with its computer ran out, if it runs here
        self.seconds = seconds
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self.desktops.start_vms()  # the pool's machines that are not started yet
        self._task = asyncio.create_task(self._loop(), name="release-shared")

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
                await self.desktops.release_all(self.stop)
            except Exception:  # e.g. the store is down: tried again next time
                logger.warning("releasing shared computers failed", exc_info=True)
