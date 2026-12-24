"""Memory for a LangChain agent: its tools, and its part of the system prompt.

One per turn, with what the session recalled once as it began, so the system prompt stays the same while the session
works and a model's cache of it holds."""

from collections.abc import Awaitable, Callable

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage

from computer_use.agent.handover import Handed
from computer_use.memory import Memory, MemoryStore
from computer_use.memory.tools import memory_tools
from computer_use.middleware.common import with_section
from computer_use.prompts.memory import handed, recalled


class MemoryMiddleware(AgentMiddleware):
    """`user`'s memory in a run of conversation `thread` in `project` (None for none): with `learn`, the agent may
    remember and forget notes; it is `told` those the session recalled, if any, and with `use` those there are now
    when one does not fit."""

    def __init__(
        self, store: MemoryStore, user: str, project: str | None, thread: str, run: str, *, learn: bool,
        use: bool, told: str,
    ):
        super().__init__()
        self.tools = memory_tools(store, user, project, thread, run, use=use) if learn else []
        self.told = told

    async def awrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]
    ) -> ModelResponse | AIMessage:
        return await handler(with_section(request, self.told) if self.told else request)


class UserMemory:
    """`user`'s memory in a session of conversation `thread` in `project` (None for none), as they let it: with `learn`,
    its main agent may remember and forget notes; with `use`, it is told those it has, recalled once as the session
    begins, and each task opens with those there are when it starts (agent.handover.SessionMemory)."""

    def __init__(self, store: MemoryStore, user: str, project: str | None, thread: str, *, learn: bool, use: bool):
        self.store, self.user, self.project, self.thread = store, user, project, thread
        self.learn, self.use = learn, use
        self.memories: tuple[Memory, ...] = ()  # its own and the project's, oldest first

    async def _listed(self) -> tuple[Memory, ...]:
        listed = await self.store.list(self.user) if self.use else []
        return tuple(each for each in listed if each.project is None or each.project == self.project)

    async def recall(self) -> None:
        self.memories = await self._listed()

    def middleware(self, run: str) -> list[AgentMiddleware]:
        return [MemoryMiddleware(self.store, self.user, self.project, self.thread, run, learn=self.learn,
                                 use=self.use, told=recalled(self.memories, self.project))]

    async def hand(self) -> Handed:
        memories = await self._listed()
        return Handed(handed(memories), [{"id": memory.id, "text": memory.text} for memory in memories])
