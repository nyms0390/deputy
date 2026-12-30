"""The code runner over HTTP, normally on the shared Unix socket of the code-runner container."""

import asyncio
import time

import httpx

from computer_use.sandbox import CodeRunnerError, Reference, RunOutput, Status

# How long a status read stands, so the settings page, which asks every second or two, does not ask the runner as often.
STATUS_SECONDS = 30.0
# How long to wait for the runner to answer anything but a command, which waits as long as the command may run.
REQUEST_SECONDS = 10.0


class HttpCodeRunner:
    def __init__(self, url: str, transport: httpx.AsyncBaseTransport | None = None):
        self.url = url
        base = url
        if url.startswith("unix://"):
            base = "http://code-runner"
            transport = transport or httpx.AsyncHTTPTransport(uds=url.removeprefix("unix://"))
        self._client = httpx.AsyncClient(base_url=base, transport=transport, timeout=REQUEST_SECONDS)
        self._status: tuple[float, Status] | None = None
        self._probe: asyncio.Future[Status] | None = None  # the status read under way, shared by all who ask meanwhile

    async def status(self) -> Status:
        if self._status is not None and time.monotonic() - self._status[0] < STATUS_SECONDS:
            return self._status[1]
        if self._probe is None or self._probe.done():
            self._probe = asyncio.ensure_future(self._read_status())
        return await asyncio.shield(self._probe)

    async def _read_status(self) -> Status:
        try:
            await self._request("GET", "/status")
            status = Status(True, "Code runner: connected")
        except CodeRunnerError as error:
            status = Status(False, f"Code runner: not reachable at {self.url} ({error})")
        self._status = (time.monotonic(), status)
        return status

    async def run(self, thread: str, task: str, script: str, seconds: float, project: str = "") -> RunOutput:
        """Run a script for a task with bash in the conversation's folder. A task stopped meanwhile stops its command
        too, and only its own."""
        try:
            body = await self._request(
                "POST", "/run", {"thread": thread, "task": task, "script": script, "seconds": seconds, "project": project},
                timeout=seconds + REQUEST_SECONDS,
            )
        except asyncio.CancelledError:
            await asyncio.shield(self.stop(task))
            raise
        return RunOutput(body["code"], body["output"], body["cut"])

    async def reference(self, project: str) -> Reference | None:
        body = await self._request("GET", "/reference", params={"project": project})
        texts = tuple((each["name"], each["version"]) for each in body["texts"])
        return Reference(body["folder"], texts) if texts else None

    async def write(self, thread: str, path: str, content: str) -> str:
        body = await self._request("POST", "/write", {"thread": thread, "path": path, "content": content})
        return f"Wrote {body['path']} ({body['bytes']} bytes)."

    async def has(self, thread: str, path: str, source: str | None = None) -> bool:
        try:
            response = await self._client.head("/files", params={"thread": thread, "path": path,
                                                               **({"source": source} if source else {})})
        except httpx.HTTPError as error:
            raise CodeRunnerError(f"{type(error).__name__}: {error}") from error
        return response.status_code == 200

    async def put(self, thread: str, path: str, data: bytes, source: str | None = None) -> bool:
        params = {"thread": thread, "path": path, **({"source": source} if source else {})}
        return (await self._request("PUT", "/files", params=params, content=data))["written"]

    async def stop(self, task: str) -> None:
        try:
            await self._request("POST", "/stop", {"task": task})
        except CodeRunnerError:  # nothing more to do: it stops itself once the command's time is up
            pass

    async def delete(self, thread: str) -> None:
        await self._request("POST", "/delete", {"thread": thread})

    async def read(self, thread: str, path: str) -> bytes:
        try:
            response = await self._client.get("/files", params={"thread": thread, "path": path})
        except httpx.HTTPError as error:
            raise CodeRunnerError(f"{type(error).__name__}: {error}") from error
        if response.status_code == 404:
            raise FileNotFoundError(path)
        if response.status_code == 400:
            raise ValueError(response.json().get("error", "refused"))
        if response.status_code != 200:
            raise CodeRunnerError(f"HTTP {response.status_code}: {response.text[:200]}")
        return response.content

    async def listing(self, thread: str, path: str, limit: int) -> tuple[bool, list[tuple[str, int]]]:
        try:
            response = await self._client.get("/files/list", params={"thread": thread, "path": path, "limit": limit})
        except httpx.HTTPError as error:
            raise CodeRunnerError(f"{type(error).__name__}: {error}") from error
        if response.status_code == 404:
            raise FileNotFoundError(path)
        if response.status_code == 400:
            raise ValueError(response.json().get("error", "refused"))
        if response.status_code != 200:
            raise CodeRunnerError(f"HTTP {response.status_code}: {response.text[:200]}")
        found = response.json()
        return bool(found["folder"]), [(file["path"], int(file["bytes"])) for file in found["files"]]

    async def close(self) -> None:
        await self._client.aclose()

    async def _request(
        self, method: str, path: str, body: dict | None = None, timeout: float | None = None,
        params: dict | None = None, content: bytes | None = None,
    ) -> dict:
        try:
            response = await self._client.request(
                method, path, json=body, params=params, content=content, timeout=timeout or REQUEST_SECONDS,
            )
        except httpx.HTTPError as error:
            raise CodeRunnerError(f"{type(error).__name__}: {error}") from error
        if response.status_code == 400:
            raise ValueError(response.json().get("error", "refused"))
        if response.status_code != 200:
            raise CodeRunnerError(f"HTTP {response.status_code}: {response.text[:200]}")
        return response.json()

