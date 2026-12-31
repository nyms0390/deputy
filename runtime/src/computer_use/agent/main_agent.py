"""The main agent, which talks with the user, works with its own tools and hands work on a computer over, and a run
of it.

A run is a session of the conversation (agent.session): it ends when the main agent has replied, no task runs and no
message waits."""

import contextlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from functools import partial

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool

from computer_use.agent import title
from computer_use.agent.background import Background
from computer_use.agent.blackboard import Blackboard
from computer_use.agent.computer_agent import ComputerAgent, DesktopPicker
from computer_use.agent.history import Earlier, take_up
from computer_use.agent.inbox import Inbox
from computer_use.agent.models import MAIN_AGENT, build_chat_model, chosen
from computer_use.agent.plan import Plan
from computer_use.agent.session import Opening, Session
from computer_use.agent.subagent import MakeAgent, Subagent, TaskContext
from computer_use.agent.tracing import configure_tracing
from computer_use.agent.trajectory import MAIN, Listener, Trajectory
from computer_use.desktops import Desktops, system_of
from computer_use.config import Approvals, RunChoices, Settings
from computer_use.desktop.control import HOLD_IDLE_SECONDS
from computer_use.desktop.judge import ScreenJudge
from computer_use.desktop.ocr import TextReader
from computer_use.memory import MemoryStore
from computer_use.middleware.memory import UserMemory
from computer_use.middleware.skills import SkillsMiddleware
from computer_use.prompts.computer import computers_named, listed_computers
from computer_use.prompts.main import MAIN_PROMPT
from computer_use.sandbox import CodeRunner, CodeRunnerError
from computer_use.tools.coding import Attached, coding_tools
from computer_use.tools.ocr import file_ocr_tools
from computer_use.tools.skills import propose_skill_tool
from computer_use.tools.web_search import web_search_tool
from computer_use.storage import ProjectStore, Runs
from computer_use.streaming import Draft
from computer_use.userskills import UserSkills
from computer_use.vms import POOL_ID

# The agents the main agent may hand work to with start_task.
SUBAGENTS: tuple[type[Subagent], ...] = (ComputerAgent,)


def main_agent(model: BaseChatModel, tools: Sequence, middleware: Sequence, skills: Callable[[], tuple] = tuple):
    """The main agent for one turn: its model, its tools and what runs around its calls, after its skills, the
    user's own as they are when the turn begins."""
    return create_agent(
        model,
        tools,
        system_prompt=MAIN_PROMPT,
        middleware=[SkillsMiddleware(MAIN_AGENT, user=skills()), *middleware],
    )


@dataclass
class TurnResult:
    reply: str
    run: str


async def run_turn(
    settings: Settings,
    message: str,
    *,
    max_steps: int,
    desktops: Desktops,
    store: Runs,
    listeners: Sequence[Listener] = (),
    thread: str | None = None,
    computers: Sequence[str] = (),
    inbox: Inbox | None = None,
    draft: Draft | None = None,
    code_runner: CodeRunner | None = None,
    judge: ScreenJudge | None = None,
    ocr: TextReader | None = None,
    choices: RunChoices = RunChoices(),
    titles: title.Titles | None = None,
    approvals: Callable[[], Approvals] | None = None,
    project: str | None = None,
    projects: ProjectStore | None = None,
    memory: MemoryStore | None = None,
    opened: Callable[[Session], None] | None = None,
    sent: float | None = None,
    media: Sequence[dict] = (),
    kept: Callable[[], Awaitable[None]] | None = None,
) -> TurnResult:
    """Answer a message, continuing `thread` when given; the run belongs to the store's user, in `project` when it
    begins a conversation there.

    Raises ValueError if the thread cannot be continued. `computers`: the saved computers the message names, by id, which
    the main agent is told of; whether the work needs a computer, and which, is its call. Failure or cancellation stops the tasks and closes the log with usage, then
    raises.

    `max_steps` limits the model calls of each task, and of each turn of the main agent. `choices` fixes the models for the session; `approvals` is read for each step."""
    configure_tracing()
    earlier = await take_up(store, thread) if thread is not None else Earlier()
    main = chosen(settings, MAIN_AGENT, choices.agents)  # the main agent's, for the whole session
    inbox = inbox if inbox is not None else Inbox()
    draft = draft if draft is not None else Draft()
    approvals = approvals if approvals is not None else lambda: choices.approvals
    log = await Trajectory.open(store, listeners)
    computer_model = chosen(settings, ComputerAgent.agent, choices.agents).model
    log.start(message, thread, computer_model, main.model, computers, choices.approvals, project, sent=sent)
    log.uses(main.model, MAIN)
    thread = thread or log.run
    if titles is not None:
        titles.start(log, thread)
    background = Background()
    blackboard = Blackboard(store, thread, log.run, Plan(), background)
    blackboard.add_turns(earlier.logs)
    skills = UserSkills(settings.skills_folder(store.user), settings.proposals_folder(store.user))
    context = TaskContext(
        settings=settings, thread=thread, request=message, max_steps=max_steps, user=inbox, choices=choices,
        blackboard=blackboard, skills=skills.listed,
    )
    # Each computer task's desktop: the one its hand-over names, else the only one saved, connected as the task first
    # needs it.
    picker = DesktopPicker(desktops, store.user)
    agents: dict[type[Subagent], MakeAgent] = {
        ComputerAgent: lambda task, remembered, held: ComputerAgent(
            context, task, remembered, held.desktop, approvals, judge, ocr, code_runner,
        ),
    }

    async def listed() -> str | None:
        """The user's computers, for the main agent to name one, while there are several to choose from; with the
        pool's virtual machines also when they are all there is, for what the agent is to know of them."""
        offered = await desktops.offered(store.user)
        computers = [(each.name, each.id, system_of(each)) for each in offered]
        if desktops.vms is not None:
            return listed_computers(computers, POOL_ID, desktops.vms.count, HOLD_IDLE_SECONDS, desktops.hold_limit)
        return listed_computers(computers) if len(offered) > 1 else None

    async def named(ids: Sequence[str]) -> str | None:
        """What the main agent is told of the saved computers a message names: which they are, by name and id."""
        saved = {each.id: each.name for each in await desktops.store.list(store.user)}
        found = [(saved[id], id) for id in dict.fromkeys(ids) if id in saved]
        return computers_named(found) if found else None

    # The main agent's code tools, in the conversation's folder on the code runner. Offered while the runner is down
    # too: a call then fails at once, saying so.
    attached = None
    if code_runner is not None:
        attached = Attached(code_runner, store, thread, earlier.logs,
                            [each for each in media if "filename" in each], log.run)

    async def own() -> list[BaseTool]:
        """The code tools for one turn, naming the reference texts the conversation's project has now."""
        if code_runner is None:
            return []
        within = await projects.get(store.user, project) if projects is not None and project else None
        reference = None
        if within is not None:
            with contextlib.suppress(CodeRunnerError):  # a code tool's call says the runner is down
                reference = await code_runner.reference(within.name)
        tools = coding_tools(code_runner, thread, lambda: session.current().run, attached.place,
                             within.name if within is not None else "", reference)
        if ocr is not None:  # the runner has no network: the runtime reads its files for it
            tools += file_ocr_tools(code_runner, thread, ocr, attached.place)
        return tools

    # A message that continues a conversation is in the conversation's project, as its first turn says.
    if earlier.logs:
        project = earlier.project
    remembering = (
        UserMemory(memory, store.user, project, thread, learn=choices.learn, use=choices.recall)
        if memory is not None else None
    )

    async def stored() -> None:
        """The message and its files are in the run's store: its uploads can go, and its files to the folder."""
        if kept is not None:
            await kept()
        if attached is not None:
            with contextlib.suppress(CodeRunnerError):  # left for a code tool's call, which says the runner is down
                await attached.put_new()

    # Web search, where the deployment offers it and the user has not turned it off, with the main agent's model.
    searching = []
    if settings.web_search and choices.web_search:
        found = web_search_tool(settings, main, lambda: session.current(), MAIN)
        searching = [found] if found is not None else []

    async def extra_tools() -> list[BaseTool]:
        return [*await own(), *searching, propose_skill_tool(skills, thread, lambda: session.current())]

    session = Session(
        partial(main_agent, build_chat_model(main, settings, stream=True), skills=skills.listed), first=log,
        thread=thread,
        agents=agents, resources={ComputerAgent.agent: picker.pick},
        named=named, computers=listed,
        inbox=inbox, draft=draft, choices=choices,
        models=(computer_model, main.model), memory=remembering, project=project,
        watch=settings.web_url, background=background, blackboard=blackboard,
        extra_tools=extra_tools,
        max_calls=max_steps,
    )
    if opened is not None:  # the caller's hold on it, to stop its turn or a task on its own
        opened(session)
    try:
        reply = await session.run(Opening(message, computers, earlier, media, stored if media else None))
    finally:  # a task that never got to run, or ended without letting go, still frees its desktop
        picker.release()
    return TurnResult(reply, log.run)

