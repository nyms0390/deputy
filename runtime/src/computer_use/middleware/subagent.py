"""Subagent turn handling: steering, message logging, and the hand-over at the model call limit.

Desktop tasks also handle approvals, takeover and reconnection
(middleware.desktop). Input validation and dispatch belong to desktop.executor."""

import asyncio

from langchain.agents.middleware import AgentMiddleware, ModelResponse, hook_config
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from computer_use.agent.inbox import SUBAGENT, Inbox
from computer_use.agent.spending import Spending
from computer_use.agent.trajectory import Trajectory
from computer_use.middleware.common import prune_screenshots
from computer_use.prompts import notes
from computer_use.tools.plan import FINISH_STEP


def closing(message: AIMessage | None) -> str | None:
    """The final reply a turn ended its task with: finish_step alone, with a reply (tools.plan)."""
    calls = message.tool_calls if message is not None else []
    reply = calls[0]["args"].get("reply") if len(calls) == 1 and calls[0]["name"] == FINISH_STEP else None
    return reply.strip() or None if isinstance(reply, str) else None


def read_before_ending(message: AIMessage, inbox: Inbox) -> dict | None:
    """Send an ending reply back to the model if steering messages remain unread."""
    if not message.tool_calls and inbox.unread(SUBAGENT):
        return {"jump_to": "model"}
    return None


class SubagentMiddleware(AgentMiddleware):
    """An agent's turns on a task: what the main agent tells it, read before its next model call and before it ends;
    and every message logged as it arrives."""

    def __init__(self, log: Trajectory, inbox: Inbox):
        super().__init__()
        self.log = log
        self.inbox = inbox
        self.last: AIMessage | None = None  # the agent's own latest turn; the closing messages below are not its own
        self.stopped: str | None = None  # why a guard ended the task, if it did

    def closes(self) -> bool:
        """Whether the agent's last turn ended its task (closing), with nothing the main agent said left to read."""
        return closing(self.last) is not None and not self.inbox.unread(SUBAGENT)

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime) -> dict | None:
        if self.closes():
            return {"jump_to": "end"}
        sent = self.inbox.take(SUBAGENT)
        if not sent:
            return None
        message = HumanMessage(content=notes.told([each.text for each in sent]))
        await self.log.input(message, "message")
        return {"messages": [message]}

    @hook_config(can_jump_to=["model"])
    async def aafter_model(self, state, runtime) -> dict | None:
        message = state["messages"][-1]
        if isinstance(message, AIMessage):
            self.last = message
            await self.log.model(message)
            # What a call pruned stays pruned, so the state lets go of those images too; the log keeps them.
            kept = prune_screenshots(state["messages"])
            dropped = [new for old, new in zip(state["messages"], kept) if new is not old]
            return ({"messages": dropped} if dropped else {}) | (read_before_ending(message, self.inbox) or {}) or None
        return None

    async def awrap_model_call(self, request, handler):
        # An agent keeps only its latest images, as with screenshots: one it looked at is in its folder still.
        request = request.override(messages=prune_screenshots(request.messages))
        try:
            return await handler(request)
        except asyncio.CancelledError:
            self.log.cut()
            raise

    async def awrap_tool_call(self, request, handler):
        result = await self.held(request) or await handler(request)
        await self.log.action(request.tool_call, result)
        return result

    async def held(self, request) -> ToolMessage | None:
        """Why the call must not run yet, as its result, or None once it may: no call is held here."""
        return None


def in_words(message: BaseMessage) -> BaseMessage:
    """An agent's turn with its tool calls dropped: only what it wrote."""
    if not isinstance(message, AIMessage):
        return message
    return message.model_copy(update={"content": message.text, "tool_calls": [], "invalid_tool_calls": []})


class HandOverAtLimit(AgentMiddleware):
    """Once a task has used its `limit` of model calls, or its run the budget (`spending`), one more tells the agent
    that its reply is the hand-over to whoever continues (notes.HAND_OVER, HAND_OVER_RUN) and ends the task. That
    call's reply is words only, so no step runs past the limit: a reply that is only a tool call hands over nothing."""

    def __init__(self, limit: int, log: Trajectory, spending: Spending | None = None):
        super().__init__()
        self.limit = limit
        self.log = log
        self.spending = spending
        self.calls = 0
        self.asked: str | None = None  # why the task was asked for its hand-over, as its stop reason

    async def abefore_model(self, state, runtime) -> dict | None:
        if self.asked:
            return None
        spent = self.spending is not None and self.spending.spent
        if self.calls < self.limit and not spent:
            return None
        self.asked = "run_budget" if spent else "step_limit"
        message = HumanMessage(content=notes.HAND_OVER_RUN if spent else notes.HAND_OVER)
        await self.log.input(message, "handover")
        return {"messages": [message]}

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
