"""A run given a budget: its turns and tasks work until the run, not a turn, has used what it may."""

import asyncio

from langchain_core.messages import AIMessage

from computer_use.agent.inbox import Inbox
from computer_use.config import Budget
from computer_use.prompts import notes
from computer_use.sandbox import RunOutput
from computer_use.tools.plan import ASK
from computer_use.tools.tasks import START_TASK
from conftest import (
    BIG, SMALL, computer_use_result, delegate, helper_script, logged, read_events, run_turn, session_folders, tool_call,
    use_script,
)


def bash(n: int) -> AIMessage:
    return AIMessage(content="", tool_calls=[tool_call(f"b{n}", "bash", script=f"echo {n}")])


def look(n: int, **usage) -> AIMessage:
    return AIMessage(content="", tool_calls=[tool_call(f"c{n}", "screenshot")], **usage)


def used(tokens: int) -> dict:
    return {"usage_metadata": {"input_tokens": tokens, "output_tokens": 0, "total_tokens": tokens}}


def task_actions(settings, result) -> list[dict]:
    return [event for folder in session_folders(settings, result.run) for event in read_events(folder)
            if event["type"] == "action" and event.get("agent") is None]


async def test_a_turn_goes_on_past_its_own_limit_until_the_run_has_used_its_calls(settings, computer, code_runner, monkeypatch):
    _, main_model = use_script(monkeypatch, [], main=[*map(bash, range(1, 6)), AIMessage(
        content="Five ran.", tool_calls=[tool_call("b6", "bash", script="echo 6")])])

    result = await run_turn(settings, "count", max_steps=2, budget=Budget(5), computer=computer, code_runner=code_runner)

    assert result.reply == "Five ran."
    assert [script for _, script in code_runner.commands] == [f"echo {n}" for n in range(1, 6)]
    system = main_model.received[0][0].text
    assert system.endswith(notes.run_budget(5, None)) and notes.turn_limit(2) not in system
    assert main_model.received[5][-1].text.endswith(notes.run_budget_reached(notes.run_used(5, 5, 0, None)))


async def test_work_is_handed_over_as_often_as_the_budget_allows_and_its_calls_count(settings, computer, monkeypatch):
    computer_model, main_model = use_script(
        monkeypatch, [reply for n in range(4) for reply in (look(n), AIMessage(f"Part {n} done."))],
        main=[*[delegate(f"Do part {n}.", f"m{n}") for n in range(4)], AIMessage("All four are done.")],
    )

    result = await run_turn(settings, "do four parts", max_steps=10, budget=Budget(50), computer=computer)

    assert result.reply == "All four are done." and len(computer_model.received) == 8  # two hand-overs is the usual limit
    start = next(each for each in main_model.bindings[0]["tools"] if each.name == START_TASK)
    assert "times" not in start.description
    # One call of its own and two of the task's, told as the second turn begins; and to the second task, with its own.
    assert any(notes.run_used(3, 50, 0, None) in message.text for message in main_model.received[1])
    assert notes.task_in_run(notes.run_used(4, 50, 0, None)) in computer_model.received[2][1].text


async def test_a_task_hands_over_once_the_run_has_used_its_calls_and_the_main_agent_replies(settings, computer, monkeypatch):
    computer_model, main_model = use_script(
        monkeypatch, [look(1), look(2), AIMessage(content="Two of nine rows.", tool_calls=[tool_call("c3", "screenshot")])],
        main=[delegate(), AIMessage(content="Two rows were entered.", tool_calls=delegate("Go on.", "m2").tool_calls)],
    )

    result = await run_turn(settings, "enter the rows", max_steps=10, budget=Budget(3), computer=computer)

    assert result.reply == "Two rows were entered."
    assert len(computer_model.received) == 3 and len(main_model.received) == 2  # one reply each past the budget
    assert computer_model.received[2][-1].text == notes.HAND_OVER_RUN
    outcome = computer_use_result(result)
    assert outcome["message"]["data"]["artifact"]["stop_reason"] == "run_budget"
    assert notes.stopped("run_budget", 10) in outcome["result"] and "Two of nine rows." in outcome["result"]


async def test_a_run_ends_once_it_has_cost_what_it_may_whichever_agent_spent_it(settings, computer, monkeypatch):
    settings.main_model, settings.computer_model = SMALL, BIG
    monkeypatch.setattr("computer_use.agent.models.unavailable", lambda *_: None)
    computer_model, main_model = use_script(
        monkeypatch, [look(1, **used(100_000)), look(2, **used(400_000)), AIMessage("Half done.")],  # $0.20, then $0.80
        main=[delegate(), AIMessage("Half of it is done.")],
    )

    result = await run_turn(settings, "enter the rows", max_steps=10, budget=Budget(100, 1.0), computer=computer)

    assert result.reply == "Half of it is done." and len(computer_model.received) == 3
    heard = main_model.received[1][-1].text
    assert notes.run_used(4, 100, 1.0, 1.0) in heard and "$1.00 of $1.00" in heard


async def test_tasks_side_by_side_share_the_budget_and_each_hands_over(settings, computer, code_runner, monkeypatch):
    again = [AIMessage(content="So far.", tool_calls=[tool_call(f"h{n}", "bash", script="echo")]) for n in range(20)]
    helper = helper_script(monkeypatch, settings, again, code_runner)
    both = [tool_call(f"m{n}", START_TASK, agent="helper", title="Part", task=f"Part {n}.") for n in (1, 2)]
    _, main_model = use_script(monkeypatch, [], main=[
        AIMessage(content="", tool_calls=both), AIMessage("Part of it."), AIMessage("Part of it."),
    ])

    result = await asyncio.wait_for(
        run_turn(settings, "do both", max_steps=10, budget=Budget(6), computer=computer, code_runner=code_runner), 20)

    assert result.reply == "Part of it."
    # One call was the main agent's; then five of the tasks', the last maybe made twice at once, and a hand-over each.
    assert 7 <= len(helper.received) <= 8
    assert sum(call[-1].text == notes.HAND_OVER_RUN for call in helper.received) == 2


async def test_a_message_that_comes_as_the_last_tool_call_runs_is_left_unread(settings, computer, code_runner, monkeypatch):
    inbox = Inbox()

    def answer(script):
        inbox.put("also do Y")
        return RunOutput(0, "ok", 0)

    code_runner.answer = answer
    _, main_model = use_script(monkeypatch, [], main=[bash(1), AIMessage("X is done.")])

    await run_turn(settings, "do X", max_steps=10, budget=Budget(1), computer=computer, code_runner=code_runner, inbox=inbox)

    assert all("also do Y" not in message.text for message in main_model.received[1])
    assert [message.text for message in inbox.close()] == ["also do Y"]  # which the next run starts with (runner)


async def test_a_question_nobody_can_answer_any_more_does_not_hold_the_run(settings, computer, monkeypatch):
    computer_model, main_model = use_script(
        monkeypatch, [AIMessage(content="", tool_calls=[tool_call("c1", ASK, question="Which file?")]),
                      AIMessage("I did not know which file.")],
        main=[delegate(), AIMessage("It is not known which file.")],
    )

    result = await asyncio.wait_for(
        run_turn(settings, "open the file", max_steps=10, budget=Budget(2), computer=computer), 20)

    assert result.reply == "It is not known which file."
    (asked,) = [event for event in task_actions(settings, result) if event["tool"] == ASK]
    assert "answer" not in asked  # the page shows that as the main agent's words
    assert any(notes.NOT_ANSWERED in message.text for message in computer_model.received[1])


async def test_a_run_without_a_budget_is_told_nothing_of_one(settings, computer, monkeypatch):
    _, main_model = use_script(monkeypatch, [AIMessage("Done.")])

    result = await run_turn(settings, "open notepad", max_steps=10, computer=computer)

    assert all("budget" not in event for event in logged(result, "start"))
    assert all("This run" not in message.text for call in main_model.received for message in call)
