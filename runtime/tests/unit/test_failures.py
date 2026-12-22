from types import SimpleNamespace

import anthropic
import httpx
import openai
import pytest
from langchain_anthropic.chat_models import _handle_anthropic_bad_request
from langchain_openai.chat_models.base import _convert_responses_chunk_to_generation_chunk, _handle_openai_bad_request
from langgraph.errors import GraphRecursionError

from computer_use.agent.failures import error_code, failed_in_stream
from computer_use.computers import ComputerError

REQUEST = httpx.Request("POST", "https://api.invalid/v1/responses")


def status_error(sdk, status: int) -> Exception:
    return sdk.APIStatusError("refused", response=httpx.Response(status, request=REQUEST), body=None)


@pytest.mark.parametrize("sdk", [openai, anthropic])
@pytest.mark.parametrize(("status", "code"), [
    (401, "E-MODEL-KEY"),
    (403, "E-MODEL-KEY"),
    (429, "E-MODEL-LIMIT"),
    (400, "E-MODEL-REQUEST"),
    (404, "E-MODEL-REQUEST"),
    (500, "E-MODEL-DOWN"),
    (529, "E-MODEL-DOWN"),
])
def test_a_model_api_error_is_coded_by_its_status(sdk, status, code):
    assert error_code(status_error(sdk, status)) == code


@pytest.mark.parametrize("sdk", [openai, anthropic])
def test_a_model_api_that_cannot_be_reached_or_times_out_is_down(sdk):
    assert error_code(sdk.APIConnectionError(request=REQUEST)) == "E-MODEL-DOWN"
    assert error_code(sdk.APITimeoutError(request=REQUEST)) == "E-MODEL-DOWN"


# An error the model API sends in a stream it has opened (HTTP 200), as each SDK raises it: OpenAI's a bare APIError
# with the error object as its body, Anthropic's a status error with status 200 and the whole event as its body.
def stream_error(sdk, kind: str) -> Exception:
    error = {"type": kind, "message": "from the stream"}
    if sdk is openai:
        return openai.APIError("from the stream", REQUEST, body=error)
    response = httpx.Response(200, request=REQUEST)
    return anthropic.APIStatusError("from the stream", response=response, body={"type": "error", "error": error})


@pytest.mark.parametrize(("sdk", "kind", "code"), [
    (openai, "server_error", "E-MODEL-DOWN"),
    (anthropic, "overloaded_error", "E-MODEL-DOWN"),
    (anthropic, "api_error", "E-MODEL-DOWN"),
    (openai, "rate_limit_exceeded", "E-MODEL-LIMIT"),
    (anthropic, "rate_limit_error", "E-MODEL-LIMIT"),
    (openai, "invalid_request_error", "E-MODEL-REQUEST"),
    (anthropic, "invalid_request_error", "E-MODEL-REQUEST"),
])
def test_an_error_in_an_open_stream_is_coded_by_its_type(sdk, kind, code):
    assert error_code(stream_error(sdk, kind)) == code


def overflow(sdk) -> Exception:
    """A request longer than the model's context window, refused as each API does, raised as LangChain raises it.
    Uses each integration's private handler, so an upgrade that changes what it raises fails here."""
    response = httpx.Response(400, request=REQUEST)
    if sdk is openai:
        error = {"type": "invalid_request_error", "code": "context_length_exceeded",
                 "message": "Your input exceeds the context window of this model."}
        refused, handle = openai.BadRequestError("refused", response=response, body=error), _handle_openai_bad_request
    else:
        error = {"type": "invalid_request_error", "message": "prompt is too long: 1048577 tokens > 1048576 maximum"}
        refused = anthropic.BadRequestError(error["message"], response=response, body={"type": "error", "error": error})
        handle = _handle_anthropic_bad_request
    with pytest.raises(Exception) as raised:
        handle(refused)
    return raised.value


@pytest.mark.parametrize("sdk", [openai, anthropic])
def test_a_request_longer_than_the_context_window_is_its_own_failure(sdk):
    assert error_code(overflow(sdk)) == "E-CONTEXT-FULL"
    assert not failed_in_stream(overflow(sdk))


def test_an_overflow_the_responses_api_reports_in_its_stream_is_its_own_failure():
    event = SimpleNamespace(type="error", code="context_length_exceeded", message="Your input exceeds the context window.")
    with pytest.raises(ValueError) as raised:
        _convert_responses_chunk_to_generation_chunk(event, 0, 0, 0)
    assert error_code(raised.value) == "E-CONTEXT-FULL"


def test_another_refused_request_is_not_an_overflow():
    assert error_code(ValueError("invalid_prompt: the request was flagged")) == "E-UNKNOWN"


def test_the_desktop_the_call_limit_and_anything_else():
    assert error_code(ComputerError("screenshot failed: X connection failed: error 1")) == "E-DESKTOP"
    assert error_code(GraphRecursionError("Recursion limit of 70 reached")) == "E-CALL-LIMIT"
    assert error_code(ValueError("something else")) == "E-UNKNOWN"


@pytest.mark.parametrize("sdk", [openai, anthropic])
def test_only_a_stream_that_failed_on_the_apis_side_is_worth_another_try(sdk):
    # What the SDK retries itself (a failing status, no connection) or what would fail again is not.
    assert failed_in_stream(stream_error(sdk, "server_error"))
    assert failed_in_stream(stream_error(sdk, "overloaded_error"))
    assert failed_in_stream(stream_error(sdk, "rate_limit_error"))
    assert not failed_in_stream(stream_error(sdk, "invalid_request_error"))
    assert not failed_in_stream(status_error(sdk, 500))
    assert not failed_in_stream(sdk.APIConnectionError(request=REQUEST))
    assert not failed_in_stream(ValueError("not the model API"))
