"""The main agent's tool to propose a skill of the user's (userskills), new or changed. A proposal writes nothing: the
user saves or declines it through the API."""

from collections.abc import Callable
from typing import Annotated, Literal

from langchain_core.tools import BaseTool, ToolException, tool
from pydantic import BaseModel, Field

from computer_use.agent.trajectory import Trajectory
from computer_use.middleware.skills import built_in, parse
from computer_use.prompts import skills as say
from computer_use.tools.common import CallId
from computer_use.userskills import (
    MAX_DESCRIPTION, MAX_INSTRUCTIONS, MAX_NAME, NAME, UserSkills, apply_edits, skill_text,
)

PROPOSE = "propose_skill"


class Edit(BaseModel):
    old_string: str = Field(description=say.EDIT_OLD)
    new_string: str = Field(description=say.EDIT_NEW)


def propose_skill_tool(skills: UserSkills, thread: str, turn: Callable[[], Trajectory]) -> BaseTool:
    """propose_skill, for one user's skills, in conversation `thread` and the turn under way."""

    @tool(PROPOSE, description=say.PROPOSE_SKILL)
    def propose_skill(
        name: Annotated[str, Field(description=say.skill_name(MAX_NAME))],
        description: Annotated[str | None, Field(description=say.skill_description(MAX_DESCRIPTION))] = None,
        instructions: Annotated[str | None, Field(description=say.skill_instructions(MAX_INSTRUCTIONS))] = None,
        edits: Annotated[list[Edit] | None, Field(description=say.SKILL_EDITS)] = None,
        os: Annotated[Literal["windows", "linux"] | None, Field(description=say.SKILL_OS)] = None,
        *,
        call_id: CallId,
    ) -> str:
        if not NAME.fullmatch(name) or len(name) > MAX_NAME:
            raise ToolException(say.not_a_name(name, MAX_NAME))
        if name in built_in():
            raise ToolException(say.built_in_name(name))
        before = skills.read(name)
        if before is None:
            if edits or not description or instructions is None:
                raise ToolException(say.no_such_skill(name))
            body = instructions
        else:
            if instructions is not None:
                raise ToolException(say.skill_exists(name))
            if not edits and not description and not os:
                raise ToolException(say.NOTHING_TO_CHANGE)
            try:
                meta, body = parse(skills.path(name))
                body = apply_edits(body, [(edit.old_string, edit.new_string) for edit in edits or []])
            except (OSError, ValueError) as error:  # an edit that does not apply, or a file broken by hand
                raise ToolException(str(error)) from None
            description = description or str(meta.get("description", ""))
            os = os or meta.get("os")
        description = " ".join(description.split())
        if not description or len(description) > MAX_DESCRIPTION:
            raise ToolException(say.too_long("description", MAX_DESCRIPTION))
        if not body.strip() or len(body) > MAX_INSTRUCTIONS:
            raise ToolException(say.too_long("instructions", MAX_INSTRUCTIONS))
        skills.propose(name, description, os, skill_text(name, description, body, os), before, thread, turn().run, call_id)
        return say.proposed(name)

    propose_skill.handle_tool_error = True  # a proposal that cannot be is the agent's to hear
    return propose_skill
