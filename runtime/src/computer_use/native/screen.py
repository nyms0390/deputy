"""The windows on a Windows desktop's screen, as its host tells them: its picture alone does not say which window a
click or a key goes to."""

from computer_use.computers import Layout, Window
from computer_use.native import HostError
from computer_use.native.lease import Lease

# Asked around every action. The host answers in milliseconds unless something else runs there, and the action goes
# on without it.
LAYOUT_SECONDS = 2.0


async def layout(lease: Lease) -> Layout | None:
    """None when the host cannot be asked now, or is too old to know."""
    if lease.target is None or "screen.windows" not in lease.capabilities:
        return None
    try:
        told = await lease.channel.call("screen.windows", lease.target, timeout=LAYOUT_SECONDS)
        return Layout(
            size=(told["screen"]["width"], told["screen"]["height"]),
            front=told["front"], focus=told["focus"], menu=told["menu"],
            windows=tuple(
                Window(each["id"], (each["left"], each["top"], each["right"], each["bottom"])) for each in told["windows"]
            ),
        )
    except (HostError, KeyError, TypeError):
        return None
