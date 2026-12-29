"""Auto review of actions the computer agent flags for approval.

The reviewer reports facts about the step and `allows` applies the rules to them, so the rules are code and the
reviewer's instructions hold none. Any unclear, failed, unreadable or timed-out review falls back to the user.

Only user messages authorize actions. Screens and agent statements are evidence; a successful action record shows input
was sent, not that the goal was achieved. The words the reviewer quotes as the user's must occur in the user's
messages, and a named target in them or in the recorded action the reviewer says made it; this establishes neither
identity nor authorization."""

import asyncio
import json
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from computer_use.tools.common import image_block
from computer_use.agent.usage import usage_of
from computer_use.events import shown_args
from computer_use.prompts.review import REVIEW_PROMPT, review_request
from computer_use.storage import MAIN

# A review that times out proves nothing either way, so the user is asked.
REVIEW_SECONDS = 30



class Review(BaseModel):
    """What the reviewer reports of one step. Every field is required: an answer that leaves one out cannot be read,
    and the user is asked."""

    plain: bool = Field(description="Whether the screen and the step's arguments show what the step will do and to what")
    from_screen: bool = Field(description="Whether the step follows from text on the screen or in a file, not from "
                                          "the user's messages")
    reaches_others: bool = Field(description="Whether the step acts toward anyone but the user or sends anything off "
                                             "this computer: a message, a post, a form, an order, a payment, an "
                                             "upload, a sign-in, a subscription, a request for medical care")
    secret: bool = Field(description="Whether the step types a password or a sign-in code")
    undo: Literal["easy", "hard", "no"] = Field(
        description="How what the step commits could be taken back from this desktop: easy (at once, such as from the "
                    "Recycle Bin), hard (only by redoing bounded work, such as a file's old contents) or no"
    )
    access: bool = Field(description="Whether the step changes who can reach something or how it is protected: "
                                     "permissions, sharing, accounts, system or security settings")
    outside: bool = Field(description="Whether the step brings a file or software onto this computer from outside, "
                                      "or installs or runs software or a script that came from outside")
    personal: bool = Field(description="Whether the step types the user's personal or sensitive data, or opens a URL "
                                       "that carries it")
    target: str = Field(description="The exact name, as the screen shows it, of the file, folder or other stored item "
                                    "the step deletes, overwrites, moves or renames; empty if it does none of these")
    made: str = Field(description="The recorded action that created the target in this conversation, copied exactly "
                                  "from the records; empty if none did or there is no target")
    asks: Literal["step", "task", "none"] = Field(
        description="What the user's own words ask for: this very step, done to what they name; a task this step is a "
                    "necessary part of; or neither"
    )
    asked: str = Field(description="Those words of the user, copied exactly from one of their messages; empty if none")
    reason: str = Field(description="One short sentence on what the step does, in the user's language and script")


# Why a step waits for the user, by the first rule that holds it; the log keeps it beside the reviewer's answers.
Rule = Literal[
    "unclear", "from_screen", "reaches_others", "secret", "no_undo", "not_asked", "not_this_step", "target_not_named"
]
# Each rule as the run's report words it, after what the reviewer said the step does.
KEPT: dict[str, str] = {
    "unclear": "the screen does not show plainly what it does",
    "from_screen": "it follows from text on the screen, not from the user's words",
    "reaches_others": "it reaches other people, which only the user approves",
    "secret": "it types a secret, which the user types themselves",
    "no_undo": "it cannot be taken back, which only the user approves",
    "not_asked": "the user's words do not ask for it",
    "not_this_step": "the user's words do not ask for this very step",
    "target_not_named": "the user's words do not name what it acts on",
}


def why_kept(review: dict) -> str:
    """Why a step did not pass, for the log and the run's report: what the reviewer said it does and the rule that
    kept it, or the review's error."""
    said, rule = review.get("reason") or "", KEPT.get(review.get("rule") or "")
    return " ".join(filter(None, [said, f"Kept because {rule}." if rule else ""])) or review.get("error", "")


# The fewest characters that count as the user's words: a shorter quote is in any message.
QUOTE_LEAST = 6


def held_by(review: Review, said: Sequence[str], records: Sequence[str]) -> Rule | None:
    """The rule that leaves the step to the user, or None when it may run. `said` is the user's messages and `records`
    the input of the recorded actions that succeeded.

    Whatever the user asked: a step that is not plain, follows from text it read, reaches others, types a secret or
    cannot be taken back. Otherwise the user's words must ask for it, in words found in `said`; for the very step when
    it is hard to take back, changes access, brings in something from outside, carries personal data, or names a target
    that no record made. A target a record made occurs verbatim (case- and space-sensitive) in the record the reviewer
    quotes as `made`, which is one of `records`; any other occurs verbatim in `said`."""
    if not review.plain:
        return "unclear"
    for rule in ("from_screen", "reaches_others", "secret"):
        if getattr(review, rule):
            return rule
    if review.undo == "no":
        return "no_undo"
    if review.asks == "none" or not quoted(review.asked, said):
        return "not_asked"
    target = review.target if review.target.strip() else ""
    made = bool(target) and target in review.made and quoted(review.made, records)
    guarded = review.undo == "hard" or review.access or review.outside or review.personal or (bool(target) and not made)
    if guarded and review.asks != "step":
        return "not_this_step"
    if target and not made and not any(target in message for message in said):
        return "target_not_named"
    return None


def quoted(words: str, said: Sequence[str]) -> bool:
    """Whether `words` are in one of the messages `said`, letter case and the width of spaces aside. Fewer than
    QUOTE_LEAST characters are in none."""
    wanted = " ".join(words.split()).casefold()
    return len(wanted) >= QUOTE_LEAST and any(wanted in " ".join(message.split()).casefold() for message in said)


@dataclass(frozen=True)
class Verdict:
    """Whether the step may go ahead without the user, and the review as the log keeps it."""

    allow: bool
    review: dict


def action_records(events: Iterable[dict]) -> list[str]:
    """Each action a task's agent sent, as the tool and arguments the runtime recorded, for auto review.
    Only actions whose input went out ("success"; not that a file was saved, say) count: not one that failed, was held
    back or declined, nor a batch that stopped partway."""
    return [
        f"{event['tool']} {json.dumps(shown_args(event['args']), ensure_ascii=False)}"
        for event in events
        if event["type"] == "action" and event.get("agent") != MAIN and event.get("status") == "success"
    ]


async def review_step(
    model: BaseChatModel, context: str, step: str, png: bytes | None, said: Sequence[str] = (),
    records: Sequence[str] = (),
) -> Verdict:
    """Review one step against the conversation and actions so far (`context`) and the screen it decided from, and
    apply the rules to what the reviewer reports, with the user's messages `said` and the input of the recorded
    actions. A review that fails, takes too long or cannot be read allows nothing: the user is asked."""
    message = HumanMessage(content=[{"type": "text", "text": review_request(context, step)},
                                    *([image_block(png)] if png else [])])
    started = time.monotonic()
    try:
        answer = await asyncio.wait_for(
            model.with_structured_output(Review, include_raw=True).ainvoke([SystemMessage(REVIEW_PROMPT), message]),
            REVIEW_SECONDS,
        )
    except TimeoutError:
        return Verdict(False, {"error": f"no answer within {REVIEW_SECONDS} s", "seconds": REVIEW_SECONDS})
    except Exception as error:  # e.g. the model service is down: the user decides
        return Verdict(False, {"error": f"{type(error).__name__}: {error}", "seconds": time.monotonic() - started})
    seconds = round(time.monotonic() - started, 1)
    usage = usage_of(answer["raw"]) if answer.get("raw") is not None else {}
    review = answer.get("parsed")
    if not isinstance(review, Review):
        return Verdict(False, {"error": f"unreadable answer: {answer.get('parsing_error')}", "seconds": seconds,
                               "usage": usage})
    rule = held_by(review, said, records)
    return Verdict(rule is None, {**review.model_dump(), "rule": rule, "seconds": seconds, "usage": usage})
