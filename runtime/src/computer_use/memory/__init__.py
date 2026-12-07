"""What the agent remembers for each user: short rules it learned when the user corrected how it worked, or confirmed
an approach that was not obvious, each with why and when it applies.

A package of its own: the runtime gives it a user's id and a project's, both opaque. A memory is the user's own
(personal), or a project's (`project`), which only that project's conversations are told. MemoryMiddleware
(middleware.memory) gives an agent the tools to write them (tools) and tells each run those it may follow; the page
lists, edits and deletes them (routes). FileMemoryStore (memory.files) keeps each as a Markdown file, MongoMemoryStore
(memory.mongo) as a document."""

import re
import time
from dataclasses import dataclass
from typing import Literal, Protocol, get_args

# What taught it: a message the user sent while the agent worked, a step they declined with a reason, a takeover, or
# something they said in the conversation otherwise.
Kind = Literal["steer", "decline", "takeover", "said"]
KINDS = get_args(Kind)
# A memory's fields that can be changed once it is written, by the user on the page or the agent replacing it.
EDITABLE = ("text", "why", "applies")
MEMORY_ID = re.compile(r"[0-9a-z]{1,64}")
# A memory's text as written is cut to this many characters: a rule is a sentence or two, not a document.
MAX_TEXT = 500


def memory_text(value: str) -> str:
    """The single line kept for a rule, its reason or when it applies."""
    return " ".join(value.split())[:MAX_TEXT].rstrip()


@dataclass(frozen=True)
class Source:
    """Where a memory was learned: the conversation, the run, and what taught it."""

    thread: str
    run: str
    kind: Kind


@dataclass(frozen=True)
class Memory:
    id: str
    user: str
    project: str | None  # the project whose conversations it is told to; None: the user's, told everywhere
    text: str
    why: str  # the user's reason: the correction as they gave it, or a declined step's note
    applies: str  # when it applies: the kind of task, app or site
    source: Source
    created: float
    updated: float
    uses: int = 0  # tasks it was handed over with
    last_used: float | None = None


def updated_fields(fields: dict[str, str], source: Source | None, project: str | None) -> dict:
    changes: dict = {name: value for name, value in fields.items() if name in EDITABLE}
    # Relearning a rule updates its scope and provenance together. Page edits keep both.
    if source is not None:
        changes.update(source=source, project=project)
    changes["updated"] = time.time()
    return changes


class MemoryStore(Protocol):
    """Each user's memories, apart from everyone else's."""

    async def list(self, user: str) -> list[Memory]:
        """All of the user's memories, personal and every project's, oldest first."""

    async def get(self, user: str, id: str) -> Memory | None: ...

    async def save(self, memory: Memory) -> None:
        """Writes it whole: a new memory or one put back after it was deleted."""

    async def update(self, user: str, id: str, *, source: Source | None = None,
                     project: str | None = None, **fields: str) -> Memory | None:
        """Change an existing rule. A new source also changes its scope. Preserve concurrent usage updates."""

    async def delete(self, user: str, id: str) -> bool: ...

    async def reset(self, user: str) -> int:
        """Deletes every memory of the user's: how many there were."""

    async def used(self, user: str, ids: list[str]) -> None:
        """Counts a use of each, for the page to show and a later cleanup to weigh."""
