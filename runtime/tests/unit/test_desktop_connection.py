"""Desktop control goes back to the agent only on a desktop that answers."""

import httpx
import pytest

from computer_use.computers import ComputerError, Status
from computer_use.desktop.control import ControlSyncError, hand_over
from computer_use.server import create_app
from conftest import desktops_of


async def test_return_refuses_a_disconnected_desktop(control, computer):
    control.write("user", "taken over by user")

    async def disconnected():
        return Status(False, "disconnected")

    computer.status = disconnected
    with pytest.raises(ControlSyncError, match="Reconnect"):
        await hand_over(control, computer, "agent", "returned by user")
    assert control.read().owner == "user"


async def test_http_return_requires_a_fresh_desktop_observation(settings, computer):
    app = create_app(settings, 10, desktops_of(computer, settings))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        await client.post("/api/desktops/test/control", json={"owner": "user"})
        observed = []
        screenshot = computer.screenshot

        async def unavailable():
            raise ComputerError("capture failed")

        computer.screenshot = unavailable
        failed = await client.post("/api/desktops/test/control", json={"owner": "agent"})
        assert failed.status_code == 503
        assert (await client.get("/api/status")).json()["desktops"][0]["control"]["owner"] == "user"

        async def capture():
            observed.append(True)
            return await screenshot()

        computer.screenshot = capture
        returned = await client.post("/api/desktops/test/control", json={"owner": "agent"})
        assert returned.status_code == 200 and returned.json()["owner"] == "agent" and observed == [True]
