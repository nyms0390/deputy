"""Memories as files: data/users/<user>/memory/<id>.md, the rule as the body under a header of its other fields, one
JSON value a line, so a person can read and fix one by hand."""

import asyncio
import fcntl
import json
import time
from collections.abc import Callable
from dataclasses import asdict, fields, replace
from pathlib import Path

from computer_use.files.local import atomic_write
from computer_use.memory import MEMORY_ID, Memory, Source, updated_fields
from computer_use.users import user_id

HEADER = [each.name for each in fields(Memory) if each.name != "text"]


def write(memory: Memory) -> str:
    values = asdict(memory)
    head = "\n".join(f"{name}: {json.dumps(values[name], ensure_ascii=False)}" for name in HEADER)
    return f"---\n{head}\n---\n{memory.text}\n"


def read(text: str) -> Memory:
    _, head, body = text.split("---\n", 2)
    values = {}
    for line in head.splitlines():
        name, value = line.split(": ", 1)
        values[name] = json.loads(value)
    values["source"] = Source(**values["source"])
    return Memory(text=body.rstrip("\n"), **values)


def _load(path: Path) -> Memory | None:
    try:
        return read(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _save(path: Path, memory: Memory) -> None:
    atomic_write(path, write(memory).encode("utf-8"))


def _locked[T](folder: Path, change: Callable[[], T]) -> T:
    """Serialize a user's edits, including reset. Only save creates a missing collection."""
    with (folder / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return change()


class FileMemoryStore:
    def __init__(self, data_dir: Path):
        self.users = data_dir / "users"

    def _folder(self, user: str) -> Path:
        return self.users / user_id(user) / "memory"

    def _path(self, user: str, id: str) -> Path | None:
        return self._folder(user) / f"{id}.md" if MEMORY_ID.fullmatch(id) else None

    async def list(self, user: str) -> list[Memory]:
        folder = self._folder(user)
        memories = (memory for path in folder.glob("*.md") if (memory := _load(path)) is not None)
        return sorted(memories, key=lambda memory: memory.created)

    async def get(self, user: str, id: str) -> Memory | None:
        path = self._path(user, id)
        return _load(path) if path else None

    async def save(self, memory: Memory) -> None:
        path = self._path(memory.user, memory.id)
        if path is None:
            raise ValueError(f"not a memory id: {memory.id!r}")
        path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(_locked, path.parent, lambda: _save(path, memory))

    async def update(self, user: str, id: str, *, source: Source | None = None,
                     project: str | None = None, **fields: str) -> Memory | None:
        path = self._path(user, id)
        if path is None or not path.exists():
            return None

        def edit() -> Memory | None:
            memory = _load(path)
            if memory is None:
                return None
            changed = replace(memory, **updated_fields(fields, source, project))
            _save(path, changed)
            return changed

        return await asyncio.to_thread(_locked, path.parent, edit)

    async def delete(self, user: str, id: str) -> bool:
        path = self._path(user, id)
        if path is None or not path.exists():
            return False

        def erase() -> bool:
            try:
                path.unlink()
            except FileNotFoundError:
                return False
            return True

        return await asyncio.to_thread(_locked, path.parent, erase)

    async def reset(self, user: str) -> int:
        folder = self._folder(user)
        if not folder.is_dir():
            return 0

        def erase() -> int:
            paths = list(folder.glob("*.md"))
            for path in paths:
                path.unlink()
            return len(paths)

        return await asyncio.to_thread(_locked, folder, erase)

    async def used(self, user: str, ids: list[str]) -> None:
        if not ids:
            return
        folder = self._folder(user)
        if not folder.is_dir():
            return

        def count() -> None:
            now = time.time()
            for id in ids:
                path = self._path(user, id)
                if path is not None and (memory := _load(path)) is not None:
                    _save(path, replace(memory, uses=memory.uses + 1, last_used=now))

        await asyncio.to_thread(_locked, folder, count)
