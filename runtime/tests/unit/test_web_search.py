"""The web_search tool of the main and coding agents: offered where the deployment turns it on and the user has not
turned it off; one call to the agent's own model with its provider's built-in web search, and its answer with sources."""

import json

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from computer_use.agent.catalog import search_price
from computer_use.config import Choice, RunChoices
from computer_use.tools import web_search as web_search_module
from computer_use.tools.web_search import report, searches_of, web_search_tool

from conftest import SMALL, ScriptedModel, coding_script, events_of, run_turn, tool_call, use_script

ON = {"web_search": True}


def responses_body(searched: bool = True) -> dict:
    output = [{"type": "web_search_call", "id": "ws_1", "status": "completed",
               "action": {"type": "search", "query": "deputy release"}}] if searched else []
    output.append({
        "type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
        "content": [{"type": "output_text", "text": "Version 0.1.8 came out in December.", "annotations": [
            {"type": "url_citation", "url": "https://example.com/release", "title": "Release notes",
             "start_index": 0, "end_index": 10},
            {"type": "url_citation", "url": "https://example.com/release", "title": "Release notes",
             "start_index": 11, "end_index": 20},
        ]}],
    })
    return {
        "id": "resp_1", "object": "response", "created_at": 0, "status": "completed", "model": "gpt-5.5",
        "output": output, "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
        "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
                  "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}},
    }


@pytest.fixture
def provider(monkeypatch):
    """OpenAI, answering every request with `body`; records the requests and the choices models were built for."""
    seen = {"requests": [], "choices": [], "body": responses_body()}

    def answer(request: httpx.Request) -> httpx.Response:
        seen["requests"].append(json.loads(request.content))
        return httpx.Response(200, json=seen["body"])

    def build(choice: Choice, _settings, stream: bool = False, **_):
        seen["choices"].append(choice)
        return ChatOpenAI(
            model=choice.model.partition(":")[2], use_responses_api=True, reasoning_effort=choice.effort,
            api_key="test", disable_streaming=not stream, max_retries=0,
            http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(answer)),
        )

    monkeypatch.setattr(web_search_module, "build_chat_model", build)
    return seen


async def test_searches_with_openais_tool_and_lists_sources(settings, provider):
    searching = web_search_tool(settings, Choice("openai:gpt-5.5", "low"))

    text = await searching.ainvoke({"question": "When did deputy 0.1.8 come out?"})

    request = provider["requests"][0]
    assert request["model"] == "gpt-5.5"
    assert {"type": "web_search"} in request["tools"]
    assert request["reasoning"]["effort"] == "low"
    assert "When did deputy 0.1.8 come out?" in json.dumps(request["input"])
    assert text == ("Version 0.1.8 came out in December.\n\nSources:\n"
                    "- Release notes <https://example.com/release>")


def test_binds_anthropics_tool_for_claude(settings, monkeypatch):
    model = ScriptedModel(messages=iter([]), received=[], bindings=[])
    monkeypatch.setattr(web_search_module, "build_chat_model", lambda choice, _s, stream=False, **_: model)

    web_search_tool(settings, Choice("anthropic:claude-haiku-5-5", "low"))

    assert model.bindings[0]["tools"] == [{"type": "web_search_20250305", "name": "web_search", "max_uses": 5}]


def test_no_search_for_other_providers(settings):
    assert web_search_tool(settings, Choice("ollama:llama", "low")) is None


async def test_says_when_the_model_did_not_search(settings, provider):
    provider["body"] = responses_body(searched=False)

    text = await web_search_tool(settings, Choice("openai:gpt-5.5", "low")).ainvoke({"question": "Anything?"})

    assert "answered without searching" in text


async def test_a_refused_search_is_a_tool_error(settings, monkeypatch):
    def refuse(request):
        return httpx.Response(400, json={"error": {"message": "Tool web_search is blocked", "type": "invalid_request_error"}})

    monkeypatch.setattr(web_search_module, "build_chat_model", lambda choice, _s, stream=False, **_: ChatOpenAI(
        model="gpt-5.5", use_responses_api=True, api_key="test", max_retries=0,
        http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(refuse)),
    ))
    searching = web_search_tool(settings, Choice("openai:gpt-5.5", "low"))

    result = await searching.ainvoke(tool_call("w1", "web_search", question="Anything?"))

    assert isinstance(result, ToolMessage)
    assert "Web search failed" in result.content and "blocked" in result.content


def test_report_reads_anthropic_and_standard_blocks():
    anthropic = AIMessage(content=[
        {"type": "server_tool_use", "name": "web_search", "id": "s1", "input": {"query": "q"}},
        {"type": "web_search_tool_result", "tool_use_id": "s1", "content": []},
        {"type": "text", "text": "Answer.", "citations": [
            {"type": "web_search_result_location", "url": "https://a.example", "title": "A", "cited_text": "..."}]},
    ])
    standard = AIMessage(content=[
        {"type": "server_tool_call", "name": "web_search", "id": "ws_1", "args": {"query": "q"}},
        {"type": "text", "text": "Answer.", "annotations": [{"type": "citation", "url": "https://a.example", "title": "A"}]},
    ])

    assert report(anthropic) == report(standard) == "Answer.\n\nSources:\n- A <https://a.example>"


def test_counts_the_searches_a_reply_ran():
    openai = AIMessage(content=[
        {"type": "web_search_call", "id": "1", "action": {"type": "search", "query": "a"}},
        {"type": "web_search_call", "id": "2", "action": {"type": "open_page"}},
        {"type": "web_search_call", "id": "3", "action": {"type": "search", "query": "b"}},
        {"type": "text", "text": "x"},
    ])
    anthropic = AIMessage(content=[{"type": "server_tool_use", "name": "web_search", "id": "s1"}],
                          response_metadata={"usage": {"server_tool_use": {"web_search_requests": 4}}})

    assert (searches_of(openai), searches_of(anthropic)) == (2, 4)


def test_a_deployment_prices_searches_itself():
    assert (search_price(None, "openai:gpt-5.5"), search_price(None, "anthropic:claude-x")) == (10.0, 10.0)
    assert search_price(14.0, "openai:gpt-5.6-luna") == 14.0  # Azure OpenAI: Grounding with Bing rates
    assert search_price(None, "ollama:llama") is None


def main_tools(model) -> list[str]:
    return [getattr(each, "name", None) for each in model.bindings[0]["tools"]]


async def test_main_agent_searches_with_its_own_model(settings, monkeypatch, provider, computer):
    settings.openai_api_key = SecretStr("sk-offline")
    main_replies = [AIMessage(content="", tool_calls=[tool_call("s1", "web_search", question="Latest deputy?")]),
                    AIMessage("0.1.8.")]
    _, main_model = use_script(monkeypatch, [], main=main_replies)
    choices = RunChoices(agents={"main": {"model": SMALL, "effort": "high"}})

    reply = await run_turn(settings.model_copy(update=ON), "Latest deputy?", max_steps=10, computer=computer,
                           choices=choices)

    assert reply.reply == "0.1.8."
    assert "web_search" in main_tools(main_model)
    assert provider["choices"] == [Choice(SMALL, "high")]  # the main agent's model and effort
    result = next(m for m in main_model.received[1] if isinstance(m, ToolMessage))
    assert "https://example.com/release" in result.content
    # Its tokens are the main agent's, and its searches are counted and priced, as the provider bills them on top.
    end = next(event for event in events_of(settings, reply.run) if event["type"] == "end")
    main = next(each for each in end["agents"] if each["agent"] == "main")
    assert (main["model"], main["usage"]["input"], main["usage"]["output"]) == (SMALL, 10, 5)
    assert end["searches"] == main["searches"] == 1
    # Priced at OpenAI's list price, $10 per 1,000 searches, into the agent's cost and the run's.
    assert main["cost"]["search"] == pytest.approx(0.01)
    assert end["cost"]["search"] == pytest.approx(0.01)


@pytest.mark.parametrize("offered, wanted", [(False, True), (True, False)])
async def test_no_web_search_unless_offered_and_wanted(settings, monkeypatch, computer, offered, wanted):
    _, main_model = use_script(monkeypatch, [], main=[AIMessage("Hi.")])

    await run_turn(settings.model_copy(update={"web_search": offered}), "Hello", max_steps=10, computer=computer,
                   choices=RunChoices(web_search=wanted))

    assert "web_search" not in main_tools(main_model)



async def test_the_coding_agent_searches_too_and_its_task_counts_it(settings, monkeypatch, provider, computer, code_runner):
    hand = AIMessage(content="", tool_calls=[tool_call("m1", "start_task", agent="coding", title="Docs", task="Check.")])
    use_script(monkeypatch, [], main=[hand, AIMessage("Done.")])
    coding = coding_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("k1", "web_search", question="Latest deputy?")]),
        AIMessage("It is 0.1.8."),
    ])

    result = await run_turn(settings.model_copy(update=ON), "check", max_steps=10, computer=computer,
                            code_runner=code_runner)

    assert "web_search" in main_tools(coding)
    # The main agent's tool and then the coding agent's, each with that agent's model and effort (here the same).
    assert provider["choices"] == [Choice("openai:gpt-6.1-terra", "medium")] * 2
    answer = next(m for m in coding.received[1] if isinstance(m, ToolMessage))
    assert "https://example.com/release" in answer.content
    task_end = next(e for e in events_of(settings, result.run) if e["type"] == "end" and e.get("searches"))
    assert task_end["searches"] == 1


async def test_the_desktop_agent_has_no_web_search(settings, monkeypatch, provider, computer):
    computer_model, _ = use_script(monkeypatch, [AIMessage("Nothing to do.")])

    await run_turn(settings.model_copy(update=ON), "open notepad", max_steps=10, computer=computer)

    assert "web_search" not in main_tools(computer_model)


async def test_the_search_call_waits_longer_and_never_retries(settings, monkeypatch):
    built = {}

    def build(choice, _settings, stream=False, **limits):
        built.update(limits)
        return ScriptedModel(messages=iter([]), received=[], bindings=[])

    monkeypatch.setattr(web_search_module, "build_chat_model", build)
    web_search_tool(settings, Choice("openai:gpt-5.5", "low"))

    assert built == {"timeout": web_search_module.SEARCH_TIMEOUT, "retries": 0}


class Log:
    """A turn's log as the tool sees it: what it was told of searches, and calls cut off."""

    run = "turn-1"

    def __init__(self):
        self.searches, self.cut_calls = [], 0

    def searched(self, usage, searches, price, agent=None):
        self.searches.append(searches)

    def cut(self):
        self.cut_calls += 1


async def test_a_turn_stops_searching_after_the_limit(settings, provider):
    log = Log()
    searching = web_search_tool(settings, Choice("openai:gpt-5.5", "low"), lambda: log)

    answers = [await searching.ainvoke({"question": f"q{n}"}) for n in range(web_search_module.MAX_SEARCH_CALLS + 1)]

    assert len(provider["requests"]) == web_search_module.MAX_SEARCH_CALLS
    assert answers[-1].startswith("Not searched")


async def test_a_search_cut_off_leaves_the_cost_unknown_but_a_refused_one_does_not(settings, monkeypatch):
    def answer(request):
        if b"refuse" in request.content:
            return httpx.Response(400, json={"error": {"message": "blocked", "type": "invalid_request_error"}})
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(web_search_module, "build_chat_model", lambda choice, _s, stream=False, **_: ChatOpenAI(
        model="gpt-5.5", use_responses_api=True, api_key="test", max_retries=0,
        http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(answer)),
    ))
    log = Log()
    searching = web_search_tool(settings, Choice("openai:gpt-5.5", "low"), lambda: log)

    await searching.ainvoke(tool_call("w1", "web_search", question="refuse this"))
    assert log.cut_calls == 0
    await searching.ainvoke(tool_call("w2", "web_search", question="slow one"))
    assert log.cut_calls == 1


def test_the_deployment_price_is_for_openai_models_only():
    assert search_price(14.0, "anthropic:claude-x") == 10.0

