import io
import json

import httpx
import pytest
from PIL import Image, ImageDraw
from pydantic import SecretStr

import computer_use.desktop.executor
import computer_use.desktop.screen

from computer_use.adapters import build_screen_judge
from computer_use.desktop.decisions import SAME_SCREEN, DecisionsJudge


def judge_answering(probability: float, asked: list[dict]) -> DecisionsJudge:
    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        asked.append(body)
        answers = [{"type": "predicate", "name": q["name"], "probability": probability} for q in body["questions"]]
        return httpx.Response(200, json={"answers": answers})

    return DecisionsJudge("test-key", transport=httpx.MockTransport(respond))


async def test_same_screen_compares_two_screens():
    asked: list[dict] = []
    assert await judge_answering(0.9, asked).same_screen(b"before", b"after")
    images = [part for part in asked[0]["input"][0]["content"] if part["type"] == "input_image"]
    assert len(images) == 2 and asked[0]["questions"][0]["instructions"] == SAME_SCREEN


async def test_a_failed_request_answers_no():
    judge = DecisionsJudge("test-key", transport=httpx.MockTransport(lambda request: httpx.Response(500)))
    assert await judge.same_screen(b"before", b"after") is False


def test_the_judge_is_built_only_with_an_openai_key(settings):
    assert build_screen_judge(settings.model_copy(update={"openai_api_key": None})) is None
    assert isinstance(build_screen_judge(settings.model_copy(update={"openai_api_key": SecretStr("test-key")})), DecisionsJudge)


class Judge:
    """A screen judge that answers `same` to whether a changed screen is the same screen."""

    def __init__(self, same: bool):
        self.same = same

    async def same_screen(self, before: bytes, after: bytes) -> bool:
        return self.same


def drawn(row: int) -> bytes:
    image = Image.new("RGB", (1280, 800), "white")
    ImageDraw.Draw(image).rectangle((0, 40 * row, 1280, 40 * row + 30), fill="black")
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def quick(monkeypatch, fast_polls):
    monkeypatch.setattr(computer_use.desktop.executor, "SETTLE_SECONDS", 0.05)
    monkeypatch.setattr(computer_use.desktop.executor, "MOVING_WATCH_SECONDS", 0)
    monkeypatch.setattr(computer_use.desktop.screen, "SETTLE_QUIET_SECONDS", 0.02)


@pytest.mark.parametrize("same, sent", [(True, True), (False, False)])
async def test_a_key_on_a_changed_screen_is_sent_only_if_the_judge_sees_the_same_screen(
    computer, executor, quick, same, sent,
):
    computer.screen = lambda: drawn(0)
    executor.judge = Judge(same)
    await executor.observe("start")
    computer.screen = lambda: drawn(15)
    result = await executor.run("hold_key", {"text": "x", "duration": 0.2})
    assert result.ok is sent and bool(computer.calls) is sent
