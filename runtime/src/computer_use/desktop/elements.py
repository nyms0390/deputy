"""Screen elements contract: what the window in front tells assistive tools of the elements in it, such as buttons,
fields and their text, and how the model reads it (tools.elements).

native.execution reads them through the Windows Tools host (UI Automation), and LinuxElements
(computers.linux_desktop) through the socket a Linux desktop serves (AT-SPI)."""

import json
from collections.abc import Iterator
from typing import Protocol

# A page of the elements, in characters: the text of a large window or document comes in several.
PAGE_CHARACTERS = 12_000
# How far the computer reads a window: the Windows Tools host's and linux-desktop/serve.py's own limits.
MOST_ELEMENTS, MOST_SECONDS = 5000, 10
# For its answer: a question to the program may still be under way once that time is over.
READ_SECONDS = 20
# What only decorates or scrolls: never listed.
BARE = frozenset({"scrollbar", "separator", "split pane", "thumb"})
# Why not all elements were read, after how many were.
CUTS = {
    "count": "a call reads no more.", "size": "a call reads no more text.", "time": "reading them took too long.",
    "unanswered": "the program does not answer.",
}
# What only holds other elements, unless it has a name, text or state of its own.
PLAIN = frozenset({
    "cell", "custom", "group", "image", "list", "pane", "paragraph", "row", "scroll pane", "section", "tab", "table",
    "tablist", "text", "titlebar", "toolbar", "window",
})
# Of an element's states, those that say nothing of what a plain one is for.
QUIET = frozenset({"disabled", "offscreen"})


class ElementsUnread(Exception):
    """The elements could not be read; why, for the agent."""


class ScreenElements(Protocol):
    async def read(self) -> dict:
        """`elements` of the window in front, each before what is inside it: depth, role, name, value, left, top,
        right, bottom and states; `screen`, the width and height those places are in; and `cut`, why not all were
        read (count, size, time or unanswered), or None. ElementsUnread when it cannot be asked."""


def report(told: dict, screen: tuple[int, int], find: str | None = None, offset: int = 0) -> str:
    """A page of the elements from character `offset` on, with the center of each in the pixels of a `screen` of that
    width and height; only those with `find` in them, when given."""
    elements, size = told["elements"], (told["screen"]["width"], told["screen"]["height"])
    if not elements and not told["cut"]:
        return "The window that was read tells of no elements."
    notes = []
    if told["cut"]:
        if not elements:
            return f"No elements were read: {CUTS[told['cut']]}"
        notes.append(f"Not all elements were read, only {len(elements)}: {CUTS[told['cut']]}")
    if size != screen:
        notes.append(f"No places: the computer's screen is {size[0]}x{size[1]}, the screenshot {screen[0]}x{screen[1]}.")
    placed = size if size == screen else None
    lines = [line for each in _found(elements, find) for line in _lines(*each, placed, find)]
    if not lines:
        none = "None of them has a name or text." if find is None else f"No element has {json.dumps(find, ensure_ascii=False)} in it."
        return " ".join([none, *notes])
    text = "\n".join(lines)
    if offset >= len(text):
        return " ".join([f"Nothing from offset {offset} on: there are {len(text)} characters.", *notes])
    end = min(offset + PAGE_CHARACTERS, len(text))
    if end < len(text) and (whole := text.rfind("\n", offset, end)) > offset:
        end = whole + 1
    if end < len(text):
        notes.append(f"Characters {offset} to {end} of {len(text)}: more from offset {end}.")
    return "\n".join([*notes, text[offset:end].rstrip("\n")])


def _found(elements: list[dict], find: str | None) -> Iterator[tuple[int, dict]]:
    """The elements worth a line and how far to indent each: inside the nearest one above it that has a line. With
    `find`, those it is in, none indented."""
    above: list[int] = []  # the depths of the elements listed that hold the one at hand
    for each in elements:
        while above and above[-1] >= each["depth"]:
            above.pop()
        if each["role"] in BARE or each["role"] in PLAIN and not (each["name"] or each["value"] or set(each["states"]) - QUIET):
            continue
        if find is None:
            yield len(above), each
            above.append(each["depth"])
        elif any(find.casefold() in text.casefold() for text in (each["role"], each["name"], each["value"] or "")):
            yield 0, each


def _lines(indent: int, element: dict, size: tuple[int, int] | None, find: str | None) -> Iterator[str]:
    margin, value = "  " * indent, element["value"] or ""
    line = f"{margin}{element['role']}"
    if element["name"]:
        line += f" {json.dumps(element['name'], ensure_ascii=False)}"
    several = "\n" in value or "\r" in value
    if value and not several:
        line += f" = {json.dumps(value, ensure_ascii=False)}"
    if size is not None and (center := _center(element, size)) is not None:
        line += f" ({center[0]}, {center[1]})"
    if element["states"]:
        line += f" [{', '.join(element['states'])}]"
    yield line
    if several:
        rows = value.splitlines()
        if find is not None and (held := [row for row in rows if find.casefold() in row.casefold()]):
            rows = held
        for row in rows:
            yield f"{margin}  | {row}"


def _center(element: dict, size: tuple[int, int]) -> tuple[int, int] | None:
    """The middle of what of the element is on the screen; None when nothing is."""
    if "offscreen" in element["states"]:
        return None
    left, top = max(element["left"], 0), max(element["top"], 0)
    right, bottom = min(element["right"], size[0]), min(element["bottom"], size[1])
    return ((left + right) // 2, (top + bottom) // 2) if left < right and top < bottom else None
