"""The main agent's tools for memory: remember a note, or forget one."""

from typing import Annotated, Literal

from langchain_core.tools import BaseTool, tool
from pydantic import Field

from computer_use.memory import BUDGET, MemoryFull, MemoryStore, NoMemory, Source, memory_text
from computer_use.prompts import memory as say

REMEMBER = "remember"
FORGET = "forget"


def memory_tools(
    store: MemoryStore, user: str, project: str | None, thread: str, run: str, *, use: bool = True
) -> list[BaseTool]:
    """The tools for `user`'s memories, in a run of conversation `thread` in `project` (None for none); without `use`,
    the agent is not told those there are."""

    @tool(REMEMBER, description=say.remember(BUDGET))
    async def remember(
        note: Annotated[str, Field(description=say.NOTE)],
        scope: Annotated[Literal["project", "personal"], Field(description=say.SCOPE)],
        replaces: Annotated[list[str] | None, Field(description=say.REPLACES)] = None,
    ) -> str:
        if scope == "project" and project is None:
            return say.NO_PROJECT
        text = memory_text(note)
        if not text:
            return say.EMPTY
        of = project if scope == "project" else None
        try:
            memory = await store.write(user, text, of, Source(thread, run), replaces or ())
        except NoMemory as missing:
            return say.nothing_to_replace(str(missing))
        except MemoryFull as full:
            return say.full(full.needed, BUDGET, full.memories if use else ())
        return say.remembered(memory.id)

    @tool(FORGET, description=say.FORGET)
    async def forget(id: Annotated[str, Field(description=say.FORGET_ID)]) -> str:
        return say.forgot(id) if await store.delete(user, id) else say.no_note(id)

    return [remember, forget]
