"""The elements of the window in front: how a Linux desktop reads them, and what the model gets of them."""

import importlib.util
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import AIMessage

from computer_use.computers.linux_desktop import DesktopSocket, LinuxElements
from computer_use.desktop.elements import MOST_ELEMENTS, MOST_SECONDS, PAGE_CHARACTERS, report
from computer_use.native import HostError
from computer_use.native.execution import WindowsElements
from computer_use.native.lease import Lease
from computer_use.tools.elements import element_tools

from conftest import logged, run_turn, tool_call, use_script

SCREEN = (1280, 800)


def element(depth, role, name="", value=None, box=(100, 100, 200, 120), states=()):
    left, top, right, bottom = box
    return {"depth": depth, "role": role, "name": name, "value": value, "left": left, "top": top, "right": right,
            "bottom": bottom, "states": list(states)}


def told(*elements, cut=None, size=SCREEN):
    return {"screen": {"width": size[0], "height": size[1]}, "elements": list(elements), "cut": cut}


FORM = told(
    element(0, "window", "Order", box=(0, 0, 400, 300)),
    element(1, "group"),
    element(2, "edit", "City", "Taipei", states=["focused"]),
    element(2, "button", box=(300, 280, 340, 300), states=["disabled"]),
    element(1, "scrollbar", value="0"),
    element(1, "document", "Terms", "First line\nSecond line", box=(-100, 0, 100, 40)),
    element(1, "listitem", "Far down", box=(0, 900, 50, 920), states=["offscreen"]),
)


def test_elements_are_listed_inside_what_holds_them_with_their_center_on_the_screen():
    assert report(FORM, SCREEN) == """\
window "Order" (200, 150)
  edit "City" = "Taipei" (150, 110) [focused]
  button (320, 290) [disabled]
  document "Terms" (50, 20)
    | First line
    | Second line
  listitem "Far down" [offscreen]"""


def test_find_lists_what_has_the_text_and_of_a_long_text_the_lines_with_it():
    assert report(FORM, SCREEN, "taipei") == 'edit "City" = "Taipei" (150, 110) [focused]'
    assert report(FORM, SCREEN, "SECOND") == 'document "Terms" (50, 20)\n  | Second line'
    assert report(FORM, SCREEN, "Paris") == 'No element has "Paris" in it.'


def test_pages_join_to_the_whole_and_each_says_where_the_next_begins():
    lines = "\n".join(f"line {number} " + "x" * 50 for number in range(600))
    window = told(element(0, "document", "Log", lines))
    pages, offset = [], 0
    while True:
        first, _, rest = report(window, SCREEN, offset=offset).partition("\n")
        more = first.startswith("Characters ")
        pages.append(rest if more else f"{first}\n{rest}")
        assert len(pages[-1]) <= PAGE_CHARACTERS
        if not more:
            break
        offset = int(first.rpartition(" ")[2].rstrip("."))
    assert len(pages) == 4
    assert [line.removeprefix("  | ") for line in "\n".join(pages).splitlines()[1:]] == lines.splitlines()
    assert report(window, SCREEN, offset=10**6).startswith("Nothing from offset 1000000 on")


def test_a_line_longer_than_a_page_is_read_on_too():
    window = told(element(0, "edit", "Token", "x" * (PAGE_CHARACTERS * 2)))
    first, second = report(window, SCREEN), report(window, SCREEN, offset=PAGE_CHARACTERS)
    assert f"more from offset {PAGE_CHARACTERS}." in first and f"more from offset {PAGE_CHARACTERS * 2}." in second


def test_what_was_not_read_and_places_of_another_size_are_said():
    assert report(told(), SCREEN) == "The window that was read tells of no elements."
    assert report(told(cut="unanswered"), SCREEN) == "No elements were read: the program does not answer."
    assert report(told(element(0, "button", "Save"), cut="time"), SCREEN) == (
        'Not all elements were read, only 1: reading them took too long.\nbutton "Save" (150, 110)')
    assert report(told(element(0, "button", "Save"), size=(2560, 1600)), SCREEN) == (
        'No places: the computer\'s screen is 2560x1600, the screenshot 1280x800.\nbutton "Save"')


def linux(monkeypatch, answer) -> LinuxElements:
    client = lambda _self, timeout: httpx.AsyncClient(  # noqa: E731
        transport=httpx.MockTransport(answer), base_url="http://desktop", timeout=timeout)
    monkeypatch.setattr(DesktopSocket, "client", client)
    return LinuxElements(DesktopSocket(":5"))


async def read_ui(executor, elements, **args):
    [tool] = element_tools(executor, elements)
    return await tool.ainvoke({"type": "tool_call", "id": "c1", "name": "read_ui", "args": args})


async def test_reading_a_linux_desktop_asks_its_server_and_only_while_the_agent_has_it(executor, control, monkeypatch):
    asked = []

    def answer(request):
        asked.append((request.method, request.url.path))
        return httpx.Response(200, json=FORM)

    elements = linux(monkeypatch, answer)
    result = await read_ui(executor, elements, find="city")
    assert result.status == "success" and result.content == 'edit "City" = "Taipei" (150, 110) [focused]'
    assert asked == [("POST", "/elements")] and not executor.unshown
    control.write("user", "took over")
    held = await read_ui(executor, elements)
    assert held.status == "error" and "the user has control" in held.content and len(asked) == 1


@pytest.mark.parametrize("status, body, why", [
    (404, None, "the computer answered HTTP 404"), (400, {"error": "no display"}, "the computer answered: no display"),
])
async def test_a_linux_desktop_that_cannot_read_them_says_why(executor, monkeypatch, status, body, why):
    result = await read_ui(executor, linux(monkeypatch, lambda _: httpx.Response(status, json=body)))
    assert result.status == "error" and result.content == f"Not read: {why}."


class Host:
    def __init__(self, answer, capabilities):
        self.answer, self.capabilities = answer, capabilities

    async def call(self, method, target=None, args=None, *, timeout=5):
        if method != "screen.elements":
            return {"target": {"controlEpoch": 1}, "capabilities": self.capabilities}
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    async def tools(self, *, timeout=5):
        return []


@pytest.mark.parametrize("answer, why", [
    (HostError("screen_error", "Access is denied."), "Access is denied"),
    (told(cut="stopped"), "the desktop changed hands"),
])
async def test_a_windows_host_that_cannot_read_them_says_why(executor, control, answer, why):
    lease = Lease(Host(answer, ["screen.elements"]), control)
    unheld = await read_ui(executor, WindowsElements(lease))
    assert unheld.content == "Not read: Windows tools are unavailable right now (not started yet)."
    await lease.step()
    result = await read_ui(executor, WindowsElements(lease))
    assert result.status == "error" and result.content == f"Not read: {why}."


@pytest.mark.parametrize("capabilities, offered", [(["exec.run", "screen.elements"], True), (["exec.run"], False)])
async def test_a_windows_task_can_read_them_when_its_host_can(settings, control, computer, monkeypatch, capabilities, offered):
    model, _ = use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "read_ui")] if offered else []), AIMessage(content="Taipei."),
    ])
    result = await run_turn(settings, "which city?", max_steps=5, computer=computer,
                            windows=Lease(Host(FORM, capabilities), control))
    read = [event for event in logged(result, "action") if event["tool"] == "read_ui"]
    assert len(read) == offered
    if offered:
        assert read[0]["status"] == "success" and '"City" = "Taipei"' in read[0]["result"]


class Gone(Exception):
    pass


class Node:
    """An element as AT-SPI gives it, answered by the program it is in."""

    def __init__(self, role, name="", *children, states=("SHOWING", "VISIBLE", "SENSITIVE"), box=(0, 0, 10, 10), text=None,
                 amount=None, process=None):
        self.role, self.name, self.children = role, name, children
        self.states, self.box, self.text, self.amount, self.process = states, box, text, amount, process

    def get_process_id(self):
        return self.process

    def get_child_count(self):
        return len(self.children)

    def get_child_at_index(self, number):
        if isinstance(self.children[number], Exception):
            raise self.children[number]
        return self.children[number]

    def get_state_set(self):
        return SimpleNamespace(contains=self.states.__contains__)

    def get_role(self):
        return self.role

    get_role_name = get_role

    def get_name(self):
        return self.name

    def get_component_iface(self):
        return self

    def get_extents(self, _kind):
        return SimpleNamespace(**dict(zip(("x", "y", "width", "height"), self.box)))

    def get_text_iface(self):
        return self.text

    def get_value_iface(self):
        return self.amount


class States:
    def __getattr__(self, name):
        return name


ATSPI = SimpleNamespace(
    StateType=States(), Role=SimpleNamespace(WINDOW="window", MENU="menu"), CoordType=SimpleNamespace(SCREEN=0),
    Text=SimpleNamespace(get_character_count=len, get_text=lambda text, start, end: text[start:end]),
    Value=SimpleNamespace(get_current_value=float),
)
SHOWN = ("SHOWING", "VISIBLE", "SENSITIVE")


@pytest.fixture(scope="module")
def serve():
    spec = importlib.util.spec_from_file_location("serve", Path(__file__).parents[2] / "linux-desktop" / "serve.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def desktop(*inside, menu=None, front=SHOWN):
    """One program with its window in front, a second one and an open menu, beside another program."""
    menu = menu or Node("window", "", Node("menu item", "Copy"))
    return Node("desktop frame", "", Node("application", "other", Node("frame", "Front"), process=7), Node(
        "application", "app", Node("frame", "Second"), Node("frame", "Front", *inside, states=front), menu, process=8,
    ))


def read(serve, inside, **more):
    return serve.Reading(ATSPI, Gone).of(desktop(*inside, **more), 8, "Front")


def test_a_linux_desktop_reads_the_front_window_after_its_open_menu(serve):
    closed = Node("menu item", "Quit", states=("VISIBLE", "SENSITIVE"), box=(-2**31, -2**31, 1, 1))
    elements, cut = read(serve, [
        Node("menu", "File", closed),
        Node("text", "", states=(*SHOWN, "EDITABLE", "FOCUSED"), box=(5, 6, 20, 10), text="a\ufffcb.txt"),
        Node("password text", "Secret", text="hunter2"),
        Gone(),
        Node("check box", "Keep", states=(*SHOWN, "CHECKED")),
        Node("check box", "Some", states=(*SHOWN, "INDETERMINATE")),
        Node("list item", "Later", states=("VISIBLE", "ENABLED"), box=(0, 900, 10, 10)),
        Node("push button", "Back", states=("SHOWING", "VISIBLE")),
        Node("static", "Total ", text="Total "),
        Node("entry", "Email", states=(*SHOWN, "EDITABLE"), text="Email"),
        Node("combo box", "Size", Node("menu", "", Node("menu item", "S", states=()), Node("menu item", "M"), states=())),
        Node("slider", "Volume", amount=40),
    ])
    assert cut is None
    assert [(each["depth"], each["role"], each["name"], each["value"], each["states"]) for each in elements] == [
        (0, "window", "", None, []), (1, "menuitem", "Copy", None, []),
        (0, "window", "Front", None, []), (1, "menu", "File", None, []),
        (1, "edit", "", "ab.txt", ["focused"]), (1, "edit", "Secret", None, ["password"]),
        (1, "checkbox", "Keep", None, ["checked"]), (1, "checkbox", "Some", None, ["mixed"]),
        (1, "listitem", "Later", None, ["offscreen"]), (1, "button", "Back", None, ["disabled"]),
        (1, "text", "Total", None, []), (1, "edit", "Email", "Email", []),
        (1, "combobox", "Size", None, []), (3, "menuitem", "M", None, []), (1, "slider", "Volume", "40", []),
    ]
    edit = elements[4]
    assert (edit["left"], edit["top"], edit["right"], edit["bottom"]) == (5, 6, 25, 16)


def test_a_menu_that_is_the_active_window_and_inside_what_opened_it_is_read_once(serve):
    choices = Node("menu", "", Node("menu item", "Small"))
    popup = Node("window", "", choices, states=(*SHOWN, "ACTIVE"))
    elements, _ = read(serve, [Node("combo box", "Size", choices)], menu=popup)
    assert [(each["role"], each["name"]) for each in elements] == [
        ("window", ""), ("menu", ""), ("menuitem", "Small"), ("window", "Front"), ("combobox", "Size")]


def test_the_agent_is_told_the_limits_a_linux_desktop_reads_by(serve):
    assert (serve.MAX_ELEMENTS, serve.MAX_ELEMENTS_SECONDS) == (MOST_ELEMENTS, MOST_SECONDS)


def test_a_linux_desktop_reads_a_window_of_many_elements_only_so_far(serve, monkeypatch):
    many = [Node("push button", str(number)) for number in range(9)]
    monkeypatch.setattr(serve, "MAX_ELEMENTS", 5)
    elements, cut = read(serve, many)
    assert (len(elements), cut) == (5, "count")
    hidden = [Node("list item", str(number), states=()) for number in range(9)]
    assert read(serve, [Node("list", "Rows", *hidden), Node("push button", "Save")])[1] == "count"
    monkeypatch.setattr(serve, "MAX_ELEMENTS_SECONDS", -1)
    assert read(serve, many) == ([], "time")


def test_a_program_that_stops_answering_is_not_asked_again(serve, monkeypatch):
    monkeypatch.setattr(serve, "ANSWER_MS", 20)
    asked = []

    class Hung(Node):
        def get_state_set(self):  # libatspi waits, then gives an empty answer
            asked.append(self.name)
            time.sleep(0.03)
            return super().get_state_set()

    elements, cut = read(serve, [Node("label", "First"), Hung("label", "Second"), Hung("label", "Third")])
    assert (elements[-1]["name"], cut, asked) == ("First", "unanswered", ["Second"])
