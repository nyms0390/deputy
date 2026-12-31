"""The runtime emits the same v8 event contract the web projects, without reading prose: a turn's log, its task's
and the next turn's."""

import base64
import json
from pathlib import Path
from typing import get_args

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from computer_use.files.media import MEDIA_TYPES
from computer_use.tools.desktop import desktop_tools, reply
from computer_use.storage import FORMAT, MAIN, TASK
from computer_use.computers import Frame
from computer_use.desktop.actions import ACTIONS, BATCHABLE, CLICKS, KEYBOARD
from computer_use.desktop.executor import ActionResult
from computer_use.events import ActionReason, NoteCode, shown_args
from computer_use.storage import supported
from computer_use_cli.render import line
from conftest import control_file
from conftest import read_events, run_dir
from conftest import fixture_png, new_log, run_file


def test_cli_and_runtime_show_the_same_action_arguments():
    args = {
        "actions": [{"action": "scroll", "amount": 0, "x": None}, "older action"],
        "label": "", "repeat": False, "optional": None,
    }
    expected = {"actions": [{"action": "scroll", "amount": 0}, "older action"], "label": "", "repeat": False}
    assert shown_args(args) == expected
    event = {"type": "action", "n": 1, "tool": "computer_batch", "args": args, "status": "success"}
    assert line(event) == f"[  1] computer_batch {json.dumps(expected, ensure_ascii=False)}"


@pytest.mark.parametrize("block, marked", [
    ({"type": "compaction", "content": "Summary: 20 files read.", "signature": "sig"}, True),  # Anthropic
    ({"type": "compaction", "id": "cmp_1", "encrypted_content": "opaque"}, True),  # OpenAI
    ({"type": "compaction", "content": None}, False),  # Anthropic wrote no summary: nothing was replaced
])
async def test_a_reply_whose_call_summarized_the_conversation_is_marked(settings, block, marked):
    log = await new_log(settings.data_dir)
    await log.model(AIMessage(content=[block, {"type": "text", "text": "Done."}]), MAIN)

    assert read_events(run_dir(settings, log.run))[-1].get("compacted") == (True if marked else None)


async def test_shared_web_fixture_matches_runtime_writers(settings):
    records = json.loads((Path(__file__).parents[1] / "fixtures/events-v8.json").read_text())["records"]
    for events in records:
        start = events[0]
        log = await new_log(settings.data_dir)
        if start["kind"] == TASK:
            log.start_task(start["thread"], start["session"], start["parent"], start["id"], start["agent"],
                           start["goal"], start["title"])
        else:
            log.start(start["goal"], start["thread"], settings.computer_model, settings.main_model, start["computers"],
                      session=start["session"])
        written = read_events(run_dir(settings, log.run))
        assert start["v"] == FORMAT and supported(written)
        for field in ("kind", "thread", "session", "goal", *(("parent", "id", "agent", "title") if start["kind"] == TASK else ())):
            assert written[0][field] == start[field], field
        await written_as_in(settings, log, events[1:])


async def written_as_in(settings, log, events: list[dict]) -> None:
    for event in events:
        if event["type"] == "note":
            assert event["code"] in get_args(NoteCode)
            log.note(event["text"], event["code"], **event.get("data", {}))
            written = read_events(run_dir(settings, log.run))[-1]
            assert written["code"] == event["code"]
            assert written["text"] == event["text"]
            assert written["data"] == event.get("data", {})
        elif event["type"] == "action":
            reason = event.get("reason")
            assert reason is None or reason in get_args(ActionReason)
            frame = Frame.of(fixture_png("EVENT-CONTRACT")) if event["screenshot"] else None
            result = reply(ActionResult(event["status"] == "success", event["result"], frame, reason=reason),
                           event["id"], event["tool"])
            call = {"id": event["id"], "name": event["tool"], "args": event["args"]}
            await log.action(call, result, event.get("agent"), event.get("gate", ()))
            written = read_events(run_dir(settings, log.run))[-1]
            for field in ("tool", "id", "args", "n", "status", "result", "reason", "screenshot"):
                assert written[field] == event[field], field
            assert written.get("gate") == event.get("gate")  # how the gate settled each of its steps
            assert written["message"]["data"]["artifact"]["reason"] == reason
        elif event["type"] == "confirm":  # a step the gate kept for the reviewer or the user
            call = {"id": event["id"], "name": event["tool"]}
            png = fixture_png("EVENT-CONTRACT") if event["screenshot"] else None
            await log.confirm(call, event["args"], event["consequence"], png, event["auto_review"],
                              part=event.get("part"), read=event["read"], entry=event["entry"], files=event["files"],
                              waits=event["waits"], why=event.get("why", ""))
            written = read_events(run_dir(settings, log.run))[-1]
            assert {key: value for key, value in written.items() if key != "time"} == {
                key: value for key, value in event.items() if key != "time"}
        elif event["type"] == "review":  # what the reviewer reported of it, and the rule that kept it
            told = {key: value for key, value in event.items()
                    if key not in ("type", "time", "id", "allow", "waits", "part")}
            log.review(event["id"], event["allow"], told, event.get("part"), event["waits"])
            written = read_events(run_dir(settings, log.run))[-1]
            assert {key: value for key, value in written.items() if key != "time"} == {
                key: value for key, value in event.items() if key != "time"}
        elif event["type"] == "decision":
            log.decision(event["id"], event["outcome"], event["note"], event["by"], event.get("part"),
                         event.get("always", ""))
            written = read_events(run_dir(settings, log.run))[-1]
            assert {key: value for key, value in written.items() if key != "time"} == {
                key: value for key, value in event.items() if key != "time"}
        elif event["type"] == "task":
            log.task(event["id"], event["agent"], event["brief"], event["title"], event["record"])
            written = read_events(run_dir(settings, log.run))[-1]
            for field in ("state", "id", "agent", "brief", "title", "record"):
                assert written[field] == event[field], field
        elif event["type"] == "plan":
            log.plan({"version": event["version"], "steps": event["steps"]})
            written = read_events(run_dir(settings, log.run))[-1]
            for field in ("version", "steps"):
                assert written[field] == event[field], field
        elif event["type"] == "end":
            log.end(event["stop_reason"], event["summary"], agent_stop_reason=event.get("agent_stop_reason"))
            written = read_events(run_dir(settings, log.run))[-1]
            for field in ("stop_reason", "summary", "agent_stop_reason"):
                assert written.get(field) == event.get(field), field
            # The gate's work in the log, summed from its actions: each number the report and the eval read.
            assert ("gate" in written) is ("gate" in event)
            assert written.get("gate", {}) | event.get("gate", {}) == written.get("gate", {})
        elif event["type"] == "model":
            calls = [{**call, "id": f"call-{n}"} for n, call in enumerate(event["tool_calls"])]
            summary = [{"type": "compaction", "content": "Summary."}] if event.get("compacted") else []
            content = [*summary, {"type": "text", "text": event["text"]}]
            await log.model(AIMessage(content=content, tool_calls=calls), event.get("agent"))
            written = read_events(run_dir(settings, log.run))[-1]
            assert written.get("agent") == event.get("agent")
            assert written.get("compacted") == event.get("compacted")
            for field in ("text", "tool_calls"):
                assert written[field] == event[field], field
        elif event["type"] == "input":  # the user's message, with what they attached
            types = {extension: media_type for media_type, extension in MEDIA_TYPES.items()}
            attached = [
                {"type": "image" if each["file"].endswith(".png") else "file", "base64": "AAAA",
                 "mime_type": types[each["file"].rsplit(".", 1)[1]], "filename": each["name"]}
                for each in event["attachments"]
            ]
            await log.input(HumanMessage(content=[{"type": "text", "text": "See these."}, *attached]), "message",
                            event.get("agent"))
            written = read_events(run_dir(settings, log.run))[-1]
            assert (written.get("agent"), written["attachments"]) == (event.get("agent"), event["attachments"])
        else:
            raise AssertionError(f"no writer checked for {event['type']} events")


def test_action_classification_covers_the_actual_tools_and_dispatch(executor):
    tools = {tool.name: tool for tool in desktop_tools(executor)}
    assert set(ACTIONS) == set(executor._actions)
    assert set(tools) == {*ACTIONS, "computer_batch"}
    assert set(BATCHABLE) <= set(ACTIONS)
    assert set(CLICKS) <= set(BATCHABLE)
    assert set(KEYBOARD) <= set(BATCHABLE)
    for name, tool in tools.items():
        # The call id is injected by LangChain, never asked of the model or required in batch arguments.
        schema = tool.tool_call_schema.model_json_schema()
        assert "call_id" not in schema["properties"]


async def test_refusal_metadata_survives_tool_invocation_and_batch_stop(executor, settings, computer):

    tools = {tool.name: tool for tool in desktop_tools(executor)}
    control_file(settings).write("user", "manual")
    call = {"type": "tool_call", "id": "blocked", "name": "computer_batch", "args": {
        "actions": [{"action": "left_click", "coordinate": [10, 10]}],
    }}
    result = await tools["computer_batch"].ainvoke(call)
    assert result.tool_call_id == "blocked" and result.status == "error"
    assert result.artifact == {"reason": "userControl"}
    assert computer.calls == []


async def test_a_partially_executed_batch_is_not_reported_as_wholly_held_back(executor, settings, computer):

    click = computer.click

    async def take_over_after_click(*args):
        await click(*args)
        control_file(settings).write("user", "manual")

    computer.click = take_over_after_click
    tools = {tool.name: tool for tool in desktop_tools(executor)}
    result = await tools["computer_batch"].ainvoke({"type": "tool_call", "id": "partial", "name": "computer_batch",
        "args": {"actions": [{"action": "left_click", "coordinate": [10, 10]},
                             {"action": "left_click", "coordinate": [20, 20]}]}})
    assert len(computer.calls) == 1
    assert result.status == "error" and result.artifact == {"reason": None}
    assert "Stopped at action 2 of 2" in str(result.content)


async def test_an_action_with_several_images_lists_them_all(settings):
    """view_image's files and pages are each a picture of the step; the first stays its screen."""
    log = await new_log(settings.data_dir)
    log.start("Look", "thread", settings.computer_model, settings.main_model, [], session="session")
    images = [{"type": "image", "base64": base64.b64encode(fixture_png(code)).decode(), "mime_type": "image/png"}
              for code in ("1", "2")]
    result = ToolMessage(content=[{"type": "text", "text": "a.png"}, images[0], {"type": "text", "text": "b.png"},
                                  images[1]], tool_call_id="look", name="view_image")
    await log.action({"id": "look", "name": "view_image", "args": {"paths": ["a.png", "b.png"]}}, result, "main")
    written = read_events(run_dir(settings, log.run))[-1]
    assert len(written["screenshots"]) == 2 and written["screenshot"] == written["screenshots"][0]
    assert [run_file(settings, log.run, name).read_bytes() for name in written["screenshots"]] == [
        fixture_png("1"), fixture_png("2")]

    await log.action({"id": "one", "name": "view_image", "args": {"paths": ["a.png"]}},
                     ToolMessage(content=[images[0]], tool_call_id="one", name="view_image"), "main")
    assert "screenshots" not in read_events(run_dir(settings, log.run))[-1]
