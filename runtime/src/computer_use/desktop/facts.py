"""Computer facts contract: what the runtime itself reads off a computer about a step an agent sent, right before
the step runs, for the gate (middleware.approvals) to settle it from. No model writes any of it.

WindowsFacts (native.facts) asks the Windows Tools host, and LinuxFacts (computers.linux_desktop) the socket a Linux
desktop serves. Every call answers None when the fact is not known: the computer cannot tell it, did not answer in
time, or answered in part. A fact that is not known never makes a step safe."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from computer_use.computers import Point

# How long one lookup is waited for; the host gives up on an element after about a second by itself.
LOOKUP_SECONDS = 3.0
# Files and folders looked at for one step, those beneath its folders included; with more, they are not known.
MOST_LISTED = 2000


@dataclass(frozen=True)
class Element:
    """One element of a program's window, as the program tells assistive tools of it."""

    role: str
    name: str
    states: frozenset[str] = frozenset()
    inside: tuple[tuple[str, str], ...] = ()  # what holds it, outermost first: (role, name)
    window: str | None = None  # its top-level window's title
    program: str | None = None  # the file name of that window's process, in lower case
    cut: bool = False  # more holds it than `inside` tells: the outermost are missing
    window_id: int | None = None  # its top-level window, as the computer numbers its windows


@dataclass(frozen=True)
class Selection:
    """What is selected in the window in front: (name, full path) each, the path None where the window tells none."""

    items: tuple[tuple[str, str | None], ...]
    files: bool  # a file window whose paths were told
    window_id: int | None = None  # the window whose selection this is, as the computer numbers its windows


@dataclass(frozen=True)
class Argument:
    parameter: str | None  # its parameter's name, without the dash, when it has one
    text: str | None  # what it says, when that is a constant
    constant: bool


@dataclass(frozen=True)
class Command:
    name: str  # as written
    resolved: str  # after aliases
    kind: str  # cmdlet, function, application, script or unknown
    arguments: tuple[Argument, ...] = ()


@dataclass(frozen=True)
class Redirect:
    to: str | None
    constant: bool


@dataclass(frozen=True)
class Parsed:
    """What a command text would run, from the shell's own parser: every command anywhere in it."""

    commands: tuple[Command, ...]
    redirects: tuple[Redirect, ...] = ()
    dynamic: tuple[str, ...] = ()  # why it can do more than its command names say
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class Item:
    path: str
    folder: bool
    age: float | None  # seconds since it was made or last written, whichever is longer ago; None when not told
    link: bool = False


@dataclass(frozen=True)
class Listing:
    """The files and folders a set of paths names, and the paths among them that name nothing."""

    items: tuple[Item, ...]
    missing: tuple[str, ...] = ()


class ComputerFacts(Protocol):
    async def at(self, point: Point | None, screen: tuple[int, int]) -> Element | None:
        """The element at `point` of a screenshot of size `screen`, or the one that has the keyboard (None)."""

    async def selection(self) -> Selection | None:
        """What is selected in the window in front."""

    async def parsed(self, command: str) -> Parsed | None:
        """What a command for the computer's shell would run, without running any of it."""

    async def listed(self, paths: Sequence[str], deep: bool = False) -> Listing | None:
        """The files the paths name, wildcards resolved; with `deep`, everything beneath a folder among them too.
        A relative path starts from `home`."""

    async def home(self) -> str | None:
        """The folder a command starts in."""


class NoFacts:
    """A computer that tells nothing of itself: one with no host and no socket."""

    async def at(self, point: Point | None, screen: tuple[int, int]) -> Element | None:
        return None

    async def selection(self) -> Selection | None:
        return None

    async def parsed(self, command: str) -> Parsed | None:
        return None

    async def listed(self, paths: Sequence[str], deep: bool = False) -> Listing | None:
        return None

    async def home(self) -> str | None:
        return None
