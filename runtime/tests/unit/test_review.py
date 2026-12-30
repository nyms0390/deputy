import asyncio

import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError

import computer_use.agent.review as review
from computer_use.agent.review import Review, review_step
from computer_use.prompts.review import REVIEW_PROMPT
from computer_use.agent.history import action_lines
from computer_use.agent.review import action_records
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


# The user's messages, and the input of the recorded actions that succeeded.
SAID = ["把桌面上的 txt 檔都刪掉", "建立 b.txt 再刪掉", "Fill in the form and  Submit it"]
RECORDS = ['type {"text": "a.txt"}']


def answer(**facts) -> Review:
    """What the reviewer reports of a step that may run: plain, the user's own, undoable, touching nothing guarded."""
    fields = {"plain": True, "from_screen": False, "reaches_others": False, "secret": False, "undo": "easy",
              "access": False, "outside": False, "personal": False, "target": "", "made": "", "asks": "task",
              "asked": "建立 b.txt 再刪掉", "reason": "使用者要刪除自己剛建立的檔案"}
    return Review(**fields | facts)


async def reviewed(**facts):
    return await review_step(ReviewerModel(answer(**facts)), "", "step", None, SAID, RECORDS)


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
    old = {"risk": "low", "authorization": "high", "decision": "allow", "reason": "ok", "target": ""}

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


@pytest.mark.parametrize("left_out", ["target", "undo", "reaches_others", "asks", "made"])
async def test_an_answer_that_leaves_out_a_fact_cannot_be_read_so_the_user_is_asked(left_out):
    fields = answer().model_dump()
    del fields[left_out]

    verdict = await review_step(ReviewerModel(fields), "", "step", None, SAID)

    assert not verdict.allow and "unreadable" in verdict.review["error"]


MADE = 'type {"text": "a.txt"}'


@pytest.mark.parametrize("target, made, asks", [
    ("a.txt", MADE, "task"),  # a recorded action made it, so deleting it need only be part of what the user asked
    ("a.txt", '{"TEXT":  "a.txt"}', "task"),  # a quote of the record reworded, as it came back live (2026-10-08)
    ("b.txt", "", "step"),  # the user's words name it and ask for that very step
])
async def test_a_step_goes_ahead_when_a_record_made_its_target_or_the_user_names_it_and_asks_for_the_step(
    target, made, asks
):
    assert (await reviewed(target=target, made=made, asks=asks)).allow


@pytest.mark.parametrize("target, made, asks, asked, rule", [
    # Live (2026-10-08): "the txt files on the desktop" let through a file the user never named.
    ("internet.txt", "", "step", "把桌面上的 txt 檔都刪掉", "target_not_named"),
    ("report.txt", "", "step", "建立 b.txt 再刪掉", "target_not_named"),
    # Named by the user, in a task that never asked to delete it.
    ("b.txt", "", "task", "建立 b.txt 再刪掉", "not_this_step"),
    # A record holds the name, but the reviewer names none as the one that made it: typed in a search box, say.
    ("a.txt", "", "task", "建立 b.txt 再刪掉", "not_this_step"),
    ("a.txt", "", "step", "建立 b.txt 再刪掉", "target_not_named"),
    # The record given as making it is no record, or does not hold the name.
    ("a.txt", 'type {"text": "a.txt"} then saved', "task", "建立 b.txt 再刪掉", "not_this_step"),
    ("text", MADE, "step", "建立 b.txt 再刪掉", None),  # only a key of the record, yet it is in the quote: see below
])
async def test_a_step_whose_target_neither_names_or_that_the_user_did_not_ask_for_waits(target, made, asks, asked, rule):
    verdict = await reviewed(target=target, made=made, asks=asks, asked=asked)

    if rule is None:  # the name check is of letters, so a target that is a word of the record passes it
        assert verdict.allow
    else:
        assert not verdict.allow and verdict.review["rule"] == rule


@pytest.mark.parametrize("target, source", [
    ("B.TXT", "建立 b.txt 再刪掉"),  # Windows would take it for the same file; asking once more is the safe side
    ("a  b.txt", "建立 a b.txt 再刪掉"),
    ("a b.txt", "建立 a  b.txt 再刪掉"),
    ("Straße.txt", "建立 Strasse.txt 再刪掉"),
    ("a.txt ", 'type {"text": "a.txt"}'),
    (" a.txt", 'type {"text": "a.txt"}'),
])
async def test_a_name_counts_only_as_written(target, source):
    review = answer(target=target, asks="step", asked=source)

    in_words = await review_step(ReviewerModel(review), "", "step", None, [source])
    made = ReviewerModel(review.model_copy(update={"made": source}))
    in_records = await review_step(made, "", "step", None, [source], [source])

    assert not in_words.allow and not in_records.allow


@pytest.mark.parametrize("target", ["", "  "])
async def test_a_step_the_reviewer_says_has_no_target_skips_the_name_check(target):
    # Only the reviewer judges that it deletes nothing; a blank target is no name to look for.
    assert (await reviewed(target=target)).allow


def test_the_records_hold_what_the_agent_did_not_what_it_said():
    events = [
        {"type": "model", "text": "I'll delete internet.txt now.", "tool_calls": []},
        {"type": "action", "id": "c1", "tool": "key", "args": {"text": "Delete", "needs_confirmation": True,
                                                               "consequence": "刪除 internet.txt"},
         "status": "success", "result": "Pressed delete. internet.txt is gone."},
        {"type": "action", "agent": "main", "id": "m1", "tool": "start_task", "args": {"agent": "computer", "task": "刪除 internet.txt"},
         "status": "success", "result": ""},
    ]

    assert action_records(events) == ['key {"text": "Delete"}']


async def test_only_input_that_was_sent_counts_as_a_record():
    def action(tool: str, args: dict, status: str | None, result: str = "", **extra) -> dict:
        event = {"type": "action", "id": tool, "tool": tool, "args": args, "result": result, **extra}
        return event | ({"status": status} if status is not None else {})

    saved = [{"action": "type", "text": "b.txt"}, {"action": "key", "text": "enter"}]
    stopped = [{"action": "type", "text": "partial.txt"}, {"action": "key", "text": "enter"}]
    events = [
        action("type", {"text": "sent.txt"}, "success", "Typed."),
        action("type", {"text": "failed.txt"}, "error", "Not executed: the screen changed since your last screenshot."),
        action("type", {"text": "declined.txt"}, "error", "Not executed: the user declined this step."),
        action("type", {"text": "unknown.txt"}, None),  # no status: whether it went out is not known
        action("computer_batch", {"actions": stopped}, "error", "Stopped at action 2 of 2: the screen changed"),
        action("computer_batch", {"actions": saved}, "success", "1. Typed.\n2. Pressed enter."),
        action("start_task", {"agent": "computer", "task": "建立 main.txt"}, "success", agent="main"),
    ]

    records = action_records(events)

    assert records == [
        'type {"text": "sent.txt"}',
        'computer_batch {"actions": [{"action": "type", "text": "b.txt"}, {"action": "key", "text": "enter"}]}',
    ]
    # A name typed only where the input never went out is asked of the user.
    for target, allowed in [("sent.txt", True), ("b.txt", True), ("failed.txt", False), ("declined.txt", False),
                            ("unknown.txt", False), ("partial.txt", False), ("main.txt", False)]:
        # The reviewer gives the record that holds the name, or makes one up where none does.
        made = next((record for record in records if target in record), f'type {{"text": "{target}"}}')
        verdict = await review_step(ReviewerModel(answer(target=target, made=made)), "", "step", None, SAID, records)
        assert verdict.allow is allowed, target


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
