"""The main agent's turns: what the user sends and tasks report while it works, the computers a message names, the limits
on hand-overs and on a turn's model calls, and every message logged as it arrives."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence

from langchain.agents.middleware import AgentMiddleware, ModelResponse, hook_config
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool

from computer_use.agent.background import ROUNDS_PER_STEP, Background, from_user, runtime_message
from computer_use.streaming import Draft
from computer_use.agent.inbox import Inbox
from computer_use.agent.plan import MAX_STEPS
from computer_use.agent.spending import Spending
from computer_use.agent.trajectory import MAIN, Trajectory
from computer_use.middleware.common import prune_screenshots, with_section
from computer_use.middleware.subagent import in_words
from computer_use.prompts import notes
from computer_use.tools.ask_user import ASK_USER
from computer_use.tools.common import not_executed
from computer_use.tools.plan import WRITE_PLAN
from computer_use.tools.tasks import START_TASK, STOP_TASK, TELL_TASK

# The runtime's note after a message that names computers, as logged.
COMPUTERS_NAMED = "computers_named"
# What the main agent is told of the saved computers a user's message names by id: None when it names none of them.
Named = Callable[[Sequence[str]], Awaitable[str | None]]


async def named_note(named: Named | None, computers: Sequence[str]) -> HumanMessage | None:
    """The runtime's note on the saved computers a message names; None when it names none."""
    said = await named(computers) if named is not None and computers else None
    return runtime_message(said, COMPUTERS_NAMED) if said else None


def over_limit(request, idle: set[str]) -> ToolMessage | None:
    """A refusal once the user's latest message has used its rounds of hand-overs: ROUNDS_PER_STEP for each step of the
    latest plan, this reply's included, or for the message without one. Only the replies the main agent wrote while none
    of its tasks ran (`idle`, by id) count."""
    if request.tool_call["name"] != START_TASK:
        return None
    messages = request.state["messages"]
    latest = next(index for index in range(len(messages) - 1, -1, -1) if from_user(messages[index]))
    steps, rounds = 1, 0
    for index, message in enumerate(messages):
        if not isinstance(message, AIMessage):
            continue
        for call in message.tool_calls:
            if call["name"] == WRITE_PLAN and isinstance(written := call["args"].get("steps"), list):
                steps = min(max(len(written), 1), MAX_STEPS)
        if index > latest and message.id in idle and any(call["name"] == START_TASK for call in message.tool_calls):
            rounds += 1
    if rounds <= ROUNDS_PER_STEP * steps:
        return None
    return not_executed(request.tool_call, notes.message_rounds(ROUNDS_PER_STEP * steps), "taskLimit")


def lost_arguments(reply: AIMessage, tools: Sequence) -> bool:
    """Whether a call came back with no arguments though its tool requires some: a stream can lose them all."""
    empty = {call["name"] for call in reply.tool_calls if not call["args"]}
    return any(
        isinstance(each, BaseTool) and each.name in empty
        and convert_to_openai_tool(each)["function"]["parameters"].get("required")
        for each in tools
    ) if empty else False


class RestartingDraft(AgentMiddleware):
    """Inside the retries of the main agent's model calls (common.retrying_failed_streams): each try writes its draft
    afresh, what a failed one wrote taken back. A reply whose calls lost their arguments is sent for once more; if that
    one lost them too, the calls fail and the model hears why."""

    def __init__(self, draft: Draft):
        super().__init__()
        self.draft = draft

    async def awrap_model_call(self, request, handler):
        self.draft.restart()
        response = await handler(request)
        if lost_arguments(response.result[-1], request.tools):
            self.draft.restart()
            response = await handler(request)
        return response


class ReplyAtLimit(AgentMiddleware):
    """Once a turn has used its `limit` of model calls, or in a run with a budget (`spending`) the run has used that
    instead, one more asks the main agent for its reply, telling it so. That call's reply is words only, so no tool runs
    past the limit and the turn ends with it."""

    def __init__(self, limit: int, log: Trajectory, spending: Spending | None = None):
        super().__init__()
        self.limit = limit
        self.spending = spending
        self.log = log
        self.calls = 0
        self.asked = False

    async def abefore_model(self, state, runtime) -> dict | None:
        reached = self.spending.spent if self.spending is not None else self.calls >= self.limit
        if not reached or self.asked:
            return None
        self.asked = True
        note = (
            runtime_message(notes.run_budget_reached(self.spending.told()), "run_budget") if self.spending is not None
            else runtime_message(notes.turn_limit_reached(self.limit), "turn_limit")
        )
        await self.log.input(note, "turn-limit", MAIN)
        return {"messages": [note]}

    async def awrap_model_call(self, request, handler):
        self.calls += 1
        if self.spending is not None:
            self.spending.call()
        response = await handler(request)
        if not self.asked:
            return response
        if isinstance(response, ModelResponse):
            return ModelResponse([in_words(each) for each in response.result], response.structured_response)
        return in_words(response)


class ChatMiddleware(AgentMiddleware):
    """Handle steering, task reports, delegation limits, the computers a message names, and logging."""

    def __init__(
        self, log: Trajectory, inbox: Inbox, background: Background, given: int, draft: Draft, date: str,
        named: Named | None, idle: set[str], calls: set[asyncio.Future],
        rounds_limited: bool = True,
    ):
        super().__init__()
        self.log = log
        self.inbox = inbox
        self.background = background
        self.given = given  # messages the turn started with, logged already
        self.date = date  # fixed for the session, appended after the rules and recalled memory
        self.draft = draft
        self.busy = False  # whether tasks ran when the main agent's model was last called
        self.idle = idle  # its replies written while none ran, whose hand-overs count (over_limit), across turns
        self.calls = calls  # its task tools' calls under way, each to finish even if the turn is stopped
        self.named = named  # what a message's named computers come with
        self.rounds_limited = rounds_limited  # not in a run with a budget, which bounds its hand-overs instead

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime) -> dict | None:
        """Inject what arrived since the last call: task reports, and the user's messages word for word, each with the
        computers it names. With none, a turn that has just handed work over or told a task something ends there: nothing asks the
        main agent for more until a task ends or the user writes."""
        messages = self.background.reports()
        for message in messages:
            await self.log.input(message, "task-ended", MAIN)
        sent = self.inbox.take(MAIN)
        for each in sent:
            message = HumanMessage(content=each.text, id=each.id)
            await self.log.input(message, "message", MAIN)
            messages.append(message)
            if (note := await named_note(self.named, each.computers)) is not None:
                await self.log.input(note, COMPUTERS_NAMED, MAIN)
                messages.append(note)
        if sent and (status := await self.background.status()) is not None:
            await self.log.input(status, "task-status", MAIN)
            messages.append(status)
        if messages:
            return {"messages": messages}
        # The results of its last reply's calls: work handed over, or a task told something, waits on the task; a
        # question waits on the user.
        results = []
        for message in reversed(state["messages"]):
            if not isinstance(message, ToolMessage):
                break
            results.append(message)
        if any(result.name in (START_TASK, TELL_TASK, ASK_USER) and result.status != "error" for result in results):
            return {"jump_to": "end"}
        return None

    async def awrap_model_call(self, request, handler):
        self.busy = self.background.running
        dated = with_section(request, self.date)
        try:
            return await handler(dated.override(messages=prune_screenshots(request.messages)))
        except asyncio.CancelledError:
            self.log.cut()
            raise

    async def aafter_model(self, state, runtime) -> dict | None:
        for message in state["messages"][self.given:]:
            if isinstance(message, AIMessage) and message.id not in self.log.recorded:
                await self.log.model(message, MAIN)
        if isinstance(newest := state["messages"][-1], AIMessage) and not self.busy:
            self.idle.add(newest.id)
        self.draft.clear()  # in the same step as the log line, so the page never has both or neither
        return None

    async def awrap_tool_call(self, request, handler):
        if request.tool_call["name"] not in (START_TASK, TELL_TASK, STOP_TASK):
            return await self.call(request, handler)
        # A stop of the turn lets a hand-over finish and be logged, so whether it happened is known.
        call = asyncio.ensure_future(self.call(request, handler))
        self.calls.add(call)
        call.add_done_callback(self.calls.discard)
        return await asyncio.shield(call)

    async def call(self, request, handler):
        refused = over_limit(request, self.idle) if self.rounds_limited else None
        result = refused or await handler(request)
        await self.log.action(request.tool_call, result, MAIN)
        return result
