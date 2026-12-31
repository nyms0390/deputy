"""The built-in safe list: the steps that run with nobody looking, because a fact the runtime gathered itself
(desktop.facts) shows that the step only looks, focuses, selects or reads. Data first, then the rules that read it.

Whatever is not listed here is not safe: it goes on to the allow lists and the reviewer (middleware.approvals). The
lists are a judgment about programs in general, kept short on purpose: an entry earns its place only when what it does
is plain from the fact alone, in every program. Nothing an agent writes about its own step is read here."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from computer_use.desktop.facts import Argument, Command, Element, Parsed

# ---------------------------------------------------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------------------------------------------------

# Tools of a desktop task that send the computer nothing it acts on, by name.
LOOKS = {
    # They read the screen or move over it: no click, no key.
    "screenshot": "reads the screen", "zoom": "reads the screen", "cursor_position": "reads the pointer's place",
    "mouse_move": "moves the pointer without a button", "scroll": "turns the wheel", "wait": "lets time pass",
    "read_ui": "reads the window's elements", "ocr": "reads the screen's text",
    # It reads files off the computer into the conversation's own folder.
    "copy_to_folder": "reads files",
    # It gives the desktop to the user.
    "request_takeover": "hands the desktop to the user",
    # They act on the runtime's own records, not on the computer.
    "read_blackboard": "reads the runtime's notes", "finish_step": "ends the task", "ask": "asks the main agent",
    "read_skill": "reads a skill's text",
}
# Browser calls that read the pages or choose which one is in front.
BROWSER_LOOKS = frozenset({"list_pages", "select_page", "take_snapshot", "wait_for"})
# The arguments each browser call may carry and still be on the list. Any other argument takes the call off it: a
# script to run in the next page, a file to write, what to answer a page's own question with.
BROWSER_ARGS: dict[str, frozenset[str]] = {
    "list_pages": frozenset(),
    "select_page": frozenset({"pageId", "bringToFront"}),
    "take_snapshot": frozenset({"pageId", "verbose"}),
    "wait_for": frozenset({"pageId", "text", "timeout"}),
    "new_page": frozenset({"url", "background", "timeout"}),
    "navigate_page": frozenset({"pageId", "type", "url", "timeout", "ignoreCache"}),
    "click": frozenset({"pageId", "uid", "dblClick", "includeSnapshot"}),
    "fill": frozenset({"pageId", "uid", "value", "includeSnapshot"}),
    "fill_form": frozenset({"pageId", "elements", "includeSnapshot"}),
    "press_key": frozenset({"pageId", "key", "includeSnapshot"}),
    "handle_dialog": frozenset({"pageId", "action"}),
}
# What one field of fill_form may carry.
FORM_FIELD = frozenset({"uid", "value"})

# ---------------------------------------------------------------------------------------------------------------------
# Elements under the pointer
# ---------------------------------------------------------------------------------------------------------------------

# A click on one of these only puts the caret or the selection there, opens a list to choose from, or moves a view.
SELECTS = frozenset({
    "edit",  # a text field: the caret goes there
    "tab",  # another page of the same window shows
    "listitem", "list", "treeitem", "tree", "row", "cell", "table", "grid",  # an item is selected
    "combobox",  # its list opens
    "scrollbar", "thumb",  # the view moves
    "titlebar",  # the window comes to the front
})
# Left out on purpose: "document" (a web page or a drawn surface is one too, and what a click does there is the
# program's own), "text", "image", "group", "pane", "custom" and "window" (a program that draws its own buttons tells
# of nothing more), and whatever commits: "button", "link", "checkbox", "radio", "splitbutton", "slider", "spinner",
# "headeritem", "menuitem" (but for one on a menu bar, which opens its menu).

# An element in one of these states is a box to tick, whatever its role: a click on it changes the state.
TICKS = frozenset({"checked", "unchecked", "mixed"})

# Anything inside one of these is part of it, and a click there is a click on it.
COMMITS = frozenset({"button", "link", "checkbox", "radio", "splitbutton", "menuitem", "menu"})
# Inside a document (a web page, a mail, a rich editor) a program names its own elements, so only a text field or
# a list that opens counts there, and nothing that holds them changes that: no menu bar and no scrollbar of the
# document's own.
IN_DOCUMENT = frozenset({"edit", "combobox", "scrollbar", "thumb"})
# A drag that starts on one of these selects text, moves a view, or moves a window.
DRAGS = frozenset({"edit", "scrollbar", "thumb", "slider", "titlebar"})
# The clicks the list covers. A middle click opens, closes or pastes, by program.
SINGLE_CLICKS = frozenset({"left_click", "right_click"})
# A double or triple click selects a word or a line in a text field. On an item of a file window a double click opens
# it, which the file's type settles (DOCUMENTS); anywhere else it is the program's own.
MULTI_CLICKS = frozenset({"double_click", "triple_click"})
WORD_SELECTS = frozenset({"edit"})
OPENS = frozenset({"listitem", "treeitem"})
# Keys held during a click that only widen or toggle a selection.
SELECTING_MODIFIERS = frozenset({"shift", "ctrl"})

# ---------------------------------------------------------------------------------------------------------------------
# Programs
# ---------------------------------------------------------------------------------------------------------------------

# Text typed here is a command, or keys for a program running inside, whatever the element says it is.
TERMINALS = frozenset({
    "cmd.exe", "powershell.exe", "pwsh.exe", "powershell_ise.exe", "windowsterminal.exe", "wt.exe", "conhost.exe",
    "openconsole.exe", "wsl.exe", "bash.exe", "mintty.exe", "putty.exe", "alacritty.exe", "wezterm-gui.exe",
})
# The shell's own text fields: the Run box runs what it holds, a rename box renames once the focus leaves it.
SHELLS = frozenset({"explorer.exe"})
# A window here shows a page, which chooses the window's title and what its elements are called: a click by the
# pointer has no allow entry and keeps no pass there, where the page's address is not known.
BROWSERS = frozenset({
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "iexplore.exe", "chromium.exe",
})
# Programs whose document is text being edited and nothing else. In any other program a document may be a mail being
# read, a page or a program's own surface, where a key is a shortcut.
EDITORS = frozenset({"notepad.exe", "winword.exe"})
# The shell's surfaces where one click on an item starts it: Start and search. No click is on the list there.
LAUNCHERS = frozenset({"startmenuexperiencehost.exe", "searchhost.exe", "searchapp.exe", "shellexperiencehost.exe"})

# ---------------------------------------------------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------------------------------------------------

MOVING = frozenset({"up", "down", "left", "right", "home", "end", "pageup", "pagedown"})
# Safe wherever the keyboard is. Each is a set of keys pressed together.
ANYWHERE = frozenset({
    # Moving, and selecting while moving.
    *(frozenset({*held, key}) for key in MOVING for held in ((), ("shift",), ("ctrl",), ("ctrl", "shift"))),
    frozenset({"ctrl", "a"}),  # select all
    frozenset({"ctrl", "f"}), frozenset({"f3"}),  # find
    frozenset({"esc"}),  # close a menu, cancel a dialog
    frozenset({"tab"}), frozenset({"shift", "tab"}),  # move the focus
    # Switching windows and tabs.
    frozenset({"alt", "tab"}), frozenset({"alt", "shift", "tab"}), frozenset({"ctrl", "tab"}),
    frozenset({"ctrl", "shift", "tab"}), frozenset({"win", "tab"}),
    # Opening a surface of the shell, which commits nothing: Start, the desktop, a file window, the Run box, search.
    frozenset({"win"}), frozenset({"win", "d"}), frozenset({"win", "e"}), frozenset({"win", "r"}),
    frozenset({"win", "s"}),
})
# Copying: safe wherever no terminal has the keyboard, where ctrl+c stops what runs.
COPYING = frozenset({frozenset({"ctrl", "c"}), frozenset({"ctrl", "insert"})})
# Safe only while text being edited has the keyboard (in_text): they change that text and nothing else. Paste is not
# among them: what the clipboard holds is not read, and a line end in it commits.
IN_TEXT = frozenset({
    frozenset({"backspace"}), frozenset({"delete"}), frozenset({"ctrl", "backspace"}), frozenset({"ctrl", "delete"}),
    frozenset({"ctrl", "x"}),  # cut: delete, and copy
})
# Safe only while a text field (the role "edit") has the keyboard, with every key that types one character: in a
# document they are as often a program's own shortcut.
SPACES = frozenset({frozenset({"space"}), frozenset({"shift", "space"})})
# Of ANYWHERE, those after which the keyboard may be somewhere else: a key for text sent after one is not safe.
MOVES_FOCUS = frozenset(combo for combo in ANYWHERE if combo & {"tab", "esc", "win", "f3", "f"})
# Outside text, these delete what is selected: a file step when a file window has the keyboard.
DELETES = frozenset({frozenset({"delete"}), frozenset({"shift", "delete"}), frozenset({"ctrl", "d"})})
# Never listed: enter, ctrl+s, ctrl+p, ctrl+w, alt+f4, f5 and every other shortcut, which commit, save, print, close
# or mean something else in each program.

# ---------------------------------------------------------------------------------------------------------------------
# Commands (PowerShell, as the host's parser resolves them)
# ---------------------------------------------------------------------------------------------------------------------

# Read what a path or a name names and change nothing. Every argument must be a constant: a variable could hold a
# network path, or another computer's name.
READS_PLACES = frozenset({
    "get-content", "get-childitem", "get-item", "get-itemproperty", "get-itempropertyvalue", "get-filehash",
    "get-acl", "test-path", "resolve-path", "convert-path", "join-path", "split-path", "select-string", "import-csv",
    "get-process", "get-service",
})
# Work on what the pipeline hands them, or tell of the session itself.
READS_PIPELINE = frozenset({
    "where-object", "select-object", "sort-object", "measure-object", "group-object", "compare-object", "get-unique",
    "get-member", "format-table", "format-list", "format-wide", "format-custom", "out-string", "out-host",
    "out-default", "out-null", "write-output", "write-host", "write-verbose", "write-warning", "write-error",
    "write-debug", "write-information", "convertto-json", "convertfrom-json", "convertto-csv", "convertfrom-csv",
    "convertto-html", "convertto-xml", "convertfrom-stringdata", "get-date", "get-random",
    "get-culture", "get-uiculture", "get-host", "get-timezone", "get-variable", "get-alias", "get-location",
    "get-psdrive", "start-sleep",
})
# Change only where this one command works from, which ends with it. A relative path after one is not known. The
# shell's own functions that move are among them, and so is a drive's letter with its colon (DRIVE).
MOVES_LOCATION = frozenset({"set-location", "push-location", "pop-location", "cd..", "cd\\"})
DRIVE = re.compile(r"^[a-z]:$")
READ_ONLY = READS_PLACES | READS_PIPELINE | MOVES_LOCATION
# Left out on purpose: foreach-object (its -MemberName calls any method by name), get-command and get-help (they load
# modules, and -Online opens a browser), select-xml (a file it reads can name another to fetch), get-clipboard,
# get-ciminstance and get-wmiobject, every application (a name on the path is whatever file is there), and whatever
# starts, sets, writes, sends or removes.

# The kinds of command a name on the list may be; an application or a script of the same name is something else.
BUILT_IN = frozenset({"cmdlet", "function"})
# Parameters that make any command reach another computer or ask for a sign-in. A parameter may be written short, so
# one that begins any of these counts (reaches_out).
REACHES_OUT = frozenset({"computername", "cn", "cimsession", "session", "credential"})
# An argument that may name a place off this computer, where reading it sends the user's sign-in: two slashes of
# either kind anywhere in it, or a provider written before the path (FileSystem::).
NETWORK = re.compile(r"[\\/]{2}|::")
# Commands that run a text or a program they are given, or change what a later name means: a text with one of them
# has no allow entry, as its names do not say what it runs. So does any whose name begins with RUNS_PREFIX.
RUNS_OTHER = frozenset({"start-process", "start-job", "start-threadjob", "set-alias", "new-alias", "import-module"})
RUNS_PREFIX = "invoke-"


@dataclass(frozen=True)
class FileCommand:
    """How a command that removes, moves or writes files names them."""

    positional: tuple[str, ...]  # its parameters that take an argument without their name, in order
    gone: tuple[str, ...] = ()  # parameters whose paths are deleted or moved away, with everything beneath
    written: tuple[str, ...] = ()  # parameters whose path is written over if it is there
    into: str = ""  # the parameter that names where the paths of `read` or `gone` go: a file, or a folder for them
    read: tuple[str, ...] = ()  # parameters whose paths are only read
    joined: str = ""  # a parameter whose name is added to the path
    values: tuple[str, ...] = ()  # other parameters that take a value, which changes no file
    switches: tuple[str, ...] = ()  # parameters that take none and change which files in no way
    # Parameters whose path is taken as written, or may be, besides -LiteralPath and `into`.
    literal: tuple[str, ...] = ()
    makes: bool = False  # it always leaves a file under a name that was not there


# Values and switches every command takes.
COMMON_VALUES = ("erroraction", "warningaction", "informationaction", "errorvariable", "warningvariable", "outvariable",
                 "encoding")
COMMON_SWITCHES = ("force", "verbose", "debug", "confirm", "passthru")
FILE_COMMANDS: dict[str, FileCommand] = {
    "remove-item": FileCommand(("path",), gone=("path", "literalpath"), switches=("recurse",)),
    "move-item": FileCommand(("path", "destination"), gone=("path", "literalpath"), into="destination"),
    "rename-item": FileCommand(("path", "newname"), gone=("path", "literalpath"), values=("newname",),
                               literal=("path",), makes=True),
    "copy-item": FileCommand(("path", "destination"), read=("path", "literalpath"), into="destination",
                             switches=("recurse", "container")),
    "set-content": FileCommand(("path", "value"), written=("path", "literalpath"), values=("value",),
                               switches=("nonewline",)),
    "add-content": FileCommand(("path", "value"), written=("path", "literalpath"), values=("value",),
                               switches=("nonewline",)),
    "clear-content": FileCommand(("path",), written=("path", "literalpath")),
    "out-file": FileCommand(("filepath",), written=("filepath", "literalpath"), values=("inputobject", "width"),
                            switches=("append", "noclobber", "nonewline"), literal=("filepath",)),
    "tee-object": FileCommand(("filepath",), written=("filepath", "literalpath"), values=("inputobject",),
                              switches=("append",), literal=("filepath",)),
    "export-csv": FileCommand(("path", "delimiter"), written=("path", "literalpath"),
                              values=("delimiter", "inputobject"),
                              switches=("append", "noclobber", "notypeinformation", "useculture")),
    "new-item": FileCommand(("path",), written=("path",), joined="name", values=("itemtype", "type", "value"),
                            literal=("path", "name")),
}
# A redirect to one of these writes no file.
NOWHERE = frozenset({"$null", "nul"})
# A path code can place: on a lettered drive, or relative with no drive or provider in it. A network path, a registry
# key or a path from the current drive's root is not one.
ON_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
WILDCARD = re.compile(r"[*?\[]")
# What the computer's list of files reads as a pattern, or as taking the next character as written. A command that
# takes its path as written touches another file than the list would then name.
PATTERN = re.compile(r"[*?\[\]`]")

# ---------------------------------------------------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------------------------------------------------

# A double click on one of these in a file window opens it in its program and changes nothing. A program, a script,
# a shortcut, an installer or a type not listed is not one.
DOCUMENTS = frozenset({
    "txt", "log", "md", "csv", "tsv", "json", "xml", "yaml", "yml", "ini", "pdf", "rtf", "doc", "docx", "xls", "xlsx",
    "ppt", "pptx", "odt", "ods", "odp", "png", "jpg", "jpeg", "gif", "bmp", "tif", "tiff", "webp", "svg", "mp3", "wav",
    "mp4", "mov", "avi", "mkv", "zip",
})

# ---------------------------------------------------------------------------------------------------------------------
# Browser calls
# ---------------------------------------------------------------------------------------------------------------------

# A browser click on one of these focuses a field, opens its list, or follows an address the page itself shows. A
# page's "tab" or "option" is whatever the page made of it, and is not listed.
PAGE_SELECTS = frozenset({"textbox", "searchbox", "combobox", "link"})
# What fill may fill.
PAGE_FIELDS = frozenset({"textbox", "searchbox", "combobox"})
# A field so named takes a secret, which only the user types.
SECRET_NAMES = ("password", "passcode", "passphrase", "pin", "otp", "one-time", "verification code", "security code",
                "cvv", "cvc", "密碼", "驗證碼")
# How navigate_page moves without an address of the agent's.
HISTORY = frozenset({"back", "forward"})
# Calls that write into fields and leave the page where it is.
FILLS = frozenset({"fill", "fill_form"})


# ---------------------------------------------------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------------------------------------------------

def click_selects(tool: str, element: Element | None, held: Sequence[str] = ()) -> bool:
    """Whether a click on the element only focuses, selects, opens a list or moves a view."""
    if element is None or not set(held) <= SELECTING_MODIFIERS:
        return False
    if tool in MULTI_CLICKS:
        return element.role in WORD_SELECTS and _selects(element)
    return tool in SINGLE_CLICKS and _selects(element)


def in_document(element: Element) -> bool:
    """Whether a document holds the element, or may: with the outermost of what holds it not told, one may be among
    them."""
    return element.cut or element.role == "document" or "document" in {role for role, _ in element.inside}


def click_opens(tool: str, element: Element | None, held: Sequence[str] = ()) -> bool:
    """Whether the click is a double click on an item of a list or tree outside a document: one that opens the item,
    which is safe when the item is a folder or a document of a file window."""
    return (tool == "double_click" and element is not None and not held and element.role in OPENS
            and element.program not in LAUNCHERS and not in_document(element) and not element.states & TICKS
            and not {role for role, _ in element.inside} & COMMITS)


def _selects(element: Element) -> bool:
    above = [role for role, _ in element.inside]
    if element.program in LAUNCHERS or element.states & TICKS:
        return False
    if in_document(element):  # before every other case: what holds an element there is the document's own too
        return element.role in IN_DOCUMENT and not set(above) & COMMITS
    if element.role == "menuitem":  # one on a menu bar opens its menu
        holder = next((role for role in reversed(above) if role in ("menubar", "menu")), None)
        return holder == "menubar" and not set(above) & COMMITS
    if set(above) & COMMITS:
        return False
    return "scrollbar" in above or element.role in SELECTS  # a scrollbar's arrows and track move the view


def drag_selects(element: Element | None, held: Sequence[str] = ()) -> bool:
    """Whether a drag that starts on the element selects text or moves a view or a window."""
    if element is None or held or element.program in LAUNCHERS:
        return False
    above = {role for role, _ in element.inside}
    if in_document(element):
        return element.role in IN_DOCUMENT and not above & COMMITS
    return not above & COMMITS and (element.role in DRAGS or "scrollbar" in above)


def in_text(focus: Element | None) -> bool:
    """Whether what has the keyboard is text being edited: a text field, or the document of an editor (EDITORS); not
    a password box, a terminal or one of the shell's own fields."""
    if focus is None or focus.program is None or "password" in focus.states:
        return False
    if focus.program in TERMINALS or focus.program in SHELLS or focus.program in LAUNCHERS:
        return False
    return focus.role == "edit" or focus.role == "document" and focus.program in EDITORS


def typing_is_text(text: str, focus: Element | None) -> bool:
    """Whether typing the text only adds it to the text being edited: no Enter, and no Tab, which leaves the field."""
    return in_text(focus) and not set(text) & {"\n", "\r", "\t"}


def keys_need_focus(combos: Sequence[Sequence[str]]) -> bool:
    """Whether what has the keyboard decides if these keys are safe; ANYWHERE keys need no look."""
    return any(frozenset(combo) not in ANYWHERE for combo in combos)


def keys_are_safe(combos: Sequence[Sequence[str]], focus: Element | None) -> bool:
    """Whether every one of the keys, pressed in turn, moves, selects, copies, finds or switches, or edits the text
    that has the keyboard."""
    moved = False
    for combo in map(frozenset, combos):
        if combo in ANYWHERE:
            moved = moved or combo in MOVES_FOCUS
        elif combo in COPYING:
            if focus is None or focus.program is None or focus.program in TERMINALS:
                return False
        elif combo in IN_TEXT:
            if moved or not in_text(focus):
                return False
        elif combo in SPACES or _character(combo):
            if moved or not in_text(focus) or focus.role != "edit":
                return False
        else:
            return False
    return True


def _character(combo: frozenset[str]) -> bool:
    """One key that types a character, with shift or without."""
    keys = combo - {"shift"}
    return len(keys) == 1 and len(next(iter(keys))) == 1


def keys_delete(combos: Sequence[Sequence[str]]) -> bool:
    """Whether the keys are one press that deletes what is selected."""
    return len(combos) == 1 and frozenset(combos[0]) in DELETES


def opens_a_document(path: str, folder: bool) -> bool:
    """Whether a double click on the file opens a folder or a document."""
    name = path.replace("\\", "/").rpartition("/")[2]
    return folder or name.rpartition(".")[2].casefold() in DOCUMENTS and "." in name


def resolved(parsed: Parsed) -> list[str]:
    """The names of the commands a text runs, after aliases, each once, in lower case."""
    return list(dict.fromkeys(command.resolved.casefold() for command in parsed.commands))


def clean(parsed: Parsed) -> bool:
    """Whether the command names say all the text can do."""
    return not parsed.errors and not parsed.dynamic


def moves(name: str) -> bool:
    """Whether a command of this resolved name changes where the text works from."""
    return name in MOVES_LOCATION or bool(DRIVE.match(name))


def reaches_out(parameter: str | None) -> bool:
    """Whether a parameter, as written, is or may stand for one of REACHES_OUT."""
    written = (parameter or "").casefold()
    return bool(written) and any(name.startswith(written) for name in REACHES_OUT)


def command_reads(command: Command) -> bool:
    """Whether one command of a text is on the read-only list, with no argument that takes it off."""
    name = command.resolved.casefold()
    if (name not in READ_ONLY and not DRIVE.match(name)) or command.kind not in BUILT_IN:
        return False
    if any(reaches_out(each.parameter) or NETWORK.search(each.text or "") for each in command.arguments):
        return False
    return name in READS_PIPELINE or all(each.constant for each in command.arguments)


def built_in(parsed: Parsed) -> bool:
    """Whether a text is made of the shell's own commands and their names say what it does: nothing dynamic, no
    application or script, and no command that runs a text or a program it is given. Only such a text has an allow
    entry."""
    return clean(parsed) and bool(parsed.commands) and all(
        command.kind in BUILT_IN and command.resolved.casefold() not in RUNS_OTHER
        and not command.resolved.casefold().startswith(RUNS_PREFIX) for command in parsed.commands)


def only_reads(parsed: Parsed) -> bool:
    """Whether a command text only reads: no parse error, nothing its names do not say, no file written to, and
    every command read-only."""
    return (clean(parsed) and bool(parsed.commands) and not _writes(parsed.redirects)
            and all(command_reads(command) for command in parsed.commands))


def _writes(redirects) -> list:
    return [each for each in redirects if (each.to or "").casefold() not in NOWHERE]


@dataclass(frozen=True)
class Into:
    """Where a copy or a move puts things: `to`, a file's new place or a folder for them; `names`, the file names that
    land in it when it is a folder, None when they cannot be told (a wildcard, a folder's contents)."""

    to: str
    names: tuple[str, ...] | None


@dataclass(frozen=True)
class Touched:
    """The files a command text removes, moves or writes, as far as its arguments say."""

    gone: tuple[str, ...] = ()  # deleted or moved away, with everything beneath
    written: tuple[str, ...] = ()  # written over if there, made if not
    into: tuple[Into, ...] = ()
    told: bool = True  # False: some of them cannot be read off the text
    alone: bool = True  # every other command of the text only reads
    read: tuple[str, ...] = ()  # copied from
    makes: bool = False  # it leaves a file under a new name whatever is there


def touched(parsed: Parsed) -> Touched | None:
    """What files a command text removes, moves or writes; None when it is no file step: a text with parse errors,
    whose commands are then not known, or one with no FILE_COMMANDS and no redirect to a file. A text with dynamic
    parts is read like one that also runs a program: its file commands and redirects are listed, and it is not
    `alone`, since what the other parts do was not read."""
    if parsed.errors:
        return None
    gone, written, into, told, alone, copied, makes = [], [], [], True, not parsed.dynamic, [], False
    for command in parsed.commands:
        how = FILE_COMMANDS.get(command.resolved.casefold())
        if how is None or command.kind not in BUILT_IN:
            alone = alone and command_reads(command)
            continue
        bound = _bound(command.arguments, how)
        if bound is None:
            told = False
            continue
        named = lambda keys: [path for key in keys for path in bound.get(key, [])]  # noqa: E731
        if any(path and PATTERN.search(path) for path in named(("literalpath", how.into, *how.literal))):
            told = False
            continue
        removed, read, placed = named(how.gone), named(how.read), named(how.written)
        added = bound.get(how.joined, []) if how.joined else []
        if added and None not in added and None not in placed:
            placed = [f"{path.rstrip('/\\')}\\{name}" for path in placed for name in added]
        if None in (*removed, *read, *placed, *added) or not (removed or read or placed):
            told = False  # a variable, or a path that comes down the pipeline
            continue
        gone += removed
        written += placed
        copied += read
        makes = makes or how.makes
        if how.into:
            target = bound.get(how.into, [])
            if len(target) != 1 or target[0] is None:
                told = False
                continue
            sources = removed + read
            plain = not any(WILDCARD.search(path) for path in sources) and "recurse" not in bound
            into.append(Into(target[0], tuple(_name(path) for path in sources) if plain else None))
    for redirect in _writes(parsed.redirects):
        if redirect.to is None or not redirect.constant or PATTERN.search(redirect.to):
            told = False
        else:
            written.append(redirect.to)
    if not (gone or written or into) and told:
        return None
    return Touched(tuple(gone), tuple(written), tuple(into), told, alone, tuple(copied), makes)


def _name(path: str) -> str:
    return path.rstrip("/\\").replace("\\", "/").rpartition("/")[2]


def _bound(arguments: Sequence[Argument], how: FileCommand) -> dict[str, list[str | None]] | None:
    """Each parameter's arguments, by its name in lower case: the text of a constant one, None for one that is not;
    a switch that is set has an empty list. None when a parameter is not one of the command's known ones. The host
    may give a parameter with its value, or the two apart."""
    takes = {*how.positional, *how.gone, *how.written, *how.read, *how.values, *COMMON_VALUES,
             *filter(None, (how.into, how.joined))}
    switches = {*how.switches, *COMMON_SWITCHES}
    bound: dict[str, list[str | None]] = {}
    free, waiting = [], iter(arguments)
    for each in waiting:
        if each.parameter is None:
            free.append(each.text if each.constant else None)
            continue
        name = each.parameter.casefold()
        if name in switches:
            bound.setdefault(name, [])
        elif name not in takes:
            return None
        elif each.text is None and each.constant:  # its value is the next argument
            value = next(waiting, None)
            if value is None or value.parameter is not None:
                return None
            bound.setdefault(name, []).append(value.text if value.constant else None)
        else:
            bound.setdefault(name, []).append(each.text if each.constant else None)
    open_slots = [name for name in how.positional if name not in bound and not (name == "path" and "literalpath" in bound)]
    if len(free) > len(open_slots):
        return None
    for name, value in zip(open_slots, free):
        bound.setdefault(name, []).append(value)
    # A text with a comma may be several paths or one name with a comma in it: not told apart, so not known.
    return {name: [None if value is not None and "," in value else value for value in values]
            for name, values in bound.items()}


def placed(path: str, home: str | None, moved: bool) -> str | None:
    """The path as the computer's file call takes it: as written on a lettered drive, from `home` (where a command
    starts) when it is relative; None when code cannot place it: a network path, another provider's, one from the
    user's folder (~), which need not be where a command starts, one with a space at either end, or a relative one in
    a text that changes where it works from (`moved`) or with no `home` known."""
    if path != path.strip() or path == "~" or path[:2] in ("~/", "~\\"):
        return None
    if ON_DRIVE.match(path):
        return path
    if ":" in path or path[:1] in ("/", "\\") or not path or moved or home is None:
        return None
    return f"{home.rstrip('/\\')}\\{path}"


def changes_location(parsed: Parsed) -> bool:
    return any(moves(command.resolved.casefold()) for command in parsed.commands)


def page_click_selects(role: str | None, url: str | None, double: bool) -> bool:
    """Whether a browser click on an element of that role only focuses, opens a list, or follows a plain link."""
    if role not in PAGE_SELECTS or double:
        return False
    return role != "link" or web_address(url)


def page_field(role: str | None, name: str | None) -> bool:
    """Whether fill may fill the element: a text box with a name, which does not say that it takes a secret."""
    lowered = (name or "").casefold()
    return role in PAGE_FIELDS and bool(lowered.strip()) and not any(word in lowered for word in SECRET_NAMES)


def browser_args_listed(short: str, args: dict) -> bool:
    """Whether a browser call carries only arguments its place on the list covers (BROWSER_ARGS). One the tool fills
    with null for the model is one not given."""
    listed = BROWSER_ARGS.get(short)
    given = {key for key, value in args.items() if value is not None}
    if listed is None or not given <= listed:
        return False
    fields = args.get("elements") if short == "fill_form" else []
    return isinstance(fields, list) and all(
        isinstance(each, dict) and {key for key, value in each.items() if value is not None} <= FORM_FIELD
        for each in fields)


def web_address(url: str | None) -> bool:
    try:
        parts = urlsplit(url or "")
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname)


def site_of(url: str | None) -> str | None:
    """The site an address is on, as allow entries name it: scheme, host and port."""
    if not web_address(url):
        return None
    parts = urlsplit(url)
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{parts.hostname}{port}"
