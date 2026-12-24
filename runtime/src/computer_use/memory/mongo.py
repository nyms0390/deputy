"""Memories in MongoDB, one document each, unique by (user, id) so users never collide."""

from dataclasses import asdict

from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from computer_use.memory import (
    MEMORY_ID, OLD_FIELDS, Memory, MemoryStore, Source, from_record, updated_fields,
)
from computer_use.users import user_id

NO_ID = {"_id": 0}
# Unique keys first; storage.mongo.connect makes them.
INDEXES = {"memories": [(["user", "id"], {"unique": True}), (["user", "created"], {})]}


class MongoMemoryStore(MemoryStore):
    def __init__(self, database: AsyncDatabase):
        super().__init__()
        self.memories = database.memories

    async def list(self, user: str) -> list[Memory]:
        return [from_record(doc) async for doc in self.memories.find(_of(user), NO_ID).sort("created")]

    async def get(self, user: str, id: str) -> Memory | None:
        found = await self.memories.find_one(_of(user, id=id), NO_ID)
        return from_record(found) if found else None

    async def save(self, memory: Memory) -> None:
        if not MEMORY_ID.fullmatch(memory.id):
            raise ValueError(f"not a memory id: {memory.id!r}")
        await self.memories.replace_one(_of(memory.user, id=memory.id), asdict(memory), upsert=True)

    async def update(self, user: str, id: str, text: str, *, source: Source | None = None,
                     project: str | None = None) -> Memory | None:
        changes = updated_fields(text, source, project)
        if source is not None:
            changes["source"] = asdict(source)
        found = await self.memories.find_one_and_update(
            _of(user, id=id),
            {"$set": changes, "$unset": dict.fromkeys(OLD_FIELDS, "")},
            NO_ID, return_document=ReturnDocument.AFTER,
        )
        return from_record(found) if found else None

    async def delete(self, user: str, id: str) -> bool:
        return (await self.memories.delete_one(_of(user, id=id))).deleted_count == 1

    async def reset(self, user: str) -> int:
        return (await self.memories.delete_many(_of(user))).deleted_count


def _of(user: str, **fields) -> dict:
    """A query for a user's memories; ValueError for a malformed id."""
    return {"user": user_id(user), **fields}
