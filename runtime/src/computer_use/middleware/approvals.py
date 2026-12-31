"""The gate: code looks at every step of a desktop task before it runs, from facts the runtime gathered itself.

The first of these that holds settles a step: the user's "always ask" list; the built-in safe list (desktop.safe); the
file rule, for a step that only removes or replaces files this run made; an allow list (allow); the file rule again,
which keeps for the user a step whose files it cannot list or that touches an older file the user's message does not
name; a pass kept from earlier in the run, for a step with no files; the reviewer model, whose reported facts code
applies its rules to (agent.review). A step none of them lets through is asked of the user, or, in a run nobody
watches ("report"), not run and listed. Nothing the working agent writes moves a step along this order: its arguments
are read as what the step is, never as a fact about it.

An approval covers one step, under an id of its own; silence never approves. How the user has steps approved is read
for each step."""

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass

from langchain_core.messages import ToolMessage
from PIL import Image
from pydantic import ValidationError

from computer_use.agent.review import Files, Verdict, kept_by, why_kept
from computer_use.agent.trajectory import Trajectory
from computer_use.allow import Holder, Lists
from computer_use.computers import ComputerError
from computer_use.config import Approvals
from computer_use.desktop.control import Approval, ApprovalFile, Control
from computer_use.desktop.executor import ActionResult, Executor
from computer_use.desktop.reading import Reader, Reading, Step
from computer_use.desktop.screen import gray, mark
from computer_use.events import ActionReason, Settled, shown_args
from computer_use.prompts.computer import TOOK_CONTROL, declined, held_back
from computer_use.prompts.review import ALWAYS_ASK, MOST_NAMED, OLDER_FILES, UNLISTED_FILES, step_line
from computer_use.tools.common import not_executed

# A task ends after this many of its steps in a row were not run (held back, or declined by the user), or this many
# in all. A row is broken only by a step that someone let through: an allow entry, the reviewer, or the user. One that
# code settles alone (the safe list, the file rule, a kept pass) does not break it, so an agent that looks at the
# screen, tidies its own files and tries again still reaches the end. The numbers are those of the major coding
# agents' auto modes.
MAX_ROW = 3
MAX_NOT_RUN = 20
BREAKS_ROW: frozenset[Settled] = frozenset({"allow", "review", "approved"})
# The steps of one reply the reviewer reads in one call; a reply's later ones are read when their turn comes.
REVIEW_MOST = 10
# The most of a step's own text (a command, what it types) an approval carries for the user to read.
MOST_TEXT = 4000

# What reviews the open steps of a reply: their lines, what code read of each one's files, the marked screen, and
# whether nobody watches; a verdict each.
Review = Callable[[Sequence[str], Sequence[Files], bytes | None, bool], Awaitable[list[Verdict]]]


@dataclass(frozen=True)
class Refusal:
    """Why a step is not run, as its result for the agent, and as a code the page reads."""

    text: str
    code: ActionReason


class Gate:
    """The steps of one desktop task, each settled before it runs. `review` reads the steps code leaves open; `mode`
    says how the user has steps approved, asked as each step comes up; `lists` gives the allow lists that hold now;
    `always` keeps an entry the user answered "always" for, in the user's list or the project's, and says in which
    it now is ("" for none); `keeps` names the lists it can keep one in."""

    def __init__(
        self,
        approvals: ApprovalFile,
        control: Control,
        executor: Executor,
        log: Trajectory,
        reader: Reader,
        review: Review,
        mode: Callable[[], Approvals],
        lists: Callable[[], Awaitable[Lists]],
        always: Callable[[dict, str], Awaitable[str]] | None = None,
        keeps: Sequence[str] = (),
    ):
        self.approvals = approvals
        self.control = control
        self.executor = executor
        self.log = log
        self.reader = reader
        self.review = review
        self.mode = mode
        self.lists = lists
        self.always = always
        self.keeps = tuple(keeps) if always is not None else ()
        self.row = 0  # steps in a row that were not run
        self.not_run = 0  # steps not run in all
        self.last: Settled | None = None  # how the latest step not run was kept: "held" or "declined"
        self.kept: set[tuple] = set()  # the passes kept for the rest of the run, by Reading.key
        self.since = control.read().since
        self.reply: list[Step] = []  # the steps of the reply at hand, in order
        self.reviewed = False  # the reply's open steps went to the reviewer together already
        # The verdicts of that review for the steps after the first, each with the reading the reviewer was shown and
        # the window in front then.
        self.verdicts: dict[tuple[str, int | None], tuple[Verdict, Reading, tuple | None]] = {}
        self.batch: tuple[str, int] | None = None  # the batch call at hand and the number of its last step looked at
        self.record: dict[str, list[dict]] = {}  # how each call's steps were settled, for its action in the log

    @property
    def exhausted(self) -> bool:
        """MAX_ROW steps in a row, or MAX_NOT_RUN in all, were not run: the task ends, and the main agent hears why."""
        return self.row >= MAX_ROW or self.not_run >= MAX_NOT_RUN

    def begin(self, calls: Sequence[dict]) -> None:
        """A reply's calls, in the order they will run: each call a step, each action of a batch one too."""
        self.reply, self.reviewed, self.verdicts, self.batch = [], False, {}, None
        for call in calls:
            args = call.get("args") or {}
            if call["name"] == "computer_batch" and isinstance(args.get("actions"), list):
                self.reply += [
                    Step(call["id"], str(action.get("action")), _given(action), number)
                    for number, action in enumerate(args["actions"], 1) if isinstance(action, dict)
                ]
            else:
                self.reply.append(Step(call["id"], call["name"], args))

    def taken(self, call: str) -> list[dict]:
        """How the call's steps were settled, handed over once for its action in the log."""
        return self.record.pop(call, [])

    async def check(self, request) -> ToolMessage | None:
        """Why the call must not run, as its result for the agent; or None once it may: code or the reviewer let it
        through, the user approved it, or its arguments are wrong, which the tool itself reports without sending
        anything. A batch runs: each of its actions is looked at as its turn comes (`part`)."""
        call = request.tool_call
        if request.tool is None:  # no such tool: nothing can run
            return None
        if call["name"] == "computer_batch":
            self.batch = (call["id"], 0)
            return None
        schema = request.tool.tool_call_schema
        try:
            # A relayed tool's JSON schema validates nothing here: its arguments are read as they came.
            args = call["args"] if isinstance(schema, dict) else schema.model_validate(call["args"]).model_dump()
        except (ValidationError, ValueError):
            return None
        refusal = await self.settle(Step(call["id"], call["name"], args))
        return None if refusal is None else not_executed(call, refusal.text, refusal.code)

    async def part(self, name: str, args: dict) -> ActionResult | None:
        """The next action of the batch at hand, before the executor sends it: why it must not run, as its result."""
        call, number = self.batch
        self.batch = (call, number + 1)
        refusal = await self.settle(Step(call, name, args, number + 1))
        return None if refusal is None else ActionResult(False, f"Not executed: {refusal.text}", reason=refusal.code)

    async def settle(self, step: Step) -> Refusal | None:
        """Look at one step right before it runs: None when it may run, else why not."""
        if (since := self.control.read().since) != self.since:  # the user had the desktop: what was passed before is theirs
            self.kept.clear()
            self.since = since
        reading = await self.reader.read(step)
        lists, files, mode = await self.lists(), reading.files, self.mode()
        if lists.asks(reading.kind, reading.ask):
            return await self._ask(step, reading, mode, ALWAYS_ASK)
        if reading.safe:
            return self._runs(step, reading, "safe")
        if files is not None and files.runs:
            return self._runs(step, reading, "file")
        if (holder := lists.allows(reading.entry)) is not None:
            return self._runs(step, reading, "allow", holder)
        if files is not None and (files.listed is None or files.unnamed):
            return await self._ask(step, reading, mode, UNLISTED_FILES if files.listed is None else OLDER_FILES)
        if files is None and reading.key is not None and reading.key in self.kept:
            return self._runs(step, reading, "reused")
        return await self._reviewed(step, reading, lists, mode)

    def _runs(self, step: Step, reading: Reading, how: Settled, holder: Holder | None = None) -> None:
        """The step may run: the log keeps how it was settled, and one that someone let through breaks the row."""
        if how in BREAKS_ROW:
            self.row = 0
        self.reader.passed(step, reading)
        self._note(step, reading, how, holder)

    def _note(self, step: Step, reading: Reading, how: Settled, holder: Holder | None = None) -> None:
        self.record.setdefault(step.call, []).append({
            "how": how, "what": reading.what, "lookups": reading.lookups, "unanswered": reading.unanswered,
            "ms": reading.ms, "slowest": reading.slowest,
            **({"part": step.part} if step.part is not None else {}), **({"holder": holder} if holder else {}),
        })

    def _kept(self, step: Step, reading: Reading, how: Settled) -> None:
        """The step is not run, and counts toward the task's end."""
        self.row, self.not_run, self.last = self.row + 1, self.not_run + 1, how
        self._note(step, reading, how)

    async def _reviewed(self, step: Step, reading: Reading, lists: Lists, mode: Approvals) -> Refusal | None:
        """The reviewer's verdict on a step code left open: it runs on a pass, and is asked of the user without one."""
        began = await self._now()
        screenshot = await self._logged(step, reading, reviewed=True)
        verdict = await self._verdict(step, reading, lists, mode)
        self.log.review(step.call, verdict.allow, verdict.review, step.part,
                        waits=not verdict.allow and mode != "report")
        if not verdict.allow:
            return await self._ask(step, reading, mode, kept_by(verdict.review), verdict.review.get("reason", ""),
                                   (screenshot, began), why_kept(verdict.review))
        self.log.decision(step.call, "approved", verdict.review.get("reason", ""), "auto", step.part)
        if verdict.lasting and reading.key is not None and reading.files is None:
            self.kept.add(reading.key)
        self.executor.approve_next(began)
        return self._runs(step, reading, "review")

    async def _verdict(self, step: Step, reading: Reading, lists: Lists, mode: Approvals) -> Verdict:
        """The verdict this reply's review already gave the step, where it still holds: the reviewer saw the step's
        target, what the computer says of the step is what the reviewer was shown, and the same window is in front.
        Otherwise a review now: of this step and, the first time in a reply, of the reply's later open steps too."""
        if (given := self.verdicts.pop((step.call, step.part), None)) is not None:
            verdict, shown, front = given
            if (verdict.seen and (shown.what, shown.read) == (reading.what, reading.read) and front is not None
                    and front == await self._front()):
                return verdict
        opened = [(step, reading)]
        if not self.reviewed:
            self.reviewed = True
            for later in self._later(step):
                if len(opened) >= REVIEW_MOST:
                    break
                preview = await self.reader.read(later)
                # What looking ahead cost is counted with the step that is being settled.
                reading.lookups, reading.unanswered = reading.lookups + preview.lookups, reading.unanswered + preview.unanswered
                reading.ms, reading.slowest = round(reading.ms + preview.ms, 1), max(reading.slowest, preview.slowest)
                if not self._settled_by_code(preview, lists):
                    opened.append((later, preview))
        lines = [step_line(number, _call(each), read.read) for number, (each, read) in enumerate(opened, 1)]
        png = await self._marked([read for _, read in opened])
        verdicts = await self.review(lines, [_listed(read) for _, read in opened], png, mode == "report")
        front = await self._front()
        for (later, preview), verdict in zip(opened[1:], verdicts[1:]):
            self.verdicts[(later.call, later.part)] = (verdict, preview, front)
        return verdicts[0]

    def _later(self, step: Step) -> list[Step]:
        """The steps of the reply after this one."""
        for index, each in enumerate(self.reply):
            if (each.call, each.part) == (step.call, step.part):
                return self.reply[index + 1:]
        return []

    def _settled_by_code(self, reading: Reading, lists: Lists) -> bool:
        """Whether code settles the step as it reads now, with no reviewer: to run, or to be asked."""
        files = reading.files
        return (lists.asks(reading.kind, reading.ask) or reading.safe
                or files is not None and (files.runs or files.listed is None or files.unnamed)
                or lists.allows(reading.entry) is not None
                or files is None and reading.key is not None and reading.key in self.kept)

    async def _front(self) -> tuple | None:
        """The window in front and its open menu, where the desktop can tell."""
        layout = await self.executor.layout()
        return None if layout is None or layout.front is None else (layout.front, layout.menu)

    async def _ask(
        self, step: Step, reading: Reading, mode: Approvals, why: str, said: str = "",
        logged: tuple[str | None, Image.Image | None] | None = None, report: str = "",
    ) -> Refusal | None:
        """A step nothing let through: in a run nobody watches it is not run and the log keeps why, for the run's
        report (`report`, else `why`); otherwise the user is asked, and it runs only on their approval. `why` is the
        rule that kept it; `said`, the reviewer's sentence on the step; `logged`, when the reviewer read it and the
        log has it already, its marked screen's file and the screen as the wait for the reviewer began."""
        if logged is None:
            began = await self._now()
            logged = (await self._logged(step, reading, reviewed=False, waits=mode != "report", why=why), began)
        screenshot, began = logged
        if mode == "report":
            self.log.decision(step.call, "held", report or why, "auto", step.part)
            self._kept(step, reading, "held")
            return Refusal(held_back(self.row, self.not_run), "heldBack")
        # An id of its own for each time a step is asked: an answer to one card never reaches another.
        id = f"{step.call}:{uuid.uuid4().hex[:8]}"
        self.approvals.ask(Approval(
            id, self.log.run, step.tool, reading.what, screenshot, time.time(), call=step.call, part=step.part,
            why=why, said=said, read=reading.read, text=reading.text[:MOST_TEXT], entry=reading.entry,
            files=_files(reading), keeps=list(self.keeps) if reading.entry is not None else [],
        ))
        try:
            answer = await self.approvals.wait(id, self.control)
        finally:  # a run stopped while it waits leaves nothing to answer
            self.approvals.clear(id)
        if answer is None:
            self.log.decision(step.call, "took_control", part=step.part)
            self._note(step, reading, "took_control")
            return Refusal(TOOK_CONTROL, "tookControl")
        if answer.decision == "approve":
            saved = ""
            if answer.always and reading.entry is not None and self.always is not None:
                saved = await self.always(reading.entry, answer.always)
            self.log.decision(step.call, "approved", by=answer.by, part=step.part, always=saved)
            self.executor.approve_next(began)
            return self._runs(step, reading, "approved")
        self.log.decision(step.call, "declined", answer.note, answer.by, step.part)
        self._kept(step, reading, "declined")
        return Refusal(declined(answer.note), "declined")

    async def _logged(
        self, step: Step, reading: Reading, reviewed: bool, waits: bool = False, why: str = "",
    ) -> str | None:
        """The log's record of a step kept for the reviewer or, with `waits`, asked of the user now, with code's own
        reason where code kept it (`why`); the file its marked screen is kept in."""
        call = {"id": step.call, "name": step.tool}
        return await self.log.confirm(
            call, shown_args(step.args), reading.what, await self._marked([reading]), reviewed, part=step.part,
            read=reading.read, entry=reading.entry, files=_files(reading), waits=waits, why=why,
        )

    async def _now(self) -> Image.Image | None:
        """The screen as a wait for the reviewer or the user begins: what changes on it during the wait does not hold
        an approved key back, what changed before does (Executor.approve_next). None when it cannot be seen."""
        try:
            return await gray(self.executor.computer)
        except ComputerError:
            return None

    async def _marked(self, readings: Sequence[Reading]) -> bytes | None:
        """The screen as the agent was last given it, with where each of the steps acts marked. Keys go wherever the
        focus is, so they mark nothing."""
        shown = await self.executor.shown()
        if shown is None:
            return None
        png = shown.png
        for reading in readings:
            if reading.points:
                png = await asyncio.to_thread(mark, png, reading.points)
        return png


def _given(action: dict) -> dict:
    """A batch action's own arguments: those a strict schema filled with null are left out, as its tool leaves them."""
    return {key: value for key, value in action.items() if key != "action" and value is not None}


def _call(step: Step) -> str:
    """A step as the agent sent it: its tool and arguments."""
    return f"{step.tool} {json.dumps(shown_args(step.args), ensure_ascii=False)}"


def _listed(reading: Reading) -> Files:
    """What code read of the files a step removes or replaces, as the reviewer's rules take it. Where the step also
    does something code cannot place, the list is only part of it."""
    files = reading.files
    if files is None or files.listed is None:
        return "none"
    if not files.alone:
        return "partly_named" if files.named else "partly"
    return "named" if files.named else "listed"


def _files(reading: Reading) -> dict | None:
    """The files a step removes or replaces, for the card and the report: the first MOST_NAMED by name, each with
    whether it was there before the run, and how many there are; None for a step that is no file step, and an empty
    list with `listed` false when code cannot list them."""
    if reading.files is None:
        return None
    listed = reading.files.listed
    if listed is None:
        return {"listed": False, "count": None, "files": []}
    return {"listed": True, "count": len(listed), "files": [asdict(each) for each in listed[:MOST_NAMED]]}
