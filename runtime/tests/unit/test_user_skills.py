"""A user's own skills: every agent lists them beside its built-in ones, and one is written only when the user saves
the main agent's proposal for it."""

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from computer_use.storage import MAIN
from computer_use.userskills import MAX_INSTRUCTIONS, UserSkills, skill_routes, skill_text
from conftest import delegate, logged, run_turn, use_script

INVOICES = "Open the ledger from the Finance folder, not the desktop copy: the copy is last year's."


def skills_of(settings, user="local") -> UserSkills:
    return UserSkills(settings.skills_folder(user), settings.proposals_folder(user))


def save(settings, name, description="Entering invoices.", instructions=INVOICES, os=None, user="local"):
    path = skills_of(settings, user).path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(skill_text(name, description, instructions, os), encoding="utf-8")
    return path


def proposing(**args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"id": "p1", "name": "propose_skill", "args": args, "type": "tool_call"}])


def reading(name) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"id": "s1", "name": "read_skill", "args": {"name": name}, "type": "tool_call"}])


async def propose(settings, computer, monkeypatch, **args) -> ToolMessage:
    """One turn in which the main agent proposes a skill; what the call answered."""
    _, main = use_script(monkeypatch, [], main=[proposing(**args), AIMessage("Proposed.")])
    await run_turn(settings, "keep that as a skill", max_steps=5, computer=computer)
    return main.received[1][-1]


@pytest.fixture
async def client(settings):
    async def error(request, exc: HTTPException):
        return JSONResponse({"error": exc.detail}, exc.status_code)

    app = Starlette(routes=skill_routes(lambda request: skills_of(settings, request.headers.get("x-user", "local"))),
                    exception_handlers={HTTPException: error})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        yield client


@pytest.mark.usefixtures("the_log_is_the_whole_record")
async def test_the_main_agent_and_a_computer_task_list_the_users_skills_and_read_one(settings, computer, monkeypatch):
    save(settings, "invoice-entry")
    save(settings, "bobs-own", user="bob")
    computer_model, main_model = use_script(
        monkeypatch, [reading("invoice-entry"), AIMessage("Entered.")],
        main=[reading("invoice-entry"), delegate(), AIMessage("Done.")],
    )

    result = await run_turn(settings, "enter the invoices", max_steps=5, computer=computer)

    for model in (main_model, computer_model):
        listed = model.received[0][0].text
        assert "- invoice-entry: Entering invoices." in listed and "bobs-own" not in listed
        read = model.received[1][-1]
        assert isinstance(read, ToolMessage) and read.status == "success" and read.text == INVOICES
    assert [action["tool"] for action in logged(result, "action", MAIN)][0] == "read_skill"


def test_a_skill_switched_off_broken_or_named_as_a_built_in_one_is_not_listed(settings, caplog):
    save(settings, "invoice-entry")
    save(settings, "expenses")
    save(settings, "windows")  # the computer agent's built-in skill keeps its name
    save(settings, "broken").write_text("no frontmatter", encoding="utf-8")
    save(settings, "mac-only", os="macos")  # no computer the agents work on runs it
    (settings.skills_folder("local") / "a-folder" / "SKILL.md").mkdir(parents=True)
    own = skills_of(settings)

    assert own.switch("expenses", off=True)
    assert [skill.name for skill in own.listed()] == ["invoice-entry"]
    assert [(skill.name, off) for skill, off in own.saved()] == [("expenses", True), ("invoice-entry", False)]
    assert "skipped a user skill" in caplog.text

    assert own.switch("expenses", off=False) and not own.switch("missing", off=True)
    assert [skill.name for skill in own.listed()] == ["expenses", "invoice-entry"]


@pytest.mark.usefixtures("the_log_is_the_whole_record")
async def test_a_computer_task_is_not_shown_a_skill_for_another_system(settings, computer, monkeypatch):
    save(settings, "invoice-entry", os="windows")  # the test desktop is reached as a Windows one is
    save(settings, "other-system", os="linux")
    computer_model, main_model = use_script(monkeypatch, [AIMessage("Entered.")])

    await run_turn(settings, "enter the invoices", max_steps=5, computer=computer)

    assert "- invoice-entry:" in computer_model.received[0][0].text
    assert "other-system" not in computer_model.received[0][0].text
    assert "- other-system:" in main_model.received[0][0].text  # the main agent is on no computer


async def test_a_task_lists_a_skill_saved_after_its_turn_began(settings, computer, monkeypatch):
    def turn():
        save(settings, "invoice-entry")  # once the main agent's first call is under way, its list already sent
        yield delegate()
        yield AIMessage("Done.")

    computer_model, main_model = use_script(monkeypatch, [AIMessage("Entered.")], main=turn())

    await run_turn(settings, "enter the invoices", max_steps=5, computer=computer)

    assert "invoice-entry" not in main_model.received[0][0].text
    assert "- invoice-entry: Entering invoices." in computer_model.received[0][0].text


async def test_a_skill_deleted_or_broken_after_it_was_listed_answers_the_agent_instead_of_failing_the_turn(
    settings, computer, monkeypatch,
):
    path = save(settings, "invoice-entry")

    def turn():
        path.write_text("no frontmatter", encoding="utf-8")
        yield reading("invoice-entry")
        yield proposing(name="invoice-entry", description="Entering supplier invoices.")
        yield AIMessage("It cannot be read.")

    _, main_model = use_script(monkeypatch, [], main=turn())

    result = await run_turn(settings, "use the invoice skill", max_steps=5, computer=computer)

    assert result.reply == "It cannot be read."
    read, proposed = main_model.received[1][-1], main_model.received[2][-1]
    assert read.status == "error" and "cannot be read" in read.text
    assert proposed.status == "error" and skills_of(settings).proposals() == []


async def test_a_proposal_writes_nothing_until_the_user_saves_it_and_then_writes_what_it_showed(
    settings, computer, monkeypatch, client,
):
    answer = await propose(settings, computer, monkeypatch, name="invoice-entry", description="Entering  invoices.",
                           instructions=INVOICES, os="windows")

    assert answer.status == "success" and "nothing is written until they save it" in answer.text
    own = skills_of(settings)
    assert own.read("invoice-entry") is None and own.listed() == ()
    (shown,) = (await client.get("/api/skills")).json()["proposals"]
    assert (shown["name"], shown["description"], shown["os"], shown["before"], shown["decision"], shown["call"]) == (
        "invoice-entry", "Entering invoices.", "windows", None, None, "p1")
    assert shown["text"] == skill_text("invoice-entry", "Entering invoices.", INVOICES, "windows")
    assert (shown["instructions"], shown["was"], shown["changed"]) == (INVOICES, None, False)

    saved = await client.post(f"/api/skills/proposals/{shown['id']}", json={"decision": "saved"})

    assert saved.status_code == 200 and saved.json()["decision"] == "saved"
    assert own.read("invoice-entry") == shown["text"]
    (skill,) = (await client.get("/api/skills")).json()["skills"]
    assert skill == {"name": "invoice-entry", "description": "Entering invoices.", "os": "windows", "off": False,
                     "instructions": INVOICES}
    _, main_model = use_script(monkeypatch, [], main=[AIMessage("Hello.")])
    await run_turn(settings, "hello", max_steps=5, computer=computer)
    assert "- invoice-entry: Entering invoices." in main_model.received[0][0].text


async def test_a_declined_proposal_writes_nothing_and_an_answer_is_given_once(settings, computer, monkeypatch, client):
    await propose(settings, computer, monkeypatch, name="invoice-entry", description="Entering invoices.",
                  instructions=INVOICES)
    (shown,) = (await client.get("/api/skills")).json()["proposals"]
    url = f"/api/skills/proposals/{shown['id']}"

    assert (await client.post(url, json={"decision": "approve"})).status_code == 400
    assert (await client.post("/api/skills/proposals/not-an-id", json={"decision": "saved"})).status_code == 404
    assert (await client.post(url, json={"decision": "saved"}, headers={"x-user": "bob"})).status_code == 404
    assert (await client.post(url, json={"decision": "declined"})).json()["decision"] == "declined"
    again = await client.post(url, json={"decision": "saved"})

    assert again.status_code == 409 and "already declined" in again.json()["error"]
    assert skills_of(settings).read("invoice-entry") is None
    assert (await client.get("/api/skills", headers={"x-user": "bob"})).json() == {"skills": [], "proposals": []}


async def test_a_change_is_proposed_as_edits_and_saving_it_replaces_the_skill(settings, computer, monkeypatch, client):
    save(settings, "invoice-entry", os="windows")
    before = skills_of(settings).read("invoice-entry")

    await propose(settings, computer, monkeypatch, name="invoice-entry",
                  edits=[{"old_string": "last year's", "new_string": "out of date"}])

    (shown,) = (await client.get("/api/skills")).json()["proposals"]
    after = skill_text("invoice-entry", "Entering invoices.", INVOICES.replace("last year's", "out of date"), "windows")
    assert (shown["before"], shown["text"]) == (before, after)
    assert skills_of(settings).read("invoice-entry") == before
    assert (await client.post(f"/api/skills/proposals/{shown['id']}", json={"decision": "saved"})).status_code == 200
    assert skills_of(settings).read("invoice-entry") == after


async def test_a_change_can_move_a_skill_to_another_system_and_otherwise_keeps_its_own(settings, computer, monkeypatch):
    save(settings, "invoice-entry", os="windows")

    await propose(settings, computer, monkeypatch, name="invoice-entry", os="linux")
    await propose(settings, computer, monkeypatch, name="invoice-entry", description="Entering supplier invoices.")

    kept, moved = skills_of(settings).proposals()
    assert (moved.os, kept.os) == ("linux", "windows")


def test_a_save_cut_off_before_its_answer_was_kept_can_be_given_again(settings):
    own = skills_of(settings)
    proposal = own.propose("invoice-entry", "Entering invoices.", None, skill_text("invoice-entry", "Entering invoices.", INVOICES),
                           None, "t1", "r1", "p1")
    own.path("invoice-entry").parent.mkdir(parents=True)
    own.path("invoice-entry").write_text(proposal.text, encoding="utf-8")  # written, then the runtime stopped

    assert own.decide(proposal.id, "saved").decision == "saved"


async def test_a_change_to_a_skill_that_changed_meanwhile_is_not_saved(settings, computer, monkeypatch, client):
    path = save(settings, "invoice-entry")
    await propose(settings, computer, monkeypatch, name="invoice-entry", description="Entering supplier invoices.")
    (shown,) = (await client.get("/api/skills")).json()["proposals"]
    by_hand = skill_text("invoice-entry", "Entering invoices.", "Use the new ledger.")
    path.write_text(by_hand, encoding="utf-8")

    assert shown["was"] == {"description": "Entering invoices.", "os": None, "instructions": INVOICES}
    assert not shown["changed"] and (await client.get("/api/skills")).json()["proposals"][0]["changed"]

    refused = await client.post(f"/api/skills/proposals/{shown['id']}", json={"decision": "saved"})

    assert refused.status_code == 409 and "changed since" in refused.json()["error"]
    assert path.read_text(encoding="utf-8") == by_hand
    assert (await client.get("/api/skills")).json()["proposals"][0]["decision"] is None  # still the user's to decline


@pytest.mark.parametrize(("args", "error"), [
    ({"name": "Invoice Entry", "description": "x", "instructions": "y"}, "not a skill name"),
    ({"name": "windows", "description": "x", "instructions": "y"}, "built-in skill"),
    ({"name": "new-one", "description": "x"}, "has no skill new-one"),
    ({"name": "new-one", "description": "x", "instructions": "y" * (MAX_INSTRUCTIONS + 1)}, f"takes {MAX_INSTRUCTIONS} characters"),
    ({"name": "invoice-entry", "description": "x", "instructions": "y"}, "has a skill invoice-entry"),
    ({"name": "invoice-entry"}, "Nothing to change"),
    ({"name": "invoice-entry", "edits": [{"old_string": "not there", "new_string": "x"}]}, "occurs 0 times"),
])
async def test_a_proposal_that_cannot_be_reaches_no_one(settings, computer, monkeypatch, args, error):
    save(settings, "invoice-entry")

    answer = await propose(settings, computer, monkeypatch, **args)

    assert answer.status == "error" and error in answer.text
    assert skills_of(settings).proposals() == []


async def test_the_user_switches_a_skill_off_and_deletes_it_with_its_files(settings, client):
    path = save(settings, "invoice-entry")
    (path.parent / "references").mkdir()
    (path.parent / "references" / "ledger.md").write_text("Columns.", encoding="utf-8")
    save(settings, "bobs-own", user="bob")

    assert (await client.patch("/api/skills/invoice-entry", json={"off": True})).json() == {"name": "invoice-entry", "off": True}
    assert (await client.get("/api/skills")).json()["skills"][0]["off"] is True
    assert (await client.patch("/api/skills/invoice-entry", json={"off": "yes"})).status_code == 400
    for name in ("bobs-own", "..", "missing"):
        assert (await client.patch(f"/api/skills/{name}", json={"off": True})).status_code == 404
        assert (await client.delete(f"/api/skills/{name}")).status_code == 404

    assert (await client.delete("/api/skills/invoice-entry")).json() == {"deleted": "invoice-entry"}
    assert not path.parent.exists() and skills_of(settings, "bob").read("bobs-own") is not None
