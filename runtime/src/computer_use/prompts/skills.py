"""What an agent is told of its skills: one line each, and when to read one."""

from collections.abc import Iterable

SKILLS = "Skills: when your work matches a skill's description, read it with read_skill before acting, and follow it."


def section(skills: Iterable[tuple[str, str]]) -> str:
    """The system prompt's list of skills, by name and description."""
    return "\n".join([SKILLS, *(f"- {name}: {description}" for name, description in skills)])


PROPOSE_SKILL = """\
Propose a skill of the user's, new or changed. The user sees the whole proposal on a card in the conversation and \
saves or declines it there. The call does not wait for them, and nothing is written unless they save it. A saved \
skill is in the skills list of your next turn and of each task started after it.

A skill is a name, a description and instructions. A skills list shows the name and description, and read_skill \
returns the instructions whole. A skill holds how one kind of work is done, not what is true whatever the work \
is. An agent on a task knows its brief and nothing else of this conversation.

For a new skill give name, description and instructions. For a change to one of the user's skills give its name \
and what changes: edits to its instructions, a description to replace its own, another os. Built-in skills cannot \
be changed."""


def skill_name(most: int) -> str:
    return f"Lowercase words joined by hyphens, at most {most} characters; for a change, the skill's own name."


def skill_description(most: int) -> str:
    return (
        "What the skill covers and when it applies: the tasks, apps, sites or files. An agent decides by this text "
        f"alone whether to read the skill. At most {most} characters."
    )


def skill_instructions(most: int) -> str:
    return f"A new skill's instructions, in Markdown, at most {most} characters."


SKILL_OS = (
    "The one system the skill is for, when it is for one. An agent on a computer running another system is not shown "
    "the skill. Left out of a change, the skill keeps its own."
)
SKILL_EDITS = "A change's edits to the skill's instructions, applied in order."
EDIT_OLD = "Text copied exactly from the skill's instructions, occurring there once."
EDIT_NEW = "Its replacement; empty to delete it."


def proposed(name: str) -> str:
    return f"Proposed. The user has the skill {name} on a card to save or decline; nothing is written until they save it."


def not_a_name(name: str, most: int) -> str:
    return f"{name!r} is not a skill name: lowercase words joined by hyphens, {most} characters at most."


def built_in_name(name: str) -> str:
    return f"{name} is a built-in skill, which cannot be changed."


def no_such_skill(name: str) -> str:
    return f"The user has no skill {name}: a new one needs a description and instructions, and takes no edits."


def skill_exists(name: str) -> str:
    return f"The user has a skill {name}: a change to it is given as edits."


NOTHING_TO_CHANGE = "Nothing to change: a change needs edits, a description or an os."


def too_long(what: str, most: int) -> str:
    return f"The {what} must not be empty and takes {most} characters at most."
