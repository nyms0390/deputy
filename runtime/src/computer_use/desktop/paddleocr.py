"""TextReader over a PaddleOCR inference server: PP-OCR for text lines, PaddleOCR-VL for layout and HTML.

Each endpoint takes one image as a multipart upload. The raw ones answer with a list of pages, each `{"res": {...}}`:
text lines in `rec_texts`, `rec_scores` and `rec_boxes`, layout blocks in `parsing_res_list`. The HTML one answers
with an HTML fragment that the server renders from the same layout blocks, leaving out headers, footers and page
numbers."""

import logging
import math
import time
from collections.abc import Callable

import httpx

from computer_use.computers import Status
from computer_use.desktop.ocr import Block, Box, Line, OcrError

TEXT_PATH = "/infer/v6/raw"
LAYOUT_PATH = "/infer/vl/raw"
HTML_PATH = "/infer/vl/html"
# The server runs one request per model at a time and queues the rest; layout on a full screen takes seconds.
TIMEOUT_SECONDS = 120
# The server's request log tells callers apart by this header.
CALLER = "computer-use"
# The server's own check, which answers while a model is busy: whether it is up and every model has loaded.
PROBE_PATH = "/probe"
PROBE_SECONDS = 3
# How long a status read stands, so the settings page, which asks every second or two, does not ask the server as often.
STATUS_SECONDS = 30.0

logger = logging.getLogger(__name__)


class PaddleOcrReader:
    def __init__(self, url: str, transport: httpx.AsyncBaseTransport | None = None):
        self._http = httpx.AsyncClient(
            base_url=url.rstrip("/"), headers={"X-Caller": CALLER}, timeout=TIMEOUT_SECONDS, transport=transport,
        )
        self.url = url
        self._status: tuple[float, Status] | None = None

    async def status(self) -> Status:
        if self._status is not None and time.monotonic() - self._status[0] < STATUS_SECONDS:
            return self._status[1]
        try:
            response = await self._http.get(PROBE_PATH, timeout=PROBE_SECONDS)
            response.raise_for_status()
            probe = response.json()
            if not isinstance(probe, dict):
                raise ValueError("not a JSON object")
            if probe.get("loaded") is False:
                why = probe.get("error")
                status = Status(False, f"OCR service: at {self.url}, but not every model has loaded"
                                       + (f" ({why})" if isinstance(why, str) and why else ""))
            else:
                status = Status(True, "OCR service: connected")
        except httpx.HTTPError as error:
            status = Status(False, f"OCR service: not reachable at {self.url} ({type(error).__name__}: {error})")
        except ValueError as error:
            status = Status(False, f"OCR service: {self.url} answered its probe with something unexpected ({error})")
        if self._status is None or self._status[1].connected != status.connected:  # each change, not each check
            (logger.info if status.connected else logger.warning)("%s", status.detail)
        self._status = (time.monotonic(), status)
        return status

    async def lines(self, png: bytes) -> list[Line]:
        return await self._read(TEXT_PATH, png, _lines)

    async def blocks(self, png: bytes) -> list[Block]:
        return await self._read(LAYOUT_PATH, png, _blocks)

    async def html(self, png: bytes) -> str:
        return await self._read(HTML_PATH, png, None)

    async def _read[T](self, path: str, png: bytes, parse: Callable[[list[dict]], T] | None) -> T | str:
        """The image read at `path`, parsed from its pages, or the answer's text without `parse`; a failure is also
        logged, with the cause the model is not told."""
        try:
            response = await self._post(path, png)
            return response.text if parse is None else parse(_pages(response))
        except OcrError as error:
            cause = f" ({type(error.__cause__).__name__}: {error.__cause__})" if error.__cause__ else ""
            logger.warning("OCR request to %s%s failed: %s%s", self.url.rstrip("/"), path, error, cause)
            raise

    async def _post(self, path: str, png: bytes) -> httpx.Response:
        try:
            response = await self._http.post(path, files={"file": ("screen.png", png, "image/png")})
        except httpx.HTTPError as error:
            raise OcrError(f"the OCR service could not be reached ({type(error).__name__})") from error
        if response.status_code in (429, 503):
            raise OcrError(f"the OCR service is busy or its model is not loaded (HTTP {response.status_code})")
        if response.status_code == 404:  # a server from before this endpoint
            raise OcrError(f"the OCR service at this address does not offer {path} (HTTP 404)")
        if response.status_code != 200:
            raise OcrError(f"the OCR service refused the image (HTTP {response.status_code})")
        return response


def _pages(response: httpx.Response) -> list[dict]:
    try:
        pages = response.json()
    except ValueError:
        raise OcrError("the OCR service answered with something other than JSON") from None
    if not isinstance(pages, list) or not all(isinstance(page, dict) and isinstance(page.get("res"), dict)
                                              for page in pages):
        raise OcrError("the OCR service answered without a list of page results")
    return [page["res"] for page in pages]


def _lines(pages: list[dict]) -> list[Line]:
    lines = []
    for res in pages:
        texts, scores, boxes = res.get("rec_texts"), res.get("rec_scores"), res.get("rec_boxes")
        if not (isinstance(texts, list) and isinstance(scores, list) and isinstance(boxes, list)
                and len(texts) == len(scores) == len(boxes)):
            raise OcrError("the OCR service answered without aligned text lines, scores and boxes")
        for text, score, box in zip(texts, scores, boxes):
            lines.append(Line(_text(text), _box(box), _score(score)))
    return lines


def _blocks(pages: list[dict]) -> list[Block]:
    blocks = []
    for res in pages:
        parsed = res.get("parsing_res_list")
        if not isinstance(parsed, list):
            raise OcrError("the OCR service answered without layout blocks")
        for block in parsed:
            if not isinstance(block, dict):
                raise OcrError("the OCR service answered with a malformed layout block")
            box = block.get("block_bbox")
            blocks.append(Block(
                _text(block.get("block_label")), _text(block.get("block_content")),
                None if box is None else _box(box),
            ))
    return blocks


def _text(value) -> str:
    if not isinstance(value, str):
        raise OcrError("the OCR service answered with text that is not a string")
    return value


def _number(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise OcrError("the OCR service answered with a number that is not finite")
    return value


def _score(value) -> float:
    score = _number(value)
    if not 0 <= score <= 1:
        raise OcrError("the OCR service answered with a score outside 0 to 1")
    return float(score)


def _box(value) -> Box:
    if not isinstance(value, list) or len(value) != 4:
        raise OcrError("the OCR service answered with a box that is not four numbers")
    x0, y0, x1, y1 = (round(_number(each)) for each in value)
    return x0, y0, x1, y1
