"""The windows on the screen: how each desktop tells them, and the input held back when they are no longer those the
model saw, though the picture where it goes looks the same."""

import io
from dataclasses import replace
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage
from PIL import Image
from Xlib import X
from Xlib import error as xerror

import computer_use.agent.computer_agent as computer_agent
import computer_use.desktop.executor
from computer_use.computers import Frame, Layout, Window
from computer_use.computers.x11 import X11Computer
from computer_use.native import HostError, screen
from computer_use.native.lease import Lease

from conftest import fixture_png, logged, run_turn, tool_call, use_script

EDITOR, DIALOG = Window(1, (0, 0, 1000, 700)), Window(2, (400, 300, 800, 500))
SEEN = Layout(size=(1280, 800), front=1, focus=11, menu=None, windows=(EDITOR,))
INSIDE, OUTSIDE = [500, 400], [100, 100]  # of the dialog


async def tried(executor, computer, now, action, seen=SEEN, **args):
    """What came of an action once the windows went from `seen` to `now`, the picture staying as it was."""
    computer.windows = seen
    await executor.observe("Start.")
    computer.windows = now
    result = await executor.run(action, args)
    assert result.ok == bool(computer.calls)
    if not result.ok:
        assert result.reason == "screenChanged" and result.frame is not None
        assert result.text.startswith("Not executed: the screen changed since your last screenshot.")
    return result.ok


@pytest.mark.parametrize("now", [
    replace(SEEN, front=2, windows=(DIALOG, EDITOR)),
    replace(SEEN, focus=12),
    replace(SEEN, menu=3),
])
async def test_keys_are_held_back_once_something_else_would_get_them(executor, computer, now):
    assert not await tried(executor, computer, now, "type", text="hello")


async def test_approved_keys_are_held_back_too(executor, computer):
    executor.approve_next()
    assert not await tried(executor, computer, replace(SEEN, front=2), "key", text="enter")


@pytest.mark.parametrize("now, held", [
    (replace(SEEN, windows=(DIALOG, EDITOR)), True),  # opened over the point
    (replace(SEEN, windows=(replace(EDITOR, box=(50, 0, 1050, 700)),)), True),  # the window there moved
    (replace(SEEN, windows=()), True),
    (replace(SEEN, focus=12), False),  # a click goes where it lands, wherever the keyboard is
    (replace(SEEN, windows=(replace(DIALOG, box=(900, 0, 1000, 90)), EDITOR)), False),  # opened elsewhere
])
async def test_a_click_is_held_back_once_another_window_is_under_it(executor, computer, now, held):
    assert await tried(executor, computer, now, "left_click", coordinate=INSIDE) != held


async def test_a_drag_is_held_back_for_either_of_its_ends(executor, computer):
    now = replace(SEEN, windows=(DIALOG, EDITOR))
    assert not await tried(executor, computer, now, "left_click_drag", start_coordinate=OUTSIDE, coordinate=INSIDE)


@pytest.mark.parametrize("seen, now", [
    (None, SEEN), (SEEN, None), (SEEN, replace(SEEN, front=None, focus=None)), (replace(SEEN, front=None, focus=None), SEEN),
])
async def test_what_the_desktop_cannot_tell_holds_nothing_back(executor, computer, seen, now):
    assert await tried(executor, computer, now, "key", seen, text="enter")


async def test_points_are_not_looked_up_in_a_desktop_drawn_at_another_size(executor, computer):
    seen = replace(SEEN, size=(2560, 1600))
    assert await tried(executor, computer, replace(seen, windows=(DIALOG, EDITOR)), "left_click", seen, coordinate=INSIDE)


async def test_an_action_is_checked_against_the_windows_the_one_before_it_left(executor, computer):
    computer.windows = SEEN
    await executor.observe("Start.")

    async def opens_dialog(*_):
        computer.windows = replace(SEEN, front=2, focus=21, windows=(DIALOG, EDITOR))

    computer.press = opens_dialog
    result = await executor.run_batch([("key", {"text": "ctrl+s"}), ("type", {"text": "a.txt"})])
    assert result.ok and computer.calls == [("type_text", "a.txt")]


async def test_a_window_that_opens_while_the_pictures_are_compared_holds_keys_back(executor, computer, monkeypatch):
    pictures = iter([fixture_png("one"), fixture_png("one")])  # shown, then once the text on it moved on
    computer.screen = lambda: next(pictures, fixture_png("TWO " * 20))
    monkeypatch.setattr(computer_use.desktop.executor, "MOVING_WATCH_SECONDS", 0)

    async def same_screen(*_):
        computer.windows = replace(SEEN, front=2)
        return True

    executor.judge = SimpleNamespace(same_screen=same_screen)
    computer.windows = SEEN
    await executor.observe("Start.")
    next(pictures)
    result = await executor.run("key", {"text": "enter"})
    assert result.reason == "screenChanged" and computer.windows.front == 2 and computer.calls == []


async def test_a_window_that_opens_as_the_screen_is_taken_holds_approved_keys_back(executor, computer):
    def screen():
        computer.windows = replace(SEEN, front=2)
        return fixture_png("one")

    computer.windows, computer.screen = SEEN, screen
    await executor.observe("Start.")
    executor.approve_next()
    result = await executor.run("key", {"text": "enter"})
    assert result.reason == "screenChanged" and computer.calls == []


async def test_what_an_action_is_said_to_have_done_is_what_its_screen_shows(executor, computer, monkeypatch):
    monkeypatch.setattr(computer_use.desktop.executor, "SETTLE_SECONDS", 0)
    computer.windows = SEEN
    await executor.observe("Start.")
    after = fixture_png("Opened late")

    async def layout():  # what the key opened draws only while the desktop is asked for its windows
        if computer.calls:
            computer.screen = lambda: after
        return SEEN

    executor.layout = layout
    result = await executor.run("key", {"text": "win"})
    assert result.frame.png == Frame.encode(Image.open(io.BytesIO(after)).convert("RGB")).png
    assert result.changed and "has not changed" not in result.text and executor.unchanged == 0


TOLD = {"screen": {"width": 1280, "height": 800}, "front": 1, "focus": 11, "menu": None,
        "windows": [{"id": 1, "process": 40, "left": 0, "top": 0, "right": 1000, "bottom": 700}]}


class Host:
    def __init__(self, answer, capabilities=("screen.windows",)):
        self.answer, self.capabilities, self.asked = answer, capabilities, 0

    async def call(self, method, target=None, args=None, *, timeout=5):
        if method != "screen.windows":
            return {"target": {"controlEpoch": 1}, "capabilities": list(self.capabilities)}
        self.asked += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    async def tools(self, *, timeout=5):
        return []


async def test_the_windows_host_tells_its_windows(control):
    lease = Lease(Host(TOLD), control)
    assert await screen.layout(lease) is None  # not held yet
    await lease.step()
    assert await screen.layout(lease) == SEEN


@pytest.mark.parametrize("host, asked", [
    (Host(TOLD, ("exec.run",)), 0),  # a host from before it knew
    (Host(HostError("no_reply", "The host did not reply.")), 1),
    (Host({}), 1),
])
async def test_a_host_that_cannot_tell_its_windows_leaves_the_picture_to_decide(control, host, asked):
    lease = Lease(host, control)
    await lease.step()
    assert await screen.layout(lease) is None and host.asked == asked


async def test_a_windows_task_holds_back_keys_for_a_window_its_host_says_went(settings, control, computer, monkeypatch):
    host = Host(TOLD)
    model, _ = use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "type", text="hello")]), AIMessage(content="Stopped."),
    ])

    def begin(_spec, _settings):  # asked for once the first screen is taken: another program comes to the front
        host.answer = TOLD | {"front": 2}
        return model

    monkeypatch.setattr(computer_agent, "build_chat_model", begin)
    result = await run_turn(settings, "write hello", max_steps=5, computer=computer, windows=Lease(host, control))
    [typed] = logged(result, "action")
    assert typed["status"] == "error" and "the screen changed" in typed["result"] and computer.calls == []


class XWindow:
    def __init__(self, id, box=(0, 0, 100, 100), kind=None, shown=True, passes=False, closed=False):
        self.id, self.box, self.kind, self.shown, self.passes, self.closed = id, box, kind, shown, passes, closed

    def get_attributes(self):
        if self.closed:
            raise xerror.BadWindow.__new__(xerror.BadWindow)
        return SimpleNamespace(map_state=X.IsViewable if self.shown else X.IsUnmapped, win_class=X.InputOutput)

    def shape_get_rectangles(self, _kind):
        return SimpleNamespace(rectangles=[] if self.passes else [self.box])

    def get_geometry(self):
        left, top, right, bottom = self.box
        return SimpleNamespace(x=left, y=top, width=right - left - 2, height=bottom - top - 2, border_width=1)

    def get_full_property(self, _name, _type):
        return self.kind and SimpleNamespace(value=[self.kind])


async def test_an_x_display_lists_what_a_click_can_land_on_and_its_open_menu(monkeypatch):
    back_to_front = [
        XWindow(1, EDITOR.box), XWindow(5, shown=False), XWindow(6, closed=True),
        XWindow(2, DIALOG.box, kind="_NET_WM_WINDOW_TYPE_POPUP_MENU"), XWindow(7, (0, 0, 1280, 800), passes=True),
    ]
    root = SimpleNamespace(
        query_tree=lambda: SimpleNamespace(children=back_to_front),
        get_full_property=lambda name, _type: SimpleNamespace(value=[1]) if name == "_NET_ACTIVE_WINDOW" else None,
    )
    display = SimpleNamespace(
        screen=lambda: SimpleNamespace(root=root, width_in_pixels=1280, height_in_pixels=800),
        intern_atom=lambda name: name, get_input_focus=lambda: SimpleNamespace(focus=SimpleNamespace(id=11)),
    )
    computer = X11Computer(":1")
    monkeypatch.setattr(computer, "_lasting", lambda: display)
    assert await computer.layout() == Layout((1280, 800), front=1, focus=11, menu=2, windows=(DIALOG, EDITOR))

    display.get_input_focus = lambda: 1 / 0  # the display went away
    assert await computer.layout() is None
