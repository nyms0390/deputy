"""Offline check that screenshots in tool results are serialized as image content per provider.

Uses each integration's private `_get_request_payload`, so a dependency upgrade
that changes serialization fails here before it costs a real model call.
"""

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage, message_to_dict

from computer_use.agent.models import COMPACT_TOKENS, build_chat_model
from computer_use.agent.usage import usage_of
from computer_use.config import Choice
from conftest import restore


def _payload(settings, conversation, spec):
    settings.anthropic_api_key = "sk-offline"
    settings.openai_api_key = "sk-offline"
    tools, messages = conversation
    bound = build_chat_model(Choice(spec, "high"), settings).bind_tools(tools)
    return bound.bound._get_request_payload(messages, **bound.kwargs)


def test_anthropic_puts_image_inside_tool_result(settings, observe_conversation):
    payload = _payload(settings, observe_conversation, "anthropic:claude-opus-5-5")

    assert payload["output_config"] == {"effort": "high"}
    # Thinking blocks whose conversation changed under them (pruned screenshots) are dropped, not an error.
    assert payload["thinking"]["block_binding"] == {"prefix_mismatch_behavior": "drop_block"}
    assert payload["betas"] == ["thinking-binding-controls-2026-08-01", "compact-2026-01-12"]
    assert payload["cache_control"] == {"type": "ephemeral"}
    tool_result = payload["messages"][-1]["content"][0]
    assert tool_result["type"] == "tool_result"
    assert tool_result["tool_use_id"] == "call_observe"
    image = tool_result["content"][1]
    assert image["type"] == "image"
    assert image["source"]["type"] == "base64"
    assert image["source"]["media_type"] == "image/png"


def test_anthropic_caches_the_system_prompt_apart_from_the_conversation(settings, observe_conversation):
    # Pruning screenshots changes the conversation, never what comes before it: the system prompt keeps its own entry.
    tools, messages = observe_conversation
    sections = SystemMessage(content=[{"type": "text", "text": "Rules."}, {"type": "text", "text": "\n\nSkills."}])
    payload = _payload(settings, (tools, [sections, *messages]), "anthropic:claude-sonnet-5-5")
    assert payload["system"] == [
        {"type": "text", "text": "Rules."},
        {"type": "text", "text": "\n\nSkills.", "cache_control": {"type": "ephemeral"}},
    ]
    payload = _payload(settings, (tools, [SystemMessage("Rules."), *messages]), "anthropic:claude-sonnet-5-5")
    assert payload["system"] == [{"type": "text", "text": "Rules.", "cache_control": {"type": "ephemeral"}}]
    assert payload["cache_control"] == {"type": "ephemeral"}  # and the conversation, up to its newest block


def test_anthropic_gets_a_failed_result_with_the_screen_as_a_plain_one(settings, observe_conversation):
    # Anthropic takes only text in a result marked an error; ours carry the screen, so the mark goes, the text stays.
    tools, messages = observe_conversation
    failed = messages[-1].model_copy(update={"status": "error"})
    payload = _payload(settings, (tools, [*messages[:-1], failed]), "anthropic:claude-haiku-5-5")

    tool_result = payload["messages"][-1]["content"][0]
    assert "is_error" not in tool_result and tool_result["content"][1]["type"] == "image"
    text_only = ToolMessage("Not executed: no such key.", tool_call_id="call_observe", name="observe", status="error")
    payload = _payload(settings, (tools, [*messages[:-1], text_only]), "anthropic:claude-haiku-5-5")
    assert payload["messages"][-1]["content"][0]["is_error"] is True


def test_openai_responses_puts_image_inside_function_call_output_at_original_resolution(settings, observe_conversation):
    tools, messages = observe_conversation
    # A run starts with the screen in the first user message, then gets one in every tool result.
    first_screen = HumanMessage(content=messages[-1].content)
    payload = _payload(settings, (tools, [first_screen, *messages[1:]]), "openai:gpt-6.1-sol")

    assert payload["reasoning"] == {"effort": "high"}
    user, output = payload["input"][0], payload["input"][-1]
    assert output["type"] == "function_call_output"
    assert output["call_id"] == "call_observe"
    image = output["output"][1]
    assert image["type"] == "input_image"
    assert image["image_url"].startswith("data:image/png;base64,")
    images = [block for block in [*user["content"], *output["output"]] if block["type"] == "input_image"]
    assert len(images) == 2
    assert all(image["detail"] == "original" for image in images)


def test_model_calls_time_out_instead_of_hanging(settings):
    settings.anthropic_api_key = settings.openai_api_key = "sk-offline"
    openai = build_chat_model(Choice("openai:gpt-6.1-sol", "low"), settings)
    anthropic = build_chat_model(Choice("anthropic:claude-opus-5-5", "high"), settings)
    assert (openai.request_timeout, openai.max_retries) == (120, 2)
    assert (anthropic.default_request_timeout, anthropic.max_retries) == (120, 2)


def test_only_a_model_built_to_stream_streams(settings):
    # The main agent's (agent.main_agent): streaming it would stream the subagents' calls under it too, unless they say no.
    settings.anthropic_api_key = settings.openai_api_key = "sk-offline"
    for spec in ("openai:gpt-6-luna", "anthropic:claude-opus-5-5"):
        assert build_chat_model(Choice(spec, "high"), settings).disable_streaming is True
        assert build_chat_model(Choice(spec, "high"), settings, stream=True).disable_streaming is False


def test_openai_is_offered_the_hand_over_tools_and_left_to_choose_among_them(settings):
    from computer_use.agent.computer_agent import ComputerAgent
    from computer_use.tools.tasks import handover_tools, TaskTool

    settings.openai_api_key = "sk-offline"
    desktop = TaskTool(ComputerAgent.agent, ComputerAgent.about, None)  # schema only
    tools = handover_tools([desktop], background=None, user=None)
    bound = build_chat_model(Choice("openai:gpt-6-luna", "high"), settings).bind_tools(tools)
    payload = bound.bound._get_request_payload([HumanMessage("open Notepad")], **bound.kwargs)

    assert "tool_choice" not in payload  # a message for the desktop is not forced (prompts.computer computers_named)
    # Without a code runner, start_task offers only the computer agent.
    assert [each["name"] for each in payload["tools"]] == ["start_task", "tell_task", "stop_task"]
    assert list(payload["tools"][0]["parameters"]["properties"]) == ["agent", "title", "task", "steps"]
    assert payload["tools"][0]["parameters"]["properties"]["agent"]["enum"] == ["computer"]
    assert list(payload["tools"][2]["parameters"]["properties"]) == ["task_id"]


def test_openai_is_offered_a_plan_of_steps_each_with_an_id_and_a_title(settings):
    from computer_use.agent.plan import Plan
    from computer_use.tools.plan import plan_tool

    settings.openai_api_key = "sk-offline"
    bound = build_chat_model(Choice("openai:gpt-6-luna", "high"), settings).bind_tools([plan_tool(Plan(), lambda: None)])
    payload = bound.bound._get_request_payload([HumanMessage("Plan it.")], **bound.kwargs)

    (offered,) = payload["tools"]
    step = offered["parameters"]["properties"]["steps"]["items"]
    assert offered["name"] == "write_plan" and list(offered["parameters"]["properties"]) == ["steps"]
    assert list(step["properties"]) == ["id", "title", "done_when", "needs", "done", "reopen"]
    assert step["required"] == ["id", "title"]


async def test_openai_responses_gets_back_an_update_before_a_call_as_commentary_after_the_log_restores_it(settings, store):
    """OpenAI asks for each message's phase back as it came: an update the agent sends before its tool calls taken
    for its final answer can end its turn early. The log keeps the message as the model gave it (agent.trajectory)."""
    settings.openai_api_key = "sk-offline"
    update = AIMessage(
        content=[{"type": "text", "text": "Opening File Explorer to read C:.", "phase": "commentary", "id": "msg_1"}],
        tool_calls=[{"id": "call_1", "name": "key", "args": {"text": "win+e"}, "type": "tool_call"}],
    )
    answer = AIMessage(content=[{"type": "text", "text": "C: has 41 GB free.", "phase": "final_answer", "id": "msg_2"}])
    messages = [HumanMessage("How much space is left on C:?"), update, ToolMessage("Pressed win+e.", tool_call_id="call_1"),
                answer, HumanMessage("Thanks.")]
    restored = [await restore(store, "r1", message_to_dict(message)) for message in messages]

    payload = build_chat_model(Choice("openai:gpt-6-luna", "high"), settings)._get_request_payload(restored)

    said = [item for item in payload["input"] if item.get("type") == "message" and item.get("role") == "assistant"]
    assert [(item["content"][0]["text"], item["phase"]) for item in said] == [
        ("Opening File Explorer to read C:.", "commentary"), ("C: has 41 GB free.", "final_answer"),
    ]


def test_each_provider_compacts_the_conversation_once_a_request_reaches_the_same_size(settings):
    settings.anthropic_api_key = settings.openai_api_key = "sk-offline"
    openai = build_chat_model(Choice("openai:gpt-6-luna", "high"), settings)._get_request_payload([HumanMessage("Hi.")])
    anthropic = build_chat_model(Choice("anthropic:claude-opus-5-5", "high"), settings)._get_request_payload(
        [HumanMessage("Hi.")]
    )

    assert openai["context_management"] == [{"type": "compaction", "compact_threshold": COMPACT_TOKENS}]
    assert anthropic["context_management"] == {
        "edits": [{"type": "compact_20260112", "trigger": {"type": "input_tokens", "value": COMPACT_TOKENS}}]
    }
    assert "compact-2026-01-12" in anthropic["betas"]


async def test_openai_gets_the_conversation_from_its_latest_compaction_on_after_the_log_restores_it(settings, store):
    """The compaction item stands for everything before it: the runtime replays the whole log each turn, so only the
    instructions and what follows the latest compaction are sent."""
    settings.openai_api_key = "sk-offline"
    compacted = AIMessage(content=[
        {"type": "compaction", "id": "cmp_2", "encrypted_content": "summary-2"},
        {"type": "text", "text": "Read all 40 files.", "id": "msg_3"},
    ])
    messages = [
        SystemMessage("Rules."), HumanMessage("Read the reports."),
        AIMessage(content=[{"type": "compaction", "id": "cmp_1", "encrypted_content": "summary-1"},
                           {"type": "text", "text": "Read 20 files.", "id": "msg_1"}]),
        HumanMessage("Go on."), compacted, HumanMessage("Which one is largest?"),
    ]
    restored = [await restore(store, "r1", message_to_dict(message)) for message in messages]

    payload = build_chat_model(Choice("openai:gpt-6-luna", "high"), settings)._get_request_payload(restored)

    items = payload["input"]
    assert items[0]["role"] in ("system", "developer") and items[0]["content"] == "Rules."
    assert items[1] == {"type": "compaction", "id": "cmp_2", "encrypted_content": "summary-2"}
    assert [item.get("content") for item in items[2:] if item.get("role") == "user"] == ["Which one is largest?"]
    assert "summary-1" not in str(items) and "Read the reports." not in str(items)


async def test_anthropic_gets_the_conversation_from_its_latest_summary_on_after_the_log_restores_it(settings, store):
    settings.anthropic_api_key = "sk-offline"
    first = AIMessage(content=[{"type": "compaction", "content": "Summary: 20 files read.", "signature": "sig-1"},
                               {"type": "text", "text": "Read 20 files."}])
    unwritten = AIMessage(content=[{"type": "compaction", "content": None}, {"type": "text", "text": "Read 30 files."}])
    messages = [HumanMessage("Read the reports."), first, HumanMessage("Go on."), unwritten, HumanMessage("Which?")]
    restored = [await restore(store, "r1", message_to_dict(message)) for message in messages]

    payload = build_chat_model(Choice("anthropic:claude-opus-5-5", "high"), settings)._get_request_payload(restored)

    # A compaction that wrote no summary stands for nothing, so the latest summary is where the conversation starts.
    assert payload["messages"][0]["content"][0] == {
        "type": "compaction", "content": "Summary: 20 files read.", "signature": "sig-1",
    }
    assert [message["role"] for message in payload["messages"]] == ["assistant", "user", "assistant", "user"]


def test_a_streamed_anthropic_compaction_keeps_the_signature_it_is_sent_back_with(settings):
    from anthropic.types.beta import (
        BetaCompactionBlock, BetaCompactionContentBlockDelta, BetaRawContentBlockDeltaEvent,
        BetaRawContentBlockStartEvent,
    )

    settings.anthropic_api_key = "sk-offline"
    model = build_chat_model(Choice("anthropic:claude-opus-5-5", "high"), settings, stream=True)
    events = [
        BetaRawContentBlockStartEvent(type="content_block_start", index=0, content_block=BetaCompactionBlock(
            type="compaction", signature="sig-1", tool_changes=[])),
        BetaRawContentBlockDeltaEvent(type="content_block_delta", index=0, delta=BetaCompactionContentBlockDelta(
            type="compaction_delta", content="Summary: 20 files read.")),
    ]
    chunks = [model._make_message_chunk_from_anthropic_event(event, coerce_content_to_string=False)[0]
              for event in events]
    streamed = AIMessage(content=sum(chunks[1:], chunks[0]).content)

    payload = model._get_request_payload([HumanMessage("Read the reports."), streamed, HumanMessage("Go on.")])

    assert payload["messages"][0]["content"][0] == {
        "type": "compaction", "content": "Summary: 20 files read.", "signature": "sig-1", "tool_changes": [],
    }


def anthropic_usage(cls, **fields):
    """A Claude reply's usage whose call compacted 67,000 tokens into a 2,000-token summary first."""
    from anthropic.types.beta import BetaCompactionIterationUsage, BetaMessageIterationUsage

    passes = [
        BetaCompactionIterationUsage(type="compaction", input_tokens=66_000, cache_read_input_tokens=1_000,
                                     cache_creation_input_tokens=0, output_tokens=2_000),
        BetaMessageIterationUsage(type="message", input_tokens=200, cache_read_input_tokens=0,
                                  cache_creation_input_tokens=81, output_tokens=5),
    ]
    return cls(input_tokens=200, cache_read_input_tokens=0, cache_creation_input_tokens=81, output_tokens=5,
               iterations=passes, **fields)


COMPACTED = {"input": 67_281, "cached": 1_000, "cache_write": 81, "output": 2_005, "reasoning": 0}


def test_a_streamed_claude_reply_counts_the_compaction_its_call_ran(settings):
    """Anthropic bills the compaction pass but leaves it out of the reply's own counts."""
    from anthropic.types.beta import BetaMessageDeltaUsage, BetaRawMessageDeltaEvent
    from anthropic.types.beta.beta_raw_message_delta_event import Delta

    settings.anthropic_api_key = "sk-offline"
    model = build_chat_model(Choice("anthropic:claude-opus-5-5", "high"), settings, stream=True)
    event = BetaRawMessageDeltaEvent(type="message_delta", delta=Delta(stop_reason="end_turn"),
                                     usage=anthropic_usage(BetaMessageDeltaUsage), context_management=None)

    chunk, _ = model._make_message_chunk_from_anthropic_event(event, coerce_content_to_string=False)

    assert usage_of(chunk) == COMPACTED


def test_a_claude_reply_counts_the_compaction_its_call_ran(settings):
    from anthropic.types.beta import BetaMessage, BetaTextBlock, BetaUsage

    settings.anthropic_api_key = "sk-offline"
    model = build_chat_model(Choice("anthropic:claude-opus-5-5", "high"), settings)
    reply = BetaMessage(id="msg_1", type="message", role="assistant", model="claude-opus-5-5", stop_reason="end_turn",
                        content=[BetaTextBlock(type="text", text="ZEBRA-42")], usage=anthropic_usage(BetaUsage))

    message = model._format_output(reply).generations[0].message

    assert usage_of(message) == COMPACTED
