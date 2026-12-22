"""Model-facing browser tools, on the browser of the computer a task works on."""

import re
from dataclasses import replace

from langchain.tools import ToolRuntime
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from pydantic import TypeAdapter

from computer_use.computers import OS
from computer_use.desktop.browser import BROWSER_PREFIX, ComputerBrowser
from computer_use.tools.common import confirmation
from computer_use.tools.desktop import ConsequenceArg, NeedsConfirmationArg, reply


# The browser server's tools offered, without the prefix: enough to open, read and act on a page. Those that commit
# nothing take no confirmation. Screenshots, uploads, files and diagnostics are left out: the screen covers them, and
# every listed tool costs each call's input.
READ_ONLY = {"list_pages", "select_page", "take_snapshot", "wait_for"}
OFFERED = READ_ONLY | {
    "new_page", "navigate_page", "click", "fill", "fill_form", "press_key", "type_text", "evaluate_script",
    "handle_dialog",
}
# Opening a page is mostly followed by reading it: its snapshot comes along, which saves the agent a step.
SHOWS_PAGE = {"new_page", "navigate_page"}
# What the server's descriptions leave out, said where it holds (prompt rule 7): the browser these tools drive, by the
# computer's OS, and that a call's screen comes after it (ComputerBrowser.browse).
CHROME = ("The browser tools start Google Chrome when it is not running, in a profile of its own: it has none of the "
          "user's tabs or sign-ins and does not see pages opened another way.")
CHROMIUM = ("The browser tools drive the Chromium on this desktop, with the pages and sign-ins it has, and open it when it "
            "is not running.")
DRIVES = {"windows": CHROME, "linux": CHROMIUM}
SNAPSHOT = "The page's snapshot comes with the result."
NAMES_BROWSER = {"new_page", "list_pages"}
RETURNS = "Returns text; the screen comes before your next step."
SELECTED = re.compile(r"^(\d+): .*\[selected\]$", re.M)
CONFIRM = {
    "needs_confirmation": TypeAdapter(NeedsConfirmationArg).json_schema(),
    "consequence": TypeAdapter(ConsequenceArg).json_schema(),
}


def browser_tools(listed: list[dict], browser: ComputerBrowser, os: OS) -> list[BaseTool]:
    """The offered browser tools among those the computer lists, called on its browser."""
    offered = {BROWSER_PREFIX + name for name in OFFERED}
    return [_browser_tool(spec, browser, os) for spec in listed if spec.get("name") in offered]


def _browser_tool(spec: dict, browser: ComputerBrowser, os: OS) -> BaseTool:
    name = spec["name"]
    short = name.removeprefix(BROWSER_PREFIX)
    schema = spec.get("inputSchema", {"type": "object"})
    # No file is written from a page: the tools' file paths are left out.
    properties = {key: value for key, value in schema.get("properties", {}).items() if key != "filePath"}
    required = [key for key in schema.get("required", []) if key in properties]
    confirms = short not in READ_ONLY
    if confirms:
        properties |= CONFIRM
        required = [*required, "needs_confirmation"]
    schema = {**schema, "properties": properties, "required": required}
    shows_page = short in SHOWS_PAGE

    async def call(runtime: ToolRuntime, **args) -> ToolMessage:
        if confirms:
            try:
                confirmation(args)
            except ValueError as error:
                return ToolMessage(f"Not executed: {error}", tool_call_id=runtime.tool_call_id, name=name, status="error")
        # A strict schema has the model write every field: one left out comes as null.
        sent = {
            key: value for key, value in args.items()
            if key not in CONFIRM and not (value is None and key not in required)
        }
        result = await browser.browse(name, sent)
        page = sent.get("pageId") or next(iter(SELECTED.findall(result.text)), None)
        if shows_page and page is not None and result.ok:
            snapshot = await browser.browse(BROWSER_PREFIX + "take_snapshot", {"pageId": int(page)})
            result = replace(result, text=f"{result.text}\n{snapshot.text}")
        return reply(result, runtime.tool_call_id, name)

    said = [spec.get("description") or name]
    said += [SNAPSHOT] if shows_page else []
    said += [DRIVES[os]] if short in NAMES_BROWSER else []
    description = " ".join([*said, RETURNS])
    return StructuredTool.from_function(
        coroutine=call, name=name, description=description, args_schema=schema, infer_schema=False,
    )
