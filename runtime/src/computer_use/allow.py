"""Allow lists: the steps a person has said may run with nobody looking, and those that never may.

An entry names a step by the facts the runtime gathers about it itself (desktop.facts), so it is matched by code,
field for field, without a model. Three holders allow: the user, a project (for its runs) and the deployment (a file
the settings name). The user's "always ask" list wins over all of them. Entries are added by a person: through the
API, or by answering an approval with "always". Nothing a model writes adds one."""

import hashlib
import json
import ntpath
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

# What each kind of entry names, every field a text but a command's names.
FIELDS: dict[str, tuple[str, ...]] = {
    "click": ("program", "window", "role", "name"),  # an element of a program's window
    "command": ("names", "folder"),  # the commands a text runs, and the folder it works in
    "site": ("site",),  # what a browser sends to this site: scheme, host and port
    "copy": ("folder",),  # files copied into this folder
}
# Fields where letter case and the way a folder is written make no difference.
LOOSE = frozenset({"program", "folder", "site", "names"})
ListName = Literal["allow", "ask"]
Holder = Literal["user", "project", "deployment"]
MAX_TEXT = 2000


def checked(entry: object) -> dict:
    """The entry with exactly its kind's fields; ValueError for anything else."""
    if not isinstance(entry, dict) or entry.get("kind") not in FIELDS:
        raise ValueError(f"an entry's kind is one of {', '.join(FIELDS)}")
    fields = FIELDS[entry["kind"]]
    if set(entry) != {"kind", *fields}:
        raise ValueError(f"a {entry['kind']} entry has {', '.join(fields)}")
    for field in fields:
        value = entry[field]
        if field == "names":
            if not isinstance(value, list) or not value or not all(isinstance(name, str) and name for name in value):
                raise ValueError("names is a list of command names")
        elif not isinstance(value, str) or not value or len(value) > MAX_TEXT:
            raise ValueError(f"{field} is a text")
    return {"kind": entry["kind"], **{field: entry[field] for field in fields}}


def folder(path: str) -> str:
    """A folder as two ways of writing it compare: its `.` and `..` parts resolved, one kind of slash, none at the
    end, letter case aside."""
    return ntpath.normpath(path.replace("/", "\\")).rstrip("\\").casefold()


def within(path: str, holder: str) -> bool:
    """Whether the folder `path` is `holder` or beneath it."""
    inner, outer = folder(path), folder(holder)
    return inner == outer or inner.startswith(outer + "\\")


def _plain(field: str, value):
    if field == "names":
        return sorted({name.casefold() for name in value})
    if field == "folder":
        return folder(value)
    return value.casefold() if field in LOOSE else value


def same(one: dict, other: dict) -> bool:
    """Whether two entries name the same step: the same kind, and every field the same."""
    return one["kind"] == other["kind"] and all(
        _plain(field, one[field]) == _plain(field, other[field]) for field in FIELDS[one["kind"]]
    )


def mark(entry: dict, list: ListName, project: str | None) -> str:
    """One short text for an entry in a list: two entries have the same one exactly when they name the same step
    (`same`) in the same list of the same holder. A store that cannot hold a lock keeps its entries apart by it."""
    plain = [list, project, entry["kind"], [_plain(field, entry[field]) for field in FIELDS[entry["kind"]]]]
    return hashlib.sha256(json.dumps(plain, ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class Lists:
    """The entries that hold for one run, by holder."""

    ask: tuple[dict, ...] = ()
    user: tuple[dict, ...] = ()
    project: tuple[dict, ...] = ()
    deployment: tuple[dict, ...] = ()

    def asks(self, kind: str | None, step: dict | None) -> bool:
        """Whether the user's "always ask" list holds a step of this kind of entry (None: a step no entry names, such
        as one that only looks). `step` is what was read of it: a click's own entry; a command's `names` and the
        `folders` it works in; a `site`; the `folders` a copy writes to. The list holds more than an allow entry
        would name, and holds wherever a fact is missing: a command entry holds a text that runs its commands among
        others, in its folder or beneath it, and any text there whose names do not say what it runs (`names` None: a
        program, a script, anything dynamic); a site's holds every step on the site; and with nothing read of the
        step (None), or its folders not known, any entry of its kind holds it."""
        entries = [each for each in self.ask if each["kind"] == kind]
        if step is None:
            return bool(entries)
        return any(_asked(each, step) for each in entries)

    def allows(self, entry: dict | None) -> Holder | None:
        """Whose allow list names the step: the first of the user's, the project's and the deployment's."""
        if entry is None:
            return None
        for holder in ("user", "project", "deployment"):
            if any(same(entry, each) for each in getattr(self, holder)):
                return holder
        return None


def _asked(entry: dict, step: dict) -> bool:
    kind = entry["kind"]
    if kind == "click":
        return same(entry, step)
    if kind == "site":
        return _plain("site", entry["site"]) == _plain("site", step["site"])
    folders = step.get("folders")
    beneath = folders is None or any(within(each, entry["folder"]) for each in folders)
    if kind == "copy":
        return beneath
    names = step.get("names")
    return beneath and (names is None or set(_plain("names", entry["names"])) <= set(_plain("names", names)))


@dataclass(frozen=True)
class Saved:
    """An entry as a store keeps it."""

    id: str
    list: ListName
    project: str | None  # the project whose runs it holds for; None for all of the user's
    entry: dict
    added: float


class AllowStore(Protocol):
    async def list(self, user: str) -> list[Saved]:
        """Every entry of the user's, oldest first."""

    async def add(self, user: str, entry: dict, list: ListName = "allow", project: str | None = None) -> Saved:
        """Keep the entry; one that names the same step in the same list is kept once."""

    async def remove(self, user: str, id: str) -> bool: ...

    async def drop_project(self, user: str, project: str) -> None:
        """Forget a deleted project's entries."""


def new(entry: dict, list: ListName, project: str | None) -> Saved:
    if list == "ask" and project is not None:
        raise ValueError('only the user has an "always ask" list')
    return Saved(uuid.uuid4().hex, list, project, checked(entry), time.time())


def kept(saved: Sequence[Saved], entry: dict, list: ListName, project: str | None) -> Saved | None:
    """The saved entry that already names this step in this list."""
    return next((each for each in saved
                 if (each.list, each.project) == (list, project) and same(each.entry, entry)), None)


def deployment_entries(path: Path | None) -> tuple[dict, ...]:
    """The deployment's allow entries: a JSON list in the file the settings name. ValueError when it is not one."""
    if path is None:
        return ()
    try:
        listed = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(listed, list):
            raise ValueError("it is not a list")
        return tuple(checked(each) for each in listed)
    except (OSError, ValueError) as error:
        raise ValueError(f"the allow file {path} cannot be used: {error}") from None


async def lists_of(store: AllowStore, user: str, project: str | None, deployment: Sequence[dict] = ()) -> Lists:
    """The lists that hold for a run of `user` in `project`, as they are now."""
    saved = await store.list(user)
    return Lists(
        ask=tuple(each.entry for each in saved if each.list == "ask"),
        user=tuple(each.entry for each in saved if each.list == "allow" and each.project is None),
        project=tuple(each.entry for each in saved
                      if each.list == "allow" and project is not None and each.project == project),
        deployment=tuple(deployment),
    )
