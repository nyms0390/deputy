"""Hold flagged input actions until the user or auto reviewer approves them; in a run nobody watches, every input
action until the auto reviewer lets it through.

Approval covers one call; silence never approves. Flags are validated with the
tool schema, and actions needing approval must be sent outside batches.
How the user has steps approved is read for each step."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable

from langchain_core.messages import ToolMessage
from pydantic import ValidationError

from computer_use.agent.review import Verdict
from computer_use.agent.trajectory import Trajectory
from computer_use.computers import ComputerError
from computer_use.config import Approvals
from computer_use.desktop.actions import ACTIONS, KEYBOARD
from computer_use.desktop.control import Approval, ApprovalFile, Control
from computer_use.desktop.executor import Executor
from computer_use.desktop.screen import mark
from computer_use.events import shown_args
from computer_use.prompts.computer import (
    BATCHED,
    TOOK_CONTROL,
    UNEXPLAINED,
    UNFLAGGED,
    claimed,
    declined,
    held_back,
)
from computer_use.prompts.review import BATCH_SCREEN, UNWATCHED
from computer_use.tools.common import confirmation, not_executed

MAX_DECLINES = 3
# In a run nobody watches, the steps auto review may hold back before the task ends: as many as a user may decline.
MAX_HELD = MAX_DECLINES


class Confirmations:
    """The steps of one task that ask for the user's approval, each held until they answer, or until auto review lets
    it through (`review`: the step and its marked screen in, a verdict out) where the user has it look first (`mode`,
    asked as each step comes up). In a run nobody watches ("report") auto review looks at every step a tool of these
    takes, flagged or not, and one it does not let through is not run: nobody is asked."""

    def __init__(
        self,
        approvals: ApprovalFile,
        control: Control,
        executor: Executor,
        log: Trajectory,
        review: Callable[[str, bytes | None], Awaitable[Verdict]],
        mode: Callable[[], Approvals],
    ):
        self.approvals = approvals
        self.control = control
        self.executor = executor
        self.log = log
        self.review = review
        self.mode = mode
        self.declined = 0
        self.held = 0  # steps auto review held back with nobody to ask

    @property
    def exhausted(self) -> bool:
        """The user declined MAX_DECLINES steps: the task ends, and the main agent hears why."""
        return self.declined >= MAX_DECLINES

    @property
    def unattended(self) -> bool:
        """Auto review held back MAX_HELD steps with nobody to ask: the task ends, and the main agent hears why."""
        return self.held >= MAX_HELD

    async def check(self, request) -> ToolMessage | None:
        """Why the call must not run, as its result for the agent; or None once it may: it needs no approval, the user
        or auto review approved it, or its arguments are wrong, which the tool itself reports without sending anything."""
        call = request.tool_call
        # A tool that takes the flag is one that can be held: the desktop's (actions.CONFIRMABLE) and any beside them.
        schema = request.tool.tool_call_schema if request.tool is not None else {}
        fields = schema.get("properties", {}) if isinstance(schema, dict) else schema.model_fields
        if "needs_confirmation" not in fields:
            return None
        try:
            if isinstance(schema, dict):  # a relayed tool's JSON schema, which validates nothing here
                needed, consequence = confirmation(call["args"])
                args = {**call["args"], "needs_confirmation": needed, "consequence": consequence}
            else:
                args = schema.model_validate(call["args"]).model_dump()
        except (ValidationError, ValueError):
            return None
        mode = self.mode()
        if not args["needs_confirmation"]:
            return await self._unwatched(call, args) if mode == "report" else None
        if call["name"] == "computer_batch":
            return not_executed(call, BATCHED, "batched")
        consequence = " ".join((args["consequence"] or "").split())
        if not consequence:
            return not_executed(call, UNEXPLAINED, "unexplained")
        png = await self._marked(call["name"], args)
        screenshot = await self.log.confirm(call, shown_args(call["args"]), consequence, png, mode != "ask")
        if mode != "ask":
            verdict = await self._reviewed(call, claimed(consequence), png, mode)
            if verdict.allow:
                self.log.decision(call["id"], "approved", verdict.review.get("reason", ""), "auto")
                self.executor.approve_next()
                return None
            if mode == "report":
                return self._held(call, verdict)
        self.approvals.ask(Approval(call["id"], self.log.run, call["name"], consequence, screenshot, time.time()))
        try:
            answer = await self.approvals.wait(call["id"], self.control)
        finally:  # a run stopped while it waits leaves nothing to answer
            self.approvals.clear(call["id"])
        if answer is None:
            self.log.decision(call["id"], "took_control")
            return not_executed(call, TOOK_CONTROL, "tookControl")
        if answer.decision == "approve":
            self.log.decision(call["id"], "approved", by=answer.by)
            self.executor.approve_next()
            return None
        self.declined += 1
        self.log.decision(call["id"], "declined", answer.note, answer.by)
        return not_executed(call, declined(answer.note), "declined")

    async def _unwatched(self, call: dict, args: dict) -> ToolMessage | None:
        """A step the agent did not flag, in a run nobody watches: auto review looks at it all the same, and it runs
        only if let through. It then meets the checks every step meets (Executor), which a step the user had to wait
        for is spared."""
        verdict = await self._reviewed(call, UNFLAGGED, await self._marked(call["name"], args), "report")
        return None if verdict.allow else self._held(call, verdict)

    def _held(self, call: dict, verdict: Verdict) -> ToolMessage:
        """Auto review did not let the step through and nobody is here to ask: it is not run, and the log keeps why,
        for the run's report."""
        self.held += 1
        why = verdict.review.get("reason") or verdict.review.get("error", "")
        self.log.decision(call["id"], "held", why, "auto")
        return not_executed(call, held_back(self.held, MAX_HELD), "heldBack")

    async def _reviewed(self, call: dict, said: str, png: bytes | None, mode: Approvals) -> Verdict:
        """Auto review's verdict on the call, logged. It reads what the agent `said` of the step, and what the step's
        arguments and screen do not show: that a batch's screen is from before its first action, and that nobody is
        there to ask."""
        facts = [said]
        if call["name"] == "computer_batch":
            facts.append(BATCH_SCREEN)
        if mode == "report":
            facts.append(UNWATCHED)
        step = f"{call['name']} {json.dumps(shown_args(call['args']), ensure_ascii=False)}\n" + "\n".join(facts)
        verdict = await self.review(step, png)
        self.log.review(call["id"], verdict.allow, verdict.review)
        return verdict

    async def _marked(self, name: str, args: dict) -> bytes | None:
        """The screen the agent decided from, where the step acts marked: its points, or the pointer for a click without
        one. Keys go wherever the focus is, so they mark nothing,
        and neither does a batch or a tool that takes no point."""
        shown = await self.executor.shown()
        if shown is None:
            return None
        points = [tuple(args[key]) for key in ("start_coordinate", "coordinate") if args.get(key)]
        if not points and name in ACTIONS and name not in KEYBOARD:
            try:
                points = [await self.executor.computer.cursor_position()]
            except ComputerError:  # the screen still shows what the step would act on
                points = []
        return await asyncio.to_thread(mark, shown.png, points) if points else shown.png
