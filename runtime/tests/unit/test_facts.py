"""What each kind of computer tells the runtime of a step (desktop.facts): a Windows computer through its host's
reading calls, a Linux desktop from the elements its socket reads."""

import pytest

from computer_use.computers.linux_desktop import element_of
from computer_use.desktop.facts import LOOKUP_SECONDS, MOST_LISTED, Element, Item, Selection
from computer_use.native.facts import WindowsFacts
from computer_use.native.lease import Lease
from conftest import command, element, item, parse

SCREEN = (1280, 800)


@pytest.fixture
async def facts(host, control) -> WindowsFacts:
    lease = Lease(host, control)
    await lease.step()  # the task holds the lease
    return WindowsFacts(lease)


async def test_the_element_at_a_point_comes_with_what_holds_it_its_window_and_its_program(facts, host):
    host.at[(300, 200)] = element("menuitem", "Save As", "focused", inside=["menubar", ("menu", "File")],
                                  window="Untitled - Notepad", process="Notepad.EXE")

    found = await facts.at((300, 200), SCREEN)

    assert found == Element(
        "menuitem", "Save As", frozenset({"focused"}),
        (("window", "Untitled - Notepad"), ("menubar", ""), ("menu", "File")), "Untitled - Notepad", "notepad.exe",
        window_id=1,
    )
    assert host.asked("screen.at") == [{"x": 300, "y": 200}]


async def test_an_element_with_as_many_holders_as_the_host_ever_tells_says_the_outermost_may_be_missing(facts, host):
    host.at[(300, 200)] = element("listitem", "Inbox", inside=["group"] * 10)  # 11 with the window
    host.at[(300, 400)] = element("listitem", "Inbox", inside=["group"] * 11)

    assert not (await facts.at((300, 200), SCREEN)).cut
    assert (await facts.at((300, 400), SCREEN)).cut


async def test_what_has_the_keyboard_is_asked_without_a_point(facts, host):
    host.at[None] = element("edit", "Text editor", "focused")

    assert (await facts.at(None, SCREEN)).role == "edit"
    assert host.asked("screen.at") == [None]


async def test_a_point_on_a_screen_of_another_size_than_the_screenshot_names_no_element(facts, host):
    # The agent's point is a pixel of its screenshot: on a desktop drawn larger it lies somewhere else.
    host.at[(300, 200)] = element("edit", "Text editor")
    host.at[None] = element("edit", "Text editor")
    host.screen = {"width": 1920, "height": 1080}

    assert await facts.at((300, 200), SCREEN) is None
    assert await facts.at(None, SCREEN) is not None  # the keyboard's place is no pixel


@pytest.mark.parametrize("method, ask", [
    ("screen.at", lambda facts: facts.at((1, 1), SCREEN)),
    ("screen.selection", lambda facts: facts.selection()),
    ("exec.parse", lambda facts: facts.parsed("dir")),
    ("file.list", lambda facts: facts.listed(["C:\\r\\a.txt"])),
])
@pytest.mark.parametrize("trouble", ["fails", "cut", "missing", "no lease", "another shape"])
async def test_a_fact_the_host_cannot_give_whole_is_not_known(facts, host, control, method, ask, trouble):
    host.at[(1, 1)] = element("edit", "Text editor")
    host.selected = {"window": None, "items": [{"name": "a.txt", "path": "C:\\r\\a.txt"}], "files": True}
    host.parses["dir"] = parse(command("dir", resolved="Get-ChildItem"))
    host.files = [item("C:\\r\\a.txt", 5)]
    assert await ask(facts) is not None  # known while nothing is wrong

    if trouble == "fails":
        host.fail.add(method)
    elif trouble == "cut":
        host.cut[method] = "count" if method == "file.list" else "unanswered"
    elif trouble == "missing":  # a host from before it had the call
        host.capabilities.remove(method)
        await facts.lease.close()
        await facts.lease.step()
    elif trouble == "no lease":  # the user has the desktop
        control.write("user", "took over")
        await facts.lease.step()
    else:
        real = host.call

        async def odd(called, target=None, args=None, *, timeout=5):
            return {"cut": None} if called == method else await real(called, target, args, timeout=timeout)

        host.call = odd

    assert await ask(facts) is None


async def test_a_lookup_is_given_a_few_seconds_at_most(facts, host):
    waited = []
    real = host.call

    async def timed(method, target=None, args=None, *, timeout=5):
        waited.append((method, timeout))
        return await real(method, target, args, timeout=timeout)

    host.call = timed
    await facts.at((1, 1), SCREEN)
    await facts.selection()

    assert waited == [("screen.at", LOOKUP_SECONDS), ("screen.selection", LOOKUP_SECONDS)]


async def test_the_selection_says_whether_it_is_of_files_and_where_they_are(facts, host):
    host.selected = {"window": {"id": 1, "title": "Reports", "process": "explorer.exe"}, "files": True,
                     "items": [{"name": "a.txt", "path": "C:\\r\\a.txt"}, {"name": "b", "path": None}]}

    assert await facts.selection() == Selection((("a.txt", "C:\\r\\a.txt"), ("b", None)), True, 1)


async def test_a_window_the_host_gives_no_number_for_has_none(facts, host):
    # Whether an element is in the window whose selection was told is then not known.
    host.selected = {"window": {"id": "one", "title": "Reports", "process": "explorer.exe"}, "files": True, "items": []}

    assert (await facts.selection()).window_id is None


@pytest.mark.parametrize("lands", [
    {"id": 2, "title": "Sign in", "process": "mail.exe"}, None, {"id": None, "title": "Mail", "process": "mail.exe"}, ...,
], ids=["another window", "no window", "a window with no number", "a host that does not tell"])
async def test_an_element_in_another_window_than_the_one_a_click_lands_in_is_not_known(facts, host, lands):
    """The program tells of the element; Windows itself tells where the click goes. When the two differ, or the second
    is not told, the click does not reach that element."""
    told = element("button", "Close", window="Mail", process="mail.exe")
    assert (await facts.at((1, 1), SCREEN)) is None  # nothing is told of the place yet
    host.at[(1, 1)] = told
    assert (await facts.at((1, 1), SCREEN)).name == "Close"

    host.at[(1, 1)] = {key: value for key, value in told.items() if key != "lands"} | ({} if lands is ... else {"lands": lands})

    assert await facts.at((1, 1), SCREEN) is None


async def test_an_element_whose_own_window_has_no_number_is_not_known(facts, host):
    told = element("listitem", "a.txt")
    host.at[(1, 1)] = {**told, "window": {**told["window"], "id": None}}

    assert await facts.at((1, 1), SCREEN) is None


async def test_a_command_whose_name_is_no_constant_is_named_by_the_text_that_stands_for_it(facts, host):
    host.parses["& $tool x"] = parse({"name": "$tool", "resolved": None, "kind": "unknown", "arguments": []},
                                     dynamic=["command_expression", "variable"])

    parsed = await facts.parsed("& $tool x")

    assert [(each.name, each.resolved, each.kind) for each in parsed.commands] == [("$tool", "$tool", "unknown")]
    assert parsed.dynamic == ("command_expression", "variable")


async def test_a_command_is_parsed_by_the_computers_own_shell_without_running_it(facts, host):
    host.parses["del *.txt > out.txt"] = parse(
        command("del", "*.txt", ("Recurse", None), ("Path", ...), resolved="Remove-Item"),
        redirects=["out.txt"], dynamic=["member_call"], errors=["Missing '}'"],
    )

    parsed = await facts.parsed("del *.txt > out.txt")

    (removes,) = parsed.commands
    assert (removes.name, removes.resolved, removes.kind) == ("del", "Remove-Item", "cmdlet")
    assert [(each.parameter, each.text, each.constant) for each in removes.arguments] == [
        (None, "*.txt", True), ("Recurse", None, True), ("Path", None, False)]
    assert [(each.to, each.constant) for each in parsed.redirects] == [("out.txt", True)]
    assert (parsed.dynamic, parsed.errors) == (("member_call",), ("Missing '}'",))
    assert "exec.run" not in [method for method, _ in host.calls]


async def test_a_files_age_is_the_earlier_of_when_it_was_made_and_last_written(facts, host):
    # A move from another drive keeps the last write and gives a new creation time; a save in place keeps the
    # creation time and gives a new last write. Either way the file was there before.
    host.files = [item("C:\\r\\moved.txt", 9000, made=2), item("C:\\r\\saved.txt", 2, made=9000),
                  item("C:\\r\\new.txt", 2), item("C:\\r\\sub", 7, folder=True), item("C:\\r\\link", 1, link=True)]

    listing = await facts.listed(["C:\\r\\*", "C:\\r\\none.txt"], deep=True)

    assert listing.items == (
        Item("C:\\r\\moved.txt", False, 9000.0), Item("C:\\r\\saved.txt", False, 9000.0),
        Item("C:\\r\\new.txt", False, 2.0), Item("C:\\r\\sub", True, 7.0), Item("C:\\r\\link", False, 1.0, True),
    )
    assert listing.missing == ("C:\\r\\none.txt",)
    assert host.asked("file.list") == [{"paths": ["C:\\r\\*", "C:\\r\\none.txt"], "deep": True, "most": MOST_LISTED}]


async def test_ages_the_host_cannot_vouch_for_are_no_ages(facts, host):
    host.files, host.told = [item("C:\\r\\a.txt", 2)], False  # a network folder keeps its own clock

    assert (await facts.listed(["C:\\r\\a.txt"])).items == (Item("C:\\r\\a.txt", False, None),)


async def test_listing_no_paths_asks_the_host_nothing(facts, host):
    assert (await facts.listed([])).items == () and host.asked("file.list") == []


async def test_where_a_command_starts_is_asked_once_of_the_shell_the_commands_run_in(facts, host):
    assert await facts.home() == host.home and await facts.home() == host.home
    assert len(host.asked("exec.run")) == 1

    host.ran = {**host.ran, "state": "failed", "exitCode": 1}
    other = WindowsFacts(facts.lease)
    host.home = ""
    assert await other.home() is None  # no folder came back


def told(*elements: tuple, cut=None, screen=SCREEN) -> dict:
    """What a Linux desktop's socket reads of the windows: each element (depth, role, name, box, states)."""
    return {"screen": {"width": screen[0], "height": screen[1]}, "cut": cut, "elements": [
        {"depth": depth, "role": role, "name": name, "left": box[0], "top": box[1], "right": box[2], "bottom": box[3],
         "states": list(states)}
        for depth, role, name, box, states in elements
    ]}


EDITOR = (
    (0, "window", "notes.txt - Editor", (0, 0, 800, 600), ()),
    (1, "menubar", "", (0, 0, 800, 30), ()),
    (2, "menuitem", "File", (0, 0, 60, 30), ()),
    (1, "edit", "Text", (0, 30, 800, 600), ("focused",)),
    (0, "window", "Other", (900, 0, 1200, 300), ()),
    (1, "button", "OK", (950, 100, 1050, 150), ()),
)


def test_on_linux_the_element_at_a_point_is_the_innermost_one_that_holds_it():
    assert element_of(told(*EDITOR), (20, 10), SCREEN) == Element(
        "menuitem", "File", frozenset(), (("window", "notes.txt - Editor"), ("menubar", "")), "notes.txt - Editor")
    assert element_of(told(*EDITOR), (400, 300), SCREEN).role == "edit"
    assert element_of(told(*EDITOR), (1000, 120), SCREEN).name == "OK"
    assert element_of(told(*EDITOR), (1250, 700), SCREEN) is None  # nothing told of is there
    assert element_of(told(*EDITOR), None, SCREEN).role == "edit"  # what has the keyboard


def test_on_linux_a_menu_over_a_window_is_what_a_click_there_lands_on():
    menu = ((0, "window", "", (0, 30, 200, 300), ()), (1, "menu", "File", (0, 30, 200, 300), ()),
            (2, "menuitem", "Delete", (0, 60, 200, 90), ()))

    found = element_of(told(*menu, *EDITOR), (50, 70), SCREEN)

    assert (found.role, found.name) == ("menuitem", "Delete") and ("menu", "File") in found.inside


def test_on_linux_a_reading_cut_short_or_of_another_size_names_no_element():
    assert element_of(told(*EDITOR, cut="count"), (400, 300), SCREEN) is None
    assert element_of(told(*EDITOR, screen=(1920, 1080)), (400, 300), SCREEN) is None
    hidden = ((0, "window", "W", (0, 0, 800, 600), ()), (1, "button", "Gone", (0, 0, 800, 600), ("offscreen",)))
    assert element_of(told(*hidden), (10, 10), SCREEN).role == "window"


def test_on_linux_two_boxes_at_a_point_of_which_neither_holds_the_other_name_no_element():
    # The socket tells where each element is, not which is drawn on top: a button over a list, each in its own place
    # of the window's tree.
    over = (
        (0, "window", "Files", (0, 0, 800, 600), ()),
        (1, "button", "Delete permanently", (100, 100, 400, 200), ()),
        (1, "pane", "", (0, 0, 800, 600), ()),
        (2, "list", "Items", (0, 0, 800, 600), ()),
        (3, "listitem", "a.txt", (100, 100, 400, 130), ()),
    )

    assert element_of(told(*over), (150, 110), SCREEN) is None  # the item, or the button drawn over it
    assert element_of(told(*over), (150, 150), SCREEN) is None  # the button, or the list beneath it
    assert element_of(told(*over), (500, 300), SCREEN).role == "list"  # only what holds the list is there


def test_on_linux_the_program_is_not_told_so_typing_is_never_safe_there():
    assert element_of(told(*EDITOR), None, SCREEN).program is None


@pytest.mark.parametrize("reports", [..., [], ["member_call", "command_expression", "invoke_expression", "other"]],
                         ids=["not said", "none", "not the kinds the safe list rests on"])
async def test_a_parse_from_a_host_that_does_not_say_it_reports_every_dynamic_kind_is_not_known(facts, host, reports):
    """Without `expression_input`, `splat`, `variable` or `assignment` told, a text with one reads as clean."""
    text = "'\\\\elsewhere\\s' | Get-ChildItem"
    host.parses[text] = parse(command("Get-ChildItem"))
    assert (await facts.parsed(text)).commands[0].resolved == "Get-ChildItem"

    answer = {key: value for key, value in host.parses[text].items() if key != "reports"}
    host.parses[text] = answer if reports is ... else answer | {"reports": reports}

    assert await facts.parsed(text) is None
