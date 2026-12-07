"""The main agent's tools for memory: remember a rule, or forget one."""

import time
import uuid
from typing import Annotated, Literal

from langchain_core.tools import BaseTool, tool
from pydantic import Field

from computer_use.memory import Kind, Memory, MemoryStore, Source, memory_text

REMEMBER = "remember"
FORGET = "forget"


def memory_tools(store: MemoryStore, user: str, project: str | None, thread: str, run: str) -> list[BaseTool]:
    """The tools for `user`'s memories, in a run of conversation `thread` in `project` (None for none)."""

    @tool(REMEMBER)
    async def remember(
        rule: Annotated[str, Field(description="The rule, as one short instruction in English.")],
        why: Annotated[str, Field(description="Why, paraphrased in English: what the user said, or the declined step's note.")],
        applies: Annotated[str, Field(description="When it applies, in English: the kind of task, app or site.")],
        scope: Annotated[Literal["project", "personal"], Field(
            description="project: only this project's conversations; personal: everywhere."
        )],
        learned_from: Annotated[Kind, Field(
            description="steer: a message sent while work ran; decline: a declined step's reason; takeover: the user "
                        "took over and did it another way; said: anything else the user said."
        )],
        replaces: Annotated[str | None, Field(description="The id of a rule this one replaces, if any.")] = None,
    ) -> str:
        """Remember a rule the user taught by correcting how the work was done, for this and later conversations."""
        if scope == "project" and project is None:
            return "Not remembered: this conversation is in no project. Remember it as personal, or not at all."
        fields = {
            "text": memory_text(rule),
            "why": memory_text(why),
            "applies": memory_text(applies),
            "project": project if scope == "project" else None,
            "source": Source(thread, run, learned_from),
        }
        if not fields["text"]:
            return "Not remembered: the rule is empty."
        if replaces:
            memory = await store.update(user, replaces, **fields)
            if memory is None:
                return f"Not remembered: there is no rule {replaces} to replace."
        else:
            now = time.time()
            memory = Memory(id=uuid.uuid4().hex, user=user, created=now, updated=now, **fields)
            await store.save(memory)
        return f"Remembered as {memory.id}."

    @tool(FORGET)
    async def forget(id: Annotated[str, Field(description="The id of the rule to drop.")]) -> str:
        """Forget a rule, when the user asks you to or it no longer holds."""
        return f"Forgot {id}." if await store.delete(user, id) else f"There is no rule {id}."

    return [remember, forget]
