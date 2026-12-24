import asyncio
import fcntl
import json
import threading
from dataclasses import replace

import httpx
import pytest
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from computer_use.memory import BUDGET, Memory, MemoryFull, NoMemory, Source, size
from computer_use.adapters import build_stores
from computer_use.memory.files import FileMemoryStore, write
from computer_use.middleware.memory import UserMemory
from computer_use.prompts.memory import recalled
from computer_use.memory.routes import memory_routes
from computer_use.memory.tools import memory_tools


def memory(id: str = "m1", user: str = "local", project: str | None = None, at: float = 1.0) -> Memory:
    return Memory(id, user, project, "用內網查報表", Source("t1", "r1"), at, at)


@pytest.fixture
async def memories(store_settings):
    stores = build_stores(store_settings)
    yield stores.memory
    await stores.runs.close()


async def test_a_memory_is_kept_as_written_and_listed_oldest_first(memories):
    await memories.save(memory("m2", at=2.0))
    await memories.save(written := memory("m1", project="p1", at=1.0))
    assert [each.id for each in await memories.list("local")] == ["m1", "m2"]
    assert await memories.get("local", "m1") == written


async def test_the_file_store_keeps_a_memory_as_markdown_between_processes(tmp_path):
    await FileMemoryStore(tmp_path).save(written := memory())
    assert await FileMemoryStore(tmp_path).get("local", "m1") == written
    assert (tmp_path / "users/local/memory/m1.md").read_text().endswith("---\n用內網查報表\n")


async def test_a_waiting_edit_sees_the_other_writers_change(tmp_path, monkeypatch):
    store = FileMemoryStore(tmp_path)
    await store.save(saved := memory())
    folder = tmp_path / "users/local/memory"
    waiting = threading.Event()
    acquire = fcntl.flock

    def observed(file, flags):
        waiting.set()
        return acquire(file, flags)

    with (folder / ".lock").open("a") as writer:
        acquire(writer, fcntl.LOCK_EX)
        monkeypatch.setattr(fcntl, "flock", observed)
        editing = asyncio.create_task(store.update("local", saved.id, "edited"))
        try:
            assert await asyncio.to_thread(waiting.wait, 3)
            (folder / "m1.md").write_text(write(replace(saved, project="p1")), encoding="utf-8")
        finally:
            acquire(writer, fcntl.LOCK_UN)
            await asyncio.wait_for(editing, 3)
    result = await store.get("local", saved.id)
    assert (result.text, result.project) == ("edited", "p1")


async def test_editing_and_forgetting(memories):
    await memories.save(memory(project="p1"))
    changed = await memories.update("local", "m1", "改用 VPN")
    assert changed.text == "改用 VPN" and changed.project == "p1" and changed.updated > changed.created
    assert await memories.get("local", "m1") == changed
    assert await memories.update("local", "gone", "x") is None
    assert await memories.delete("local", "m1") and not await memories.delete("local", "m1")
    await memories.save(memory("a"))
    await memories.save(memory("b"))
    assert await memories.reset("local") == 2 and await memories.list("local") == []


OLD_RULE = {
    "id": "m1", "user": "local", "project": "p1", "why": "Google 上的是舊版", "applies": "查公司報表時",
    "source": {"thread": "t1", "run": "r1", "kind": "steer"}, "created": 1.0, "updated": 2.0, "uses": 3, "last_used": 2.5,
}


async def keep_old_rule(memories, **changes) -> None:
    """A rule as it was stored before memories were notes."""
    record = OLD_RULE | {"text": "用內網查報表"} | changes
    if isinstance(memories, FileMemoryStore):
        text = record.pop("text")
        head = "\n".join(f"{name}: {json.dumps(value, ensure_ascii=False)}" for name, value in record.items())
        folder = memories._folder("local")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{record['id']}.md").write_text(f"---\n{head}\n---\n{text}\n", encoding="utf-8")
    else:
        await memories.memories.insert_one(record)


async def test_a_rule_saved_before_memories_were_notes_is_the_note_agents_were_told_it_as(memories):
    await keep_old_rule(memories)
    await keep_old_rule(memories, id="m2", created=2.0, why="", applies="")
    told = "用內網查報表 (why: Google 上的是舊版; applies: 查公司報表時)"
    first, second = await memories.list("local")
    assert first == Memory("m1", "local", "p1", told, Source("t1", "r1"), 1.0, 2.0) == await memories.get("local", "m1")
    assert second.text == "用內網查報表"
    # Changed, it is a note like any other, without the details it had as a rule.
    await memories.update("local", "m1", "改用 VPN")
    assert (await memories.get("local", "m1")).text == "改用 VPN"


async def write_note(memories, text: str, project: str | None = None, replaces=()) -> Memory:
    return await memories.write("local", text, project, Source("t2", "r2"), replaces)


async def test_the_users_own_notes_and_each_projects_have_a_budget_of_their_own(memories):
    await write_note(memories, "a" * (BUDGET - 10))
    await write_note(memories, "b" * 10)
    with pytest.raises(MemoryFull) as full:
        await write_note(memories, "c")
    assert full.value.needed == BUDGET + 1 and [each.text[0] for each in full.value.memories] == ["a", "b"]
    await write_note(memories, "p" * BUDGET, "p1")
    await write_note(memories, "q" * BUDGET, "p2")
    with pytest.raises(MemoryFull):
        await write_note(memories, "p", "p1")
    assert len(await memories.list("local")) == 4


async def test_a_note_that_merges_several_takes_their_place_and_their_room(memories):
    first = await write_note(memories, "a" * 900)
    second = await write_note(memories, "b" * 900)
    third = await write_note(memories, "c" * 200)
    with pytest.raises(NoMemory):
        await write_note(memories, "d", None, [first.id, "gone"])
    with pytest.raises(MemoryFull):
        await write_note(memories, "d" * 1101, None, [second.id])
    assert len(await memories.list("local")) == 3  # neither changed anything
    merged = await write_note(memories, "d" * 1800, None, [second.id, first.id, second.id])
    assert (merged.id, merged.created, merged.source) == (second.id, second.created, Source("t2", "r2"))
    assert {each.id for each in await memories.list("local")} == {second.id, third.id}
    moved = await write_note(memories, "e", "p1", [third.id])
    assert (moved.id, moved.project) == (third.id, "p1")


async def test_notes_written_side_by_side_stay_within_the_budget(memories):
    written = await asyncio.gather(*(write_note(memories, letter * 900) for letter in "abcd"), return_exceptions=True)
    assert sum(isinstance(each, MemoryFull) for each in written) == 2
    assert size(await memories.list("local")) == 1800


async def test_rules_kept_past_the_budget_stay_and_can_only_get_shorter(memories):
    for id in ("m1", "m2", "m3"):
        await keep_old_rule(memories, id=id, project=None, text="x" * 500, why="y" * 400, applies="")
    before = size(await memories.list("local"))
    assert before > BUDGET
    with pytest.raises(MemoryFull):
        await write_note(memories, "new")
    longer = (await memories.get("local", "m1")).text + "!"
    with pytest.raises(MemoryFull):
        await memories.edit("local", "m1", longer)
    assert (await memories.edit("local", "m1", longer[:-10])).text == longer[:-10]
    await write_note(memories, "z" * 900, None, ["m2", "m3"])
    assert size(await memories.list("local")) <= BUDGET


async def test_memories_are_each_users_own_and_ids_are_only_ids(memories):
    await memories.save(memory(user="alice"))
    assert await memories.list("bob") == [] and await memories.get("bob", "m1") is None
    assert not await memories.delete("bob", "m1") and await memories.update("bob", "m1", "x") is None
    assert await memories.reset("bob") == 0 and (await memories.get("alice", "m1")).text == "用內網查報表"
    assert await memories.get("alice", "../m1") is None and not await memories.delete("alice", "../../x")
    with pytest.raises(ValueError):
        await memories.list("../alice")
    with pytest.raises(ValueError):
        await memories.save(memory(id="../x"))


async def test_remember_writes_a_note_and_replaces_one_in_place(tmp_path):
    store = FileMemoryStore(tmp_path)
    remember, forget = memory_tools(store, "local", "p1", "t1", "r1")
    reply = await remember.ainvoke({"note": " 用 內網 ", "scope": "project"})
    (saved,) = await store.list("local")
    assert reply == f"Remembered as {saved.id}."
    assert (saved.text, saved.project, saved.source) == ("用 內網", "p1", Source("t1", "r1"))
    await remember.ainvoke({"note": "用 VPN", "scope": "personal", "replaces": [saved.id]})
    (replaced,) = await store.list("local")
    assert (replaced.id, replaced.created, replaced.text, replaced.project) == (saved.id, saved.created, "用 VPN", None)
    assert "no note nope" in await remember.ainvoke({"note": "x", "scope": "personal", "replaces": ["nope"]})
    assert "empty" in await remember.ainvoke({"note": "  ", "scope": "personal"})
    assert await forget.ainvoke({"id": saved.id}) == f"Forgot {saved.id}." and await store.list("local") == []


async def test_a_note_that_does_not_fit_is_refused_with_the_notes_that_share_its_room(tmp_path):
    store = FileMemoryStore(tmp_path)
    await store.save(replace(memory("full"), text="f" * BUDGET))
    await store.save(memory("other", project="p1"))
    remember, _ = memory_tools(store, "local", "p1", "t1", "r1")
    refused = await remember.ainvoke({"note": "new", "scope": "personal"})
    assert refused.startswith("Not remembered") and f"{BUDGET + 3} characters of at most {BUDGET}" in refused
    assert f"[full] {'f' * BUDGET}" in refused and "[other]" not in refused
    # With memory not in use, the agent is not told what there is this way either.
    remember, _ = memory_tools(store, "local", "p1", "t1", "r1", use=False)
    assert "fff" not in await remember.ainvoke({"note": "new", "scope": "personal"})


async def test_replacing_a_note_deleted_just_before_its_write_brings_nothing_back(memories, monkeypatch):
    await memories.save(memory())
    remember, _ = memory_tools(memories, "local", "p1", "t2", "r2")
    update = memories.update

    async def after_delete(*args, **kwargs):
        await memories.delete("local", "m1")
        return await update(*args, **kwargs)

    monkeypatch.setattr(memories, "update", after_delete)
    assert "no note m1" in await remember.ainvoke({"note": "new", "scope": "project", "replaces": ["m1"]})
    assert await memories.list("local") == []


async def test_a_note_for_the_project_needs_a_conversation_in_one(tmp_path):
    store = FileMemoryStore(tmp_path)
    remember, _ = memory_tools(store, "local", None, "t1", "r1")
    reply = await remember.ainvoke({"note": "x", "scope": "project"})
    assert reply.startswith("Not remembered") and await store.list("local") == []


async def test_a_run_recalls_the_users_own_notes_and_its_projects_only(tmp_path):
    store = FileMemoryStore(tmp_path)
    for each in (memory("own", at=1), memory("mine", project="p1", at=2), memory("other", project="p2", at=3)):
        await store.save(each)
    remembering = UserMemory(store, "local", "p1", "thread", learn=False, use=True)
    await remembering.recall()
    told = recalled(remembering.memories, "p1")
    assert f"Personal (6 of {BUDGET} characters):\n- [own] 用內網查報表" in told
    assert f"This project's (6 of {BUDGET} characters):\n- [mine]" in told and "[other]" not in told
    # A task opens with the notes there are when it starts; what the session was told stays as it was.
    await store.save(replace(memory("later", at=4), text="Added since"))
    handed = await remembering.hand()
    assert [note["id"] for note in handed.notes] == ["own", "mine", "later"] and "- Added since" in handed.text
    assert "Added since" not in recalled(remembering.memories, "p1")


@pytest.mark.parametrize("user, use", [("local", False), ("bob", True)])
async def test_a_run_is_told_nothing_when_memory_is_off_or_there_is_none(tmp_path, user, use):
    store = FileMemoryStore(tmp_path)
    await store.save(memory())
    remembering = UserMemory(store, user, None, "thread", learn=True, use=use)
    await remembering.recall()
    assert recalled(remembering.memories, None) == "" and (await remembering.hand()).text == ""


@pytest.fixture
async def client(memories):
    await memories.save(memory("m1"))
    await memories.save(memory("b1", user="bob"))

    async def error(request, exc: HTTPException):
        return JSONResponse({"error": exc.detail}, exc.status_code)

    app = Starlette(routes=memory_routes(memories, lambda request: request.headers.get("x-user", "local")),
                    exception_handlers={HTTPException: error})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        yield client


async def test_the_page_lists_edits_forgets_and_puts_back_a_users_memories(client):
    shown = (await client.get("/api/memory")).json()
    assert [each["id"] for each in shown["memories"]] == ["m1"] and shown["budget"] == BUDGET
    changed = await client.patch("/api/memory/m1", json={"text": "  改用 VPN ", "project": "p9"})
    assert (changed.json()["text"], changed.json()["project"]) == ("改用 VPN", None)
    for invalid in ({"text": " "}, {"text": None}, {}):
        assert (await client.patch("/api/memory/m1", json=invalid)).status_code == 400
    assert (await client.patch("/api/memory/b1", json={"text": "x"})).status_code == 404
    assert (await client.patch("/api/memory/m1", json={"text": "x" * (BUDGET + 1)})).status_code == 409
    kept = changed.json()
    assert (await client.delete("/api/memory/m1")).status_code == 200
    assert (await client.put("/api/memory/m1", json=kept | {"user": "bob"})).status_code == 201
    assert (await client.get("/api/memory")).json()["memories"] == [kept]
    for invalid in ({"text": "x"}, kept | {"text": " "}, kept | {"project": 3}, kept | {"source": "t1"}):
        assert (await client.put("/api/memory/m2", json=invalid)).status_code == 400
    assert (await client.delete("/api/memory")).json() == {"deleted": 1}
    bobs = (await client.get("/api/memory", headers={"x-user": "bob"})).json()["memories"]
    assert [each["id"] for each in bobs] == ["b1"]


async def test_a_note_deleted_from_a_full_memory_can_still_be_put_back(memories, client):
    kept = (await client.get("/api/memory")).json()["memories"][0]
    assert (await client.delete("/api/memory/m1")).status_code == 200
    await write_note(memories, "x" * BUDGET)
    assert (await client.put("/api/memory/m1", json=kept)).status_code == 201
    assert kept in (await client.get("/api/memory")).json()["memories"]
