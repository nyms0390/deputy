"""Code runner contract: a sandbox where the main agent's commands and files go, apart from the runtime.

HttpCodeRunner (sandbox.http) talks to the code-runner container over its Unix socket; another sandbox plugs in here."""

from dataclasses import dataclass
from typing import Protocol


# Where uploaded files are staged inside a conversation's workspace.
ATTACHMENTS_DIR = "attachments"


class CodeRunnerError(RuntimeError):
    """The code runner could not be reached, or failed."""


@dataclass(frozen=True)
class Reference:
    """The reference texts a project's commands can read and not change."""

    folder: str  # as its commands see it
    texts: tuple[tuple[str, str], ...]  # each one's folder there, and which edition it is, in the deployment's words


@dataclass(frozen=True)
class Status:
    connected: bool
    detail: str = ""


@dataclass(frozen=True)
class RunOutput:
    code: int | None  # the exit code; None when the command was stopped after its time
    text: str  # what it printed, stdout and stderr together, its middle cut when long
    cut: int  # how many bytes were cut


class CodeRunner(Protocol):
    """Each conversation (`thread`) has its own working folder in the sandbox, which its tasks share; each task runs
    its commands on its own, one at a time, so tasks of one conversation run side by side. Refused requests raise
    ValueError; connection or server failures raise CodeRunnerError and end the task. File paths may be relative
    or absolute within the conversation's folder. An attachment's `source` is
    its run id (ordered by time): has/put preserve a file from that run or a later one, including the agent's edits."""

    async def status(self) -> Status: ...
    # A script, with bash. `project`: the name of the conversation's project, whose reference texts it can read.
    async def run(self, thread: str, task: str, script: str, seconds: float, project: str = "") -> RunOutput: ...
    async def reference(self, project: str) -> Reference | None: ...  # of the project by this name; None without texts
    async def write(self, thread: str, path: str, content: str) -> str: ...  # a file in the working folder
    async def has(self, thread: str, path: str, source: str | None = None) -> bool: ...  # from this run or a later one
    async def put(self, thread: str, path: str, data: bytes, source: str | None = None) -> bool: ...  # whether written
    async def read(self, thread: str, path: str) -> bytes: ...  # FileNotFoundError when missing
    # Whether the path is a folder, and its files' (path, bytes): the file itself by its name, or up to `limit` of those
    # beneath the folder by their paths from it. FileNotFoundError when missing.
    async def listing(self, thread: str, path: str, limit: int) -> tuple[bool, list[tuple[str, int]]]: ...
    async def stop(self, task: str) -> None: ...  # the task's command running, if any
    async def delete(self, thread: str) -> None: ...  # the conversation's working folder and its files, if any
    async def close(self) -> None: ...
