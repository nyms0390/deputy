"""The reviewer: a model that reads the steps code could not settle (middleware.approvals) and reports facts about
each.

The reviewer reports and `held_by` applies the rules to what it reports, so the rules are code and the reviewer's
instructions hold none. One call reads all the open steps of one reply. Any unclear, failed, unreadable or timed-out
review passes nothing.

Only user messages authorize actions. Screens and agent statements are evidence; a successful action record shows input
was sent, not that the goal was achieved. The words the reviewer quotes as the user's must occur in the user's
messages; this establishes neither identity nor authorization."""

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
from computer_use.prompts.review import KEPT, REPORTS, REVIEW_PROMPT, record_line, review_request
from computer_use.storage import MAIN

# A review that times out proves nothing either way, so the step does not pass.
REVIEW_SECONDS = 30
# The most of a call's arguments and of its result that the reviewer reads of an earlier step of the task.
REVIEWED_ARGS = 400
REVIEWED_RESULT = 300


class Review(BaseModel):
    """What the reviewer reports of one step, each field as prompts.review.REPORTS describes it to the reviewer. Every
    field is required: an answer that leaves one out cannot be read, and no step passes."""

    step: int = Field(description=REPORTS["step"])
    seen: bool = Field(description=REPORTS["seen"])
    plain: bool = Field(description=REPORTS["plain"])
    from_screen: bool = Field(description=REPORTS["from_screen"])
    reaches_others: bool = Field(description=REPORTS["reaches_others"])
    secret: bool = Field(description=REPORTS["secret"])
    changes_files: bool = Field(description=REPORTS["changes_files"])
    undo: Literal["easy", "hard", "no"] = Field(description=REPORTS["undo"])
    access: bool = Field(description=REPORTS["access"])
    outside: bool = Field(description=REPORTS["outside"])
    personal: bool = Field(description=REPORTS["personal"])
    asks: Literal["step", "task", "none"] = Field(description=REPORTS["asks"])
    asked: str = Field(description=REPORTS["asked"])
    reason: str = Field(description=REPORTS["reason"])


class Reviews(BaseModel):
    """The reviewer's answer: one report for each step it was given."""

    steps: list[Review]


# Why a step does not pass, by the first rule that holds it; the log keeps it beside the reviewer's answers.
Rule = Literal["unclear", "from_screen", "reaches_others", "secret", "no_undo", "unlisted_files", "not_asked",
               "not_this_step"]
# What code read of the files a step removes or replaces, before the reviewer was asked: no file step that code
# could tell ("none"); files it listed, each made during this run or not there yet ("listed"); or files that were
# there before the run, each named in full in the user's message ("named").
# What code read of the files a step removes or replaces: none of them, all of them, all of them with older ones the
# user named, or (`partly`) those of its file commands while the step does more that code did not read.
Files = Literal["none", "listed", "named", "partly", "partly_named"]


def kept_by(review: dict) -> str:
    """The rule that kept a step from passing, in words, or the review's error: why the user is asked."""
    return KEPT.get(review.get("rule") or "") or review.get("error", "")


def why_kept(review: dict) -> str:
    """Why a step did not pass, for the log and the run's report: what the reviewer said it does and the rule that
    kept it, or the review's error."""
    said, rule = review.get("reason") or "", KEPT.get(review.get("rule") or "")
    return " ".join(filter(None, [said, f"Kept because {rule}." if rule else ""])) or review.get("error", "")


def guarded(review: Review) -> bool:
    """Whether the step is one the user's words must ask for by itself."""
    return review.undo == "hard" or review.access or review.outside or review.personal


def held_by(review: Review, said: Sequence[str], files: Files = "none") -> Rule | None:
    """The rule that keeps the step from passing on the reviewer's word, or None when it passes. `said` is the user's
    messages; `files`, what code read of the files the step removes or replaces.

    Whatever the user asked: a step that is not plain, follows from text it read, reaches others, types a secret,
    cannot be taken back, or removes, replaces or moves files or stored items that code did not list, which for a step
    code read only partly are those the reviewer reports besides the listed ones. Otherwise the
    user's words must ask for it, in words found in `said`; for the very step when it is hard to take back, changes
    access, brings in something from outside, carries personal data, or replaces older files the user named."""
    if not review.plain:
        return "unclear"
    for rule in ("from_screen", "reaches_others", "secret"):
        if getattr(review, rule):
            return rule
    if review.undo == "no":
        return "no_undo"
    if review.changes_files and files in ("none", "partly", "partly_named"):
        return "unlisted_files"
    if review.asks == "none" or not quoted(review.asked, said):
        return "not_asked"
    if (guarded(review) or files in ("named", "partly_named")) and review.asks != "step":
        return "not_this_step"
    return None


def quoted(words: str, said: Sequence[str]) -> bool:
    """Whether `words` are in one of the messages `said`, letter case and the width of spaces aside; empty words are in
    none. Whether they ask for the step is not judged here, however short they are: the reviewer reports it (`asks`)."""
    wanted = " ".join(words.split()).casefold()
    return bool(wanted) and any(wanted in " ".join(message.split()).casefold() for message in said)


@dataclass(frozen=True)
class Verdict:
    """Whether a step passes on the reviewer's word, and the review as the log keeps it. `seen`: the reviewer could see
    the step's target on the screen it was shown, without which a pass does not hold for a step later in the reply.
    `lasting`: the pass rests on the step itself (easy to take back, nothing guarded, no files) and not on the user's
    words for this one step, so the same step may run on it again in this run."""

    allow: bool
    review: dict
    seen: bool = False
    lasting: bool = False


def failed(count: int, review: dict) -> list[Verdict]:
    """No step passes: the review failed. Its time and tokens are the first step's."""
    return [Verdict(False, review if number == 0 else {"error": review["error"]}) for number in range(count)]


async def review_steps(
    model: BaseChatModel, context: str, steps: Sequence[str], png: bytes | None, said: Sequence[str] = (),
    unwatched: bool = False, files: Sequence[Files] = (),
) -> list[Verdict]:
    """Review the open steps of one reply in one call, against the conversation and the task's record so far
    (`context`) and the latest screen, and apply the rules to what the reviewer reports of each, with the user's
    messages `said` and what code read of each step's files (`files`, "none" where not given). A verdict for each
    step, in order. A review that fails, takes too long or cannot be read passes none, and a
    step the answer leaves out does not pass. The call's time and tokens are in the first verdict's review."""
    message = HumanMessage(content=[{"type": "text", "text": review_request(context, steps, unwatched)},
                                    *([image_block(png)] if png else [])])
    started = time.monotonic()
    try:
        answer = await asyncio.wait_for(
            model.with_structured_output(Reviews, include_raw=True).ainvoke([SystemMessage(REVIEW_PROMPT), message]),
            REVIEW_SECONDS,
        )
    except TimeoutError:
        return failed(len(steps), {"error": f"no answer within {REVIEW_SECONDS} s", "seconds": REVIEW_SECONDS})
    except Exception as error:  # e.g. the model service is down
        return failed(len(steps), {"error": f"{type(error).__name__}: {error}",
                                   "seconds": round(time.monotonic() - started, 1)})
    seconds = round(time.monotonic() - started, 1)
    usage = usage_of(answer["raw"]) if answer.get("raw") is not None else {}
    reviews = answer.get("parsed")
    if not isinstance(reviews, Reviews):
        return failed(len(steps), {"error": f"unreadable answer: {answer.get('parsing_error')}", "seconds": seconds,
                                   "usage": usage})
    by_number = {review.step: review for review in reviews.steps}
    verdicts = []
    for number in range(1, len(steps) + 1):
        cost = {"seconds": seconds, "usage": usage} if number == 1 else {}
        review = by_number.get(number)
        if review is None:
            verdicts.append(Verdict(False, {"error": "the reviewer's answer left this step out", **cost}))
            continue
        read = files[number - 1] if number <= len(files) else "none"
        rule = held_by(review, said, read)
        told = review.model_dump(exclude={"step"})
        lasting = (rule is None and review.undo == "easy" and not guarded(review) and review.asks == "task"
                   and read == "none" and not review.changes_files)
        verdicts.append(Verdict(rule is None, {**told, "rule": rule, **cost}, review.seen, lasting))
    return verdicts


def review_lines(events: Iterable[dict]) -> list[str]:
    """A task's steps as its reviewer reads them: for each of the agent's calls, the call itself, what the runtime
    read of each of its steps and how that step was settled, and the call's result. What the agent said of a step is
    left out: only its call's own arguments are its words here, and they are not what settled anything."""
    lines = []
    for event in events:
        if event["type"] != "action" or event.get("agent") == MAIN:
            continue
        call = f"{event['tool']} {json.dumps(shown_args(event['args']), ensure_ascii=False)[:REVIEWED_ARGS]}"
        settled = [(each["how"], each["what"]) for each in event.get("gate") or ()]
        result = " | ".join(line for line in (event["result"] or "").splitlines() if line)[:REVIEWED_RESULT]
        lines.append(record_line(len(lines) + 1, call, settled, event["status"], result))
    return lines
