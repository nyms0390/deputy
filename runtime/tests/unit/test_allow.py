"""Allow lists: the entries a person keeps, how an entry names a step, and the stores that keep them."""

import asyncio
import itertools
import json

import pytest

from computer_use.adapters import build_stores
from computer_use.allow import Lists, checked, deployment_entries, lists_of, mark, same

CLICK = {"kind": "click", "program": "mail.exe", "window": "Weekly report - Mail", "role": "button", "name": "Send"}
COMMAND = {"kind": "command", "names": ["git", "npm"], "folder": "C:\\work\\site"}
SITE = {"kind": "site", "site": "https://example.com"}
COPY = {"kind": "copy", "folder": "C:\\work\\in"}


@pytest.fixture
async def allow(store_settings):
    stores = build_stores(store_settings)
    yield stores.allow
    await stores.runs.close()


@pytest.mark.parametrize("entry", [CLICK, COMMAND, SITE, COPY])
def test_an_entry_of_each_kind_is_kept_with_exactly_its_fields(entry):
    assert checked(dict(reversed(entry.items()))) == entry


@pytest.mark.parametrize("entry", [
    None, "site", {}, {"kind": "anything"}, {"kind": "site"}, {**SITE, "path": "/x"}, {**SITE, "site": ""},
    {**SITE, "site": 3}, {**CLICK, "name": None}, {**COMMAND, "names": "git"}, {**COMMAND, "names": []},
    {**COMMAND, "names": ["git", ""]}, {**COPY, "folder": "x" * 2001},
])
def test_an_entry_of_another_shape_is_refused(entry):
    with pytest.raises(ValueError):
        checked(entry)


@pytest.mark.parametrize("one, other, alike", [
    (CLICK, {**CLICK, "program": "MAIL.EXE"}, True),  # a program's name, whatever its letter case
    (CLICK, {**CLICK, "name": "send"}, False),  # what the element says is the element
    (CLICK, {**CLICK, "window": "Invoice - Mail"}, False),
    (CLICK, {**CLICK, "role": "link"}, False),
    (COMMAND, {**COMMAND, "names": ["NPM", "git", "git"], "folder": "c:/work/site/"}, True),
    (COMMAND, {**COMMAND, "names": ["git"]}, False),  # every command of the text is named
    (COMMAND, {**COMMAND, "folder": "C:\\work"}, False),  # the folder itself, not one above it
    (SITE, {**SITE, "site": "HTTPS://EXAMPLE.COM"}, True),
    (SITE, {**SITE, "site": "http://example.com"}, False),
    (SITE, COPY, False),
])
def test_two_entries_name_the_same_step_only_field_for_field(one, other, alike):
    assert same(one, other) is alike and same(other, one) is alike


def test_the_first_holder_that_allows_a_step_is_named_and_a_step_with_no_entry_is_on_no_list():
    lists = Lists(ask=(COPY,), user=(SITE,), project=(SITE, CLICK), deployment=(CLICK, COMMAND))
    assert [lists.allows(each) for each in (SITE, CLICK, COMMAND, COPY, None)] == [
        "user", "project", "deployment", None, None]


def test_the_always_ask_list_holds_a_step_by_what_was_read_of_it():
    lists = Lists(ask=(CLICK, {"kind": "command", "names": ["Remove-Item"], "folder": "C:\\Users\\u\\Documents"},
                       SITE, COPY))
    documents = "C:\\Users\\u\\Documents"

    def command(names, folders):
        return lists.asks("command", {"kind": "command", "names": names, "folders": folders})

    # A click by exactly what it is; a site for every step on it; a copy into the folder or beneath it.
    assert lists.asks("click", {**CLICK, "program": "MAIL.EXE"}) and not lists.asks("click", {**CLICK, "name": "Save"})
    assert lists.asks("site", {"kind": "site", "site": "https://EXAMPLE.com"})
    assert not lists.asks("site", {"kind": "site", "site": "https://example.org"})
    assert lists.asks("copy", {"kind": "copy", "folders": ["C:\\work\\in\\sub", "C:\\elsewhere"]})
    assert not lists.asks("copy", {"kind": "copy", "folders": ["C:\\work\\inbox"]})
    # A command entry holds a text that runs its commands among others, in its folder or beneath it, however the
    # folder is written.
    assert command(["remove-item"], [documents])
    assert command(["get-date", "remove-item"], [documents])
    assert command(["remove-item"], [documents + "\\."])
    assert command(["remove-item"], ["c:/users/u/documents/Reports/"])
    assert command(["remove-item"], [documents + "\\Reports\\.."])
    assert not command(["remove-item"], [documents + "\\.."])  # the folder above it
    assert not command(["remove-item"], ["C:\\Users\\u\\Documents2"])
    assert not command(["get-date"], [documents])
    # Where a text works is not known: an entry that names its commands holds it wherever it runs.
    assert command(["remove-item"], None) and not command(["get-date"], None)
    # What a text runs is not in its names (a program, a script, anything dynamic): the entry holds it in its folder
    # or beneath, and wherever it runs when that is not known either; elsewhere it does not.
    assert command(None, [documents]) and command(None, [documents + "\\Reports"]) and command(None, None)
    assert not command(None, ["C:\\Users\\u\\Documents2"])


@pytest.mark.parametrize("kind", ["click", "command", "site", "copy"])
def test_a_step_nothing_was_read_of_is_asked_while_the_user_has_any_always_ask_entry_of_its_kind(kind):
    entries = {"click": CLICK, "command": COMMAND, "site": SITE, "copy": COPY}

    assert Lists(ask=(entries[kind],)).asks(kind, None)
    assert not Lists(ask=tuple(each for name, each in entries.items() if name != kind)).asks(kind, None)
    assert not Lists(user=(entries[kind],)).asks(kind, None)  # an allow entry asks for nothing
    assert not Lists(ask=(entries[kind],)).asks(None, None)  # a step no entry names, such as one that only looks


@pytest.mark.parametrize("one, other, alike", [
    ("C:\\work\\tmp", "c:/work/tmp/", True),
    ("C:\\work\\tmp", "C:\\work\\tmp\\.", True),
    ("C:\\work\\tmp", "C:\\work\\tmp\\sub\\..", True),
    ("C:\\work\\tmp", "C:\\work\\tmp\\..", False),  # the folder above is another folder
    ("C:\\work\\tmp", "C:\\work", False),
])
def test_two_ways_of_writing_a_folder_are_one_folder_once_their_dots_are_resolved(one, other, alike):
    assert same({"kind": "copy", "folder": one}, {"kind": "copy", "folder": other}) is alike


def test_the_deployments_entries_come_from_the_file_the_settings_name(tmp_path):
    path = tmp_path / "allow.json"
    path.write_text(json.dumps([SITE, COMMAND]), encoding="utf-8")
    assert deployment_entries(path) == (SITE, COMMAND) and deployment_entries(None) == ()
    for wrong in (json.dumps({"entries": [SITE]}), json.dumps([{"kind": "site"}]), "not json"):
        path.write_text(wrong, encoding="utf-8")
        with pytest.raises(ValueError, match="cannot be used"):
            deployment_entries(path)
    with pytest.raises(ValueError, match="cannot be used"):
        deployment_entries(tmp_path / "missing.json")


async def test_a_store_keeps_each_users_entries_by_list_and_project(allow):
    site = await allow.add("ann", SITE)
    asked = await allow.add("ann", CLICK, "ask")
    scoped = await allow.add("ann", COMMAND, "allow", "p1")
    await allow.add("bob", COPY)

    assert [each.id for each in await allow.list("ann")] == [site.id, asked.id, scoped.id]
    assert (scoped.list, scoped.project, scoped.entry) == ("allow", "p1", COMMAND)
    assert await lists_of(allow, "ann", "p1", [COPY]) == Lists(
        ask=(CLICK,), user=(SITE,), project=(COMMAND,), deployment=(COPY,))
    # Another project's run, and a run in none, are not under p1's entries; another user's are nobody else's.
    assert (await lists_of(allow, "ann", "p2")).project == () and (await lists_of(allow, "ann", None)).project == ()
    assert await lists_of(allow, "bob", "p1") == Lists(user=(COPY,))


async def test_a_store_keeps_an_entry_once_per_list_and_refuses_what_is_no_entry(allow):
    first = await allow.add("ann", SITE)
    again = await allow.add("ann", {**SITE, "site": "HTTPS://example.com"})
    elsewhere = await allow.add("ann", SITE, "allow", "p1")

    assert again == first and elsewhere.id != first.id and len(await allow.list("ann")) == 2
    with pytest.raises(ValueError):
        await allow.add("ann", {"kind": "site"})
    with pytest.raises(ValueError, match="only the user"):
        await allow.add("ann", SITE, "ask", "p1")
    assert len(await allow.list("ann")) == 2


async def test_adds_of_one_entry_at_the_same_time_keep_it_once(allow):
    written = [SITE, {**SITE, "site": "HTTPS://Example.com"}] * 4

    kept = await asyncio.gather(*[allow.add("ann", entry) for entry in written])

    assert len({each.id for each in kept}) == 1 and [each.id for each in await allow.list("ann")] == [kept[0].id]


def test_two_entries_have_one_mark_exactly_when_they_name_the_same_step_in_the_same_list():
    """The mark is what a store with no lock keeps entries apart by, so it has to agree with `same`."""
    entries = [CLICK, {**CLICK, "program": "MAIL.EXE"}, {**CLICK, "name": "send"}, COMMAND,
               {**COMMAND, "names": ["NPM", "git", "git"], "folder": "c:/work/site/"}, {**COMMAND, "names": ["git"]},
               SITE, {**SITE, "site": "HTTPS://EXAMPLE.COM"}, COPY, {**COPY, "folder": "C:\\work\\in\\.\\"},
               {"kind": "copy", "folder": COMMAND["folder"]}]
    places = [("allow", None), ("allow", "p1"), ("allow", "p2"), ("ask", None)]
    kept = [(entry, *place) for entry in entries for place in places]

    for (one, list_one, project_one), (other, list_other, project_other) in itertools.combinations(kept, 2):
        alike = same(one, other) and (list_one, project_one) == (list_other, project_other)
        assert (mark(one, list_one, project_one) == mark(other, list_other, project_other)) == alike, (one, other)


async def test_an_entry_is_removed_by_its_id_and_a_deleted_projects_entries_go_with_it(allow):
    site = await allow.add("ann", SITE)
    await allow.add("ann", COMMAND, "allow", "p1")
    await allow.add("ann", COPY, "allow", "p2")

    assert await allow.remove("ann", site.id) and not await allow.remove("ann", site.id)
    assert not await allow.remove("bob", (await allow.list("ann"))[0].id)
    await allow.drop_project("ann", "p1")
    assert [(each.project, each.entry) for each in await allow.list("ann")] == [("p2", COPY)]
