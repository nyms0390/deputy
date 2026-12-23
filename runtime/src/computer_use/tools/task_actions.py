"""The main agent's way back to what a task did: its actions by number, whole, with the screens they left."""

from typing import Annotated

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, ToolException, tool
from pydantic import Field

from computer_use.agent.history import task_steps
from computer_use.prompts import notes
from computer_use.storage import TASK, Event, Runs, Thread
from computer_use.tools.common import CallId, image_block, not_executed

VIEW_TASK_ACTIONS = "view_task_actions"
MAX_ACTIONS = 10  # that one call shows, each mostly with a screen


def task_actions_tool(store: Runs, thread: Thread) -> BaseTool:
    """view_task_actions, for the tasks of the conversation `thread`, those at work and those of earlier sessions too."""

    async def events_of(task_id: str, before: int) -> list[Event] | None:
        """The log of a task by this id, `before` others by it from the latest on: each session numbers its own from
        the first."""
        for summary in reversed(await store.runs(thread)):
            if summary.kind == TASK:
                events = await store.events(summary.id)
                if events and events[0].get("id") == task_id:
                    if before == 0:
                        return events
                    before -= 1
        return None

    @tool(VIEW_TASK_ACTIONS, description=(
        "Look at actions of a task in this conversation, ended or still running, by the numbers its report and its "
        "steps so far list them under: each as it was sent, with its whole result and the screens the agent got from it, "
        f"where there are any. Action 0 is the screen the task began with. Takes up to {MAX_ACTIONS} actions a call. "
        "Tasks of different messages can share an id; the answer names the task's title."
    ))
    async def view_task_actions(
        task_id: Annotated[str, Field(description="The task's id, as handing it over returned it.")],
        actions: Annotated[list[int], Field(min_length=1, max_length=MAX_ACTIONS, description="The actions' numbers.")],
        before: Annotated[int, Field(ge=0, description=(
            "Of several tasks by this id, how many to go back from the latest."
        ))] = 0,
        *,
        call_id: CallId,
    ) -> ToolMessage:
        events = await events_of(task_id, before)
        if events is None:
            return not_executed({"id": call_id, "name": VIEW_TASK_ACTIONS}, notes.no_task_here(task_id, before), "noTask")
        steps = task_steps(events)
        last = len(steps) - 1
        if missing := [number for number in actions if not 0 <= number <= last]:
            raise ToolException(f"Not executed: {notes.no_action(task_id, last, missing)}")
        content = []
        for number in dict.fromkeys(actions):
            images = []
            for file in steps[number].screens:
                try:
                    images.append(image_block(await store.get_file(events[0]["run"], file)))
                except FileNotFoundError:
                    continue
            text = notes.task_action(task_id, events[0]["title"], number, last, steps[number].text, bool(images))
            content += [{"type": "text", "text": text}, *images]
        return ToolMessage(content=content, tool_call_id=call_id, name=VIEW_TASK_ACTIONS)

    view_task_actions.handle_tool_error = True
    return view_task_actions
