"""What a Windows computer tells of a step, asked of its Windows Tools host (desktop.facts): the element at a point or
with the keyboard, what is selected, what a command text would run, and the files a set of paths names.

The host's calls only read. One the host lacks, an error, an answer cut short or one of another shape is a fact not
known."""

from collections.abc import Sequence

from computer_use.computers import Point
from computer_use.desktop.facts import (
    LOOKUP_SECONDS, MOST_LISTED, Argument, Command, Element, Item, Listing, Parsed, Redirect, Selection,
)
from computer_use.native import HostError
from computer_use.native.lease import Lease

# The host tells at most this many of what holds an element, the nearest ones.
MOST_INSIDE = 12
# Where a command of a new shell starts: asked once a task, of the same shell the agent's commands run in.
HOME = "(Get-Location).Path"


# Every kind of `dynamic` an exec.parse answer has to be able to tell for a text without one to count as clean.
DYNAMIC = frozenset({"member_call", "command_expression", "invoke_expression", "assignment_to_drive", "type_definition",
                     "assignment", "splat", "expression_input", "variable", "other"})

class WindowsFacts:
    def __init__(self, lease: Lease):
        self.lease = lease
        self._home: str | None = None

    async def _ask(self, method: str, args: dict | None = None) -> dict | None:
        """What a reading call of the host's returned; None when it cannot be made now or was cut short."""
        target = self.lease.target
        if target is None or method not in self.lease.capabilities:
            return None
        try:
            told = await self.lease.channel.call(method, target, args, timeout=LOOKUP_SECONDS)
        except HostError:
            return None
        return told if isinstance(told, dict) and told.get("cut") is None else None

    async def at(self, point: Point | None, screen: tuple[int, int]) -> Element | None:
        told = await self._ask("screen.at", None if point is None else {"x": point[0], "y": point[1]})
        try:
            if told is None or told["element"] is None:
                return None
            # The point is a pixel of the screenshot, which a desktop drawn at another size does not share.
            if point is not None and (told["screen"]["width"], told["screen"]["height"]) != tuple(screen):
                return None
            element, window = told["element"], told["window"] or {}
            # The window Windows has a click there land in, or the keys go to. When it is not the element's own, or
            # is not told, the step does not reach the element the program told of.
            if _id(told["lands"] or {}) is None or _id(told["lands"]) != _id(window):
                return None
            process = window.get("process")
            return Element(
                str(element["role"]), str(element["name"] or ""), frozenset(element["states"]),
                tuple((str(each["role"]), str(each["name"] or "")) for each in told["inside"]),
                window.get("title"), process.casefold() if isinstance(process, str) else None,
                cut=len(told["inside"]) >= MOST_INSIDE, window_id=_id(window),
            )
        except (KeyError, TypeError):
            return None

    async def selection(self) -> Selection | None:
        told = await self._ask("screen.selection")
        try:
            if told is None:
                return None
            return Selection(tuple((str(each["name"]), each["path"]) for each in told["items"]), bool(told["files"]),
                             _id(told["window"] or {}))
        except (KeyError, TypeError):
            return None

    async def parsed(self, command: str) -> Parsed | None:
        told = await self._ask("exec.parse", {"command": command})
        try:
            # A host that does not say it looks for every kind the safe list rests on leaves a text with one of them
            # looking clean: its answer is then not known.
            if told is None or not isinstance(told["reports"], list) or not DYNAMIC <= set(told["reports"]):
                return None
            return Parsed(
                # A name that is no constant resolves to nothing: the text that stands for it names the command.
                tuple(Command(str(each["name"]), str(each["resolved"] or each["name"]), str(each["kind"]), tuple(
                    Argument(argument["parameter"], argument["text"], bool(argument["constant"]))
                    for argument in each["arguments"]
                )) for each in told["commands"]),
                tuple(Redirect(each["to"], bool(each["constant"])) for each in told["redirects"]),
                tuple(map(str, told["dynamic"])), tuple(map(str, told["errors"])),
            )
        except (KeyError, TypeError):
            return None

    async def listed(self, paths: Sequence[str], deep: bool = False) -> Listing | None:
        if not paths:
            return Listing(())
        told = await self._ask("file.list", {"paths": list(paths), "deep": deep, "most": MOST_LISTED})
        try:
            if told is None:
                return None
            # An age that cannot be trusted (a network folder) is none: the file is then as old as any.
            trusted = bool(told["told"])
            return Listing(tuple(
                Item(str(each["path"]), bool(each["folder"]),
                     max(each["madeMsAgo"], each["writtenMsAgo"]) / 1000 if trusted else None, bool(each["link"]))
                for each in told["items"]
            ), tuple(map(str, told["missing"])))
        except (KeyError, TypeError):
            return None

    async def home(self) -> str | None:
        if self._home is None:
            target = self.lease.target
            if target is None:
                return None
            args = {"command": HOME, "timeoutMs": int(LOOKUP_SECONDS * 1000)}
            try:
                result = await self.lease.channel.call("exec.run", target, args, timeout=LOOKUP_SECONDS * 2)
            except HostError:
                return None
            output = (result.get("output") or "").strip()
            if result.get("state") != "succeeded" or result.get("exitCode") != 0 or not output or "\n" in output:
                return None
            self._home = output
        return self._home


def _id(window: dict) -> int | None:
    """A window's number, when the host gave one."""
    id = window.get("id")
    return id if isinstance(id, int) and not isinstance(id, bool) else None
