"""The structured part of the run log the web interface reads; text never identifies a state or a refusal."""

from typing import Literal, TypedDict

NoteCode = Literal[
    "userControl", "controlReturned", "disconnected", "reconnected", "interrupted", "stuck", "declined", "held", "gone",
    "unusable", "runnerUnusable", "takeoverRequested", "goal", "memoryUsed",
]
ActionReason = Literal[
    "userControl", "userActed", "screenChanged", "disconnected", "declined", "heldBack", "tookControl",
    "earlierFailed", "desktopBusy", "taskLimit", "computerInUse", "tooManyTasks", "noTask", "desktopNotReset",
]
# How the gate settled a step (middleware.approvals): on the built-in safe list; by the file rule; by an allow entry;
# by a pass reused from earlier in the run; by the reviewer's pass; asked of the user and approved, or declined; held
# back in a run nobody watches; or answered by the user taking the desktop.
Settled = Literal["safe", "file", "allow", "reused", "review", "approved", "declined", "held", "took_control"]


class NoteData(TypedDict, total=False):
    seconds: float
    count: int
    tool: str
    rules: list[dict[str, str]]


class NoteEvent(TypedDict):
    type: Literal["note"]
    text: str
    code: NoteCode | None
    data: NoteData


StepStatus = Literal["pending", "in_progress", "completed"]


class PlanStep(TypedDict):
    id: str
    title: str
    done_when: str
    needs: list[str]
    status: StepStatus
    tasks: list[str]  # the ids of the tasks at work on it


class PlanSnapshot(TypedDict):
    version: int  # the newest of a conversation's snapshots is the highest
    steps: list[PlanStep]


def shown_args(args: dict) -> dict:
    """An action's arguments as people read them: without those left empty, which in a batch's actions are most of
    them."""
    shown = {key: value for key, value in args.items() if value is not None}
    if isinstance(shown.get("actions"), list):
        shown["actions"] = [
            {key: value for key, value in step.items() if value is not None} if isinstance(step, dict) else step
            for step in shown["actions"]
        ]
    return shown
