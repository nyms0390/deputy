"""Which files a step deletes or overwrites were made during the work, as the Windows Tools host tells auto review. The
commands were run on Windows Server 2025 (PowerShell 5.1); here the host's answers stand in."""

import asyncio
import time

import pytest
from langchain_core.messages import AIMessage

import computer_use.agent.computer_agent as computer_agent
from computer_use.config import RunChoices
from computer_use.native import HostError
from computer_use.native.ages import FileAges
from computer_use.native.lease import Lease
from conftest import control_file, logged, run_turn, tool_call, use_script
from test_review import ReviewerModel, answer

pytestmark = pytest.mark.usefixtures("fast_polls")

DESK = "C:\\Users\\me\\Desktop\\"
FRONT = 1049062


class Host:
    """A host with `ages` (seconds) by path, of which `selected` are selected in the window in front."""

    def __init__(self, ages: dict[str, float], selected=(), front: int | None = FRONT, answer: dict | None = None):
        self.ages, self.selected, self.front, self.answer = ages, selected, front, answer or {}
        self.commands: list[str] = []

    async def call(self, method, target=None, args=None, *, timeout=5):
        if method == "screen.windows":
            return {"screen": {"width": 1280, "height": 720}, "front": self.front, "focus": None, "menu": None, "windows": []}
        if method != "exec.run":
            return {"target": {"controlEpoch": 1}, "capabilities": ["screen.windows"]}
        self.commands.append(command := args["command"])
        if "Shell.Application" in command:
            assert f"-eq {FRONT} " in command
            # Explorer names a file without the extension it hides.
            output = "\r\n".join(f"{path.rpartition(chr(92))[2].removesuffix('.txt')}|{path}" for path in self.selected)
        else:
            asked = [age for path, age in self.ages.items() if f"'{path}'" in command]
            output = str(int(max(asked) * 1000))
        return {"state": "succeeded", "exitCode": 0, "error": None, "output": output + "\r\n"} | self.answer

    async def tools(self, *, timeout=5):
        return []


async def oldest(host, control, targets, written=(), pointed=True):
    lease = Lease(host, control)
    await lease.step()
    return await FileAges(lease).oldest(targets, written, pointed)


@pytest.mark.parametrize("shown", ["a.txt", "a"])
async def test_a_name_on_the_screen_is_the_file_selected_in_the_window_in_front(control, shown):
    assert await oldest(Host({DESK + "a.txt": 40}, [DESK + "a.txt"]), control, [shown]) == 40


async def test_all_that_is_selected_counts_though_the_reviewer_names_one(control):
    host = Host({DESK + "a.txt": 40, DESK + "old.txt": 9000}, [DESK + "a.txt", DESK + "old.txt"])

    assert await oldest(host, control, ["a.txt"]) == 9000


async def test_a_full_path_counts_only_where_the_steps_own_arguments_hold_it(control):
    host = Host({DESK + "a.txt": 40})

    assert await oldest(host, control, [DESK + "a.txt"], [f"Set-Content '{DESK}a.txt' 95"]) == 40
    for written in ([], ["Set-Content $env:USERPROFILE\\Desktop\\a.txt 95"], [f"Remove-Item {DESK}a.txt.bak"]):
        assert await oldest(host, control, [DESK + "a.txt"], written) is None
    assert await oldest(host, control, [DESK + "a.txt", "b.txt"], [DESK + "a.txt b.txt"]) is None


@pytest.mark.parametrize("written", ["Remove-Item $env:USERPROFILE\\Documents\\a.txt", "Remove-Item C:\\old\\a.txt"])
async def test_a_command_acts_on_no_selection_though_a_new_file_of_that_name_is_selected(control, written):
    host = Host({DESK + "a.txt": 40}, [DESK + "a.txt"])

    assert await oldest(host, control, ["a.txt"], [written], pointed=False) is None


@pytest.mark.parametrize("host", [
    Host({DESK + "a.txt": 40}),  # nothing selected
    Host({DESK + "a.txt": 40}, [DESK + "b.txt"]),
    Host({DESK + "a.txt": 40}, [DESK + "a.txt"], front=None),
    Host({DESK + "a.txt": 40}, [DESK + "a.txt"], answer={"state": "failed", "exitCode": 1}),  # a throw: a link, say
    Host({DESK + "a.txt": -5}, [DESK + "a.txt"]),  # the computer's clock was set back
])
async def test_what_the_computer_cannot_tell_has_no_age(control, host):
    assert await oldest(host, control, ["a.txt"]) is None


async def test_nothing_is_asked_of_the_computer_while_the_user_has_it(control):
    host = Host({DESK + "a.txt": 40}, [DESK + "a.txt"])
    control.write("user")

    assert await oldest(host, control, ["a.txt"]) is None and host.commands == []


async def test_a_host_that_stops_answering_leaves_the_age_unknown(control):
    host = Host({DESK + "a.txt": 40}, [DESK + "a.txt"])
    lease = Lease(host, control)
    await lease.step()

    async def gone(*args, **kwargs):
        raise HostError("unreachable", "no answer", sent=True)

    host.call = gone
    assert await FileAges(lease).oldest(["a.txt"], [], True) is None


KEY = ("key", {"text": "Delete"})
COMMAND = ("run_command", {"command": "Remove-Item $env:USERPROFILE\\Documents\\a.txt"})


@pytest.mark.parametrize("step, age, returned, ran", [
    (KEY, 0, False, True),  # made just now
    (KEY, 3600, False, False),  # there before the user's message
    (KEY, 1, True, False),  # made while the user had the desktop, who gave it back since
    (COMMAND, 0, False, False),  # the new file is only selected: the command deletes another of its name
])
async def test_in_a_run_a_step_may_delete_only_what_the_work_made(
    settings, computer, monkeypatch, step, age, returned, ran
):
    real = computer_agent.review_step

    async def review_step(model, *args):
        if returned:
            control_file(settings).write("agent")
        await asyncio.sleep(0.05)
        said = answer(targets=["a.txt"], destroys=True, asks="step", asked="Open a.txt")
        return await real(ReviewerModel(said), *args)

    monkeypatch.setattr(computer_agent, "review_step", review_step)
    use_script(monkeypatch, [
        AIMessage(content="", tool_calls=[
            tool_call("c1", step[0], **step[1], needs_confirmation=True, consequence="Delete a.txt")]),
        AIMessage(content="Done."),
    ])
    host = Host({DESK + "a.txt": age}, [DESK + "a.txt"])
    began = time.time()

    result = await asyncio.wait_for(run_turn(
        settings, "Open a.txt", max_steps=5, computer=computer, choices=RunChoices(approvals="report"),
        windows=Lease(host, control_file(settings))), 20)

    assert time.time() - began < 3600
    assert computer.calls == ([("press", [["delete"]])] if ran else [])
    assert not any("Remove-Item" in command for command in host.commands)
    assert logged(result, "review")[0]["rule"] == (None if ran else "not_made_here")
