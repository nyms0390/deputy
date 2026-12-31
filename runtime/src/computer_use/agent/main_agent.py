"""The main agent, which talks with the user, works with its own tools and hands work on a computer over, and a run
of it.

A run is a session of the conversation (agent.session): it ends when the main agent has replied, no task runs and no
message waits."""

import contextlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from functools import partial

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel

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
from computer_use.allow import AllowStore, Lists, lists_of
from computer_use.config import Approvals, RunChoices, Settings
from computer_use.desktop.control import HOLD_IDLE_SECONDS
from computer_use.desktop.judge import ScreenJudge
from computer_use.desktop.ocr import TextReader
from computer_use.memory import MemoryStore
from computer_use.memory.tools import FORGET, REMEMBER
from computer_use.middleware.memory import UserMemory
from computer_use.middleware.skills import READ_SKILL, SkillsMiddleware
from computer_use.prompts.computer import computers_named, listed_computers
from computer_use.prompts.main import MAIN_PROMPT
from computer_use.sandbox import CodeRunner, CodeRunnerError
from computer_use.tools.ask_user import ASK_USER
from computer_use.tools.coding import Attached, coding_tools
from computer_use.tools.conversations import READ_CONVERSATION, SEARCH_CONVERSATIONS
from computer_use.tools.ocr import file_ocr_tools
from computer_use.tools.plan import WRITE_PLAN
from computer_use.tools.skills import PROPOSE, propose_skill_tool
from computer_use.tools.task_actions import VIEW_TASK_ACTIONS
from computer_use.tools.tasks import START_TASK, STOP_TASK, TELL_TASK
from computer_use.tools.web_search import WEB_SEARCH, web_search_tool
from computer_use.storage import Runs
from computer_use.streaming import Draft
from computer_use.userskills import UserSkills
from computer_use.vms import POOL_ID

# The agents the main agent may hand work to with start_task.
SUBAGENTS: tuple[type[Subagent], ...] = (ComputerAgent,)
# The gate for the main agent's own steps: the tools that run with nobody asked, each with why. None of them reaches a
# computer: work there goes through an agent, whose steps are settled one by one (middleware.approvals). A tool not
# named here is not run.
STANDING: frozenset[str] = frozenset({
    START_TASK,  # hands work to an agent, whose own steps are each settled before they run
    TELL_TASK,  # tells a task of this conversation something; the task's steps are settled as before
    STOP_TASK,  # stops a task of this conversation
    WRITE_PLAN,  # writes the conversation's plan, which the user sees
    ASK_USER,  # asks the user a question
    VIEW_TASK_ACTIONS,  # reads the log of a task of this conversation
    SEARCH_CONVERSATIONS, READ_CONVERSATION,  # read the user's own conversations
    "bash", "write_file", "view_image",  # run in the sandbox, which cannot reach the computers or the network
    "ocr",  # reads a file of the sandbox through the deployment's own text reader
    WEB_SEARCH,  # searches the web through the model provider, where the deployment and the user left it on
    PROPOSE,  # proposes a skill, which is kept only once the user accepts it
    READ_SKILL,  # reads a skill's text
    REMEMBER,  # keeps a note in the user's own memory, which they read and edit
    FORGET,  # drops a note from the user's own memory
})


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
    memory: MemoryStore | None = None,
    opened: Callable[[Session], None] | None = None,
    sent: float | None = None,
    media: Sequence[dict] = (),
    kept: Callable[[], Awaitable[None]] | None = None,
    allow: AllowStore | None = None,
    deployment: Sequence[dict] = (),
) -> TurnResult:
    """Answer a message, continuing `thread` when given; the run belongs to the store's user, in `project` when it
    begins a conversation there.

    Raises ValueError if the thread cannot be continued. `computers`: the saved computers the message names, by id, which
    the main agent is told of; whether the work needs a computer, and which, is its call. Failure or cancellation stops the tasks and closes the log with usage, then
    raises.

    `max_steps` limits the model calls of each task, and of each turn of the main agent. `choices` fixes the models for the session; `approvals` is read for each step.
    `allow` holds the user's allow lists and their projects'; `deployment`, the entries the deployment allows."""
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
            context, task, remembered, held.desktop, approvals, judge, ocr, code_runner, lists, always, keeps,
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
    attached, own = None, []
    if code_runner is not None:
        attached = Attached(code_runner, store, thread, earlier.logs,
                            [each for each in media if "filename" in each], log.run)
        own = coding_tools(code_runner, thread, lambda: session.current().run, attached.place)
        if ocr is not None:  # the runner has no network: the runtime reads its files for it
            own += file_ocr_tools(code_runner, thread, ocr, attached.place)
    # A message that continues a conversation is in the conversation's project, as its first turn says.
    if earlier.logs:
        project = earlier.project
    remembering = (
        UserMemory(memory, store.user, project, thread, learn=choices.learn, use=choices.recall)
        if memory is not None else None
    )
    at_start = (
        await lists_of(allow, store.user, project, deployment) if allow is not None
        else Lists(deployment=tuple(deployment))
    )

    async def lists() -> Lists:
        """The lists a step is checked against, as they are now. In a run nobody watches the allow lists are those
        of when it began, so that nothing during the run adds to them; what the user always wants to be asked about
        holds from the moment they say so."""
        if allow is None:
            return at_start
        now = await lists_of(allow, store.user, project, deployment)
        return replace(at_start, ask=now.ask) if approvals() == "report" else now

    keeps = () if allow is None else ("user", "project") if project is not None else ("user",)

    async def always(entry: dict, where: str) -> str:
        """Keep an entry the user answered "always" for: in their own list, or in the project's when the run is in
        one. Where it now is; "" when there is nowhere to keep it."""
        if allow is None or (where == "project" and project is None):
            return ""
        await allow.add(store.user, entry, "allow", project if where == "project" else None)
        return where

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

    session = Session(
        partial(main_agent, build_chat_model(main, settings, stream=True), skills=skills.listed), first=log,
        thread=thread,
        agents=agents, resources={ComputerAgent.agent: picker.pick},
        named=named, computers=listed,
        inbox=inbox, draft=draft, choices=choices,
        models=(computer_model, main.model), memory=remembering, project=project,
        watch=settings.web_url, background=background, blackboard=blackboard,
        extra_tools=[*own, *searching, propose_skill_tool(skills, thread, lambda: session.current())],
        standing=STANDING,
        max_calls=max_steps,
    )
    if opened is not None:  # the caller's hold on it, to stop its turn or a task on its own
        opened(session)
    try:
        reply = await session.run(Opening(message, computers, earlier, media, stored if media else None))
    finally:  # a task that never got to run, or ended without letting go, still frees its desktop
        picker.release()
    return TurnResult(reply, log.run)

