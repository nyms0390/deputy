from collections.abc import Callable
from dataclasses import asdict

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from computer_use.memory import BUDGET, MemoryFull, MemoryStore, NoMemory, from_record, memory_text
from computer_use.routes import body


def text_of(data: dict) -> str:
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        raise HTTPException(400, "text must be nonempty text")
    return memory_text(text)


def memory_routes(store: MemoryStore, me: Callable[[Request], str]) -> list[Route]:
    """Another user's memory is as missing as one never written."""

    async def listed(request: Request) -> JSONResponse:
        memories = [asdict(memory) for memory in await store.list(me(request))]
        return JSONResponse({"memories": memories, "budget": BUDGET})

    async def change(request: Request) -> JSONResponse:
        text = text_of(await body(request))
        try:
            changed = await store.edit(me(request), request.path_params["id"], text)
        except NoMemory:
            raise HTTPException(404, "no such memory") from None
        except MemoryFull as error:
            raise HTTPException(409, str(error)) from None
        return JSONResponse(asdict(changed))

    async def put_back(request: Request) -> JSONResponse:
        """Puts a memory forgotten a moment ago back under its id (the page's undo), whatever the budget."""
        data = await body(request)
        text = text_of(data)
        try:
            memory = from_record({**data, "text": text, "id": request.path_params["id"], "user": me(request)})
        except (KeyError, TypeError) as error:
            raise HTTPException(400, f"not a memory: {error}") from error
        if not (memory.project is None or isinstance(memory.project, str)):
            raise HTTPException(400, "not a memory")
        try:
            await store.save(memory)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return JSONResponse(asdict(memory), 201)

    async def forget(request: Request) -> JSONResponse:
        if not await store.delete(me(request), request.path_params["id"]):
            raise HTTPException(404, "no such memory")
        return JSONResponse({"deleted": request.path_params["id"]})

    async def forget_all(request: Request) -> JSONResponse:
        return JSONResponse({"deleted": await store.reset(me(request))})

    return [
        Route("/api/memory", listed),
        Route("/api/memory", forget_all, methods=["DELETE"]),
        Route("/api/memory/{id}", change, methods=["PATCH"]),
        Route("/api/memory/{id}", put_back, methods=["PUT"]),
        Route("/api/memory/{id}", forget, methods=["DELETE"]),
    ]
