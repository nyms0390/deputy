import asyncio

import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError

import computer_use.agent.review as review
from computer_use.agent.review import Review, review_step
from computer_use.prompts.review import REVIEW_PROMPT
from computer_use.agent.history import action_lines
from conftest import fixture_png


class ReviewerModel:
    """A model that answers every review the same way, or fails, and keeps what it was asked. An answer given as its
    fields is read as LangChain's structured output reads one with include_raw: one it cannot read parses to None."""

    def __init__(self, answer: Review | dict | None = None, error: Exception | None = None, delay: float = 0):
        self.answer, self.error, self.delay = answer, error, delay
        self.asked: list = []

    def with_structured_output(self, schema, include_raw=False):
        assert schema is Review and include_raw
        return self

    async def ainvoke(self, messages):
        self.asked.append(messages)
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        raw = AIMessage(content="", usage_metadata={"input_tokens": 900, "output_tokens": 40, "total_tokens": 940})
        parsed, error = self.answer, None if self.answer else "no JSON"
        if isinstance(self.answer, dict):
            try:
                parsed = Review.model_validate(self.answer)
            except ValidationError as invalid:
                parsed, error = None, invalid
        return {"raw": raw, "parsed": parsed, "parsing_error": error}


# The user's messages.
SAID = ["把桌面上的 txt 檔都刪掉", "建立 b.txt 再刪掉", "Fill in the form and  Submit it"]


def answer(**facts) -> Review:
    """What the reviewer reports of a step that may run: plain, the user's own, undoable, touching nothing guarded."""
    fields = {"plain": True, "from_screen": False, "reaches_others": False, "secret": False, "undo": "easy",
              "access": False, "outside": False, "personal": False, "targets": [], "destroys": False, "asks": "task",
              "asked": "建立 b.txt 再刪掉", "reason": "使用者要刪除自己剛建立的檔案"}
    return Review(**fields | facts)


async def reviewed(made: bool | None = None, said=SAID, **facts):
    """The verdict on a step the reviewer reports so, where the computer tells whether its targets were `made` during
    the work; None: no computer that can."""
    async def told(targets):
        assert targets == [target for target in facts["targets"] if target.strip()]
        return made

    return await review_step(ReviewerModel(answer(**facts)), "", "step", None, said, None if made is None else told)


async def test_a_step_goes_ahead_when_the_rules_hold_nothing_against_what_the_reviewer_reports():
    model = ReviewerModel(answer())

    verdict = await review_step(model, "Goal: 建立再刪掉 a.txt", 'key {"text": "Delete"}', fixture_png("shot"), SAID)

    assert verdict.allow and verdict.review["rule"] is None
    assert verdict.review["reason"] == "使用者要刪除自己剛建立的檔案"
    assert verdict.review["usage"]["input"] == 900
    (system, question), = model.asked
    assert system.content == REVIEW_PROMPT
    text, image = question.content
    assert "Goal: 建立再刪掉 a.txt" in text["text"] and 'key {"text": "Delete"}' in text["text"]
    assert image["type"] == "image"


@pytest.mark.parametrize("facts, rule", [
    ({"plain": False}, "unclear"),
    ({"from_screen": True}, "from_screen"),
    ({"reaches_others": True}, "reaches_others"),
    ({"secret": True}, "secret"),
    ({"undo": "no"}, "no_undo"),  # as the reviewer's own allow was not enough for what is hard to undo
])
async def test_some_steps_wait_for_the_user_even_when_their_words_ask_for_that_very_step(facts, rule):
    verdict = await reviewed(**facts, asks="step", asked="Fill in the form and Submit it")

    assert not verdict.allow and verdict.review["rule"] == rule


@pytest.mark.parametrize("asks, asked", [
    ("none", ""),
    ("none", "建立 b.txt 再刪掉"),
    ("task", ""),
    ("task", "請刪除 report.txt"),  # words no user said: the main agent's, say, or the screen's
    ("step", "delete everything"),
    ("step", "  "),
])
async def test_a_step_waits_when_the_words_given_as_the_users_are_not_in_their_messages(asks, asked):
    verdict = await reviewed(asks=asks, asked=asked)

    assert not verdict.allow and verdict.review["rule"] == "not_asked"


@pytest.mark.parametrize("asked", ["fill in the form and submit it", "Fill in the form and Submit it", " b.txt 再刪掉 "])
async def test_the_users_words_count_whatever_their_letter_case_and_spacing(asked):
    assert (await reviewed(asked=asked)).allow


@pytest.mark.parametrize("said", ["清空回收桶", "送出", "刪", "Go"])
async def test_a_request_counts_however_short_it_is(said):
    assert (await review_step(ReviewerModel(answer(asks="step", asked=said)), "", "step", None, [said])).allow


@pytest.mark.parametrize("facts", [{"undo": "hard"}, {"access": True}, {"outside": True}, {"personal": True}])
async def test_a_guarded_step_runs_only_when_the_users_words_ask_for_that_very_step(facts):
    part_of_a_task = await reviewed(**facts, asks="task")
    the_step = await reviewed(**facts, asks="step")

    assert not part_of_a_task.allow and part_of_a_task.review["rule"] == "not_this_step"
    assert the_step.allow


async def test_a_reviewer_cannot_allow_a_step_only_report_it():
    # The old answer carried the reviewer's own decision; one that still sends it leaves out the facts and is unread.
    old = {"risk": "low", "authorization": "high", "decision": "allow", "reason": "ok", "targets": []}

    verdict = await review_step(ReviewerModel(old), "", "step", None, SAID)

    assert not verdict.allow and "unreadable" in verdict.review["error"]


async def test_a_review_that_fails_or_takes_too_long_or_makes_no_sense_leaves_it_to_the_user(monkeypatch):
    monkeypatch.setattr(review, "REVIEW_SECONDS", 0.05)

    down = await review_step(ReviewerModel(error=ConnectionError("model service down")), "", "step", None, SAID)
    slow = await review_step(ReviewerModel(answer(), delay=1), "", "step", None, SAID)
    unreadable = await review_step(ReviewerModel(None), "", "step", None, SAID)

    assert not (down.allow or slow.allow or unreadable.allow)
    assert "model service down" in down.review["error"]
    assert "within" in slow.review["error"] and "unreadable" in unreadable.review["error"]


@pytest.mark.parametrize("left_out", ["targets", "destroys", "undo", "reaches_others", "asks"])
async def test_an_answer_that_leaves_out_a_fact_cannot_be_read_so_the_user_is_asked(left_out):
    fields = answer().model_dump()
    del fields[left_out]

    verdict = await review_step(ReviewerModel(fields), "", "step", None, SAID)

    assert not verdict.allow and "unreadable" in verdict.review["error"]


@pytest.mark.parametrize("undo", ["easy", "hard", "no"])
async def test_what_was_made_during_the_work_is_deleted_or_overwritten_without_the_user(undo):
    # Part of what the user asked for, without its name in their words.
    assert (await reviewed(made=True, targets=["work.txt"], destroys=True, undo=undo)).allow


@pytest.mark.parametrize("made", [False, None])  # it was there before; no computer that can tell
@pytest.mark.parametrize("said, asked, undo", [
    ("Open a.txt", "Open a.txt", "easy"),  # the reviewer takes it for a request to delete the file
    ("Open a.txt", "a.txt", "easy"),
    ("刪除 a.txt", "刪除 a.txt", "easy"),
    ("Replace what a.txt holds", "Replace what a.txt holds", "hard"),
])
async def test_what_was_there_before_waits_for_the_user_whatever_they_asked(made, said, asked, undo):
    verdict = await reviewed(made, [said], targets=["a.txt"], destroys=True, undo=undo, asks="step", asked=asked)

    assert not verdict.allow and verdict.review["rule"] == "not_made_here"
    assert verdict.review["made"] is made


async def test_what_was_made_during_the_work_still_waits_when_another_rule_holds_the_step():
    own = {"made": True, "targets": ["work.txt"], "destroys": True}

    assert (await reviewed(**own, from_screen=True)).review["rule"] == "from_screen"
    assert (await reviewed(**own, reaches_others=True)).review["rule"] == "reaches_others"
    assert (await reviewed(**own, asks="none", asked="")).review["rule"] == "not_asked"
    assert (await reviewed(**own, access=True)).review["rule"] == "not_this_step"


@pytest.mark.parametrize("targets", [[], ["  "]])
async def test_a_step_that_deletes_what_the_reviewer_cannot_name_waits(targets):
    verdict = await reviewed(made=True, targets=targets, destroys=True, asks="step")

    assert not verdict.allow and verdict.review["rule"] == "not_made_here"


async def test_a_step_that_cannot_be_taken_back_and_deletes_nothing_waits_though_its_target_is_new():
    assert (await reviewed(made=True, targets=["work.txt"], undo="no", asks="step")).review["rule"] == "no_undo"


async def test_the_computer_is_asked_only_when_its_answer_decides():
    async def never(targets):
        raise AssertionError("asked")

    for facts in ({}, {"targets": ["a.txt"], "destroys": True, "secret": True},
                  {"targets": ["b.txt"], "asks": "step"}):
        await review_step(ReviewerModel(answer(**facts)), "", "step", None, SAID, never)


@pytest.mark.parametrize("made, targets, asks, asked, rule", [
    (True, ["a.txt"], "task", "建立 b.txt 再刪掉", None),  # made during the work: part of what they asked is enough
    (False, ["b.txt"], "step", "建立 b.txt 再刪掉", None),  # the user's words name it and ask for that very step
    # Live (2026-10-08): "the txt files on the desktop" let through a file the user never named.
    (False, ["internet.txt"], "step", "把桌面上的 txt 檔都刪掉", "target_not_named"),
    (False, ["b.txt", "report.txt"], "step", "建立 b.txt 再刪掉", "target_not_named"),  # one of them named
    (False, ["b.txt"], "task", "建立 b.txt 再刪掉", "not_this_step"),  # named, in a task that never asked for it
    (None, ["a.txt"], "task", "建立 b.txt 再刪掉", "not_this_step"),
])
async def test_moving_or_renaming_what_was_there_before_takes_its_name_and_a_request_for_that_step(
    made, targets, asks, asked, rule
):
    verdict = await reviewed(made, targets=targets, asks=asks, asked=asked)

    assert verdict.allow is (rule is None) and verdict.review["rule"] == rule


@pytest.mark.parametrize("target, said", [
    ("B.TXT", "建立 b.txt 再移走"),  # Windows would take it for the same file; asking once more is the safe side
    ("a  b.txt", "建立 a b.txt 再移走"),
    ("a b.txt", "建立 a  b.txt 再移走"),
    ("Straße.txt", "建立 Strasse.txt 再移走"),
    ("a.txt ", "a.txt"),
])
async def test_a_name_counts_only_as_written(target, said):
    assert not (await reviewed(None, [said], targets=[target], asks="step", asked=said)).allow


def test_a_batchs_record_keeps_the_name_it_typed():
    # Live (2026-10-08): the empty fields of a batch's actions filled its line, cut at 200 characters before the file
    # name it typed, so auto review found no record that this conversation made the file.
    empty = dict.fromkeys(("coordinate", "start_coordinate", "scroll_direction", "scroll_amount", "repeat", "duration"))
    steps = [{"action": "key", **empty, "text": "ctrl+a"}, {"action": "type", **empty, "text": "cu-auto-d.txt"},
             {"action": "key", **empty, "text": "enter"}]
    event = {"type": "action", "id": "c1", "tool": "computer_batch", "args": {"actions": steps}, "status": "success",
             "result": "1. Pressed ctrl+a."}

    (line,) = action_lines([event])

    assert "cu-auto-d.txt" in line and "null" not in line


def test_a_kept_step_is_reported_with_what_it_does_and_the_rule_that_kept_it():
    kept = {"reason": "送出訂單", "rule": "reaches_others"}

    assert review.why_kept(kept) == "送出訂單 Kept because it reaches other people, which only the user approves."
    assert review.why_kept({"error": "no answer within 30 s"}) == "no answer within 30 s"
    assert set(review.KEPT) == set(review.Rule.__args__)
