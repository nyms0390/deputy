"""The computer-use agent, and how each of its tasks picks and holds one of the user's desktops."""

import time
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from functools import partial

from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool

from computer_use.agent.background import Refusal
from computer_use.agent.blackboard import Board
from computer_use.agent.inbox import SUBAGENT, Inbox
from computer_use.agent.models import MAIN_AGENT, build_chat_model, chosen
from computer_use.agent.review import Files, Verdict, review_lines, review_steps
from computer_use.agent.subagent import Result, Subagent, TaskContext
from computer_use.agent.trajectory import Trajectory
from computer_use.allow import Lists
from computer_use.computers import ComputerError
from computer_use.computers.linux_browser import LinuxBrowser
from computer_use.computers.linux_desktop import DesktopSocket, LinuxCommands, LinuxElements, LinuxFacts, LinuxFiles
from computer_use.config import Approvals
from computer_use.desktop.control import HOLD_IDLE_SECONDS, RELEASING, DesktopBusy, RunLock, release_input
from computer_use.desktop.executor import STOP_REPEATS, ActionResult, Executor
from computer_use.desktop.facts import ComputerFacts, NoFacts
from computer_use.desktop.files import ComputerFiles
from computer_use.desktop.judge import ScreenJudge
from computer_use.desktop.ocr import TextReader
from computer_use.desktop.reading import Reader
from computer_use.desktops import Desktop, Desktops, wait_connected
from computer_use.middleware.approvals import MAX_NOT_RUN, MAX_ROW, Gate, Review
from computer_use.middleware.common import KEEP_SCREENSHOTS, PRUNE_EVERY
from computer_use.middleware.desktop import DesktopMiddleware
from computer_use.middleware.skills import SkillsMiddleware
from computer_use.native import HostError
from computer_use.native.execution import Commands, WindowsElements
from computer_use.native.facts import WindowsFacts
from computer_use.native.files import WindowsFiles
from computer_use.native.screen import layout as host_layout
from computer_use.prompts import notes
from computer_use.prompts.computer import (
    ABOUT, FIRST_SCREEN, LAST_SCREEN, NO_COMPUTER, computer_in_use, desktop_busy, desktop_held, desktop_not_reset,
    desktop_offline, limits, no_such_computer, no_vm_free, several_computers, stopped, system_prompt, typed_on,
)
from computer_use.prompts.review import review_context
from computer_use.storage import MAIN
from computer_use.storage.desktops import SealError
from computer_use.vms import POOL_ID
from computer_use.tools.commands import command_tools
from computer_use.tools.common import image_block
from computer_use.tools.desktop import content, desktop_tools, takeover_tool
from computer_use.sandbox import CodeRunner
from computer_use.tools.browser import browser_tools
from computer_use.tools.elements import element_tools
from computer_use.tools.files import copy_targets, file_tools
from computer_use.tools.ocr import ocr_tools


# The host lists its browser tools once their server has started, which takes seconds after the host itself starts.
LIST_SECONDS = 35


def text_entry_screens(events: Iterable[dict], limit: int = 2) -> list[tuple[int, str]]:
    """Recent full-screen observations before text entry, for the hand-over.

    Typing a filename and clicking Save in one batch otherwise hides the save dialog from the main agent. These are
    records, not proof of what happened afterward. Zooms are cropped and never replace the full screen. Actions are
    numbered as history.task_steps numbers them.
    """
    screen = None
    number = 0
    checkpoints: list[tuple[int, str]] = []
    for event in events:
        if event.get("agent") == MAIN:
            continue
        if event["type"] == "input":
            blocks = event.get("message", {}).get("data", {}).get("content", [])
            if isinstance(blocks, list):
                for block in blocks:
                    if isinstance(block, dict) and block.get("type") == "image" and block.get("file"):
                        screen = block["file"]
        elif event["type"] == "note" and event.get("code") == "controlReturned":
            number += 1
        elif event["type"] == "action":
            number += 1
            typing = event["tool"] == "type" or (
                event["tool"] == "computer_batch"
                and any(step.get("action") == "type" for step in event["args"].get("actions", []))
            )
            if typing and screen:
                checkpoints = [(n, name) for n, name in checkpoints if name != screen]
                checkpoints.append((number, screen))
            if event.get("screenshot") and event["tool"] != "zoom":
                screen = event["screenshot"]
    return checkpoints[-limit:] if limit > 0 else []


class ComputerAgent(Subagent):
    """Desktop agent for one task, with fresh context."""

    agent = "computer"
    name = "computer-use agent"
    about = ABOUT

    def __init__(
        self,
        context: TaskContext,
        log: Trajectory,
        remembered: str,
        desktop: Desktop,  # the one handed over
        approvals: Callable[[], Approvals],
        judge: ScreenJudge | None = None,
        ocr: TextReader | None = None,
        runner: CodeRunner | None = None,  # where the conversation's working folder is, for copies to and from it
        lists: Callable[[], Awaitable[Lists]] | None = None,  # the allow lists that hold for a step, read for each
        always: Callable[[dict, str], Awaitable[str]] | None = None,  # keeps an entry the user answered "always" for
        keeps: Sequence[str] = (),  # the lists `always` can keep an entry in: "user", "project"
    ):
        super().__init__(context, log, remembered)
        self.runner = runner
        self.desktop = desktop
        self.computer = desktop.computer
        self.os = desktop.os
        self.control = desktop.control
        self.judge = judge
        # The Windows host: the runtime reads its own facts of each step through it whatever the user chose, and the
        # agent gets its tools only where the user left commands on.
        self.host = desktop.tools
        self.windows = self.host if context.choices.commands else None
        linux = DesktopSocket(desktop.spec.address) if desktop.spec.kind == "x11" else None
        self.linux = linux if linux is not None and linux.served() else None
        self.ocr = ocr
        # Read per step, so a change the user makes mid-run applies.
        self.approvals = approvals
        self.lists = lists if lists is not None else _no_lists
        self.always = always
        self.keeps = keeps

    async def run(self, task: str, told: Inbox) -> Result:
        """Run a task and capture a final screen for the main agent to check; a desktop failure ends the task with an
        explanation."""
        try:
            reply, after = await self._run(task, told)
        except ComputerError as error:
            self.stop_reason = "error"
            self.log.note(f"Stopped: the desktop could not be used: {error}", "unusable")
            reply, after = "", ActionResult(False, f"No screenshot: {error}")
        screens = []
        for number, filename in text_entry_screens(await self.log.store.events(self.log.run)):
            try:
                png = await self.log.store.get_file(self.log.run, filename)
            except FileNotFoundError:
                continue
            screens += [{"type": "text", "text": typed_on(number)}, image_block(png)]
        screens.append({"type": "text", "text": after.text})
        if after.frame is not None:
            screens.append(image_block(after.frame.png))
        return await self.result(reply, content=screens)

    def opening(self, task: str, board: Board) -> str:
        return f"{super().opening(task, board)} " + limits(
            STOP_REPEATS, MAX_ROW, MAX_NOT_RUN, KEEP_SCREENSHOTS, KEEP_SCREENSHOTS + PRUNE_EVERY - 1,
        )

    def how(self) -> str:
        return stopped(self.stop_reason, self.context.max_steps, MAX_ROW, MAX_NOT_RUN)

    async def began(self) -> float:
        """When the work under way began: the user's message that began the session, or, where that is later, when the
        user last gave the desktop back, as what is there then may be theirs."""
        runs = {each.id: each for each in await self.log.store.runs(self.context.thread)}
        return max(runs[runs[self.log.run].session].started, self.control.read().since)

    async def _run(self, task: str, told: Inbox) -> tuple[str, ActionResult]:
        board = await self.context.blackboard.read(self.task_id)
        today = notes.today(self.context.choices.timezone)
        text = f"{self.opening(task, board)}\n\n{today}"
        settings, agents = self.context.settings, self.context.choices.agents
        reviewer = chosen(settings, MAIN_AGENT, agents)

        def said() -> list[str]:
            """The user's own words: this run's messages and the conversation's earlier requests. Not what the main
            agent sent the task, which opens with its own words."""
            return [*self.words(), *board.requests]

        async def review(
            steps: Sequence[str], files: Sequence[Files], png: bytes | None, unwatched: bool,
        ) -> list[Verdict]:
            """The reviewer, on the main agent's model; the words it quotes as the user's must be in their messages.
            Of the task so far it reads the runtime's record of each step, with nothing the agent said of it."""
            sent = [message.text for message in told.read(SUBAGENT)]
            context = review_context(text, sent, review_lines(await self.log.store.events(self.log.run)))
            return await review_steps(build_chat_model(reviewer, settings), context, steps, png, said(), unwatched,
                                      files)

        layout = partial(host_layout, self.windows) if self.windows is not None else None
        executor = Executor(self.computer, self.control, self.judge, layout)  # fresh for each task, so nothing carries over
        commands = self.context.choices.commands
        browser = LinuxBrowser(self.linux, executor) if self.linux is not None and commands else None
        try:
            if self.host is not None:
                await self.host.start()
            # After the lease is taken: the host lists its browser tools only to the lease's holder.
            listed = await (self._host_tools() if browser is None else browser.listed())
            tools, guard = self._equipped(executor, told, review, said, listed, browser)
            start = HumanMessage(content=content(await executor.observe(f"{text}\n\n{FIRST_SCREEN}")))
            await self.log.input(start, "observe")
            choice = chosen(settings, self.agent, agents)
            self.log.uses(choice.model, name=self.agent)
            self.log.uses(reviewer.model, MAIN)  # the reviewer's tokens are priced as the main agent's
            reply = await self.invoke(
                build_chat_model(choice, settings),
                tools,
                system_prompt(self.os), guard, start,
                middleware=[SkillsMiddleware(self.agent, os=self.os, user=self.context.skills())],
            )
            return reply, await self._after(executor)
        finally:  # let go of whatever the task left held down, after its last screen
            await release_input(self.control, self.computer, "agent")
            if browser is not None:
                browser.close()
            if self.host is not None:
                await self.host.close()

    async def _host_tools(self) -> list[dict]:
        """The tools the Windows host lists; none when it does not answer, and the task goes on without them."""
        if self.windows is None:
            return []
        try:
            return await self.windows.channel.tools(timeout=LIST_SECONDS)
        except HostError:
            return []

    def _equipped(
        self, executor: Executor, told: Inbox, review: Review, said: Callable[[], Sequence[str]], listed: list[dict],
        browser: LinuxBrowser | None,
    ) -> tuple[list[BaseTool], DesktopMiddleware]:
        """A task's tools, and the guard that settles each step, stops and re-observes around them."""
        settings = self.context.settings
        native, files = self._on_the_computer(executor, listed, browser)
        targets = None
        if self.runner is not None and files is not None:
            native += file_tools(files, executor, self.runner, self.context.thread, self.log.run)
            targets = partial(copy_targets, files, self.runner, self.context.thread)
        reader = Reader(self._facts(), executor, said, lambda: self.context.request, self.began, targets)
        gate = Gate(self.desktop.approvals, self.control, executor, self.log, reader, review, self.approvals,
                    self.lists, self.always, self.keeps)
        executor.before = gate.part
        reading = ocr_tools(executor, self.ocr) if self.ocr else []

        def announce(reason: str) -> None:
            self.log.note(f"Agent requests a takeover: {reason}\nOpen {settings.web_url}", "takeoverRequested")

        tools = [*desktop_tools(executor), *native, *reading, takeover_tool(self.control, self.computer, announce)]
        return tools, DesktopMiddleware(executor, self.control, self.log, settings.web_url, gate, told,
                                        self.desktop.spec.name)

    def _facts(self) -> ComputerFacts:
        """What this computer tells the runtime of a step: read through the Windows host or the Linux desktop's
        socket, whatever the user chose to offer the agent; nothing on a computer with neither."""
        if self.host is not None:
            return WindowsFacts(self.host)
        return LinuxFacts(self.linux) if self.linux is not None else NoFacts()

    def _on_the_computer(
        self, executor: Executor, listed: list[dict], browser: LinuxBrowser | None,
    ) -> tuple[list[BaseTool], ComputerFiles | None]:
        """The tools that act on the computer without its mouse and keyboard, and its files, for copies: none on one
        with no way to them."""
        if self.windows is not None:
            commands, elements = Commands(self.windows, executor), WindowsElements(self.windows)
            reading = element_tools(executor, elements) if elements.offered() else []
            tools = [*command_tools(commands, "windows"), *browser_tools(listed, commands, "windows"), *reading]
            return tools, WindowsFiles(commands)
        if self.linux is None:
            return [], None
        files, reading = LinuxFiles(self.linux, executor), element_tools(executor, LinuxElements(self.linux))
        if browser is None:  # the user turned commands off
            return reading, files
        commands = LinuxCommands(self.linux, executor)
        return [*command_tools(commands, "linux"), *browser_tools(listed, browser, "linux"), *reading], files

    async def _after(self, executor: Executor) -> ActionResult:
        try:
            return await executor.observe(LAST_SCREEN)
        except ComputerError as error:
            return ActionResult(False, f"No screenshot: {error}")


async def _no_lists() -> Lists:
    return Lists()


@dataclass
class DesktopPicker:
    """Which desktop a task holds: the one its hand-over names, else the only one there is; with several and none named,
    the agent hears which there are and names one itself. The pool's virtual machines are one to the agent
    (Desktops.offered): which of them a task gets is the runtime's choice (Desktops.vm_for).
    One resource for each desktop, so each runs one task at a time and different desktops run side by side."""

    desktops: Desktops
    user: str = ""  # whose saved desktops are named
    _held: dict[str, "DesktopResource"] = field(default_factory=dict, init=False)

    async def pick(self, named: str | None) -> "DesktopResource | Refusal":
        """The desktop for a task whose hand-over names `named` (an id), or none; or why there is none to give."""
        offered = await self.desktops.offered(self.user)
        if named is None and len(offered) == 1:  # connected as the task first needs it
            named = offered[0].id
        if named is None and offered:
            return several_computers([(each.name, each.id) for each in offered]), "disconnected"
        if named is None:
            return NO_COMPUTER, "disconnected"
        pool = self.desktops.vms
        if pool is not None and named == POOL_ID:
            if (id := self.desktops.vm_for(self.user)) is None:
                return no_vm_free(pool.count), "desktopBusy"
        # A machine of the pool is still named by its own id, as when the user's message names it.
        elif any(each.id == named for each in await self.desktops.store.list(self.user)):
            id = named
        else:
            return no_such_computer(named), "disconnected"
        return self._held.setdefault(id, DesktopResource(self.desktops, self.user, id))

    def release(self) -> None:
        """Let go of every desktop still held: a task that never got to run, or ended without letting go."""
        for each in self._held.values():
            each.release()


@dataclass
class DesktopResource:
    """A desktop as a task holds it while it runs: a hand-over takes its run lock, connects it unless it is connected
    as saved, and starts the task once it is up; the task keeps the lock until it ends. One shared between users is
    first released if its last user's hold ended, then taken for this user (its HoldFile), and stays theirs for a while
    after the task."""

    desktops: Desktops
    user: str  # whose saved desktop it is
    id: str
    desktop: Desktop | None = field(default=None, init=False)  # as it got ready, for the task
    lock: RunLock | None = field(default=None, init=False)  # held from acquire to release
    shared: bool = field(default=False, init=False)  # as acquire found it saved

    def in_use(self, task: str, since: float) -> Refusal:
        return computer_in_use(task, time.time() - since), "computerInUse"

    async def acquire(self, run: str) -> Refusal | None:
        spec = await self.desktops.store.get(self.user, self.id)
        self.shared = spec is not None and spec.shared
        if self.shared:
            await self.desktops.release(self.id)  # one whose hold ended is released first, for whoever takes it
            if (problem := self.desktops.not_started(spec)) is not None:  # nothing to take yet
                return desktop_offline(problem), "disconnected"
            holder = self.desktops.hold(self.id).take(self.user).user
            if holder == RELEASING:  # its hold ended with a task still on it, which is being stopped
                return desktop_busy(None), "desktopBusy"
            if holder != self.user:
                return desktop_held(HOLD_IDLE_SECONDS, self.desktops.hold_limit), "desktopBusy"
        lock = self.desktops.lock(self.id)
        try:
            lock.acquire(run)
        except DesktopBusy as busy:
            return desktop_busy(None if busy.since is None else time.time() - busy.since), "desktopBusy"
        self.lock = lock
        try:
            refused = await self._ready()
        except BaseException:
            self.release()
            raise
        if refused is not None:
            self.release()
            if refused[1] == "desktopNotReset":  # not theirs: the last user's work is still on it
                self.desktops.hold(self.id).clear()
        return refused

    async def _ready(self) -> Refusal | None:
        """Held, so connecting races no other conversation. Only a desktop it connects is waited for: one connected
        already and down is said at once, as is one whose sign-in was refused."""
        if (problem := await self.desktops.enter(self.user, self.id)) is not None:  # also one connected already
            return desktop_not_reset(problem), "desktopNotReset"
        desktop = await self.desktops.get(self.id)
        connecting = desktop is None or desktop.spec != await self.desktops.store.get(self.user, self.id)
        if connecting:
            try:
                desktop = await self.desktops.connect(self.user, self.id)
            except (LookupError, ComputerError, SealError) as error:
                return desktop_offline(str(error)), "disconnected"
        self.desktop = desktop
        status = await (wait_connected(desktop) if connecting else desktop.computer.status())
        return None if status.connected else (desktop_offline(f"{desktop.spec.name}: {status.detail}"), "disconnected")

    def name(self) -> str:
        return self.desktop.spec.name if self.desktop is not None else ""

    def taken_by(self, run: str) -> None:
        self.lock.name(run)

    def release(self) -> None:
        lock, self.lock = self.lock, None
        if lock is not None and lock.held:
            if self.shared:  # theirs from the task's end, not its start
                self.desktops.hold(self.id).take(self.user)
            lock.release()


