"""A desktop task's guard: it has the gate settle each step before it runs, stops a task that is stuck, disconnected
or whose steps keep not running, waits while the user has control, re-observes after either, and prunes old
screenshots."""

import asyncio
from typing import Literal

from langchain.agents.middleware import hook_config
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from computer_use.agent.inbox import SUBAGENT, Inbox
from computer_use.agent.trajectory import Trajectory
from computer_use.desktop.control import Control
from computer_use.desktop.executor import Disconnected, Executor
from computer_use.events import NoteCode
from computer_use.middleware.approvals import Gate
from computer_use.middleware.subagent import SubagentMiddleware
from computer_use.prompts import notes
from computer_use.prompts.computer import DECIDE_AGAIN, EARLIER_FAILED, SCREEN_NOW, disconnected_for, user_had_control
from computer_use.tools.common import not_executed
from computer_use.tools.desktop import content

# Why this guard ended a task: its actions kept leaving the screen as it was, the desktop did not reconnect, or too
# many of its steps were not run (middleware.approvals: MAX_ROW in a row, MAX_NOT_RUN in all), the latest of them
# declined by the user, or held back with nobody to ask.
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
    folded into a fresh screen before plain steering would read it, and the refusal of a step that was not run is
    logged by the guard like any result. Hooks before the model run in stack order but tool wrappers nest first-outermost, so no order of
    two separate middleware keeps both."""

    def __init__(
        self,
        executor: Executor,
        control: Control,
        log: Trajectory,
        web_url: str,  # where the user watches and takes over
        gate: Gate,
        inbox: Inbox,
        desktop: str,  # its name, said when it drops
    ):
        super().__init__(log, inbox)
        self.executor = executor
        self.desktop = desktop
        self.control = control
        self.web_url = web_url
        self.gate = gate
        self.turn: Turn | None = None

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime) -> dict | None:
        """End a task that is stuck or whose steps keep not running. Wait for the desktop, then while the user
        has control; after either, hand the model a fresh screen with what the main agent told it meanwhile. The
        desktop comes first: one that does not reconnect ends the task whoever has control. Once the user hands
        control back, wait for the desktop again: it may have gone meanwhile."""
        if self.closes():
            return {"jump_to": "end"}
        if self.executor.stuck:
            return await self.stop(f"Stopped: the last {self.executor.repeats} actions did not change the screen.", "stuck",
                             count=self.executor.repeats)
        if self.gate.exhausted:
            row, count, last = self.gate.row, self.gate.not_run, self.gate.last
            latest = "held back with nobody watching to approve it" if last == "held" else "declined by the user"
            return await self.stop(
                f"Stopped: {count} of its steps were not run, the last {row} with no approved step between them, the "
                f"latest {latest}.", "held" if last == "held" else "declined", count=count)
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
        if isinstance(message, AIMessage):
            self.gate.begin(message.tool_calls)
        return await super().aafter_model(state, runtime)

    async def awrap_tool_call(self, request, handler):
        call, turn, ok = request.tool_call, self.turn, False
        try:
            if not await turn.ready(call):
                result = not_executed(call, EARLIER_FAILED, "earlierFailed")
                await self.log.action(call, result)
                return result
            result = await super().awrap_tool_call(request, handler)
            ok = getattr(result, "status", "success") != "error"
            if isinstance(result, ToolMessage):  # what a page showed is what a later browser step is read against
                self.gate.reader.saw(call["name"], call.get("args") or {}, result.text)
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
        """The gate settles the step: one it does not let through is not run, and the refusal is its result, logged in
        its place like any other."""
        return await self.gate.check(request)

    def settled(self, call: dict) -> list[dict]:
        return self.gate.taken(call["id"])
