"""What the agent remembers for each user: short notes on what holds whatever the work is, such as who the user is,
what they wish and where things are. How one kind of work is done is a skill's (userskills).

A package of its own: the runtime gives it a user's id and a project's, both opaque. A memory is the user's own
(personal), or a project's (`project`), which only that project's conversations are told. Each conversation is told all
of them, so the user's own and each project's have a BUDGET, and what goes when one is full is the agent's or the
user's choice. MemoryMiddleware (middleware.memory) gives an agent the tools to write them (tools) and tells each run
those it has; the page lists, edits and deletes them (routes). FileMemoryStore (memory.files) keeps each as a Markdown
file, MongoMemoryStore (memory.mongo) as a document."""

import asyncio
import re
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

MEMORY_ID = re.compile(r"[0-9a-z]{1,64}")
# The characters the user's own memories may take together, and each project's.
BUDGET = 2000
# What a memory saved as a rule, before memories were notes, also held.
RULE_FIELDS = ("why", "applies")
OLD_FIELDS = (*RULE_FIELDS, "uses", "last_used")


def memory_text(value: str) -> str:
    """The single line kept for a memory."""
    return " ".join(value.split())


@dataclass(frozen=True)
class Source:
    """Where a memory was learned: the conversation and the run."""

    thread: str
    run: str


@dataclass(frozen=True)
class Memory:
    id: str
    user: str
    project: str | None  # the project whose conversations it is told to; None: the user's, told everywhere
    text: str
    source: Source
    created: float
    updated: float


def from_record(record: dict) -> Memory:
    """A memory from its stored fields. One saved as a rule becomes the note agents were told it as: the rule, with why
    and when it applies."""
    details = "; ".join(f"{name}: {record[name]}" for name in RULE_FIELDS if record.get(name))
    source = Source(record["source"]["thread"], record["source"]["run"])
    values = {name: value for name, value in record.items() if name not in OLD_FIELDS}
    return Memory(**values | {"source": source, "text": f"{record['text']} ({details})" if details else record["text"]})


def scoped(memories: Iterable[Memory], project: str | None) -> list[Memory]:
    """Those that share a budget: the user's own (None), or a project's."""
    return [memory for memory in memories if memory.project == project]


def size(memories: Iterable[Memory]) -> int:
    return sum(len(memory.text) for memory in memories)


class MemoryFull(Exception):
    """A write would leave a budget passed: what it would come to, and the memories that share the budget now."""

    def __init__(self, needed: int, memories: Sequence[Memory]):
        super().__init__(f"memory is full: {needed} of {BUDGET} characters")
        self.needed, self.memories = needed, memories


class NoMemory(Exception):
    """There is no memory with this id."""


class MemoryStore(ABC):
    """Each user's memories, apart from everyone else's."""

    def __init__(self) -> None:
        # One write at a time from looking at what is there to adding to it: an agent's calls run side by side.
        self._writing = asyncio.Lock()

    async def write(
        self, user: str, text: str, project: str | None, source: Source, replaces: Sequence[str] = ()
    ) -> Memory:
        """A new memory within the budget, in place of those it `replaces`, under the first one's id. MemoryFull or
        NoMemory leaves everything as it was."""
        async with self._writing:
            listed = await self.list(user)
            replaced = list(dict.fromkeys(replaces))
            for id in replaced:
                if all(memory.id != id for memory in listed):
                    raise NoMemory(id)
            _fit(scoped(listed, project), text, replaced)
            if not replaced:
                now = time.time()
                memory = Memory(uuid.uuid4().hex, user, project, text, source, now, now)
                await self.save(memory)
                return memory
            kept, *merged = replaced
            changed = await self.update(user, kept, text, source=source, project=project)
            if changed is None:  # deleted on the page meanwhile
                raise NoMemory(kept)
            for id in merged:
                await self.delete(user, id)
            return changed

    async def edit(self, user: str, id: str, text: str) -> Memory:
        """Another text for a memory, within the budget; NoMemory or MemoryFull."""
        async with self._writing:
            listed = await self.list(user)
            project = next((memory.project for memory in listed if memory.id == id), None)
            _fit(scoped(listed, project), text, [id])
            changed = await self.update(user, id, text)
            if changed is None:
                raise NoMemory(id)
            return changed

    @abstractmethod
    async def list(self, user: str) -> list[Memory]:
        """All of the user's memories, personal and every project's, oldest first."""

    @abstractmethod
    async def get(self, user: str, id: str) -> Memory | None: ...

    @abstractmethod
    async def save(self, memory: Memory) -> None:
        """Writes it whole, whatever the budget: a new memory or one put back after it was deleted."""

    @abstractmethod
    async def update(self, user: str, id: str, text: str, *, source: Source | None = None,
                     project: str | None = None) -> Memory | None:
        """Another text for a memory, whatever the budget. A new source also changes whose it is; without one, both
        stay."""

    @abstractmethod
    async def delete(self, user: str, id: str) -> bool: ...

    @abstractmethod
    async def reset(self, user: str) -> int:
        """Deletes every memory of the user's: how many there were."""


def _fit(memories: Sequence[Memory], text: str, replaced: Sequence[str]) -> None:
    """MemoryFull if `text` in place of those `replaced` passes the budget. Memories already past it, as rules kept
    from before there was one can be, may still be made shorter."""
    needed = size(memory for memory in memories if memory.id not in replaced) + len(text)
    if needed > max(BUDGET, size(memories)):
        raise MemoryFull(needed, memories)


def updated_fields(text: str, source: Source | None, project: str | None) -> dict:
    changes: dict = {"text": text, "updated": time.time()}
    if source is not None:
        changes |= {"source": source, "project": project}
    return changes
