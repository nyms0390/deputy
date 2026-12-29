"""Shared contract for the agents the main agent hands tasks to; a subclass provides its tool metadata and `run`."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ModelCallLimitMiddleware
from langchain_core.messages import HumanMessage

from computer_use.agent.inbox import Inbox
from computer_use.middleware.common import raise_if_stopped, retrying_failed_streams
from computer_use.middleware.subagent import closing, HandOverAtLimit, SubagentMiddleware
from computer_use.agent.spending import Spending
from computer_use.agent.trajectory import Trajectory
from computer_use.config import RunChoices, Settings
from computer_use.agent.blackboard import Blackboard, Board
from computer_use.agent.history import action_lines
from computer_use.prompts import notes
from computer_use.storage import MAIN
from computer_use.tools.plan import task_tools

# How a task ended. "replied": its own last turn called no tool. The runtime stopped the others: "step_limit" when its
# last allowed model call still asked for a tool, "run_budget" when the run's budget was used up, "error" when what it works on could not be used at all, or a reason of
# its agent's own. A task that replied has a reply, and one the limit ended has its hand-over.
StopReason = str

# A task's result as the main agent reads it, and what the log keeps of it for later tasks' blackboard.
Result = tuple[list[dict], dict]


# A task's agent, from its log, the notes it opens with and what it holds while it runs (None for an agent that holds
# nothing).
MakeAgent = Callable[[Trajectory, str, Any], "Subagent"]


@dataclass(frozen=True)
class TaskContext:
    """What every task of a session works with."""

    settings: Settings
    thread: str  # the conversation
    request: str  # the user's message, which every task quotes word for word
    max_steps: int  # model calls per task
    user: Inbox
    choices: RunChoices
    blackboard: Blackboard
    skills: Callable[[], tuple] = tuple  # the user's own skills as they are now, for an agent that lists skills
    spending: Spending | None = None  # what the run has used of its budget, if it has one


class Subagent:
    """An agent on one task the main agent handed it, started afresh on a log of its own."""

    agent: ClassVar[str]  # its name in the settings, and in start_task
    name: ClassVar[str]  # what its result calls it, e.g. "computer-use agent"
    about: ClassVar[str]  # its line in start_task's description

    def __init__(self, context: TaskContext, log: Trajectory, remembered: str):
        self.context = context
        self.log = log
        self.stop_reason: StopReason | None = None  # None until its task has ended
        self.remembered = remembered  # the notes its task opens with, word for word
        self.task_id = ""  # as the main agent knows it, once it runs

    async def run(self, task: str, told: Inbox) -> Result:
        """Carry out a task, reading what the main agent tells it meanwhile (`told`)."""
        raise NotImplementedError

    async def steps(self) -> list[str]:
        return action_lines(await self.log.store.events(self.log.run))

    def words(self) -> list[str]:
        """The user's messages in this run so far, word for word, those the main agent has read included."""
        return [self.context.request, *(message.text for message in self.context.user.read(MAIN))]

    def opening(self, task: str, board: Board) -> str:
        opening = notes.opening(task, self.words(), board.text, self.remembered)
        limit = notes.task_limit(self.context.max_steps)
        if (spending := self.context.spending) is not None:
            limit = f"{limit} {notes.task_in_run(spending.told())}"
        return f"{opening}\n\n{limit}"

    async def invoke(
        self, model, tools: list, prompt: str, guard: SubagentMiddleware, start: HumanMessage,
        middleware: Sequence[AgentMiddleware] = (),
    ) -> str:
        """Run the task's agent until it replies or the runtime stops it; its reply, or its hand-over at the model call
        limit, and how it stopped in `stop_reason`. The middleware runs in order: `guard`, the agent's own, the
        hand-over, the model call limit (one call past the task's, for the hand-over), then retries of failed streams.
        Middleware every subagent needs goes in this list."""
        if self.context.spending is not None:
            self.context.spending.follow(self.log)
        handover = HandOverAtLimit(self.context.max_steps, self.log, self.context.spending)
        stack = [
            guard, *middleware, handover,
            ModelCallLimitMiddleware(run_limit=self.context.max_steps + 1, exit_behavior="end"),
            retrying_failed_streams(),
        ]
        shared = task_tools(self.context.blackboard, self.task_id, guard.inbox, self.log)
        agent = create_agent(model, [*tools, *shared], system_prompt=prompt, middleware=stack)
        config = {
            # Each model call passes through every graph node once; only a backstop: the model call limit ends the
            # task first.
            "recursion_limit": (self.context.max_steps + 1) * len(agent.get_graph().nodes) + 10,
            # A LangSmith trace carries this run's id as metadata.
            "metadata": {"run": self.log.run},
        }
        state = await agent.ainvoke({"messages": [start]}, config)
        raise_if_stopped()
        # The model call limit's closing message is added by the graph itself, past the hooks that log the others.
        for message in state["messages"][1:]:
            if message.id not in self.log.recorded:
                await self.log.input(message, "end")
        # The transcript's last message may be the runtime's (the model call limit's, or the guard's), not the agent's.
        own = guard.last
        if handover.asked:
            self.stop_reason = handover.asked
        elif guard.stopped is not None:
            self.stop_reason = guard.stopped
        else:
            self.stop_reason = "replied"
        if self.stop_reason not in ("replied", "step_limit", "run_budget") or own is None:
            return ""
        return closing(own) or own.text.strip()

    def how(self) -> str:
        """How the task ended, in the main agent's words."""
        raise NotImplementedError

    async def result(self, reply: str, after: str = "", content: Sequence[dict] = ()) -> Result:
        """The task's result: its report, with `after` and then `content` for the main agent to read, and the artifact,
        which the model does not see, keeping the task's parts for the blackboard of later tasks."""
        actions = await self.steps()
        report = {"type": "text", "text": notes.report(self.name, self.how(), reply, actions, after)}
        return [report, *content], {"stop_reason": self.stop_reason, "reply": reply, "actions": actions}
