"""Copies of files between the computer a task works on and the conversation's working folder."""

import posixpath
from dataclasses import replace
from typing import Annotated

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool, tool
from pydantic import Field

from computer_use.desktop.executor import ActionResult, Executor
from computer_use.desktop.files import ComputerFiles, CopyFailed, stopped
from computer_use.sandbox import CodeRunner, CodeRunnerError
from computer_use.tools.common import CallId
from computer_use.tools.desktop import reply

MAX_COPY_FILES = 100  # that one copy call moves


def megabytes(count: int) -> str:
    return f"{count / 2**20:.1f} MB"


def within(files: list[tuple[int, str]], most: int) -> None:
    """CopyFailed unless a call takes these (bytes, name): some, no more than MAX_COPY_FILES or `most` bytes in all."""
    limit = megabytes(most)
    if not files:
        raise stopped("there are no files there.")
    if len(files) > MAX_COPY_FILES:
        raise stopped(f"that is more than {MAX_COPY_FILES} files; a call takes up to {MAX_COPY_FILES} files, {limit} in all.")
    total = sum(size for size, _ in files)
    if total > most and len(files) == 1:
        raise stopped(f"{files[0][1]} is {megabytes(total)}; a call takes up to {limit}.")
    if total > most:
        size, largest = max(files)
        raise stopped(f"they are {len(files)} files, {megabytes(total)} in all, the largest {largest} "
                      f"({megabytes(size)}); a call takes up to {limit}.")


def told(done: list[str], total: int, where: str) -> str:
    """What a copy of several files says: how many, how much, and where each is."""
    files = "1 file" if len(done) == 1 else f"{len(done)} files"
    return f"Copied {files} ({megabytes(total)}) to {where}:\n" + "\n".join(done)


async def to_copy(runner: CodeRunner, thread: str, paths: list[str]) -> tuple[list[tuple[int, str, str]], bool]:
    """The files a copy onto the computer takes from the working folder, each as (bytes, its path there, its name
    beneath where they go), and whether they are one file that was named itself. CopyFailed when a path names
    nothing there or the folder cannot be read."""
    chosen, one = [], False
    for path in paths:
        try:
            is_folder, found = await runner.listing(thread, path, MAX_COPY_FILES + 1)
        except FileNotFoundError:
            raise stopped(f"there is no {path} in the working folder.") from None
        except ValueError as refused:
            raise stopped(f"{refused}.") from None
        except CodeRunnerError as error:
            raise stopped(f"the working folder could not be used: {error}") from None
        # A folder keeps its own name, one that starts with a dot too; the working folder itself (".") has
        # none, so what it holds goes straight under `to`.
        inside = posixpath.normpath(path)
        top = "" if inside == "." else posixpath.basename(inside)
        for name, size in found:
            chosen.append((size, posixpath.normpath(posixpath.join(inside, name)), posixpath.join(top, name))
                          if is_folder else (size, path, name))
        one = len(paths) == 1 and not is_folder
        if len(chosen) > MAX_COPY_FILES:
            break
    return chosen, one


async def copy_targets(files: ComputerFiles, runner: CodeRunner, thread: str, paths: list[str], to: str) -> list[str] | None:
    """Where on the computer a copy from the working folder would write, as its tool places them; None when that cannot
    be told now."""
    try:
        chosen, one = await to_copy(runner, thread, paths)
    except CopyFailed:
        return None
    return [to if one else files.beneath(to, name) for _, _, name in chosen]


def file_tools(files: ComputerFiles, executor: Executor, runner: CodeRunner, thread: str, source: str) -> list[BaseTool]:
    """Copies of files between the computer's `files` and the conversation's folder on the code runner, which the main
    agent's code tools work in. `source`: the task's log, which the folder keeps the files under."""
    folder = f"/workspace/{thread}"
    limit = megabytes(files.most())

    def partly(failed: CopyFailed, done: list[str]) -> ActionResult:
        """The failure, with the files copied before it: they stay where they were put."""
        if not done:
            return failed.result
        return replace(failed.result, text=f"{failed.result.text}\nCopied before that:\n" + "\n".join(done))

    @tool(description=(
        "Copy files from this computer into the conversation's working folder: a folder outside this computer, where "
        "the main agent runs code on files and from which the user can download them. A folder is copied with every "
        f"file beneath it, hidden ones too, under its own name. Takes up to {MAX_COPY_FILES} files a call, {limit} in "
        "all, and copies none when they are more. Returns each copy's path in the folder."
    ))
    async def copy_to_folder(
        paths: Annotated[list[str], Field(min_length=1, max_length=MAX_COPY_FILES, description=(
            f"Files and folders on this computer; from the user's {files.home} when relative."
        ))],
        to: Annotated[str | None, Field(description=(
            "For one file, its path in the working folder; for several or a folder, the folder there they go under. "
            "Omitted, each keeps its own name at the top of the working folder."
        ))] = None,
        *,
        call_id: CallId,
    ) -> ToolMessage:
        done: list[str] = []
        try:
            found = await files.listed(paths, MAX_COPY_FILES + 1)
            within([(size, full) for size, _, full in found], files.most())
            one = len(paths) == 1 and len(found) == 1 and "/" not in found[0][1]
            names = [to if one and to else posixpath.join(to or "", name) for _, name, _ in found]
            if len(set(names)) < len(names):
                raise stopped("two of them have the same name and would land on one path; copy them in separate calls.")
            for (size, _, full), name in zip(found, names):
                data = await files.fetched(full, size)
                try:
                    await runner.put(thread, name, data, source)
                except ValueError as refused:
                    raise stopped(f"{refused}.") from None
                except CodeRunnerError as error:
                    raise stopped(f"the working folder could not be used: {error}") from None
                done.append(name if name.startswith("/") else posixpath.join(folder, name))
            if one:
                size, _, full = found[0]
                result = ActionResult(True, f"Copied {full} ({megabytes(size)}) to {done[0]} in the working folder.")
            else:
                result = ActionResult(True, told(done, sum(size for size, _, _ in found), "the working folder"))
        except CopyFailed as failed:
            result = partly(failed, done)
        finally:
            executor.acted_unshown()
        return reply(result, call_id, "copy_to_folder")

    @tool(description=(
        "Copy files from the conversation's working folder onto this computer, replacing any file at the same path and "
        "making folders that are missing. A folder is copied with every file beneath it, under its own name. Takes up "
        f"to {MAX_COPY_FILES} files a call, {limit} in all, and copies none when they are more. Returns each copy's "
        "full path on this computer."
    ))
    async def copy_from_folder(
        paths: Annotated[list[str], Field(min_length=1, max_length=MAX_COPY_FILES, description=(
            "Files and folders in the working folder."
        ))],
        to: Annotated[str, Field(min_length=1, description=(
            "For one file, where it goes on this computer, with its file name; for several or a folder, the folder "
            f"here they go under. From the user's {files.home} when relative."
        ))],
        *,
        call_id: CallId,
    ) -> ToolMessage:
        done: list[str] = []
        try:
            chosen, one = await to_copy(runner, thread, paths)
            within([(size, path) for size, path, _ in chosen], files.most())
            names = [name for _, _, name in chosen]
            if len(set(names)) < len(names):
                raise stopped("two of them have the same name and would land on one path; copy them in separate calls.")
            for size, path, name in chosen:
                try:
                    data = await runner.read(thread, path)
                except FileNotFoundError:
                    raise stopped(f"there is no {path} in the working folder.") from None
                except ValueError as refused:
                    raise stopped(f"{refused}.") from None
                except CodeRunnerError as error:
                    raise stopped(f"the working folder could not be used: {error}") from None
                if len(data) > files.most():  # it grew since it was listed
                    raise stopped(f"{path} is {megabytes(len(data))}; a call takes up to {megabytes(files.most())}.")
                done.append(await files.stored(to if one else files.beneath(to, name), data))
            if one:
                size, path, _ = chosen[0]
                result = ActionResult(True, f"Copied {path} ({megabytes(size)}) to {done[0]} on this computer.")
            else:
                result = ActionResult(True, told(done, sum(size for size, _, _ in chosen), "this computer"))
        except CopyFailed as failed:
            result = partly(failed, done)
        finally:
            executor.acted_unshown()
        return reply(result, call_id, "copy_from_folder")

    return [copy_to_folder, copy_from_folder]
