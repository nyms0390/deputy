"""The whole loop with scripted models: main agent -> start_task -> computer-use agent -> guards -> tool -> executor
-> computer -> screenshot -> computer-use agent -> ... -> the main agent's reply."""

import asyncio
import contextlib
import json

import pytest
from langchain_core.messages import AIMessage

import computer_use.agent.main_agent as main_agent
from computer_use.prompts import notes
from computer_use.prompts.computer import desktop_busy, system_prompt
import computer_use.desktop.executor
from computer_use.agent.inbox import Inbox
from computer_use.middleware.subagent import SubagentMiddleware
from computer_use.agent.history import tasks
from conftest import TEST_DESKTOP
from conftest import approval_file, control_file, reviews, run_lock, use_reviewer
from conftest import SMALL
from conftest import desktop_ended, run_turn, runs_dir
from conftest import events_of, first_run, read_events, run_file, session_folders, task_folder
from computer_use.computers import ComputerError
from conftest import (
    ScriptedModel,
    computer_use_result,
    delegate,
    fixture_png,
    handed_back,
    logged,
    telling,
    tool_call,
    use_script,
)

pytestmark = pytest.mark.usefixtures("the_log_is_the_whole_record")


def notes_so_far(settings) -> list[str]:
    if not runs_dir(settings.data_dir).exists():
        return []
    return [event["text"] for event in events_of(settings, first_run(settings)) if event["type"] == "note"]


async def test_loop_executes_every_allowed_tool_call_of_a_turn(settings, computer, monkeypatch):
    use_script(monkeypatch, [
        AIMessage(content="Open Start.", tool_calls=[tool_call("c1", "key", text="win")]),
        AIMessage(content="", tool_calls=[
            tool_call("c2", "type", text="notepad"),
            tool_call("c3", "key", text="enter"),
        ]),
        AIMessage(content="", tool_calls=[tool_call("c4", "key", text="ctrl+alt+delete")]),  # blocked input
        AIMessage(content="", tool_calls=[tool_call("c5", "left_click", coordinate=[5000, 10])]),
        AIMessage(content="", tool_calls=[tool_call("c6", "type", text="會議紀錄")]),
        AIMessage(content="Typed the note."),
        AIMessage(content="never reached"),
    ])

    result = await run_turn(settings, "type a note", max_steps=10, computer=computer)

    assert (result.reply, desktop_ended(result)) == ("Done.", "replied")
    assert handed_back(result)["reply"] == "Typed the note."
    # Desktop calls of one reply run in the order the model wrote them.
    assert computer.calls[:4] == [
        ("press", [["win"]]), ("type_text", "notepad"), ("press", [["enter"]]), ("type_text", "會議紀錄"),
    ]
    actions = {event["id"]: event for event in logged(result, "action")}
    assert {call_id: event["status"] for call_id, event in actions.items()} == {
        "c1": "success", "c2": "success", "c3": "success", "c4": "error", "c5": "error", "c6": "success",
    }
    assert "the security screen" in actions["c4"]["result"]
    assert "outside" in actions["c5"]["result"]
    for event in actions.values():
        if event["status"] == "success":
            assert run_file(settings, result.run, event["screenshot"]).exists()
    assert '1. Open Start. -> key {"text": "win"} -> success' in computer_use_result(result)["result"]


async def test_a_desktop_task_lets_the_model_send_several_calls_and_stops_after_one_fails(
    settings, computer, monkeypatch,
):
    computer_model, _ = use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[
            tool_call("c1", "key", text="win"),
            tool_call("c2", "key", text="ctrl+alt+delete"),  # refused
            tool_call("c3", "type", text="notepad"),
        ]),
        AIMessage(content="Opened Start."),
    ])

    result = await run_turn(settings, "open start", max_steps=10, computer=computer)

    assert not any("parallel_tool_calls" in binding for binding in computer_model.bindings)
    assert computer.calls == [("press", [["win"]])]
    actions = {event["id"]: event for event in logged(result, "action")}
    assert actions["c3"]["reason"] == "earlierFailed" and actions["c3"]["status"] == "error"
    assert sorted(event["n"] for event in actions.values()) == [1, 2, 3]


async def test_steps_that_wait_for_the_user_can_come_with_other_calls_in_one_reply(settings, computer, monkeypatch):
    # The clicks are ones code cannot place on this desktop, and the reviewer passes neither: the user is asked about
    # each in its turn, on a card of its own.
    use_reviewer(monkeypatch, [reviews({"reaches_others": True}, {"reaches_others": True}),
                               reviews({"reaches_others": True})])
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[
            tool_call("c1", "key", text="win"),
            tool_call("c2", "left_click", coordinate=[10, 10]),
            tool_call("c3", "left_click", coordinate=[20, 20]),
        ]),
        AIMessage(content="Stopped."),
    ])
    approvals, cards = approval_file(settings), []

    async def user():
        while len(cards) < 2:
            pending = approvals.read()
            if pending is not None and pending.decision is None and pending.id not in [card.id for card, _ in cards]:
                cards.append((pending, list(computer.calls)))
                assert approvals.decide(pending.id, "approve", "", "web")
            await asyncio.sleep(0.01)

    answering = asyncio.create_task(user())
    result = await run_turn(settings, "send it", max_steps=10, computer=computer)
    await asyncio.wait_for(answering, 5)

    (first, before_first), (second, before_second) = cards
    assert (first.call, second.call) == ("c2", "c3") and first.id != second.id
    # Nothing the user is asked about ran before they answered.
    assert before_first == [("press", [["win"]])]
    assert before_second == [("press", [["win"]]), ("click", (10, 10), "left", 1, [])]
    actions = {event["id"]: event for event in logged(result, "action")}
    assert [actions[id]["status"] for id in ("c1", "c2", "c3")] == ["success", "success", "success"]
    assert computer.calls == [("press", [["win"]]), ("click", (10, 10), "left", 1, []),
                              ("click", (20, 20), "left", 1, [])]
    assert [each["how"] for id in ("c1", "c2", "c3") for each in actions[id]["gate"]] == ["safe", "approved", "approved"]


async def test_loop_runs_a_batch_as_one_tool_call(settings, computer, monkeypatch):
    use_script(monkeypatch, [
        AIMessage(content="Fill in the form.", tool_calls=[tool_call("b1", "computer_batch", actions=[
            {"action": "left_click", "coordinate": [100, 100]},
            {"action": "type", "text": "Ada"},
            {"action": "key", "text": "tab"},
            {"action": "type", "text": "Lovelace"},
        ])]),
        AIMessage(content="Filled it in."),
    ])

    result = await run_turn(settings, "fill in the form", max_steps=10, computer=computer)

    assert desktop_ended(result) == "replied"
    assert computer.calls == [
        ("click", (100, 100), "left", 1, []), ("type_text", "Ada"), ("press", [["tab"]]), ("type_text", "Lovelace"),
    ]
    (batch,) = logged(result, "action")
    assert (batch["tool"], batch["status"]) == ("computer_batch", "success")
    assert "\n4. Typed 8 characters." in batch["result"] and run_file(settings, result.run, batch["screenshot"]).exists()
    handback = computer_use_result(result)["result"]
    assert "4. Typed 8 characters." in handback
    assert "Earlier screen before action 1" in handback


async def test_handoff_images_use_task_action_numbers_after_an_earlier_delegation(settings, computer, monkeypatch):
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "type", text="Draft")]),
        AIMessage(content="Typed the draft."),
        AIMessage(content="", tool_calls=[tool_call("c2", "key", text="ctrl+a")]),
        AIMessage(content="", tool_calls=[tool_call("c3", "type", text="Final")]),
        AIMessage(content="Replaced the draft."),
    ], main=[
        delegate("Type the draft.", "m1"), delegate("Replace it with Final.", "m2"), AIMessage("Done."),
    ])

    result = await run_turn(settings, "type Draft, then replace it with Final", max_steps=10, computer=computer)

    assert [event["n"] for event in logged(result, "action")] == [1, 1, 2]  # each task numbers its own
    handoffs = [
        event["message"]["data"] for event in logged(result, "input", "main")
        if event["message"]["data"].get("additional_kwargs", {}).get("runtime", {}).get("event") == "task_ended"
    ]
    assert len(handoffs) == 2
    blocks = handoffs[-1]["content"]
    text = "\n".join(block["text"] for block in blocks if block.get("type") == "text")
    assert "Its actions (2):" in text and '2. type {"text": "Final"}' in text
    assert "Earlier screen before action 2" in text
    assert "Earlier screen before action 3" not in text
    assert sum(block.get("type") == "image" for block in blocks) == 2  # this task's historical and final screens


async def test_loop_ends_at_the_step_limit_instead_of_crashing(settings, computer, monkeypatch):
    # Long enough that a recursion limit below the graph's real size would raise first.
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call(f"c{n}", "key", text="a")]) for n in range(30)
    ])
    # Every key press draws a new number, a visible change, so pressing the same key is not being stuck.
    computer.screen = lambda: fixture_png(str(len(computer.calls)))

    result = await run_turn(settings, "keep going", max_steps=20, computer=computer)

    assert len(computer.calls) == 20
    assert len(logged(result, "action")) == 20
    assert desktop_ended(result) == "step_limit"
    ends = [(event["stop_reason"], event.get("agent_stop_reason")) for event in logged(result, "end")]
    assert ends == [("replied", None), ("ended", "step_limit"), ("replied", None)]  # turn, task, last turn
    handback = computer_use_result(result)["result"]
    assert "the runtime stopped it after 20 model calls" in handback
    # The hand-over call wrote nothing, and the model call limit's closing message is not the agent's reply.
    assert handed_back(result)["reply"] == ""
    assert "Its final message (a claim, not evidence): (none)" in handback
    assert "Model call limits exceeded" not in handback


async def test_a_task_at_the_step_limit_hands_over_in_words(settings, computer, monkeypatch, the_log_is_the_whole_record):
    computer_model, _ = use_script(monkeypatch, [
        *[AIMessage(content="", tool_calls=[tool_call(f"c{n}", "key", text="a")]) for n in range(3)],
        # It writes the hand-over but still asks for a step: the step does not run.
        AIMessage(content="Named the rival BLUE; next, leave the lab.", tool_calls=[tool_call("c9", "key", text="b")]),
    ])
    computer.screen = lambda: fixture_png(str(len(computer.calls)))

    result = await run_turn(settings, "keep going", max_steps=3, computer=computer)

    assert len(computer.calls) == 3 and len(logged(result, "action")) == 3
    assert desktop_ended(result) == "step_limit"
    asked = computer_model.received[-1][-1]
    assert asked.content == notes.HAND_OVER
    assert handed_back(result)["reply"] == "Named the rival BLUE; next, leave the lab."
    handback = computer_use_result(result)["result"]
    assert "the runtime stopped it after 3 model calls" in handback
    assert "Its final message (a claim, not evidence): Named the rival BLUE; next, leave the lab." in handback


async def test_a_reply_on_the_last_allowed_call_is_a_reply_not_the_step_limit(settings, computer, monkeypatch):
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "key", text="a")]),
        AIMessage(content="Pressed a."),
    ])

    result = await run_turn(settings, "press a", max_steps=2, computer=computer)

    assert (handed_back(result)["reply"], desktop_ended(result)) == ("Pressed a.", "replied")
    assert "the runtime stopped it" not in computer_use_result(result)["result"]


async def test_loop_asks_for_another_way_then_stops_when_actions_change_nothing(settings, computer, monkeypatch):
    # The fake screen never changes, like a panel that does not open however often the key is pressed.
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call(f"c{n}", "key", text="win")]) for n in range(10)
    ])

    result = await run_turn(settings, "open start", max_steps=20, computer=computer)

    # The runtime stopped it, so it has no reply: the runtime's own words are not passed off as the agent's.
    assert handed_back(result)["reply"] == ""
    assert desktop_ended(result) == "stuck"
    assert "its last actions did not change the screen" in computer_use_result(result)["result"]
    assert len(computer.calls) == 6
    results = [event["result"] for event in logged(result, "action")]
    assert "did not change the screen" not in results[1]
    assert "Your last 3 actions did not change the screen" in results[2]


async def test_only_the_same_action_repeating_without_effect_stops_a_run(settings, computer, monkeypatch):
    # Different keys, none of which changes the screen: the model is told none changed it, but trying is not
    # being stuck.
    use_script(monkeypatch, [
        *(AIMessage(content="", tool_calls=[tool_call(f"c{n}", "key", text=key)]) for n, key in enumerate("ab" * 4)),
        AIMessage(content="Nothing worked."),
    ])

    result = await run_turn(settings, "try things", max_steps=20, computer=computer)

    assert len(computer.calls) == 8 and desktop_ended(result) != "stuck"
    results = [event["result"] for event in logged(result, "action")]
    assert "Your last 3 actions did not change the screen" in results[2]


async def test_loop_does_not_act_on_a_screen_that_changed_while_the_model_decided(settings, computer, monkeypatch):
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "key", text="ctrl+s")]),
        AIMessage(content="", tool_calls=[tool_call("c2", "key", text="ctrl+s")]),
        AIMessage(content="Saved."),
    ])
    monkeypatch.setattr(computer_use.desktop.executor, "MOVING_WATCH_SECONDS", 0)
    screens = iter([fixture_png("Loading"), fixture_png("Notepad")])
    # The first observation shows the app loading; it has finished by the time the model acts.
    computer.screen = lambda: next(screens, fixture_png("Notepad"))

    result = await run_turn(settings, "save", max_steps=10, computer=computer)

    assert computer.calls == [("press", [["ctrl", "s"]])]  # only the second, decided on the current screen
    first, second = logged(result, "action")
    assert first["status"] == "error" and "screen changed since your last screenshot" in first["result"]
    assert first["screenshot"] and second["status"] == "success"


async def test_the_log_records_tokens_per_model_call_and_in_total(settings, computer, monkeypatch):
    settings.computer_model, settings.openai_api_key = SMALL, "sk-offline"
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "key", text="ctrl+s")], usage_metadata={
            "input_tokens": 1000, "output_tokens": 50, "total_tokens": 1050,
            "input_token_details": {"cache_read": 600}, "output_token_details": {"reasoning": 30},
        }),
        AIMessage(content="Saved.", usage_metadata={"input_tokens": 1200, "output_tokens": 20, "total_tokens": 1220}),
    ])

    result = await run_turn(settings, "save", max_steps=10, computer=computer)

    assert [event["usage"] for event in logged(result, "model")] == [
        {"input": 1000, "cached": 600, "cache_write": 0, "output": 50, "reasoning": 30},
        {"input": 1200, "cached": 0, "cache_write": 0, "output": 20, "reasoning": 0},
    ]
    # SMALL's prices: 1,600 plain input x $0.10 + 600 cached x $0.01 + 70 output x $0.50 per million.
    (task,) = [end for end in logged(result, "end") if end["stop_reason"] == "ended"]
    assert task["usage"] == {"input": 2200, "cached": 600, "cache_write": 0, "output": 70, "reasoning": 30}
    assert round(sum(task["cost"].values()), 4) == 0.0002


async def test_loop_waits_while_the_user_has_control(settings, computer, monkeypatch, fast_polls):
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("h1", "request_takeover", reason="sign in")]),
        AIMessage(content="", tool_calls=[tool_call("c1", "key", text="ctrl+s")]),
        AIMessage(content="Saved after the user signed in."),
    ])
    control = control_file(settings)

    async def user_returns_control():
        # Once the agent waits for it: returned sooner, the agent's next step is refused as decided from an older screen.
        while "The user has control." not in "".join(
            path.read_text() for path in runs_dir(settings.data_dir).glob("*/steps.jsonl")
        ):
            await asyncio.sleep(0.05)
        assert computer.calls == []
        control.write("agent")

    user = asyncio.create_task(user_returns_control())
    result = await asyncio.wait_for(run_turn(settings, "save", max_steps=10, computer=computer), timeout=20)
    await user

    assert (handed_back(result)["reply"], desktop_ended(result)) == ("Saved after the user signed in.", "replied")
    assert computer.calls == [("press", [["ctrl", "s"]])]
    assert any("Control returned" in note["text"] for note in logged(result, "note"))
    assert [note["text"] for note in logged(result, "note") if note["code"] == "takeoverRequested"] == [
        f"Agent requests a takeover: sign in\nOpen {settings.web_url}"
    ]


async def test_what_the_main_agent_tells_a_task_while_the_user_has_the_desktop_comes_with_the_fresh_screen(
    settings, computer, monkeypatch, fast_polls
):
    told = telling(monkeypatch)
    computer_model, _ = use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("h1", "request_takeover", reason="sign in")]),
        AIMessage(content="Signed in."),
    ], main=[
        delegate("Sign in."),
        AIMessage(content="", tool_calls=[tool_call("m2", "tell_task", task_id="t1", message="The user says they have signed in.")]),
        AIMessage("Got it."),
        AIMessage("Signed in."),
    ])
    control, inbox = control_file(settings), Inbox()

    async def user_writes_then_returns_control():
        while control.read().owner != "user":
            await asyncio.sleep(0.05)
        inbox.put("I signed in already")
        while not told:  # the main agent answers at once, while the task waits for the desktop
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)
        control.write("agent")

    user = asyncio.create_task(user_writes_then_returns_control())
    await asyncio.wait_for(run_turn(settings, "save", max_steps=10, computer=computer, inbox=inbox), timeout=20)
    await user

    note = computer_model.received[1][-1]
    text, image = note.content
    assert text["text"].startswith("From the main agent, while you work.")
    assert "The user says they have signed in." in text["text"] and "- I signed in already" in text["text"]
    assert "\n\nThe user had control for " in text["text"] and image["type"] == "image"


async def test_a_run_never_takes_the_desktop_from_the_user(settings, computer, monkeypatch, fast_polls):
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "key", text="ctrl+s")]),
        AIMessage(content="Saved."),
    ])
    control = control_file(settings)
    control.write("user", "editing a slide")

    async def user_returns_control():
        while not any("The user has control" in text for text in notes_so_far(settings)):
            await asyncio.sleep(0.01)
        assert control.read().reason == "editing a slide" and computer.calls == []
        control.write("agent", "returned by user")

    user = asyncio.create_task(user_returns_control())
    result = await asyncio.wait_for(run_turn(settings, "save", max_steps=10, computer=computer), timeout=20)
    await asyncio.wait_for(user, timeout=5)  # times out if the task never waited for the user

    assert handed_back(result)["reply"] == "Saved." and computer.calls == [("press", [["ctrl", "s"]])]


async def test_a_run_lets_go_of_what_the_agent_still_held_when_it_ends(settings, computer, monkeypatch):
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "left_mouse_down")]),
        AIMessage(content="Pressed it."),
    ])

    await run_turn(settings, "press the button", max_steps=10, computer=computer)

    assert computer.calls == [("mouse_button", True)] and computer.releases == 1


async def test_a_message_for_the_desktop_while_another_run_has_it_is_refused_with_the_fact(
    settings, computer, control, monkeypatch,
):
    use_script(monkeypatch, [AIMessage(content="never asked")], main=[
        delegate(), AIMessage("Another conversation is using the desktop."),
    ])
    control.write("user", "taken over by user")

    with run_lock(settings) as other:
        other.name("20261007-120000")
        result = await run_turn(settings, "open start", max_steps=10, computer=computer, computers=[TEST_DESKTOP])

    handed = computer_use_result(result)
    assert (handed["reason"], computer.calls) == ("desktopBusy", [])
    assert control.read().owner == "user"  # nothing hands it to the agent


async def test_other_messages_go_on_while_another_run_has_the_desktop(settings, computer, monkeypatch):
    with run_lock(settings) as other:
        other.name("20261007-120000")
        use_script(monkeypatch, [], main=[AIMessage("Paris.")])
        answered = await run_turn(settings, "capital of France?", max_steps=10, computer=computer)
        computer_model, _ = use_script(monkeypatch, [AIMessage(content="never asked")], main=[
            delegate(), AIMessage("Another conversation is using the desktop; try again when it is done."),
        ])
        refused = await run_turn(settings, "open start", max_steps=10, computer=computer)
        assert run_lock(settings).holder()["run"] == "20261007-120000"

    assert (answered.reply, desktop_ended(answered)) == ("Paris.", None)
    assert desktop_ended(refused) is None and computer_model.received == []
    assert computer.calls == [] and computer.releases == 0
    handed = computer_use_result(refused)
    assert handed["status"] == "error" and handed["result"] == "Not executed: " + desktop_busy(0)
    assert handed["reason"] == "desktopBusy"
    assert tasks(events_of(settings, refused.run)) == []
    ends = logged(refused, "end")
    assert [(end["stop_reason"], end.get("agent_stop_reason")) for end in ends] == [("replied", None)]


async def test_a_run_takes_the_desktop_when_it_first_uses_it_and_lets_go_at_the_end(settings, computer, monkeypatch):
    holders = []

    async def release_all():  # what the run left down is let go of while the run still has the desktop
        holders.append(run_lock(settings).holder())

    computer.release_all = release_all
    lock = run_lock(settings)
    use_script(monkeypatch, [AIMessage(content="Opened Start.")])

    result = await run_turn(settings, "open start", max_steps=10, computer=computer)

    assert [holder["run"] for holder in holders] == [task_folder(settings, result.run, "t1").name]  # the task's log
    assert lock.holder() is None
    started = asyncio.Event()

    async def press(combos):  # never finishes: the run is stopped during it
        started.set()
        await asyncio.Event().wait()

    computer.press = press
    use_script(monkeypatch, [AIMessage(content="", tool_calls=[tool_call("c1", "key", text="win")])])
    run = asyncio.create_task(run_turn(settings, "open start", max_steps=10, computer=computer))
    await started.wait()
    assert lock.holder()["run"] != result.run
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    assert lock.holder() is None


async def test_a_stopped_run_still_ends_its_log_and_frees_the_desktop(settings, computer, monkeypatch):
    pressing = asyncio.Event()

    async def press(combos):  # never finishes: the run is stopped during it
        pressing.set()
        await asyncio.Event().wait()

    computer.press = press
    use_script(monkeypatch, [AIMessage(content="", tool_calls=[tool_call("c1", "key", text="win")])])
    run = asyncio.create_task(run_turn(settings, "open start", max_steps=10, computer=computer))
    await pressing.wait()
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run

    ends = [event for event in events_of(settings, first_run(settings)) if event["type"] == "end"]
    # The turn that handed it over had ended; the task ends stopped.
    assert [(end["stop_reason"], end["summary"], end.get("agent_stop_reason")) for end in ends] == [
        ("replied", "", None), ("stopped", "", None),
    ]
    assert "error" not in ends[1] and "usage" in ends[1]
    assert run_lock(settings).holder() is None


async def test_a_desktop_that_cannot_be_used_is_told_to_the_main_agent_which_replies(settings, computer, monkeypatch):
    computer_model, _ = use_script(monkeypatch, [AIMessage(content="never asked")], main=[
        AIMessage(content="", tool_calls=[tool_call("m1", "start_task", agent="computer", title="Task", task="Open Start.")]),
        AIMessage("The desktop can't be reached right now."),
    ])

    def gone():
        raise ComputerError("the display is gone")

    computer.screen = gone
    result = await run_turn(settings, "open start", max_steps=10, computer=computer)

    assert (result.reply, desktop_ended(result)) == ("The desktop can't be reached right now.", "error")
    assert computer_model.received == []
    handback = computer_use_result(result)
    assert handback["status"] == "success" and "the desktop could not be seen or used" in handback["result"]
    assert "No screenshot: the display is gone" in handback["result"]
    assert "Stopped: the desktop could not be used: the display is gone" in [n["text"] for n in logged(result, "note")]
    ends = logged(result, "end")
    (task,), last = [end for end in ends if end["stop_reason"] == "ended"], ends[-1]
    assert (task["stop_reason"], task["agent_stop_reason"], last["stop_reason"]) == ("ended", "error", "replied")
    assert "error" not in task and "error" not in last


async def test_a_run_whose_main_agent_fails_ends_its_log_with_the_error(settings, computer, monkeypatch):
    class Broken(ScriptedModel):
        async def ainvoke(self, input, config=None, **kwargs):
            raise RuntimeError("the model API is down")

    use_script(monkeypatch, [])
    monkeypatch.setattr(main_agent, "build_chat_model", lambda _spec, _settings, **_: Broken(messages=iter([])))
    with pytest.raises(RuntimeError):
        await run_turn(settings, "open start", max_steps=10, computer=computer)

    end = events_of(settings, first_run(settings))[-1]
    assert (end["type"], end["stop_reason"], end["error"]) == ("end", "error", "RuntimeError: the model API is down")
    assert end["error_code"] == "E-UNKNOWN"
    assert run_lock(settings).holder() is None


async def test_loop_waits_while_the_desktop_is_disconnected(settings, computer, monkeypatch, fast_polls):
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "key", text="ctrl+a")]),
        AIMessage(content="", tool_calls=[tool_call("c2", "key", text="ctrl+s")]),
        AIMessage(content="Saved."),
    ])
    press = computer.press

    async def press_then_drop(combos):
        await press(combos)
        if len(computer.calls) == 1:
            computer.connected = False

    monkeypatch.setattr(computer, "press", press_then_drop)

    async def session_comes_back():
        while computer.connected:
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)
        assert computer.calls == [("press", [["ctrl", "a"]])]  # nothing is sent while disconnected
        computer.connected = True

    session = asyncio.create_task(session_comes_back())
    result = await asyncio.wait_for(run_turn(settings, "save", max_steps=10, computer=computer), timeout=20)
    await session

    assert handed_back(result)["reply"] == "Saved."
    assert computer.calls == [("press", [["ctrl", "a"]]), ("press", [["ctrl", "s"]])]
    notes = [note["text"] for note in logged(result, "note")]
    assert any(note.startswith("Test is disconnected;") for note in notes)
    assert any(note.startswith("Test reconnected after") for note in notes)
    assert any("disconnected for" in json.dumps(event) for event in logged(result, "input"))


async def test_a_run_stops_when_the_desktop_does_not_reconnect(settings, computer, monkeypatch, fast_polls):
    monkeypatch.setattr(computer_use.desktop.executor, "RECONNECT_LIMIT_SECONDS", 0.05)
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "key", text="ctrl+a")]),
        AIMessage(content="never asked"),
    ])
    press = computer.press

    async def press_then_drop(combos):
        await press(combos)
        computer.connected = False

    monkeypatch.setattr(computer, "press", press_then_drop)
    result = await run_turn(settings, "select all", max_steps=10, computer=computer)

    assert desktop_ended(result) == "disconnected"
    assert handed_back(result)["reply"] == ""
    assert "the desktop did not reconnect in time" in computer_use_result(result)["result"]
    assert "Stopped: the desktop did not reconnect within 0.05 seconds." in [n["text"] for n in logged(result, "note")]
    timeout = next(note for note in logged(result, "note") if note["code"] == "gone")
    assert timeout["data"] == {"seconds": 0.05}


async def test_a_desktop_that_is_gone_ends_the_task_even_while_the_user_has_control(
    settings, computer, monkeypatch, fast_polls
):
    monkeypatch.setattr(computer_use.desktop.executor, "RECONNECT_LIMIT_SECONDS", 0.05)
    use_script(monkeypatch, [AIMessage(content="never asked")])
    control = control_file(settings)
    control.write("user", "taken over by user")
    status = computer.status
    asked = []

    async def dropping():  # connected as the task is handed over, gone once it starts
        computer.connected = not asked
        asked.append(True)
        return await status()

    monkeypatch.setattr(computer, "status", dropping)

    # Times out if the task waits for the user to hand back a desktop that is gone.
    result = await asyncio.wait_for(run_turn(settings, "save", max_steps=10, computer=computer), timeout=5)

    assert desktop_ended(result) == "disconnected" and computer.calls == []
    codes = [note["code"] for note in logged(result, "note")]
    assert "userControl" not in codes and codes.index("disconnected") < codes.index("gone")
    assert control.read().owner == "user"


async def test_a_desktop_task_is_refused_at_once_while_the_desktop_is_down(settings, computer, monkeypatch):
    computer_model, main_model = use_script(monkeypatch, [AIMessage(content="never asked")], main=[
        delegate("Open Start."), AIMessage("The desktop is not connected."),
    ])
    computer.connected = False

    # Times out if the task waits the RECONNECT_LIMIT_SECONDS it gives a desktop that drops while it works.
    result = await asyncio.wait_for(run_turn(settings, "open start", max_steps=10, computer=computer), 5)

    assert result.reply == "The desktop is not connected." and desktop_ended(result) is None
    assert computer_model.received == [] and computer.calls == []
    refused = computer_use_result(result)
    assert refused["status"] == "error" and refused["reason"] == "disconnected"
    assert refused["result"].startswith("Not executed: the computer is not connected (Test: Test session: DISCONNECTED)")
    assert run_lock(settings).holder() is None


def test_the_prompt_says_the_user_sees_what_the_agent_writes_with_a_call():
    """With no word on it the agent said nothing in 60 of 60 steps of a long task (2026-10-19). The prompt now states
    the fact, not when to write: the stage 2 eval A/B checks that it still speaks."""
    assert "What you write with a call is shown to the user with that step" in system_prompt()
    assert f"your last {notes.RECENT_ACTIONS} actions with what you wrote with them" in system_prompt()  # what report passes


async def test_a_task_ends_on_finish_step_with_its_final_reply(settings, computer, monkeypatch):
    computer_model, _ = use_script(monkeypatch, [
        AIMessage(content="Opening Start.", tool_calls=[tool_call("c1", "key", text="win")]),
        AIMessage(content="", tool_calls=[tool_call("c2", "finish_step", steps=["1"], reply="Start is open.")]),
        AIMessage(content="never reached"),
    ])

    result = await run_turn(settings, "open start", max_steps=10, computer=computer)

    assert len(computer_model.received) == 2  # no reply after the one finish_step carried
    assert handed_back(result)["reply"] == "Start is open." and desktop_ended(result) == "replied"


async def test_finish_step_without_a_reply_or_beside_another_call_goes_on(settings, computer, monkeypatch):
    computer_model, _ = use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[tool_call("c1", "finish_step", steps=["1"])]),
        AIMessage(content="", tool_calls=[
            tool_call("c2", "key", text="win"), tool_call("c3", "finish_step", steps=["2"], reply="Done."),
        ]),
        AIMessage(content="Start is open."),
    ])

    result = await run_turn(settings, "open start", max_steps=10, computer=computer)

    assert len(computer_model.received) == 3 and handed_back(result)["reply"] == "Start is open."


def test_a_closing_finish_step_waits_while_the_main_agent_has_said_something_unread():
    inbox = Inbox()
    guard = SubagentMiddleware(log=None, inbox=inbox)
    guard.last = AIMessage(content="", tool_calls=[tool_call("c1", "finish_step", steps=["1"], reply="Done.")])
    assert guard.closes()
    inbox.put("and save it as well")
    assert not guard.closes()  # read first: the next model call hears it


async def test_a_hand_over_that_fails_before_its_task_runs_lets_go_of_the_desktop_and_ends_its_log(
    settings, computer, monkeypatch,
):
    held = []

    def broken(self, *args, **kwargs):
        held.append(run_lock(settings).holder())
        raise RuntimeError("could not build the agent")

    monkeypatch.setattr(main_agent.ComputerAgent, "__init__", broken)
    use_script(monkeypatch, [], main=[
        AIMessage(content="", tool_calls=[tool_call("m1", "start_task", agent="computer", title="Task", task="Open Start.")]),
        AIMessage("It could not start."),
    ])
    with contextlib.suppress(Exception):
        await run_turn(settings, "open start", max_steps=10, computer=computer)

    assert held and held[0] is not None  # it had the desktop when it failed
    assert run_lock(settings).holder() is None
    (task,) = [folder for folder in session_folders(settings, first_run(settings))
               if read_events(folder)[0].get("kind") == "task"]
    (end,) = [event for event in read_events(task) if event["type"] == "end"]
    assert (end["stop_reason"], "could not build the agent" in end["error"]) == ("error", True)
