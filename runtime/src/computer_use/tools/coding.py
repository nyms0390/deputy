"""The main agent's code tools: bash, write_file and view_image in the conversation's folder on the code runner; and what
the user attached, put in that folder for it."""

import asyncio
import base64
import io
import logging
from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from typing import Annotated

import pypdfium2
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, ToolException, tool
from PIL import Image
from pydantic import Field

from computer_use.files.media import IMAGE_MIME, MAX_IMAGE_SIDE, MAX_MEDIA_BYTES
from computer_use.sandbox import ATTACHMENTS_DIR, CodeRunner, CodeRunnerError, Reference
from computer_use.tools.common import CallId

logger = logging.getLogger(__name__)

RUN_SECONDS = 120  # unless the call says
MAX_RUN_SECONDS = 600
# Images one view_image call shows, files and PDF pages together: each is 1,500 tokens or more to the model.
MAX_VIEWED = 10
# A PDF page is rendered at this many times 72 dpi, as ocr reads it, or smaller where that passes MAX_IMAGE_SIDE.
PDF_SCALE = 2


class Attached:
    """What the user attached, put in the conversation's folder under ATTACHMENTS_DIR. The session's own message's files
    (`media`) replace any of their names, as soon as the message is stored (`put_new`). Each earlier one (in `logs`,
    read from the run's `files`) is put where the folder lacks that revision, as after the folder expired on the
    runner, before the first call of a code tool (`place`): a session with neither never asks the runner. Of files with one
    name, the latest.

    A file is put once: it waits in `new` or `earlier` until it is there. One the folder or the store turns away is
    left out: the main agent finds it missing and says so. CodeRunnerError leaves it, and those after it, to be
    tried again."""

    def __init__(self, runner: CodeRunner, files, thread: str, logs: Sequence, media: Sequence[dict], run: str):
        self.runner, self.files, self.thread, self.run = runner, files, thread, run
        self.new = [(block["filename"], partial(self._put_new, block)) for block in media]
        self.earlier = []
        names = {name for name, _ in self.new}
        for log in reversed(logs):
            for event in reversed(log.events):
                for each in event.get("attachments", ()) if event.get("type") == "input" else ():
                    if each["name"] not in names:
                        names.add(each["name"])
                        self.earlier.append((each["name"], partial(self._put_earlier, log.summary.id, each)))
        self._lock = asyncio.Lock()  # tasks that start together put each file once

    async def put_new(self) -> None:
        async with self._lock:
            await self._put(self.new)

    async def place(self) -> None:
        async with self._lock:
            await self._put(self.new)
            await self._put(self.earlier)

    async def _put(self, waiting: list) -> None:
        while waiting:
            name, put = waiting[0]
            try:
                await put()
            except (ValueError, FileNotFoundError) as error:
                logger.warning("Could not put %s in %s's folder: %s", name, self.thread, error)
            del waiting[0]

    async def _put_new(self, block: dict) -> None:
        await self.runner.put(self.thread, f"{ATTACHMENTS_DIR}/{block['filename']}", base64.b64decode(block["base64"]), self.run)

    async def _put_earlier(self, log: str, each: dict) -> None:
        # A filename alone could still hold an older upload after a failed replacement.
        if not await self.runner.has(self.thread, path := f"{ATTACHMENTS_DIR}/{each['name']}", log):
            await self.runner.put(self.thread, path, await self.files.get_file(log, each["file"]), log)


def folder_of(thread: str) -> str:
    """A conversation's working folder, as its commands see it."""
    return f"/workspace/{thread}"


def told(reference: Reference | None) -> str:
    """What bash says of the project's reference texts; nothing without any."""
    if reference is None:
        return ""
    texts = "; ".join(f"{name} ({version})" if version else name for name, version in reference.texts)
    return (
        f" The reference texts of this conversation's project are in {reference.folder}, which commands can read and not "
        f"change, a folder for each: {texts}."
    )


def coding_tools(
    runner: CodeRunner, thread: str, task: Callable[[], str], ready: Callable[[], Awaitable[None]] | None = None,
    project: str = "", reference: Reference | None = None,
) -> list[BaseTool]:
    """bash, write_file and view_image in the conversation's folder on the code runner. `task` names the log a command
    runs under, by which it is stopped: the turn under way. `ready` is awaited before each call: it puts what the user
    attached in the folder. `project`: the name of the conversation's project, whose `reference` texts its commands can
    read. A runner that cannot be used fails the call, saying so."""
    folder = folder_of(thread)

    async def use(do: Callable[[], Awaitable]):
        try:
            if ready is not None:
                await ready()
            return await do()
        except ValueError as refused:
            raise ToolException(f"Not executed: {refused}.")
        except CodeRunnerError as error:
            raise ToolException(f"Not executed: the code runner could not be used: {error}")

    @tool(description=(
        f"Run commands with bash in your working folder, {folder}, in a Linux environment of your own. It has Python 3 "
        "with numpy, pandas, openpyxl, xlrd (.xls), python-docx, python-pptx, pypdfium2, olefile, oxmsg (Outlook .msg), "
        "Pillow and pillow_heif (HEIC opens after pillow_heif.register_heif_opener()), the 7z command, LibreOffice "
        "(soffice --headless --convert-to docx, pptx, xlsx or pdf: it reads .doc and .ppt, and turns an Office file "
        "into PDF pages), and Noto fonts for Chinese, Japanese and Korean. It is offline, and cannot reach the "
        "user's computers or their files. The folder's files stay for later turns of the conversation; what the user attached "
        f"is in {folder}/{ATTACHMENTS_DIR}. Commands write files only in this folder, which is also their HOME and "
        "TMPDIR; nothing can be written in /tmp. Each call starts afresh in the folder: files stay, variables and cd do not. "
        "Returns the exit code and what the commands printed, stdout and stderr together, cut in the middle when long. "
        "Commands still running when the timeout ends are stopped. A file in the folder that your reply links in "
        f"Markdown by its full path, such as [primes.txt](sandbox:{folder}/primes.txt), is one the user downloads from "
        "there; a picture linked so is shown. On a Windows computer that has its command tools, or a Linux desktop "
        "that shares its files, the computer agent can copy files and folders between that computer and this folder."
        + told(reference)
    ))
    async def bash(
        script: Annotated[str, Field(description="The commands, run with bash in your working folder.")],
        timeout: Annotated[int, Field(ge=1, le=MAX_RUN_SECONDS, description="seconds to let them run")] = RUN_SECONDS,
    ) -> str:
        output = await use(lambda: runner.run(thread, task(), script, timeout, project))
        if output.code is None:
            raise ToolException(f"Stopped: it ran for more than {timeout} seconds. What it printed:\n{output.text}")
        return f"Exit code {output.code}.\n{output.text}"

    @tool
    async def write_file(
        path: Annotated[str, Field(description="A path in your working folder.")],
        content: Annotated[str, Field(description="The file's whole text.")],
    ) -> str:
        """Write a text file in your working folder, replacing any there."""
        return await use(lambda: runner.write(thread, path, content))

    @tool(description=(
        f"Look at images in your working folder, at most {MAX_VIEWED} a call: PNG, JPEG or WebP files, each at most "
        f"{MAX_IMAGE_SIDE} pixels on its long side and {MAX_MEDIA_BYTES // 2**20} MB, and the pages of a PDF, which are "
        "drawn for you. Save any other picture as an image first, such as with Pillow: another format, a frame, a "
        "chart you drew."
    ))
    async def view_image(
        paths: Annotated[list[str], Field(min_length=1, max_length=MAX_VIEWED, description=(
            "Paths in your working folder: images, or PDFs."
        ))],
        call_id: CallId,
        pages: Annotated[list[int] | None, Field(description=(
            "1-based page numbers, when paths is one PDF; omit for all its pages when they fit a call"
        ))] = None,
    ) -> ToolMessage:
        if pages and len(paths) > 1:
            raise ToolException("Not executed: pages goes with one PDF; give each other file a call of its own.")
        content = []
        for path in paths:
            try:
                data = await use(partial(runner.read, thread, path))
            except FileNotFoundError:
                raise ToolException(f"Not executed: there is no {path} in your working folder.")
            if data.startswith(b"%PDF-"):
                shown = await asyncio.to_thread(pdf_images, path, data, pages, MAX_VIEWED - len(content) // 2)
            elif pages:
                raise ToolException(f"Not executed: {path} is not a PDF, so it has no pages to choose.")
            else:
                shown = [(path, data, viewable(path, data))]
            for name, image, mime_type in shown:
                content += [{"type": "text", "text": name},
                            {"type": "image", "base64": base64.b64encode(image).decode(), "mime_type": mime_type}]
            if len(content) // 2 > MAX_VIEWED:
                raise ToolException(f"Not executed: that is more than {MAX_VIEWED} images; look at them over several calls.")
        return ToolMessage(content=content, tool_call_id=call_id, name="view_image")

    tools = [bash, write_file, view_image]
    for each in tools:  # a refused or failed command is the agent's to hear and work around
        each.handle_tool_error = True
    return tools


def viewable(path: str, data: bytes) -> str:
    """The image's type, once it is one a model takes and small enough; ToolException saying how to make it so."""
    try:
        with Image.open(io.BytesIO(data), formats=tuple(IMAGE_MIME)) as image:
            kind, size = image.format, image.size
    except (OSError, Image.DecompressionBombError):
        raise ToolException(f"Not executed: {path} is not a PNG, JPEG or WebP image; save it as one first.") from None
    if max(size) > MAX_IMAGE_SIDE or len(data) > MAX_MEDIA_BYTES:
        raise ToolException(
            f"Not executed: {path} is {size[0]}x{size[1]}, {len(data) // 1024} KB; save a copy at most {MAX_IMAGE_SIDE} "
            f"pixels on its long side and {MAX_MEDIA_BYTES // 2**20} MB first."
        )
    return IMAGE_MIME[kind]


def pdf_images(path: str, data: bytes, pages: list[int] | None, room: int) -> list[tuple[str, bytes, str]]:
    """The PDF's pages asked for, or all of them, each by name as an image a model takes: a PNG, or a JPEG where the
    PNG passes MAX_MEDIA_BYTES. ToolException when they are more than `room`, or a page is not in it."""
    try:
        document = pypdfium2.PdfDocument(data)
    except pypdfium2.PdfiumError as error:
        raise ToolException(f"Not executed: {path} does not open as a PDF ({error}).") from None
    try:
        count = len(document)
        wanted = pages or list(range(1, count + 1))
        if len(wanted) > room:
            raise ToolException(
                f"Not executed: {path} has {count} pages; this call has room for {room} more images, so name the "
                "pages to look at with pages."
            )
        if missing := [number for number in wanted if not 1 <= number <= count]:
            raise ToolException(f"Not executed: {path} has {count} pages, not page {missing[0]}.")
        shown = []
        for number in wanted:
            page = document[number - 1]
            scale = min(PDF_SCALE, MAX_IMAGE_SIDE / max(page.get_size()))
            picture = page.render(scale=scale).to_pil().convert("RGB")
            for kind in ("PNG", "JPEG"):
                buffer = io.BytesIO()
                picture.save(buffer, format=kind)
                if buffer.tell() <= MAX_MEDIA_BYTES:
                    break
            shown.append((f"{path}, page {number}", buffer.getvalue(), IMAGE_MIME[kind]))
        return shown
    finally:
        document.close()
