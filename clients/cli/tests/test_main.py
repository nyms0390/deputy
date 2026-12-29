import io

import pytest
from conftest import Interrupted, sse

from computer_use_cli import main as cli
from computer_use_cli.client import ApiError

START = {"type": "start", "run": "r1", "thread": "r1", "goal": "open start"}
NOTE = {"type": "note", "text": "Goal: open start\nRun: r1", "code": "goal"}
ACTION = {"type": "action", "n": 1, "tool": "key", "args": {"text": "win", "needs_confirmation": False},
          "status": "success", "result": "Pressed win."}


def quiet(api, run: str = "r1", thread: str = "r1", logs: list[dict] | None = None):
    """The session `run` began has ended: the runtime lists no session in progress, and its conversation's logs."""
    api.on("GET", "/api/status", json_body={"running": []})
    api.on("GET", f"/api/conversations/{thread}/runs", json_body=logs or [{"id": run, "session": run}])


def end(stop_reason: str = "replied") -> dict:
    return {"type": "end", "stop_reason": stop_reason, "summary": "Start is open."}


# A task the user stopped wakes no turn, so its turn ended before it did: how it ended is in its own log.
@pytest.mark.parametrize("computer, code", [("replied", 0), ("step_limit", 2), ("stopped", 2), (None, 2)])
def test_a_run_goes_to_the_desktop_shows_its_steps_and_says_how_its_task_ended(api, client, capsys, computer, code):
    api.on("POST", "/api/runs", 201, {"id": "r1", "thread": "r1"})
    api.on("GET", "/api/runs/r1/events", raw=sse(
        (0, START), (1, NOTE), ("delta", {"text": "Start"}), (2, end()), ("done", {})
    ))
    api.on("GET", "/api/runs/r2/events", raw=sse(
        (0, {"type": "start", "kind": "task", "thread": "r1", "agent": "computer", "goal": "Open Start."}), (1, ACTION),
        (2, {"type": "end", **({"stop_reason": "stopped"} if computer == "stopped" else
                                {"stop_reason": "ended", "agent_stop_reason": computer})}), ("done", {}),
    ))
    quiet(api, logs=[{"id": "r1", "session": "r1"}, *([{"id": "r2", "session": "r1"}] if computer else [])])

    assert cli.main(["run", "open start", "--project", "eval", "--max-steps", "9", "--computer", "openai:gpt-6-luna",
                     "high"], client) == code

    (sent,) = api.sent("POST", "/api/runs")
    assert sent["body"] == {"goal": "open start", "project_name": "eval", "max_steps": 9,
                            "agents": {"computer": {"model": "openai:gpt-6-luna", "effort": "high"}}}
    out = capsys.readouterr().out
    assert ('[  1] key {"text": "win"}' in out) == (computer is not None) and "Agent: Start is open." in out
    assert f"Desktop: {computer or 'not used'}" in out and out.rstrip().endswith("Run: r1")


def test_ctrl_c_stops_the_run_and_shows_how_it_ended(api, client, capsys):
    api.on("POST", "/api/runs", 201, {"id": "r1", "thread": "r1"})
    first = sse((0, START), (1, NOTE))
    api.on("GET", "/api/runs/r1/events", stream=lambda: Interrupted(first, 5))  # cut after the start
    api.on("GET", "/api/runs/r1/events", raw=sse((1, NOTE), (2, end("cancelled")), ("done", {})))
    api.on("POST", "/api/conversations/r1/stop", 200, {"stopped": True})
    quiet(api)

    assert cli.main(["run", "open start"], client) == 130

    assert len(api.sent("POST", "/api/conversations/r1/stop")) == 1
    again = api.sent("GET", "/api/runs/r1/events")[-1]
    assert again["headers"]["Last-Event-ID"] == "0"
    assert "Stopped." in capsys.readouterr().err


def test_a_message_turned_away_says_why_and_starts_nothing(api, client, capsys):
    api.on("POST", "/api/runs", 409,
           {"error": "this conversation has a run in progress", "reason": "conversation", "run": "r8"})
    assert cli.main(["run", "open start"], client) == 2
    assert "this conversation has a run in progress: r8" in capsys.readouterr().err


def test_a_run_uploads_its_files_first_and_names_them_in_the_message(api, client, tmp_path):
    (tmp_path / "bill.pdf").write_bytes(b"%PDF-1.7")
    (tmp_path / "shot.png").write_bytes(b"png")
    api.on("POST", "/api/uploads?name=bill.pdf", 201, {"id": "u1"})
    api.on("POST", "/api/uploads?name=shot.png", 201, {"id": "u2"})
    api.on("POST", "/api/runs", 201, {"id": "r1", "thread": "r1"})
    api.on("GET", "/api/runs/r1/events", raw=sse((0, START), (1, end()), ("done", {})))
    quiet(api)

    cli.main(["run", "what is the total", "--attach", str(tmp_path / "bill.pdf"), "--attach",
              str(tmp_path / "shot.png")], client)

    assert [request["path"] for request in api.requests[:3]] == [
        "/api/uploads?name=bill.pdf", "/api/uploads?name=shot.png", "/api/runs"
    ]
    assert api.sent("POST", "/api/runs")[0]["body"]["attachments"] == ["u1", "u2"]


@pytest.mark.parametrize("size, uploaded, said", [
    (None, None, "cannot read"),
    (3, (400, {"error": "big.png is over 2048 pixels on its long side"}), "big.png is over 2048 pixels"),
    (100 * 2**20 + 1, None, "big.png is over 100 MB"),  # said before any of it is sent
])
def test_a_file_that_cannot_go_says_why_and_starts_nothing(api, client, capsys, tmp_path, size, uploaded, said):
    if size:
        with open(tmp_path / "big.png", "wb") as file:
            file.truncate(size)
    if uploaded:
        api.on("POST", "/api/uploads?name=big.png", *uploaded)
    assert cli.main(["run", "look", "--attach", str(tmp_path / "big.png")], client) == 2
    assert said in capsys.readouterr().err and not api.sent("POST", "/api/runs")
    assert bool(api.requests) == bool(uploaded)


def test_more_files_than_a_message_takes_are_said_before_any_goes(api, client, capsys, tmp_path):
    (tmp_path / "a.txt").write_text("a")
    assert cli.main(["run", "look", *["--attach", str(tmp_path / "a.txt")] * 6], client) == 2
    assert "at most 5 files" in capsys.readouterr().err and not api.requests


def test_a_path_from_home_is_found_when_the_shell_left_its_tilde(api, client, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "a.txt").write_text("a")
    api.on("POST", "/api/uploads?name=a.txt", 201, {"id": "u1"})
    api.on("POST", "/api/runs", 409, {"error": "busy", "reason": "conversation", "run": "r9"})
    cli.main(["run", "look", "--attach", "~/a.txt"], client)
    assert api.sent("POST", "/api/uploads?name=a.txt")[0]["body"] == b"a"


def test_a_conversation_that_cannot_be_continued_says_so(api, client, capsys):
    api.on("POST", "/api/runs", 404, {"error": "this conversation cannot be continued: no supported record"})
    assert cli.main(["run", "and notepad", "--thread", "old"], client) == 2
    assert "Conversation old cannot be continued" in capsys.readouterr().err


def test_resume_sends_the_latest_runs_message_again_in_its_conversation(api, client, capsys):
    api.on("GET", "/api/conversations?limit=1", json_body={"items": [{"id": "r1", "latest": {"id": "r3"}}], "next": None})
    api.on("GET", "/api/runs/r3/events", raw=sse((0, START | {"run": "r3", "goal": "and notepad"}), ("done", {})))
    api.on("POST", "/api/runs", 201, {"id": "r4", "thread": "r1"})
    api.on("GET", "/api/runs/r4/events", raw=sse((0, START), (1, end()), ("done", {})))
    quiet(api, "r4")

    assert cli.main(["resume"], client) == 2  # the desktop was not used

    assert api.sent("POST", "/api/runs")[0]["body"] | {} == {"goal": "and notepad", "thread": "r1"}
    assert "Continuing r3 in its conversation r1." in capsys.readouterr().out


def test_resume_without_runs_or_with_an_unknown_one_says_so(api, client, capsys):
    api.on("GET", "/api/conversations?limit=1", json_body={"items": [], "next": None})
    assert cli.main(["resume"], client) == 2
    api.on("GET", "/api/runs/gone/events", 404, {"error": "no such run"})
    assert cli.main(["resume", "gone"], client) == 2
    err = capsys.readouterr().err
    assert "No runs" in err and "gone cannot be continued" in err


@pytest.mark.parametrize(("command", "options", "note", "label"), [
    ("approve", [], "", "Approved"),
    ("reject", ["--message", "  not yet "], "not yet", "Declined"),
])
def test_approve_and_reject_answer_the_waiting_step_from_the_command_line(api, client, capsys, command, options, note, label):
    waiting = {"desktops": [desktop(approval={"id": "c1", "consequence": "送出表單"})]}
    api.on("GET", "/api/status", json_body=waiting)
    api.on("POST", "/api/desktops/office/approval", json_body={"id": "c1", "decision": command})

    assert cli.main([command, *options], client) == 0

    request, = api.sent("POST", "/api/desktops/office/approval")
    assert request["body"] == {"id": "c1", "decision": command, "message": note, "by": "cli"}
    assert f"{label}: 送出表單" in capsys.readouterr().out


def desktop(active=None, owner="agent", approval=None, id="office") -> dict:
    """A connected desktop as /api/status lists it."""
    return {"id": id, "name": "Office PC", "computer": {"connected": True, "detail": "RDP session: connected"},
            "control": {"owner": owner}, "active": active, "approval": approval, "windows_tools": None}


def test_a_command_for_a_desktop_names_one_when_several_are_connected(api, client, capsys):
    api.on("GET", "/api/status", json_body={"desktops": [desktop(), desktop(id="lab")]})
    api.on("POST", "/api/desktops/lab/control", json_body={"owner": "user"})
    assert cli.main(["takeover"], client) == 2
    assert "several computers are connected (office, lab): name one with --desktop" in capsys.readouterr().err
    assert cli.main(["takeover", "--desktop", "lab"], client) == 0


def test_approving_when_nothing_waits_says_so(api, client, capsys):
    api.on("GET", "/api/status", json_body={"desktops": [desktop()]})
    assert cli.main(["approve"], client) == 2
    assert "No step is waiting" in capsys.readouterr().err


def test_observe_saves_the_screen_where_asked(api, client, capsys, tmp_path):
    png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (1280).to_bytes(4, "big") + (800).to_bytes(4, "big") + b"rest"
    api.on("GET", "/api/desktops/office/screen", raw=png)
    api.on("GET", "/api/status", json_body={"desktops": [desktop()]})

    assert cli.main(["observe", "--out", str(tmp_path / "shot.png")], client) == 0

    assert (tmp_path / "shot.png").read_bytes() == png
    assert "Screen 1280x800. RDP session: connected." in capsys.readouterr().out


def test_status_idle_fails_while_a_run_is_going_or_the_user_has_control(api, client, capsys):
    def status(active=None, running=(), owner="agent"):
        return {"desktops": [desktop(active=active, owner=owner)],
                "running": [{"run": run, "thread": run} for run in running]}

    for answer in (status(), status(running=["r1"]), status(active="r2", running=["r2"]), status(owner="user")):
        api.on("GET", "/api/status", json_body=answer)

    assert [cli.main(["status", "--idle"], client) for _ in range(4)] == [0, 1, 1, 1]
    assert "Running: r1 in conversation r1." in capsys.readouterr().out


def test_status_without_idle_only_reports(api, client):
    api.on("GET", "/api/status", json_body={"desktops": [desktop(active="r1", owner="user")], "running": []})
    assert cli.main(["status"], client) == 0


def test_takeover_and_return_hand_the_desktop_over(api, client):
    api.on("GET", "/api/status", json_body={"desktops": [desktop()]})
    api.on("POST", "/api/desktops/office/control", json_body={"owner": "user"})
    assert cli.main(["takeover"], client) == 0 and cli.main(["return"], client) == 0
    assert [request["body"] for request in api.sent("POST", "/api/desktops/office/control")] == [
        {"owner": "user", "by": "cli"}, {"owner": "agent", "by": "cli"},
    ]


def test_a_runtime_that_cannot_be_reached_is_said(capsys):
    class Unreachable:
        def __call__(self, *args):
            raise ApiError(0, None, "cannot reach the runtime at http://127.0.0.1:8000: refused")

    from computer_use_cli.client import Client

    assert cli.main(["status"], Client("http://127.0.0.1:8000", send=Unreachable())) == 2
    assert "cannot reach the runtime" in capsys.readouterr().err


def test_a_run_shows_its_tasks_and_later_turns_and_ends_with_the_last_turns_reply(api, client, capsys):
    task = {"type": "task", "state": "started", "id": "t1", "agent": "computer", "brief": "Open Start.", "title": "Start",
            "record": "r2"}
    api.on("POST", "/api/runs", 201, {"id": "r1", "thread": "r1"})
    api.on("GET", "/api/runs/r1/events", raw=sse((0, START | {"kind": "turn"}), (1, task), (2, end() | {"summary": ""}),
                                                ("done", {})))
    api.on("GET", "/api/runs/r2/events", raw=sse(
        (0, {"type": "start", "kind": "task", "thread": "r1", "agent": "computer", "goal": "Open Start."}), (1, ACTION),
        (2, {"type": "end", "stop_reason": "ended", "agent_stop_reason": "replied"}), ("done", {}),
    ))
    api.on("GET", "/api/runs/r3/events", raw=sse((0, {"type": "start", "kind": "turn", "thread": "r1", "goal": ""}),
                                                (1, end()), ("done", {})))
    # In progress while its task works; quiet once its last turn has replied.
    api.on("GET", "/api/status", json_body={"running": [{"run": "r1"}]})
    api.on("GET", "/api/status", json_body={"running": []})
    logs = [{"id": "r1", "session": "r1"}, {"id": "r2", "session": "r1"}]
    api.on("GET", "/api/conversations/r1/runs", json_body=logs)
    api.on("GET", "/api/conversations/r1/runs", json_body=[*logs, {"id": "r3", "session": "r1"}])

    assert cli.main(["run", "open start"], client) == 0

    out = capsys.readouterr().out
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    assert lines[:3] == ["computer started: Open Start.", '[  1] key {"text": "win"}', "computer ended: Open Start."]
    assert "Agent: Start is open." in out and "Desktop: replied" in out and out.rstrip().endswith("Run: r1")


def test_a_run_whose_stream_drops_carries_on_from_its_last_step(api, client, capsys):
    from conftest import Dropped

    api.on("POST", "/api/runs", 201, {"id": "r1", "thread": "r1"})
    api.on("GET", "/api/runs/r1/events", stream=lambda: Dropped(sse((0, START), (1, NOTE)), 5))
    api.on("GET", "/api/runs/r1/events", raw=sse((1, NOTE), (2, end()), ("done", {})))
    quiet(api)

    assert cli.main(["run", "open start"], client) == 2  # the desktop was not used
    assert api.sent("GET", "/api/runs/r1/events")[-1]["headers"]["Last-Event-ID"] == "0"
    assert capsys.readouterr().out.count("Goal: open start") == 1


def test_agents_lists_every_agent_at_work_by_the_id_stop_takes(api, client, capsys, monkeypatch):
    monkeypatch.setattr(cli.time, "time", lambda: 1000.0)
    api.on("GET", "/api/status", json_body={"running": [
        {"run": "s1", "thread": "s1", "turn": None, "tasks": ["k1", "k2"]},
        {"run": "s2", "thread": "s2", "turn": "s2", "tasks": []},
    ]})
    api.on("GET", "/api/runs/k1/events", raw=sse(
        (0, {"type": "start", "time": 935.0, "kind": "task", "agent": "coding", "title": "Count the files"})))
    api.on("GET", "/api/runs/k2/events", raw=sse(
        (0, {"type": "start", "time": 990.0, "kind": "task", "agent": "computer", "goal": "Open Notepad."})))

    assert cli.main(["agents"], client) == 0

    assert capsys.readouterr().out.splitlines() == [
        "k1  coding    1:05  Count the files",
        "k2  computer  0:10  Open Notepad.",
    ]


def test_agents_says_when_none_is_at_work(api, client, capsys):
    api.on("GET", "/api/status", json_body={"running": [{"run": "s1", "thread": "s1", "turn": "s1", "tasks": []}]})
    assert cli.main(["agents"], client) == 0 and capsys.readouterr().out == "No agent at work.\n"


def test_stop_stops_one_agent_and_says_when_it_is_not_at_work(api, client, capsys):
    api.on("POST", "/api/runs/k1/stop", json_body={"stopped": True})
    api.on("POST", "/api/runs/k2/stop", status=409, json_body={"error": "this run is not in progress"})

    assert cli.main(["stop", "k1"], client) == 0 and cli.main(["stop", "k2"], client) == 2

    out = capsys.readouterr()
    assert "Stopped k1." in out.out and "Not in progress: k2" in out.err


def test_the_main_agents_question_is_shown_with_its_recommendation():
    from computer_use_cli.render import line

    args = {"question": "Which one?", "options": [{"label": "A", "reason": "Newer."}, {"label": "B", "reason": "Older."}]}
    shown = line({"type": "action", "agent": "main", "n": 1, "tool": "ask_user", "args": args, "status": "success", "result": ""})

    assert shown == "The agent asks: Which one?\n  1. A (recommended): Newer.\n  2. B: Older."


def test_a_question_with_several_answers_marks_no_recommendation():
    from computer_use_cli.render import line

    args = {"question": "Which?", "multiple": True, "options": [{"label": "A", "reason": "One."}]}
    shown = line({"type": "action", "agent": "main", "n": 1, "tool": "ask_user", "args": args, "status": "success", "result": ""})

    assert shown == "The agent asks (choose any): Which?\n  1. A: One."


def test_a_reply_whose_call_summarized_the_conversation_says_so_before_its_words():
    from computer_use_cli.render import line

    said = {"type": "model", "agent": "main", "text": "Done.", "tool_calls": [], "compacted": True}
    quiet = {"type": "model", "text": "", "tool_calls": [{"name": "screenshot", "args": {}}], "compacted": True}

    assert line(said) == "      summarized the conversation so far to make room\n      main: Done."
    assert line(quiet) == "      summarized the conversation so far to make room"


def test_a_computer_is_saved_with_its_secrets_from_stdin_never_from_arguments(api, client, monkeypatch, capsys):
    api.on("PUT", "/api/desktops/office-pc", json_body={"id": "office-pc", "name": "Office PC"})
    monkeypatch.setattr("sys.stdin", io.StringIO("sample-pass\nhttps://user@pc.example.test/abc\n"))
    assert cli.main(["save-desktop", "office-pc", "--name", "Office PC", "--kind", "rdp", "--address",
                     "pc.example.test", "--password", "--tools-url"], client) == 0
    sent = api.sent("PUT", "/api/desktops/office-pc")[0]["body"]
    assert (sent["password"], sent["tools_url"]) == ("sample-pass", "https://user@pc.example.test/abc")


@pytest.mark.parametrize("connected, said, code", [
    (True, "Connected office-pc.", 0), (False, "office-pc did not connect: RDP session: SIGN-IN FAILED", 1),
])
def test_connecting_says_whether_the_computer_came_up(api, client, capsys, connected, said, code):
    detail = "RDP session: connected" if connected else "RDP session: SIGN-IN FAILED (ERRCONNECT_LOGON_FAILURE)"
    api.on("POST", "/api/desktops/office-pc/connect",
           json_body={"connected": "office-pc", "status": {"connected": connected, "detail": detail}})
    assert cli.main(["connect", "office-pc"], client) == code
    assert said in capsys.readouterr().out


SKILLS = {
    "skills": [
        {"name": "invoice-entry", "description": "Entering invoices.", "os": "windows", "off": False, "instructions": "Open the ledger."},
        {"name": "expenses", "description": "Expense reports.", "os": None, "off": True, "instructions": "Scan first."},
    ],
    "proposals": [
        {"id": "a" * 32, "name": "expenses", "description": "Expense reports.", "before": "old", "text": "the new SKILL.md",
         "decision": None},
        {"id": "b" * 32, "name": "old-one", "description": "Declined before.", "before": None, "text": "x", "decision": "declined"},
    ],
}


def test_skills_lists_the_users_skills_and_only_the_proposals_still_waiting(api, client, capsys):
    api.on("GET", "/api/skills", json_body=SKILLS)

    assert cli.main(["skills"], client) == 0

    assert capsys.readouterr().out.splitlines() == [
        "* invoice-entry (windows): Entering invoices.",
        "- expenses: Expense reports.",
        f"? {'a' * 32}  change expenses: Expense reports.",
    ]


def test_a_skill_or_a_proposal_is_shown_whole_and_a_proposal_is_answered_by_its_id(api, client, capsys):
    api.on("GET", "/api/skills", json_body=SKILLS)
    api.on("POST", f"/api/skills/proposals/{'a' * 32}", json_body={"name": "expenses", "decision": "saved"})

    assert cli.main(["skills", "--show", "invoice-entry"], client) == 0
    assert cli.main(["skills", "--show", "a" * 32], client) == 0
    assert cli.main(["skills", "--show", "missing"], client) != 0
    assert capsys.readouterr().out.splitlines() == ["Open the ledger.", "the new SKILL.md"]

    assert cli.main(["save-skill", "a" * 32], client) == 0
    assert cli.main(["decline-skill", "a" * 32], client) == 0

    assert [request["body"] for request in api.sent("POST", f"/api/skills/proposals/{'a' * 32}")] == [
        {"decision": "saved"}, {"decision": "declined"}]
    assert capsys.readouterr().out.splitlines() == ["Saved expenses.", "Declined expenses."]


def test_a_skill_is_switched_off_switched_on_and_deleted_by_name(api, client, capsys):
    api.on("PATCH", "/api/skills/expenses", json_body={"name": "expenses"})
    api.on("DELETE", "/api/skills/expenses", json_body={"deleted": "expenses"})

    for change in ("--off", "--on", "--delete"):
        assert cli.main(["skills", change, "expenses"], client) == 0

    assert [request["body"] for request in api.sent("PATCH", "/api/skills/expenses")] == [{"off": True}, {"off": False}]
    assert len(api.sent("DELETE", "/api/skills/expenses")) == 1
    assert capsys.readouterr().out.splitlines() == ["Switched off expenses.", "Switched on expenses.", "Deleted expenses."]


def test_a_step_held_back_in_a_run_nobody_watches_is_shown_as_not_run():
    from computer_use_cli.render import line

    review = {"type": "review", "id": "c1", "allow": False, "reason": "No one asked for a second order"}
    assert line(review) == "      Auto review does not let it through: No one asked for a second order"
    held = {"type": "decision", "id": "c1", "outcome": "held", "by": "auto", "note": "No one asked for a second order"}
    assert line(held) == "      Not run: nobody is watching this run to approve it."
    assert line({"type": "decision", "id": "c1", "outcome": "approved", "by": "auto", "note": "asked for"}) is None


@pytest.mark.parametrize(("flags", "budget"), [
    (["--max-calls", "400"], {"calls": 400}),
    (["--max-calls", "400", "--max-cost", "2.5"], {"calls": 400, "cost": 2.5}),
])
def test_run_passes_on_the_budget_of_the_whole_run(api, client, flags, budget):
    api.on("POST", "/api/runs", 201, {"id": "r1", "thread": "r1"})
    api.on("GET", "/api/runs/r1/events", raw=sse((0, START), (1, end()), ("done", {})))
    quiet(api, logs=[{"id": "r1", "session": "r1"}])

    cli.main(["run", "file the report", *flags], client)

    (sent,) = api.sent("POST", "/api/runs")
    assert sent["body"] == {"goal": "file the report", "budget": budget}


def test_a_cost_without_a_number_of_calls_sends_nothing(api, client):
    with pytest.raises(SystemExit):
        cli.main(["run", "file the report", "--max-cost", "2.5"], client)
    assert api.sent("POST", "/api/runs") == []


def test_run_passes_on_how_its_steps_are_approved(api, client):
    api.on("POST", "/api/runs", 201, {"id": "r1", "thread": "r1"})
    api.on("GET", "/api/runs/r1/events", raw=sse((0, START), (1, end()), ("done", {})))
    quiet(api, logs=[{"id": "r1", "session": "r1"}])

    cli.main(["run", "send the order", "--approvals", "report"], client)

    (sent,) = api.sent("POST", "/api/runs")
    assert sent["body"] == {"goal": "send the order", "approvals": "report"}
