"""A desktop task's guard: it holds steps that need approval, stops a task that is stuck, declined or disconnected,
waits while the user has control, re-observes after either, and prunes old screenshots."""

import asyncio
from typing import Literal

from langchain.agents.middleware import hook_config
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from computer_use.agent.inbox import SUBAGENT, Inbox
from computer_use.agent.trajectory import Trajectory
from computer_use.desktop.control import Control
from computer_use.desktop.executor import Disconnected, Executor
from computer_use.events import NoteCode
from computer_use.middleware.approvals import Confirmations
from computer_use.middleware.subagent import SubagentMiddleware
from computer_use.prompts import notes
from computer_use.prompts.computer import (
    BATCHED, DECIDE_AGAIN, EARLIER_FAILED, SCREEN_NOW, disconnected_for, user_had_control,
)
from computer_use.tools.common import not_executed
from computer_use.tools.desktop import content

# Why this guard ended a task: its actions kept leaving the screen as it was, the desktop did not reconnect, or the user
# declined MAX_DECLINES of its steps, or auto review held back MAX_HELD of them with nobody to ask
# (middleware.approvals).
Stop = Literal["stuck", "disconnected", "declined", "held"]


class Turn:
    """One reply's calls, run one after another in the order the model sent them; one whose earlier call failed or did
    not run does not run either."""

    def __init__(self, calls: list[dict]):
        loop = asyncio.get_running_loop()
        self.ok = {call["id"]: loop.create_future() for call in calls}
        self.before = dict(zip(self.ok, [None, *self.ok]))  # each call's id, the call right before it

    async def ready(self, call: dict) -> bool:
        """Wait for the call before this one; whether every call before it succeeded."""
        before = self.before.get(call["id"])
        return before is None or await self.ok[before]

    def finish(self, call: dict, ok: bool) -> None:
        if (done := self.ok.get(call["id"])) is not None and not done.done():
            done.set_result(ok)


class DesktopMiddleware(SubagentMiddleware):
    """A desktop task's guard. It extends the guard rather than running beside it: what the main agent told it is
    folded into a fresh screen before plain steering would read it, and a held step's refusal is logged by the guard
    like any result. Hooks before the model run in stack order but tool wrappers nest first-outermost, so no order of
    two separate middleware keeps both."""

    def __init__(
        self,
        executor: Executor,
        control: Control,
        log: Trajectory,
        web_url: str,  # where the user watches and takes over
        confirm: Confirmations,
        inbox: Inbox,
        desktop: str,  # its name, said when it drops
    ):
        super().__init__(log, inbox)
        self.executor = executor
        self.desktop = desktop
        self.control = control
        self.web_url = web_url
        self.confirm = confirm
        self.turn: Turn | None = None

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime) -> dict | None:
        """End a task that is stuck or whose steps the user keeps declining. Wait for the desktop, then while the user
        has control; after either, hand the model a fresh screen with what the main agent told it meanwhile. The
        desktop comes first: one that does not reconnect ends the task whoever has control. Once the user hands
        control back, wait for the desktop again: it may have gone meanwhile."""
        if self.closes():
            return {"jump_to": "end"}
        if self.executor.stuck:
            return await self.stop(f"Stopped: the last {self.executor.repeats} actions did not change the screen.", "stuck",
                             count=self.executor.repeats)
        if self.confirm.unattended:
            return await self.stop(f"Stopped: auto review held back {self.confirm.held} of its steps.", "held",
                             count=self.confirm.held)
        if self.confirm.exhausted:
            return await self.stop(f"Stopped: the user declined {self.confirm.declined} of its steps.", "declined",
                             count=self.confirm.declined)
        changes: list[str] = []
        try:
            lost = await self.reconnect(changes)
            if self.control.read().owner == "user":
                self.log.note(
                    f"The user has control. Return it on {self.web_url} or run `computer-use return`.",
                    "userControl",
                )
            held = await self.control.wait_for_agent()
            if held is not None:
                self.log.note(f"Control returned after {held:.0f}s; re-observing.", "controlReturned", seconds=held)
                changes.append(user_had_control(held))
                lost = await self.reconnect(changes) or lost
        except Disconnected as gone:
            return await self.stop(f"Stopped: {gone}.", "disconnected", seconds=gone.seconds)
        if not changes and not self.executor.unshown:
            return await super().abefore_model(state, runtime)
        sent = self.inbox.take(SUBAGENT)
        self.executor.clear_unchanged()
        note = " ".join([*changes, DECIDE_AGAIN]) if changes else SCREEN_NOW
        if sent:
            note = f"{notes.told([each.text for each in sent])}\n\n{note}"
        message = HumanMessage(content=content(await self.executor.observe(note)))
        await self.log.input(message, ("reconnected" if lost else "returned") if changes else "observe")
        return {"messages": [message]}

    @hook_config(can_jump_to=["model"])
    async def aafter_model(self, state, runtime) -> dict | None:
        message = state["messages"][-1]
        self.turn = Turn(message.tool_calls) if isinstance(message, AIMessage) else None
        return await super().aafter_model(state, runtime)

    async def awrap_tool_call(self, request, handler):
        call, turn, ok = request.tool_call, self.turn, False
        try:
            if not await turn.ready(call):
                result = not_executed(call, EARLIER_FAILED, "earlierFailed")
            elif len(turn.ok) > 1 and (call.get("args") or {}).get("needs_confirmation") is True:
                result = not_executed(call, BATCHED, "batched")
            else:
                result = await super().awrap_tool_call(request, handler)
                ok = getattr(result, "status", "success") != "error"
                return result
            await self.log.action(call, result)
            return result
        finally:  # one that was cancelled or failed lets the calls after it go, as not run
            turn.finish(call, ok)

    async def reconnect(self, changes: list[str]) -> bool:
        """Wait for a disconnected desktop to come back, saying so in the log and in `changes`; whether it was gone.
        Disconnected if it is not back in time."""
        if (await self.executor.computer.status()).connected:
            return False
        self.log.note(f"{self.desktop} is disconnected; waiting for it to reconnect.", "disconnected")
        # Back already between the two looks: gone for no time, but the line the log opened still closes.
        lost = await self.executor.wait_for_connection() or 0.0
        self.log.note(f"{self.desktop} reconnected after {lost:.0f}s; re-observing.", "reconnected", seconds=lost)
        changes.append(disconnected_for(self.desktop, lost))
        return True

    async def stop(self, summary: str, reason: Stop, **data) -> dict:
        """End the task, its transcript closed by the runtime's message.
        The message is the runtime's, not the agent's: the task has no reply."""
        self.stopped = reason
        codes: dict[Stop, NoteCode] = {
            "stuck": "stuck", "disconnected": "gone", "declined": "declined", "held": "held",
        }
        self.log.note(summary, codes[reason], **data)
        message = AIMessage(content=summary)
        await self.log.input(message, reason)
        return {"messages": [message], "jump_to": "end"}

    async def held(self, request) -> ToolMessage | None:
        """A step that needs the user's approval runs only once they give it; a refusal is its result, logged in its
        place like any other."""
        return await self.confirm.check(request)
