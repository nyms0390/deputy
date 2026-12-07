import asyncio
import fcntl
import threading
from dataclasses import replace

import httpx
import pytest
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from computer_use.memory import Memory, Source
from computer_use.adapters import build_stores
from computer_use.memory.files import FileMemoryStore, write
from computer_use.middleware.memory import UserMemory
from computer_use.prompts.memory import recalled
from computer_use.memory.routes import memory_routes
from computer_use.memory.tools import memory_tools


def memory(id: str = "m1", user: str = "local", project: str | None = None, at: float = 1.0) -> Memory:
    return Memory(id, user, project, "用內網查報表", "Google 上的是舊版", "查公司報表時", Source("t1", "r1", "steer"),
                  at, at)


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


async def test_a_waiting_memory_increment_sees_the_other_writers_edit(tmp_path, monkeypatch):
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
        counting = asyncio.create_task(store.used("local", [saved.id]))
        try:
            assert await asyncio.to_thread(waiting.wait, 3)
            (folder / "m1.md").write_text(write(replace(saved, text="edited", uses=4)), encoding="utf-8")
        finally:
            acquire(writer, fcntl.LOCK_UN)
            await asyncio.wait_for(counting, 3)
    result = await store.get("local", saved.id)
    assert (result.text, result.uses) == ("edited", 5)


async def test_editing_forgetting_and_counting_uses(memories):
    await memories.save(memory())
    changed = await memories.update("local", "m1", text="改用 VPN", uses="9")
    assert changed.text == "改用 VPN" and changed.uses == 0 and changed.updated > changed.created
    await memories.used("local", ["m1", "gone"])
    assert (await memories.get("local", "m1")).uses == 1
    assert await memories.update("local", "gone", text="x") is None
    assert await memories.delete("local", "m1") and not await memories.delete("local", "m1")
    await memories.save(memory("a"))
    await memories.save(memory("b"))
    assert await memories.reset("local") == 2 and await memories.list("local") == []


async def test_memories_are_each_users_own_and_ids_are_only_ids(memories):
    await memories.save(memory(user="alice"))
    assert await memories.list("bob") == [] and await memories.get("bob", "m1") is None
    assert not await memories.delete("bob", "m1") and await memories.update("bob", "m1", text="x") is None
    assert await memories.reset("bob") == 0 and (await memories.get("alice", "m1")).text == "用內網查報表"
    assert await memories.get("alice", "../m1") is None and not await memories.delete("alice", "../../x")
    with pytest.raises(ValueError):
        await memories.list("../alice")
    with pytest.raises(ValueError):
        await memories.save(memory(id="../x"))


async def test_remember_writes_a_rule_and_replaces_one_in_place(tmp_path):
    store = FileMemoryStore(tmp_path)
    remember, forget = memory_tools(store, "local", "p1", "t1", "r1")
    args = {"rule": " 用 內網 ", "why": "舊" * 501, "applies": "  ", "scope": "project", "learned_from": "decline"}
    reply = await remember.ainvoke(args)
    (saved,) = await store.list("local")
    assert reply == f"Remembered as {saved.id}."
    assert (saved.text, saved.project, saved.source) == ("用 內網", "p1", Source("t1", "r1", "decline"))
    assert saved.why == "舊" * 500 and saved.applies == ""
    await remember.ainvoke(args | {"rule": "用 VPN", "scope": "personal", "replaces": saved.id})
    (replaced,) = await store.list("local")
    assert (replaced.id, replaced.created, replaced.text, replaced.project) == (saved.id, saved.created, "用 VPN", None)
    assert "no rule nope" in await remember.ainvoke(args | {"replaces": "nope"})
    assert await forget.ainvoke({"id": saved.id}) == f"Forgot {saved.id}." and await store.list("local") == []


@pytest.mark.parametrize("other_edit", ["forget", "use"])
async def test_replacing_a_rule_respects_an_edit_committed_before_its_write(memories, monkeypatch, other_edit):
    await memories.save(memory())
    remember, _ = memory_tools(memories, "local", "p1", "t2", "r2")

    def after_other_writer(write):
        async def run(*args, **kwargs):
            if other_edit == "forget":
                await memories.delete("local", "m1")
            else:
                await memories.used("local", ["m1"])
            return await write(*args, **kwargs)
        return run

    # Both inserting a complete record and changing fields reach the store after the other writer.
    for operation in ("save", "update"):
        monkeypatch.setattr(memories, operation, after_other_writer(getattr(memories, operation)))

    reply = await remember.ainvoke({"rule": "new", "why": "w", "applies": "a", "scope": "project",
                                    "learned_from": "steer", "replaces": "m1"})
    saved = await memories.get("local", "m1")
    if other_edit == "forget":
        assert saved is None and "no rule m1" in reply
    else:
        assert saved.text == "new" and saved.source == Source("t2", "r2", "steer")
        assert saved.project == "p1" and saved.uses == 1 and saved.last_used is not None


async def test_a_rule_for_the_project_needs_a_conversation_in_one(tmp_path):
    store = FileMemoryStore(tmp_path)
    remember, _ = memory_tools(store, "local", None, "t1", "r1")
    args = {"rule": "x", "why": "y", "applies": "z", "scope": "project", "learned_from": "said"}
    assert (await remember.ainvoke(args)).startswith("Not remembered") and await store.list("local") == []


async def test_a_run_recalls_the_users_own_rules_and_its_projects_only(tmp_path):
    store = FileMemoryStore(tmp_path)
    for each in (memory("own", at=1), memory("mine", project="p1", at=2), memory("other", project="p2", at=3)):
        await store.save(each)
    remembering = UserMemory(store, "local", "p1", "thread", learn=False, use=True)
    assert await remembering.recall()
    assert [each.id for each in remembering.memories] == ["own", "mine"]
    told = recalled(remembering.memories)
    assert "[mine] 用內網查報表" in told and "[other]" not in told
    assert [rule["id"] for rule in (await remembering.hand(["other", "mine"])).rules] == ["mine"]
    assert (await store.get("local", "mine")).uses == 1 and (await store.get("local", "other")).uses == 0
    assert "用內網查報表 (why: Google 上的是舊版" in (await remembering.hand(["own"])).text
    assert (await remembering.hand(["other"])).text == ""
    assert not await UserMemory(store, "bob", None, "thread", learn=False, use=True).recall()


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
    (listed,) = (await client.get("/api/memory")).json()
    assert listed["id"] == "m1" and listed["source"]["kind"] == "steer"
    changed = await client.patch("/api/memory/m1", json={"text": "  改用 VPN ", "why": "舊" * 501, "uses": 9})
    assert changed.json()["text"] == "改用 VPN" and changed.json()["uses"] == 0
    assert changed.json()["why"] == "舊" * 500
    assert (await client.patch("/api/memory/m1", json={"text": " "})).status_code == 400
    assert (await client.patch("/api/memory/b1", json={"text": "x"})).status_code == 404
    kept = changed.json()
    assert (await client.delete("/api/memory/m1")).status_code == 200
    assert (await client.put("/api/memory/m1", json=kept | {"user": "bob"})).status_code == 201
    assert (await client.get("/api/memory")).json() == [kept]
    assert (await client.put("/api/memory/m2", json={"text": "x"})).status_code == 400
    assert (await client.delete("/api/memory")).json() == {"deleted": 1}
    assert [each["id"] for each in (await client.get("/api/memory", headers={"x-user": "bob"})).json()] == ["b1"]


async def test_a_fresh_agent_memory_with_empty_details_can_be_restored_by_the_page(memories, client):
    remember, _ = memory_tools(memories, "local", None, "t1", "r1")
    await remember.ainvoke({"rule": "Keep the receipt", "why": "  ", "applies": "", "scope": "personal",
                            "learned_from": "said"})
    kept, = [row for row in (await client.get("/api/memory")).json() if row["text"] == "Keep the receipt"]
    url = f"/api/memory/{kept['id']}"
    assert (kept["why"], kept["applies"]) == ("", "")
    assert (await client.delete(url)).status_code == 200
    restored = await client.put(url, json=kept)
    assert restored.status_code == 201 and restored.json() == kept
    assert kept in (await client.get("/api/memory")).json()
    assert (await client.patch(url, json={"why": " "})).status_code == 400
    for invalid in ({"text": " "}, {"why": None}, {"applies": 12}):
        assert (await client.put(url, json=kept | invalid)).status_code == 400
    spaced = await client.put(url, json=kept | {"text": "  Keep   the receipt  "})
    assert spaced.status_code == 201 and spaced.json() == kept
    # A truncation that lands on a word separator must also survive a second normalization.
    capped = await client.patch(url, json={"text": "x" * 499 + " more"})
    assert capped.json()["text"] == "x" * 499
    assert (await client.delete(url)).status_code == 200
    assert (await client.put(url, json=capped.json())).json() == capped.json()
