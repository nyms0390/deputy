"""What the window in front says of its own elements, for the desktop agent to read."""

from typing import Annotated

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, tool
from pydantic import Field

from computer_use.computers import ComputerError
from computer_use.desktop.elements import (
    MOST_ELEMENTS, MOST_SECONDS, PAGE_CHARACTERS, ElementsUnread, ScreenElements, report,
)
from computer_use.desktop.executor import ActionResult, Executor
from computer_use.tools.common import CallId
from computer_use.tools.desktop import reply

ABOUT = f"""\
Read the elements of a window, such as buttons, fields, lists and text, as its program tells screen readers of them:
what it holds, not only what is drawn. Does not change the screen.

The window is the one that has the keyboard, with any menu it has open. It is not always the one that looks in front; a
click on a window gives it the keyboard. On Windows, when the desktop or a window too small to see has it, the top
window is read, if one is open.

Each element has a line, inside the less indented one above it: its role, "name", = "value", the (x, y) center in
screenshot pixels, and [states]; a value of several lines follows it, each after a |. An offscreen one, such as what a
list or document has scrolled away, has no center. A password's text, scroll bars and containers with no name, text or
state of note are left out. A call reads up to {MOST_ELEMENTS:,} elements, for up to {MOST_SECONDS} seconds, and a page
of the result has up to {PAGE_CHARACTERS:,} characters. Programs tell as much of themselves as they were made to: some
leave out parts, and some tell nothing."""


def element_tools(executor: Executor, elements: ScreenElements) -> list[BaseTool]:
    @tool(description=ABOUT)
    async def read_ui(
        find: Annotated[str | None, Field(min_length=1, description=(
            "only elements with this text in their role, name or value, in any case; of a value of several lines, "
            "the lines with it"
        ))] = None,
        offset: Annotated[int, Field(ge=0, description=(
            "the character to read on from, as the page before says; the window is read anew"
        ))] = 0,
        *,
        call_id: CallId,
    ) -> ToolMessage:
        if held := await executor.held():
            return reply(held, call_id, "read_ui")
        try:
            screen = await executor.computer.image()
            text = report(await elements.read(), screen.size, find, offset)
        except ComputerError as error:
            return reply(ActionResult(False, f"No screenshot: {error}"), call_id, "read_ui")
        except ElementsUnread as error:
            return reply(ActionResult(False, f"Not read: {error}."), call_id, "read_ui")
        return reply(ActionResult(True, text), call_id, "read_ui")

    return [read_ui]
