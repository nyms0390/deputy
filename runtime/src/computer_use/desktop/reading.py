"""What the runtime reads off the computer about one step, right before the step runs, and what the built-in safe
list (desktop.safe) and the file rule make of it. The gate (middleware.approvals) settles the step from a Reading.

Every fact here comes from the computer (desktop.facts), the call's own arguments as code reads them, or the user's
messages. A fact that is not known leaves the step open."""

import ntpath
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field

from computer_use.computers import ComputerError, Point
from computer_use.desktop import safe
from computer_use.desktop.actions import CLICKS
from computer_use.desktop.browser import BROWSER_PREFIX
from computer_use.desktop.executor import Executor
from computer_use.desktop.facts import ComputerFacts, Element, Listing
from computer_use.desktop.keys import blocked_combo, parse_combos, parse_modifiers
from computer_use.prompts.review import element_line, files_line, on, page_element, parse_line, quoted, some

# A line of a page snapshot: the element's id, its role, its name, then what else the page tells of it.
SNAPSHOT_LINE = re.compile(r'^[ \t]*uid=(\S+)[ \t]+(\w+)(?:[ \t]+"((?:[^"\\\n]|\\[^\n])*)")?(.*)$', re.M)
ELEMENT_URL = re.compile(r'\burl="([^"]*)"')
# A line of the list of pages: the page's id, its address, then whether it is the one in front.
PAGE_LINE = re.compile(r"^(\d+): (\S+)(.*)$", re.M)
ROOT = "RootWebArea"  # the role of a snapshot's first element, the page itself
LINK = "link"
NOT_TOLD = (None, None, None, None)  # an element no snapshot told of, or told of with different facts


@dataclass(frozen=True)
class Step:
    """One step of an agent: a tool call, or one action of a batch (`part`, from 1)."""

    call: str  # the tool call's id
    tool: str  # the tool, or the action of a batch
    args: dict
    part: int | None = None


@dataclass(frozen=True)
class File:
    path: str
    older: bool  # not known to be made during this run
    named: bool  # a file whose full name, with its extension, is in the user's message that began this run


@dataclass(frozen=True)
class Files:
    """The files a step would remove or replace. `listed` is None when code cannot list them."""

    listed: tuple[File, ...] | None
    alone: bool = True  # the step does nothing else that code cannot place
    new: bool = False  # it also leaves a file that was not there, which the file rule does not settle

    @property
    def fresh(self) -> bool:
        """Every file it removes or replaces was made during this run."""
        return self.listed is not None and not any(each.older for each in self.listed)

    @property
    def runs(self) -> bool:
        """Code settles it: it only removes or replaces files this run made."""
        return self.fresh and self.alone and not self.new

    @property
    def named(self) -> bool:
        """It removes or replaces older files, and the user's message names every one of them in full."""
        older = [each for each in self.listed or () if each.older]
        return bool(older) and all(each.named for each in older)

    @property
    def unnamed(self) -> bool:
        """It removes or replaces an older file the user's message does not name."""
        return any(each.older and not each.named for each in self.listed or ())


@dataclass
class Reading:
    what: str  # the step in words, from what was gathered: for the card, the log and the report
    safe: bool = False  # on the built-in safe list
    files: Files | None = None  # for a step that removes, replaces or moves files
    entry: dict | None = None  # the step as an allow entry names it (allow.FIELDS); None when it has none
    # The kind of entry the user's "always ask" list is searched for (None: no entry names such a step), and what
    # that list is matched against (allow.Lists.asks); None when it could not be read.
    kind: str | None = None
    ask: dict | None = None
    key: tuple | None = None  # what a pass is kept under for the rest of the run; None when none is kept
    read: str = ""  # what was read off the computer, in words for the reviewer
    text: str = ""  # the text the step carries: a command, or what it types or fills in
    points: list[Point] = field(default_factory=list)  # where it acts on the screen
    lookups: int = 0
    unanswered: int = 0  # the lookups among them that told nothing: no answer, or none to give
    ms: float = 0.0  # how long the lookups took
    slowest: float = 0.0  # how long the longest one took


def named_in(said: Sequence[str], name: str) -> bool:
    """Whether one of the messages holds the name itself, letter case aside, and not as part of a longer one."""
    wanted = re.compile(r"(?<![\w.-])" + re.escape(name.casefold()) + r"(?![\w-])(?!\.\w)")
    return bool(name) and any(wanted.search(message.casefold()) for message in said)


def full_name(name: str) -> bool:
    """Whether a file's name is one a message can name in full: a name with an extension, not a bare word."""
    stem, dot, extension = name.rpartition(".")
    return bool(stem and dot and extension) and " " not in extension


def base(path: str) -> str:
    return path.rstrip("/\\").replace("/", "\\").rpartition("\\")[2]


# A part of a path in the short form Windows keeps beside a long name (`DOCUME~1`): another spelling of some folder,
# and which one cannot be told from the text.
SHORT = re.compile(r"~\d")


def folder_of(path: str | None) -> str | None:
    """The folder a path's last part is in, with `.` and `..` resolved. None when it cannot be told from the text:
    no path, a folder part that is a pattern, or a part in the short form of a name."""
    if not path:
        return None
    parts = path.replace("/", "\\").split("\\")
    if any(safe.PATTERN.search(part) for part in parts[:-1]) or SHORT.search(path):
        return None
    return ntpath.dirname(ntpath.normpath(path.replace("/", "\\"))) or None


class Reader:
    """Reads steps for one desktop task. `said` gives the user's messages as they are now; `request`, the one that
    began this run; `began`, when the work under way began (that message, or when they last gave the desktop back,
    whichever is later); `targets`, where a copy from the working folder would write (None when that cannot be
    told)."""

    def __init__(
        self, facts: ComputerFacts, executor: Executor, said: Callable[[], Sequence[str]],
        request: Callable[[], str], began: Callable[[], Awaitable[float]],
        targets: Callable[[list[str], str], Awaitable[list[str] | None]] | None = None,
    ):
        self.facts = facts
        self.executor = executor
        self.said = said
        self.request = request
        self.began = began
        self.targets = targets
        self.pressed = False  # the left button is down on something a drag only selects or moves
        # What the browser calls returned so far: the elements of the pages by id (role, name, where a link leads,
        # and the address of the page whose snapshot told of it), each page's address by the page's id (None once a
        # step may have changed it), the page in front, and every address a link of a page led to. They are as old
        # as the result they came with: a browser step is read against the latest the browser told, not against the
        # page as it is when the step runs. An element told of again with another role, name or link is not known
        # from then on, and one told of on another site is on no known page.
        self.page_elements: dict[str, tuple[str | None, str | None, str | None, str | None]] = {}
        self.pages: dict[str, str | None] = {}
        self.front: str | None = None
        self.links: set[str] = set()

    def saw(self, tool: str, args: dict, text: str) -> None:
        """Keep what a browser call returned: its page snapshot, the pages there are and where its links lead. The
        text holds the page's own words, which can read like a line of the runtime's: an element or a page told of
        with different facts, in one result or in a later one, is then not known."""
        if not tool.startswith(BROWSER_PREFIX):
            return
        elements: dict[str, set] = {}
        for uid, role, name, rest in SNAPSHOT_LINE.findall(text):
            url = ELEMENT_URL.search(rest)
            elements.setdefault(uid, set()).add((role, name, url[1] if url else None))
        # A snapshot begins with the page itself, which says where the page is: one page a result, or none is known.
        roots = {url for role, _, url in (record for told in elements.values() for record in told) if role == ROOT}
        where = next(iter(roots)) if len(roots) == 1 else None
        for uid, told in elements.items():
            self.page_elements[uid] = self._told(uid, (*next(iter(told)), where) if len(told) == 1 else NOT_TOLD)
        self.links.update(_address(url) for told in elements.values() if len(told) == 1
                          for role, _, url in told if role == LINK and url)
        pages: dict[str, set] = {}
        for id, address, rest in PAGE_LINE.findall(text):
            pages.setdefault(id, set()).add((address, "[selected]" in rest))
        for id, told in pages.items():
            self.pages[id] = next(iter(told))[0] if len(told) == 1 else None
        selected = [id for id, told in pages.items() if any(front for _, front in told)]
        if pages:
            self.front = selected[0] if len(selected) == 1 else None
        if (id := self._page_id(args)) is not None and roots:
            self.pages[id] = where

    def _told(self, uid: str, now: tuple) -> tuple:
        """What is known of an element once a result told `now` of it, given what earlier results told."""
        before = self.page_elements.get(uid)
        if before is None:
            return now
        if before == NOT_TOLD or now == NOT_TOLD or before[:3] != now[:3]:
            return NOT_TOLD
        same_site = before[3] is not None and safe.site_of(before[3]) == safe.site_of(now[3])
        return (*now[:3], now[3] if same_site else None)

    def passed(self, step: Step, reading: Reading) -> None:
        """A step the gate let through: what the next one depends on."""
        if step.tool == "left_mouse_down":
            self.pressed = reading.safe
        elif step.tool in ("left_mouse_up", "left_click_drag") or step.tool in CLICKS:
            self.pressed = False
        elif (step.tool.startswith(BROWSER_PREFIX)
              and step.tool.removeprefix(BROWSER_PREFIX) not in safe.BROWSER_LOOKS | safe.FILLS):
            # It may take its page somewhere else: where the page is, is not known until the browser tells again.
            if (id := self._page_id(step.args)) is not None:
                self.pages[id] = None
            else:
                self.pages = dict.fromkeys(self.pages)

    def _page_id(self, args: dict) -> str | None:
        """The page a browser call acts on: the one it names, else the one in front."""
        return str(args["pageId"]) if args.get("pageId") is not None else self.front

    async def read(self, step: Step) -> Reading:
        """Gather the step's facts now and say what they make of it. Never raises for a computer that does not answer:
        the fact is then not known."""
        reading, looked = None, _Counted(self.facts)
        try:
            reading = await self._read(step, looked)
        except (ComputerError, KeyError, TypeError, ValueError, AttributeError):
            # Arguments of another shape than the tool takes, or a desktop that cannot be seen: nothing is known.
            reading = Reading(f"Use {step.tool}")
        reading.lookups, reading.unanswered = len(looked.took), looked.unanswered
        reading.ms, reading.slowest = round(sum(looked.took), 1), round(max(looked.took, default=0.0), 1)
        return reading

    async def _read(self, step: Step, facts: "_Counted") -> Reading:
        tool, args = step.tool, step.args
        if tool in safe.LOOKS:
            return Reading(f"Use {tool}", safe=True)
        if tool in CLICKS:
            return await self._click(tool, args, facts)
        if tool == "left_click_drag":
            start, end = tuple(args["start_coordinate"]), tuple(args["coordinate"])
            if (held := _held(args.get("text"))) is None:
                return _refused(tool)
            element = await facts.at(start, await self._screen())
            return Reading(
                f"Drag from ({start[0]}, {start[1]}) to ({end[0]}, {end[1]}){on(element)}",
                safe.drag_selects(element, held), read=element_line(element) if element else "", points=[start, end],
            )
        if tool == "left_mouse_down":
            point = await self.executor.computer.cursor_position()
            element = await facts.at(point, await self._screen())
            return Reading(f"Press the left button{on(element)}", safe.drag_selects(element),
                           read=element_line(element) if element else "", points=[point])
        if tool == "left_mouse_up":
            return Reading("Release the left button", self.pressed,
                           points=[await self.executor.computer.cursor_position()])
        if tool == "type":
            focus = await facts.at(None, await self._screen())
            return Reading(f"Type {len(args['text'])} characters{on(focus, 'into')}",
                           safe.typing_is_text(args["text"], focus), read=element_line(focus) if focus else "",
                           text=args["text"])
        if tool in ("key", "hold_key"):
            return await self._keys(args, facts)
        if tool == "run_command":
            return await self._command(args["command"], facts)
        if tool == "copy_from_folder":
            return await self._copy(args, facts)
        if tool.startswith(BROWSER_PREFIX):
            return self._browser(tool.removeprefix(BROWSER_PREFIX), args)
        return Reading(f"Use {tool}")

    async def _screen(self) -> tuple[int, int]:
        """The size of the screenshot the agent's points are pixels of."""
        shown = await self.executor.shown()
        if shown is not None:
            return shown.width, shown.height
        return (await self.executor.computer.image()).size

    async def _click(self, tool: str, args: dict, facts: "_Counted") -> Reading:
        label = CLICKS[tool][2]
        if (held := _held(args.get("text"))) is None:
            return _refused(tool)
        given = args.get("coordinate")
        point = tuple(given) if given else await self.executor.computer.cursor_position()
        element = await facts.at(point, await self._screen())
        if element is None:
            return Reading(f"{label} at ({point[0]}, {point[1]})", kind="click", points=[point])
        reading = Reading(f"{label}{on(element)}", safe.click_selects(tool, element, held), kind="click",
                          read=element_line(element), points=[point])
        if safe.click_opens(tool, element, held):
            reading.safe = await self._opens_a_document(element, facts)
        if element.program and element.window and element.name and tool != "middle_click":
            reading.ask = {"kind": "click", "program": element.program, "window": element.window,
                           "role": element.role, "name": element.name}
            # In a browser's window or a document the title and the names are a page's to choose, and where the
            # page is, is not known for a click by the pointer: nothing is kept or allowed by them there.
            if element.program not in safe.BROWSERS and not safe.in_document(element):
                reading.entry = dict(reading.ask)
                reading.key = ("click", tool, *list(reading.entry.values())[1:])
        return reading

    async def _opens_a_document(self, element: Element, facts: "_Counted") -> bool:
        """Whether the item double-clicked is a folder or a document of a file window: the window it is in is the one
        whose selection the computer tells, its name is among what is selected there, and what the computer says is
        at its path is a folder or a document."""
        selection = await facts.selection()
        if selection is None or not selection.files or element.window_id is None:
            return False
        if selection.window_id != element.window_id:
            return False
        # The window may hide a file's extension, so its own name for the file counts as well.
        paths = [path for name, path in selection.items if path and element.name in (name, base(path))]
        if len(paths) != 1:
            return False
        listing = await facts.listed(paths)
        if listing is None or len(listing.items) != 1:
            return False
        return safe.opens_a_document(paths[0], listing.items[0].folder)

    async def _keys(self, args: dict, facts: "_Counted") -> Reading:
        try:
            combos = parse_combos(args["text"]) * int(args.get("repeat") or 1)
        except ValueError:
            return _refused("key")  # the executor takes no such key
        if blocked_combo(combos):
            return _refused("key")
        pressed = " ".join("+".join(combo) for combo in combos[:12])
        if not safe.keys_need_focus(combos):
            return Reading(f"Press {pressed}", safe=True)
        focus = await facts.at(None, await self._screen())
        where = f" in {quoted(focus.window)}" if focus and focus.window else ""
        reading = Reading(f"Press {pressed}{where}", safe.keys_are_safe(combos, focus),
                          read=f"the keyboard is in {element_line(focus)}" if focus else "")
        if not reading.safe and safe.keys_delete(combos) and not safe.in_text(focus):
            selection = await facts.selection()
            # The files are those the keys act on only when the window whose selection was told has the keyboard.
            here = focus is not None and focus.window_id is not None and focus.window_id == getattr(
                selection, "window_id", None)
            if selection is not None and selection.files and selection.items and here:
                paths = [path for _, path in selection.items]
                reading.files = await self._files(facts, gone=None if None in paths else paths)
                reading.what = f"Press {pressed} on {len(paths)} selected items{where or ' in a file window'}"
                reading.read += "; selected there: " + some([quoted(name) for name, _ in selection.items])
        return reading

    async def _command(self, command: str, facts: "_Counted") -> Reading:
        parsed = await facts.parsed(command)
        if parsed is None:
            return Reading("Run a command", kind="command", text=command)
        names = safe.resolved(parsed)
        reading = Reading(f"Run {', '.join(names) or 'a command'}", kind="command", read=parse_line(parsed), text=command)
        if safe.only_reads(parsed):
            # Where it reads is not worked out: an always-ask entry for one of its commands holds it wherever it is.
            reading.safe, reading.ask = True, {"kind": "command", "names": names, "folders": None}
            return reading
        touched = safe.touched(parsed)
        moved, home = safe.changes_location(parsed), await facts.home()
        folders: list[str | None] = [None if moved else home]
        if touched is not None:
            # What a text does besides its file commands was not read, and can change where it works from (a script,
            # a text it runs, a method) or what a drive's letter stands for. Code then vouches only for a target
            # written in full, in a folder that is there now on a disk the computer vouches for.
            apart = moved or not touched.alone
            place = lambda paths: [safe.placed(path, home, apart) for path in paths]  # noqa: E731
            gone, written, read = place(touched.gone), place(touched.written), place(touched.read)
            into = [(safe.placed(each.to, home, apart), each.names) for each in touched.into]
            told = touched.told and None not in (*gone, *written, *read, *(to for to, _ in into))
            if told and not touched.alone:
                told = await self._held_there(facts, [*gone, *written, *(to for to, _ in into)])
            reading.files = await self._files(facts, gone if told else None, written, into, touched.alone, read,
                                              touched.makes)
            folders = [folder_of(path) for path in (*gone, *written, *(to for to, _ in into))] if told else [None]
            if reading.files.listed is not None:
                reading.read += "; " + files_line(reading.files)
        # Only a text made of the shell's own commands runs what its names say: of any other (a program, a script,
        # anything dynamic) neither the names nor the folders it works in are known, so an always-ask entry for any
        # command holds it, and no pass is kept for it: the same text can do another thing the next time.
        named = safe.built_in(parsed)
        if touched is None and named and home is not None:
            # A pass is kept for this very text, run from the same place.
            reading.key = ("command", command, home.casefold())
        known = named and bool(folders) and all(folder and not SHORT.search(folder) for folder in folders)
        reading.ask = {"kind": "command", "names": names if named else None, "folders": folders if known else None}
        one = {each.casefold(): each for each in folders if each} if known else {}
        if len(one) == 1 and names:
            folder = next(iter(one.values()))
            reading.what += f" in {folder}"
            if named:
                reading.entry = {"kind": "command", "names": sorted(names), "folder": folder}
        return reading

    async def _copy(self, args: dict, facts: "_Counted") -> Reading:
        to = args["to"]
        targets = await self.targets(list(args["paths"]), to) if self.targets is not None else None
        if targets is None:
            return Reading(f"Copy files to {to}", files=Files(None), kind="copy")
        home = await facts.home() if any(not safe.ON_DRIVE.match(path) for path in targets) else None
        placed = [safe.placed(path, home, False) for path in targets]
        files = await self._files(facts, written=None if None in placed else placed, documents=True)
        folders = [folder_of(path) for path in placed]
        count = "1 file" if len(targets) == 1 else f"{len(targets)} files"
        reading = Reading(f"Copy {count} to {to}", files.runs, files=files, kind="copy")
        if files.listed is not None:
            reading.read = files_line(files)
        if None not in folders:
            reading.ask = {"kind": "copy", "folders": folders}
            if len({each.casefold() for each in folders}) == 1:
                reading.entry = {"kind": "copy", "folder": folders[0]}
        return reading

    async def _files(
        self, facts: "_Counted", gone: Sequence[str] | None = (), written: Sequence[str] | None = (),
        into: Sequence[tuple[str | None, tuple[str, ...] | None]] = (), alone: bool = True,
        read: Sequence[str] = (), makes: bool = False, documents: bool = False,
    ) -> Files:
        """The files a step removes (`gone`, with all beneath them) or writes over (`written`, and what a copy or a
        move puts `into` a place), each with whether this run made it and whether the user's message names it, and
        whether the step also leaves a file that was not there (`makes`: it always does). Not listed when a path is
        not known (None), the computer cannot tell, or what a copy reads (`read`) is not on a disk of this computer
        that the computer vouches for. With `documents`, the runtime's own copy from the working folder, a new file
        is none the file rule leaves open when it is a document (safe.DOCUMENTS) in a folder that is vouched for."""
        if gone is None or written is None:
            return Files(None, alone)
        worked = time.time() - await self.began()  # before the computer looks, so never too long
        removed = await facts.listed(gone, deep=True) if gone else Listing(())
        over = await facts.listed(written) if written else Listing(())
        places = await facts.listed([to for to, _ in into]) if into else Listing(())
        sources = await facts.listed(read) if read else Listing(())
        if removed is None or over is None or places is None or sources is None:
            return Files(None, alone)
        if read and (not sources.items or sources.missing or not all(_vouched(each) for each in sources.items)):
            return Files(None, alone)
        # Everything told at a path written over is replaced. Where a copy or a move lands has to be told as there or
        # as missing under the path asked for: one the computer spells another way is not taken as absent.
        replaced, new = list(over.items), makes or bool(over.missing) and not documents
        if documents and over.missing:
            new = not await self._may_be_made(facts, over.missing)
        found = {each.path.casefold(): each for each in places.items}
        absent = {path.casefold() for path in places.missing}
        landing = []
        for to, names in into:
            there = found.get(to.casefold())
            if there is None and to.casefold() in absent:
                new = True
                continue
            if there is None or (there.folder and names is None):  # or which names land in the folder is not told
                return Files(None, alone)
            if not there.folder:
                replaced.append(there)
            else:
                landing += [f"{to.rstrip('/\\')}\\{name}" for name in names]
        if landing:
            if (landed := await facts.listed(landing)) is None:
                return Files(None, alone)
            replaced += landed.items
            new = new or bool(landed.missing) or len(landed.items) < len(landing)
        asked = [self.request()]
        listed = {}
        for each in (*removed.items, *replaced):
            name = base(each.path)
            listed[each.path.casefold()] = File(
                each.path, older=each.link or each.age is None or each.age >= worked,
                named=not each.folder and full_name(name) and named_in(asked, name),
            )
        return Files(tuple(listed.values()), alone, new)

    async def _may_be_made(self, facts: "_Counted", paths: Sequence[str]) -> bool:
        """Whether each new file the runtime's own copy would make is a document, in a folder that is there on a disk
        the computer vouches for."""
        return all(safe.opens_a_document(path, False) for path in paths) and await self._held_there(facts, paths)

    async def _held_there(self, facts: "_Counted", paths: Sequence[str]) -> bool:
        """Whether the folder each path's last part is in is there now, on a disk the computer vouches for."""
        folders = [folder_of(path) for path in paths]
        if None in folders:
            return False
        holding = await facts.listed(sorted(set(folders)))
        if holding is None or holding.missing:
            return False
        found = {each.path.casefold().rstrip("\\") for each in holding.items if each.folder and _vouched(each)}
        return all(folder.casefold().rstrip("\\") in found for folder in folders)

    def _browser(self, short: str, args: dict) -> Reading:
        listed = safe.browser_args_listed(short, args)
        if short in safe.BROWSER_LOOKS:
            return Reading(f"Read the browser ({short})", safe=listed, kind=None if listed else "site")
        page = self.pages.get(self._page_id(args) or "")
        if short == "click" or short in safe.FILLS:
            # A step on elements goes to the page whose snapshot told of them: all of them one page's, or none known.
            fields = list(args["elements"]) if short == "fill_form" else [args]
            told = [self.page_elements.get(each.get("uid"), NOT_TOLD) for each in fields]
            pages = {where for *_, where in told}
            page = next(iter(pages)) if len(pages) == 1 else None
        site = safe.site_of(page)
        entry = {"kind": "site", "site": site} if site else None
        there = f" on {page}" if page else ""
        reading = Reading(f"Call {short} in the browser{there}", entry=entry, kind="site", ask=entry)
        if short in ("new_page", "navigate_page"):
            url, how = args.get("url"), args.get("type") or ("url" if args.get("url") else None)
            if short == "navigate_page" and how in safe.HISTORY:
                reading.what, reading.safe = f"Go {how} in the browser{there}", listed
            elif isinstance(url, str) and (short == "new_page" or how == "url"):
                target, known = safe.site_of(url), self._known_address(url)
                reading.what, reading.safe = f"Open {quoted(url)} in the browser", listed and known
                reading.entry = reading.ask = {"kind": "site", "site": target} if target else None
                reading.read = ("the address is in the user's messages or is where a link of a page already shown leads"
                                if known else "the address is not in the user's messages, and no link shown so far leads there")
        elif short == "click":
            role, name, url, _ = told[0]
            reading.what = f"Click {page_element(role, name)}{there} with the browser"
            reading.safe = listed and safe.page_click_selects(role, url, bool(args.get("dblClick")))
            reading.read = page_element(role, name) + (f" that leads to {quoted(url)}" if url else "") if role else ""
            if role and name and page:
                reading.key = ("page", page, role, name)
        elif short in safe.FILLS:
            names = ", ".join(page_element(role, name) for role, name, *_ in told)
            values = [each.get("value") for each in fields]
            typed = all(isinstance(value, str) and not set(value) & {"\n", "\r"} for value in values)
            reading.what = f"Fill {names}{there} with the browser"
            reading.safe = (listed and bool(told) and typed
                            and all(safe.page_field(role, name) for role, name, *_ in told))
            reading.read = names if all(role for role, *_ in told) else ""
            reading.text = "\n".join(str(value) for value in values)
        elif short == "press_key":
            try:
                combos = parse_combos(str(args.get("key")))
            except ValueError:
                combos = None
            reading.what = f"Press {quoted(str(args.get('key')))}{there} with the browser"
            reading.safe = listed and combos is not None and not safe.keys_need_focus(combos)
        elif short == "handle_dialog":
            reading.what = f"Answer a page's dialog ({quoted(str(args.get('action')))}){there}"
            reading.safe = listed and args.get("action") == "dismiss"
        else:
            reading.text = "\n".join(str(args[key]) for key in ("function", "text") if isinstance(args.get(key), str))
        return reading

    def _known_address(self, url: str) -> bool:
        """Whether the address is one the user wrote, or where a link of a page already shown leads: whole, not as a
        part of a longer one."""
        wanted = _address(url)
        if wanted in self.links:
            return True
        found = re.compile(r"(?<![\w.@-])" + re.escape(wanted.casefold()) + r"/?(?![\w/?#&=%@+~-])(?!\.\w)")
        return any(found.search(message.casefold()) for message in self.said())


class _Counted:
    """The computer's facts, each lookup timed, and those that told nothing counted: the computer gave no answer, or
    had none to give (nothing has the keyboard, say). On a computer that cannot be asked, every one of them."""

    def __init__(self, facts: ComputerFacts):
        self._facts = facts
        self.took: list[float] = []  # each lookup's time, in ms
        self.unanswered = 0

    def __getattr__(self, name: str):
        ask = getattr(self._facts, name)

        async def counted(*args, **kwargs):
            started = time.monotonic()
            try:
                answer = await ask(*args, **kwargs)
            finally:
                self.took.append((time.monotonic() - started) * 1000)
            self.unanswered += answer is None
            return answer

        return counted


def _vouched(item) -> bool:
    """Whether the computer vouches for where an item is: its age is told, which it is only on a disk of the
    computer's own, and it is no link to somewhere else."""
    return item.age is not None and not item.link


def _address(url: str) -> str:
    """An address without its scheme or a slash at its end, as a person may write it."""
    return url.partition("://")[2].rstrip("/") if "://" in url else url.rstrip("/")


def _held(text: str | None) -> list[str] | None:
    """The keys held during a pointer step; None when the executor takes no such keys, and sends nothing."""
    try:
        return parse_modifiers(text)
    except ValueError:
        return None


def _refused(tool: str) -> Reading:
    """A step whose arguments the executor refuses: nothing is sent, so there is nothing to hold."""
    return Reading(f"Use {tool} (arguments the desktop does not take)", safe=True)
