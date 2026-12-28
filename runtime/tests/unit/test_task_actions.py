"""The main agent's look back at a task's actions, by the numbers its report lists them under."""

import base64

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from conftest import delegate, fixture_png, first_run, run_turn, task_folder, tool_call, use_script


def looking(call_id: str, task: str, *actions: int) -> AIMessage:
    return AIMessage(content="", tool_calls=[tool_call(call_id, "view_task_actions", task_id=task, actions=list(actions))])


def answer(model, call_id: str) -> ToolMessage:
    """What the model was last given as the call's result."""
    return next(m for m in model.received[-1] if isinstance(m, ToolMessage) and m.tool_call_id == call_id)


def images(message: ToolMessage) -> list[bytes]:
    return [base64.b64decode(block["base64"]) for block in message.content if block["type"] == "image"]


@pytest.fixture
def typing(computer):
    """The screen shows how many inputs it has had, so each action leaves one of its own."""
    computer.screen = lambda: fixture_png(f"AFTER-{len(computer.calls)}")
    return computer


def task(*texts: str) -> list[AIMessage]:
    typed = [AIMessage(content="", tool_calls=[tool_call(f"c{n}", "type", text=text)]) for n, text in enumerate(texts)]
    return [*typed, AIMessage("Typed it.")]


@pytest.mark.usefixtures("the_log_is_the_whole_record")
async def test_the_main_agent_opens_the_screens_a_task_saw_after_its_actions(settings, typing, monkeypatch):
    _, main = use_script(monkeypatch, task("one", "two", "three"), main=[
        delegate("Type three words."), looking("v1", "t1", 2, 0), AIMessage("Checked."),
    ])

    await run_turn(settings, "type three words", max_steps=10, computer=typing)

    seen = answer(main, "v1")
    assert images(seen) == [fixture_png("AFTER-2"), fixture_png("AFTER-0")]
    first = seen.content[0]["text"]
    assert "action 2 of 3" in first and '{"text": "two"}' in first and "Typed 3 characters." in first


@pytest.mark.usefixtures("the_log_is_the_whole_record")
async def test_a_later_message_can_look_at_an_earlier_ones_task(settings, typing, monkeypatch):
    use_script(monkeypatch, task("one"), main=[delegate(), AIMessage("Done.")])
    await run_turn(settings, "type one", max_steps=10, computer=typing)
    _, main = use_script(monkeypatch, [], main=[looking("v1", "t1", 1), AIMessage("It said one.")])

    await run_turn(settings, "what did it show?", max_steps=10, computer=typing, thread=first_run(settings))

    assert images(answer(main, "v1")) == [fixture_png("AFTER-1")]


async def test_a_task_whose_id_a_later_message_used_again_is_still_reached(settings, typing, monkeypatch):
    use_script(monkeypatch, task("one", "two"), main=[delegate(), AIMessage("Done.")])
    await run_turn(settings, "type two words", max_steps=10, computer=typing)
    _, main = use_script(monkeypatch, task("later"), main=[
        delegate(), AIMessage(content="", tool_calls=[
            tool_call(f"v{before}", "view_task_actions", task_id="t1", actions=[1], before=before) for before in range(3)
        ]), AIMessage("Checked."),
    ])

    await run_turn(settings, "type another", max_steps=10, computer=typing, thread=first_run(settings))

    assert '{"text": "later"}' in answer(main, "v0").text and '{"text": "one"}' in answer(main, "v1").text
    assert answer(main, "v2").text == "Not executed: this conversation has no task t1 2 before the latest."


async def test_an_action_or_task_that_is_not_there_is_said_so(settings, typing, monkeypatch):
    _, main = use_script(monkeypatch, task("one"), main=[
        delegate(), looking("v1", "t1", 1, 7), looking("v2", "t9", 1), AIMessage("Done."),
    ])

    await run_turn(settings, "type one", max_steps=10, computer=typing)

    assert answer(main, "v1").status == answer(main, "v2").status == "error"
    assert answer(main, "v1").text == "Not executed: task t1 has actions 0 to 1, not 7."
    assert answer(main, "v2").text == "Not executed: this conversation has no task t9."


async def test_a_screen_no_longer_kept_leaves_the_action_readable(settings, typing, monkeypatch):
    use_script(monkeypatch, task("one"), main=[delegate(), AIMessage("Done.")])
    result = await run_turn(settings, "type one", max_steps=10, computer=typing)
    for screen in task_folder(settings, result.run, "t1").glob("*.png"):
        screen.unlink()
    _, main = use_script(monkeypatch, [], main=[looking("v1", "t1", 1), AIMessage("Gone.")])

    await run_turn(settings, "what did it show?", max_steps=10, computer=typing, thread=first_run(settings))

    seen = answer(main, "v1")
    assert images(seen) == [] and "Typed 3 characters." in seen.text and "No screen is kept with it." in seen.text
