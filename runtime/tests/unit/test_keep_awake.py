import asyncio
import contextlib
from types import SimpleNamespace

import pytest

from computer_use.computers import ComputerError, Status
from computer_use.desktop.control import ControlState
from computer_use.desktop.keepawake import KeepAwake


class FakeComputer:
    def __init__(self, connected=True, at=(100, 50), fail=False):
        self.connected, self.at, self.fail = connected, at, fail
        self.moves: list[tuple[int, int]] = []

    async def status(self):
        return Status(self.connected, "RDP session: connected" if self.connected else "RDP session: down")

    async def cursor_position(self):
        if self.fail:
            raise ComputerError("no session")
        return self.at

    async def move(self, point, settle=True):
        assert settle is False
        self.moves.append(point)


class FakeControl:
    def __init__(self, owner="agent"):
        self.owner = owner
        self.held = False

    @contextlib.asynccontextmanager
    async def locked(self):
        self.held = True
        try:
            yield ControlState(self.owner, 0.0)
        finally:
            self.held = False


def desktop(computer, control=None, os="windows", name="PC"):
    return SimpleNamespace(computer=computer, control=control or FakeControl(), os=os, spec=SimpleNamespace(name=name))


def keep(*desktops, seconds=60, busy=lambda desktop: False):
    async def connected():
        return list(desktops)
    return KeepAwake(connected, seconds, busy)


async def test_an_idle_desktop_gets_a_nudge_there_and_back():
    computer = FakeComputer(at=(100, 50))
    assert await keep().nudge(desktop(computer))
    assert computer.moves == [(99, 50), (100, 50)]


async def test_a_pointer_at_the_left_edge_moves_right_instead():
    computer = FakeComputer(at=(0, 7))
    await keep().nudge(desktop(computer))
    assert computer.moves == [(1, 7), (0, 7)]


@pytest.mark.parametrize("computer, control, busy", [
    (FakeComputer(), FakeControl(), True),  # a run has the desktop
    (FakeComputer(), FakeControl("user"), False),  # the user has taken over
    (FakeComputer(connected=False), FakeControl(), False),  # no RDP session
])
async def test_no_nudge_unless_idle_connected_and_the_agents(computer, control, busy):
    assert not await keep(busy=lambda each: busy).nudge(desktop(computer, control))
    assert computer.moves == []


async def test_a_failed_nudge_is_reported_not_raised():
    computer = FakeComputer(fail=True)
    assert not await keep().nudge(desktop(computer))


async def test_the_nudge_holds_the_control_lock():
    control = FakeControl()
    seen = []

    class Watching(FakeComputer):
        async def move(self, point, settle=True):
            seen.append(control.held)

    await keep().nudge(desktop(Watching(), control))
    assert seen == [True, True]


async def test_the_loop_keeps_nudging_and_stops_on_close():
    computer = FakeComputer()
    awake = keep(desktop(computer), seconds=0.01)
    awake.start()
    await asyncio.sleep(0.1)
    await awake.close()
    count = len(computer.moves)
    assert count >= 4
    await asyncio.sleep(0.05)
    assert len(computer.moves) == count


async def test_each_idle_windows_desktop_is_nudged_and_linux_ones_are_not():
    first, second, linux, held = FakeComputer(), FakeComputer(), FakeComputer(), FakeComputer()
    awake = keep(desktop(first, name="a"), desktop(second, name="b"), desktop(linux, os="linux"),
                 desktop(held, name="held"), busy=lambda each: each.spec.name == "held")
    assert await awake.nudge_all() == 2
    assert first.moves and second.moves and not linux.moves and not held.moves
