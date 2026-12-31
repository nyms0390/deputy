"""Commands and browser tools on Windows through the Windows Tools host: the transport, the lease and what the
model is told."""

import asyncio
import base64
import hashlib
import re
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from computer_use.adapters import build_desktops
from computer_use.storage.desktops import Secrets
from computer_use.computers import Status
from computer_use.config import RunChoices
from computer_use.native import HostError
from computer_use.desktop.screen import capture
from computer_use.desktop.browser import page_report
from computer_use.desktop.commands import MAX_OUTPUT_CHARACTERS, PROGRAM_SECONDS, report
from computer_use.native.execution import Commands
from computer_use.native import lease as leases
from computer_use.native.lease import Lease
from computer_use.native.mcp import Connection, McpChannel, check_certificate
from computer_use.desktop.files import MAX_COPY_BYTES
from computer_use.native.files import MAX_PIECED_BYTES, READ_BYTES, WRITE_BYTES, WindowsFiles
from computer_use.tools.files import file_tools
from computer_use.tools.commands import command_tools
from computer_use.tools.browser import CHROME, RETURNS, SNAPSHOT, browser_tools

from conftest import approval_file
from conftest import reviews, run_turn, use_reviewer, use_script

TARGET = {"environmentGeneration": "g", "hostInstance": "h", "sessionId": 1, "controlEpoch": 1}
RAN = {"state": "succeeded", "exitCode": 0, "error": None, "durationMs": 340, "output": "22\r\n", "outputTruncated": False}
PAGE = {"content": [{"type": "text", "text": "Successfully clicked on the element"}]}
FORM = {"type": "object", "properties": {"pageId": {"type": "number"}, "uid": {"type": "string"},
        "includeSnapshot": {"type": "boolean"}, "filePath": {"type": "string"}}, "required": ["pageId", "uid"]}
LISTED = [
    {"name": "windows_exec_run", "inputSchema": {"type": "object"}},
    {"name": "browser_click", "description": "Clicks on the provided element", "inputSchema": FORM},
    {"name": "browser_take_snapshot", "description": "Take a text snapshot", "inputSchema": FORM},
    {"name": "browser_take_screenshot", "description": "Take a screenshot", "inputSchema": FORM},
]


class Host:
    """A host that answers calls as the real one does, and remembers them."""

    def __init__(self):
        self.calls: list[tuple[str, dict | None, dict | None]] = []
        self.fail: HostError | None = None
        self.result = RAN
        self.listed = LISTED[:1]
        self.capabilities = ["describe", "exec.run"]  # as a host before it had the file calls

    async def call(self, method, target=None, args=None, *, timeout=5):
        self.calls.append((method, target, args))
        if self.fail:
            raise self.fail
        if method == "exec.run":
            return self.result
        return {"target": TARGET, "controlOwner": "human" if method == "control.takeover" else "agent",
                "capabilities": self.capabilities}

    async def call_tool(self, name, target, args, *, timeout):
        self.calls.append((name, target, args))
        if self.fail:
            raise self.fail
        return PAGE

    async def tools(self, *, timeout=5):
        self.calls.append(("tools/list", None, None))
        return self.listed

    def sent(self) -> list[str]:
        return [method for method, _, _ in self.calls]


TOKEN, FINGERPRINT = "ab" * 32, hashlib.sha256(b"the host's certificate").hexdigest()
URL = f"https://{TOKEN}@127.0.0.1:8767/{FINGERPRINT.upper()}"


def test_one_url_says_where_the_host_is_its_token_and_its_certificate():
    assert Connection.from_url(URL) == Connection("127.0.0.1", 8767, TOKEN, FINGERPRINT)
    assert Connection.from_url(f"https://{TOKEN}@windows.example/{FINGERPRINT}").port == 8767
    for wrong in (f"https://127.0.0.1/{FINGERPRINT}", f"https://{TOKEN}@127.0.0.1", f"http://{TOKEN}@127.0.0.1/{FINGERPRINT}"):
        with pytest.raises(ValueError, match="Windows Tools URL"):
            Connection.from_url(wrong)


def test_only_the_certificate_the_url_names_is_trusted():
    connection = Connection.from_url(URL)
    check_certificate(connection, b"the host's certificate")
    with pytest.raises(HostError) as refused:
        check_certificate(connection, b"another certificate")
    assert refused.value.code == "certificate_changed" and not refused.value.sent


def test_a_desktop_has_windows_tools_only_with_a_url_and_they_write_nothing(settings, control):
    tools = build_desktops(settings, None).build_tools
    assert tools(Secrets("", URL), control) is not None
    assert tools(Secrets("", ""), control) is None
    assert not list(settings.data_dir.glob("windows-tools*"))


async def test_a_tool_call_names_the_session_it_is_for_and_the_lease_goes_beside_mcp():
    posted = []

    def post(path, body, timeout):
        posted.append((path, body))
        if path == "/connector/control":
            return {"id": body["id"], "result": {"target": TARGET}, "error": None}
        if body["method"] == "tools/call":
            return {"id": body["id"], "result": {"structuredContent": {"id": "x", "result": RAN, "error": None}}}
        return {"id": body.get("id"), "result": {"protocolVersion": "2025-11-25"}}

    channel = McpChannel(post)
    assert await channel.call("control.resume", TARGET) == {"target": TARGET}
    assert await channel.call("exec.run", TARGET, {"command": "hostname"}) == RAN
    await channel.call("exec.run", TARGET, {"command": "hostname"})
    paths = [path for path, _ in posted]
    assert paths == ["/connector/control", "/mcp", "/mcp", "/mcp", "/mcp"]  # one handshake, then the calls
    control, _, _, call, _ = (body for _, body in posted)
    assert control["method"] == "control.resume" and control["target"] == TARGET and control["args"] == {}
    assert call["params"] == {
        "name": "windows_exec_run", "arguments": {"command": "hostname"}, "_meta": {"windows-tools/target": TARGET},
    }


async def test_a_refusal_says_whether_the_call_could_have_run():
    def post(path, body, timeout):
        if body.get("method") != "tools/call":
            return {"id": body.get("id"), "result": {}}
        return {"id": body["id"], "result": {"structuredContent": {"id": "x", "result": None, "error": error}}}

    channel = McpChannel(post)
    error = {"code": "control_required", "message": "Acquire the lease.", "delivery": "not_sent"}
    with pytest.raises(HostError) as refused:
        await channel.call("exec.run", TARGET, {"command": "x"})
    assert refused.value.code == "control_required" and not refused.value.sent
    error = {"code": "internal_error", "message": "Unknown.", "delivery": "unknown"}
    with pytest.raises(HostError) as unknown:
        await channel.call("exec.run", TARGET, {"command": "x"})
    assert unknown.value.sent


async def test_a_failed_handshake_ran_nothing():
    def post(path, body, timeout):
        raise HostError("no_reply", "The host did not reply.")

    with pytest.raises(HostError) as failed:
        await McpChannel(post).call("exec.run", TARGET, {"command": "x"})
    assert not failed.value.sent


async def test_the_lease_is_held_while_the_agent_has_the_desktop_and_only_then(control):
    host = Host()
    lease = Lease(host, control)
    control.write("user", "took over")
    await lease.step()
    assert host.calls == [] and lease.target is None and "user has control" in lease.problem

    control.write("agent", "returned")
    await lease.step()
    await lease.step()
    assert host.sent() == ["describe", "control.resume", "control.heartbeat"] and lease.target == TARGET

    control.write("user", "took over")
    await lease.step()
    assert host.sent()[-1] == "control.takeover" and lease.target is None


async def test_a_fault_keeps_who_has_the_desktop_and_the_lease_is_taken_again(control):
    host = Host()
    lease = Lease(host, control)
    control.write("agent", "returned")
    before = control.read()
    await lease.step()
    host.fail = HostError("unreachable", "The host did not answer.", sent=False)
    await lease.step()
    assert lease.target is None and lease.problem == "The host did not answer." and control.read() == before
    host.fail = None
    await lease.step()
    assert lease.target == TARGET and lease.problem == "" and control.read() == before
    await lease.close()
    assert host.sent()[-1] == "control.takeover"


async def test_the_status_says_whether_the_host_answers_checked_again_after_a_while(control, monkeypatch):
    host = Host()
    lease = Lease(host, control)
    host.fail = HostError("unreachable", "The host did not answer.", sent=False)
    assert await lease.status() == Status(False, "The host did not answer.")
    host.fail = None
    assert not (await lease.status()).connected and host.sent() == ["describe"]  # the last check holds a while
    monkeypatch.setattr(leases, "STATUS_SECONDS", 0)
    assert await lease.status() == Status(True)
    control.write("agent", "returned")
    await lease.step()
    host.calls.clear()
    assert await lease.status() == Status(True) and not host.calls  # a lease held says so itself


async def test_status_reads_asked_for_at_once_share_one_describe(control):
    # A host that takes seconds to answer, or never does, while the page asks every 1.5 s.
    host, answer = Host(), asyncio.Event()
    call = host.call

    async def slow(method, *args, **kwargs):
        await answer.wait()
        return await call(method, *args, **kwargs)

    host.call = slow
    lease = Lease(host, control)
    asked = [asyncio.create_task(lease.status()) for _ in range(3)]
    await asyncio.sleep(0)
    asked[0].cancel()  # a page that goes away does not stop the read the others wait for
    answer.set()
    assert await asyncio.wait_for(asyncio.gather(*asked[1:]), 1) == [Status(True)] * 2
    assert host.sent() == ["describe"]


def commands(host, control, executor) -> tuple[Commands, Lease]:
    lease = Lease(host, control)
    return Commands(lease, executor), lease


async def test_a_command_returns_how_it_ended_what_it_printed_and_the_screen(executor, control):
    host = Host()
    run, lease = commands(host, control, executor)
    await lease.step()
    result = await run.run("(Get-Content a.txt | Select-String example).Count", 30)
    assert result.ok and result.text.startswith("Exit code 0 after 0.3 s.\n22\n") and result.frame is not None
    assert host.calls[-1] == ("exec.run", TARGET, {"command": "(Get-Content a.txt | Select-String example).Count", "timeoutMs": 30000})


async def test_no_command_is_sent_without_the_lease_or_while_the_user_has_the_desktop(executor, control):
    host = Host()
    run, lease = commands(host, control, executor)
    waiting = await run.run("hostname", 30)
    assert not waiting.ok and "unavailable right now (not started yet)" in waiting.text
    await lease.step()
    control.write("user", "took over")
    held = await run.run("hostname", 30)
    assert not held.ok and "the user has control" in held.text
    assert "exec.run" not in host.sent()


async def test_a_lost_reply_is_told_as_unknown_and_a_refusal_as_not_executed(executor, control):
    host = Host()
    run, lease = commands(host, control, executor)
    await lease.step()
    host.fail = HostError("no_reply", "The host did not reply.")
    unknown = await run.run("Remove-Item a.txt", 30)
    assert unknown.ok and unknown.text.startswith("Outcome unknown: the command may have run") and unknown.frame is not None
    host.fail = HostError("desktop_busy", "An exec job owns this session.", sent=False)
    refused = await run.run("Remove-Item a.txt", 30)
    assert not refused.ok and refused.text == "Not executed: An exec job owns this session."
    assert host.sent().count("exec.run") == 2  # neither was sent again


async def test_an_approval_covers_one_command(executor, control):
    host = Host()
    run, lease = commands(host, control, executor)
    await lease.step()
    executor.approve_next()
    await run.run("hostname", 30)
    assert not executor.approved


def test_a_report_says_how_the_command_ended():
    assert report(RAN) == "Exit code 0 after 0.3 s.\n22"
    assert report(RAN | {"output": ""}) == "Exit code 0 after 0.3 s.\n(no output)"
    assert report(RAN | {"state": "failed", "exitCode": 7}).startswith("Exit code 7 after")
    assert report(RAN | {"state": "timed_out", "exitCode": 1, "durationMs": 30012}).startswith(
        "Stopped after 30.0 s: the command did not finish in time.")
    assert report(RAN | {"state": "cancelled", "exitCode": 1}).startswith("Stopped after 0.3 s: the desktop changed hands.")
    assert report(RAN | {"state": "failed", "exitCode": None, "error": "no such program"}).startswith(
        "The command could not be started: no such program")
    long = report(RAN | {"output": "x" * (MAX_OUTPUT_CHARACTERS + 5) + "end"})
    assert "Only the end of its output is shown." in long and long.endswith("end")
    assert len(long.split("\n", 1)[1]) == MAX_OUTPUT_CHARACTERS


def test_a_command_takes_its_text_and_a_timeout_and_no_word_of_the_agents_on_its_approval(executor, control):
    [tool] = command_tools(commands(Host(), control, executor)[0], "windows")
    schema = tool.tool_call_schema.model_json_schema()
    assert tool.name == "run_command" and set(schema["properties"]) == {"command", "timeout", "opens"}
    assert schema["properties"]["timeout"]["maximum"] == 600 and schema["properties"]["command"]["maxLength"] == 32000


async def test_a_task_has_commands_unless_the_user_turned_them_off(settings, computer, control, monkeypatch):
    host = Host()
    windows = Lease(host, control)

    async def offered(**choices) -> set[str]:
        model, _ = use_script(monkeypatch, [AIMessage(content="Done.")])
        await run_turn(settings, "tidy the folder", max_steps=5, computer=computer, windows=windows, **choices)
        return {tool.name for tool in model.bindings[0]["tools"]}

    assert "run_command" in await offered()
    assert host.sent() == ["describe", "control.resume", "tools/list", "control.takeover"]
    host.calls.clear()
    assert "run_command" not in await offered(choices=RunChoices(commands=False))
    # The lease is still held: the runtime reads its own facts of each step through the host. The agent is given
    # none of the host's tools.
    assert host.sent() == ["describe", "control.resume", "control.takeover"]


async def test_the_hosts_tools_are_listed_once_the_lease_is_held(settings, computer, control, monkeypatch):
    host = Host()
    plain = host.tools

    async def tools(*, timeout=5):  # as windows-tools 0.5 does: browser tools only for the lease's holder
        held = host.sent().count("control.resume") > host.sent().count("control.takeover")
        await plain(timeout=timeout)
        return LISTED if held else LISTED[:1]

    host.tools = tools
    model, _ = use_script(monkeypatch, [AIMessage(content="Done.")])
    await run_turn(settings, "open the page", max_steps=5, computer=computer, windows=Lease(host, control))
    offered = {tool.name for tool in model.bindings[0]["tools"]}
    assert {"run_command", "browser_click", "browser_take_snapshot"} <= offered


def test_a_channel_lists_the_hosts_tools_and_calls_one_by_its_name():
    posted = []

    def post(path, body, timeout):
        posted.append(body)
        if body["method"] == "tools/list":
            return {"id": body["id"], "result": {"tools": LISTED}}
        if body["method"] == "tools/call":
            return {"id": body["id"], "result": {"structuredContent": {"id": "x", "result": PAGE, "error": None}}}
        return {"id": body.get("id"), "result": {}}

    async def both():
        channel = McpChannel(post)
        return await channel.tools(), await channel.call_tool("browser_click", TARGET, {"uid": "1_2"}, timeout=5)

    assert asyncio.run(both()) == (LISTED, PAGE)
    assert posted[-1]["params"] == {"name": "browser_click", "arguments": {"uid": "1_2"}, "_meta": {"windows-tools/target": TARGET}}


def test_only_the_offered_browser_tools_are_given_and_none_of_the_hosts_own_reading_calls(executor, control):
    # The host also lists the calls the runtime reads a step with: they are the runtime's, not a model's.
    reading = [{"name": f"windows_{name}", "inputSchema": {"type": "object"}}
               for name in ("screen_at", "screen_selection", "exec_parse", "file_list", "screen_elements")]
    listed = [*LISTED, *reading, {"name": "browser_evaluate_script", "inputSchema": FORM}]
    tools = {tool.name: tool.tool_call_schema for tool in browser_tools(listed, commands(Host(), control, executor)[0], "windows")}
    assert set(tools) == {"browser_click", "browser_take_snapshot", "browser_evaluate_script"}
    click = tools["browser_click"]
    assert "filePath" not in click["properties"] and click["required"] == ["pageId", "uid"]
    assert not {"needs_confirmation", "consequence"} & {name for each in tools.values() for name in each["properties"]}


async def test_a_browser_call_goes_to_the_host_and_says_what_the_page_did(executor, control):
    host = Host()
    run, lease = commands(host, control, executor)
    [click, _] = browser_tools(LISTED, run, "windows")
    await lease.step()
    args = {"pageId": 1, "uid": "1_2", "includeSnapshot": None}
    runtime = SimpleNamespace(tool_call_id="c1")  # what the agent's tool node passes
    message = await click.coroutine(runtime, **args)
    assert host.calls[-1] == ("browser_click", TARGET, {"pageId": 1, "uid": "1_2"})
    # The text alone: the screen comes once before the next model call.
    assert message.status == "success" and message.content == "Successfully clicked on the element"
    assert executor.unshown
    host.fail = HostError("cancelled", "Stopped: the desktop changed hands.")
    lost = await click.coroutine(runtime, **args)
    assert "Outcome unknown" in lost.content and "its pages are gone" in lost.content


def test_a_page_report_keeps_the_start_and_says_when_a_call_failed():
    assert page_report(PAGE) == "Successfully clicked on the element"
    assert page_report({"content": [], "isError": True}).startswith("The browser call failed.")
    long = page_report({"content": [{"type": "text", "text": "start" + "x" * MAX_OUTPUT_CHARACTERS}]})
    assert long.startswith("start") and long.endswith("(Only the start is shown.)")


async def test_a_browser_step_the_reviewer_does_not_pass_waits_for_the_users_approval(
    settings, computer, control, monkeypatch, fast_polls,
):
    host = Host()
    host.listed = LISTED
    windows = Lease(host, control)
    args = {"pageId": 1, "uid": "2_27"}  # an element no snapshot told of: code cannot place the click
    call = AIMessage(content="", tool_calls=[{"id": "c1", "name": "browser_click", "args": args, "type": "tool_call"}])
    reviewer = use_reviewer(monkeypatch, [reviews({"reaches_others": True, "reason": "Places the order."})])
    use_script(monkeypatch, [call, AIMessage(content="Submitted.")])
    approvals = approval_file(settings)

    async def approve():
        while (pending := approvals.read()) is None:
            await asyncio.sleep(0.01)
        assert "browser_click" not in host.sent()
        # What the step is comes from code; the reviewer's sentence and why it was kept come apart from it.
        assert pending.consequence == "Click an element the page's snapshot does not name with the browser"
        assert pending.said == "Places the order."
        assert pending.why == "it reaches other people, which only the user approves"
        approvals.decide(pending.id, "approve", "", "web")

    user = asyncio.create_task(approve())
    await asyncio.wait_for(run_turn(settings, "submit the order", max_steps=5, computer=computer, windows=windows), 20)
    await asyncio.wait_for(user, 20)
    assert ("browser_click", TARGET, {"pageId": 1, "uid": "2_27"}) in host.calls
    assert len(reviewer.received) == 1


async def test_browser_calls_of_one_reply_run_in_order_stop_at_a_failure_and_the_screen_follows_once(
    settings, computer, control, monkeypatch,
):
    host = Host()
    host.listed = LISTED
    failed = {"content": [{"type": "text", "text": "No such element"}], "isError": True}

    async def call_tool(name, target, args, *, timeout):
        host.calls.append((name, target, args))
        return failed if args["uid"] == "bad" else PAGE

    host.call_tool = call_tool
    clicks = [
        {"id": f"c{n}", "name": "browser_click", "type": "tool_call",
         "args": {"pageId": 1, "uid": uid}}
        for n, uid in enumerate(("1_2", "bad", "1_3"))
    ]
    model, _ = use_script(monkeypatch, [AIMessage(content="", tool_calls=clicks), AIMessage(content="Done.")])
    await asyncio.wait_for(run_turn(settings, "click", max_steps=5, computer=computer, windows=Lease(host, control)), 20)
    assert [args["uid"] for name, _, args in host.calls if name == "browser_click"] == ["1_2", "bad"]
    second = model.received[1]
    assert sum("after the browser calls" in message.text for message in second) == 1



async def test_a_command_that_opens_a_window_is_shown_once_it_has_drawn(executor, control, monkeypatch):
    host = Host()
    run, lease = commands(host, control, executor)
    await lease.step()
    waited = []

    async def settled(seconds):
        waited.append(seconds)
        return await capture(executor.computer)

    monkeypatch.setattr(executor, "settled", settled)
    await run.run("hostname", 30)
    assert waited == []  # a command that starts nothing is shown at once
    result = await run.run("Start-Process notepad", 30, opens=True)
    assert waited == [PROGRAM_SECONDS] and result.ok and result.frame is not None


async def test_opening_a_page_brings_its_snapshot(executor, control):
    host = Host()
    run, lease = commands(host, control, executor)
    opened = {"content": [{"type": "text", "text": "## Pages\n1: about:blank\n2: https://example.com [selected]"}]}
    snapshot = {"content": [{"type": "text", "text": "## Latest page snapshot\nuid=2_0 RootWebArea"}]}
    replies = iter([opened, snapshot])

    async def call_tool(name, target, args, *, timeout):
        host.calls.append((name, target, args))
        return next(replies)

    host.call_tool = call_tool
    listed = [{"name": "browser_new_page", "description": "Open a page", "inputSchema": {
        "type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}}]
    [new_page] = browser_tools(listed, run, "windows")
    assert "The page's snapshot comes with the result." in new_page.description
    await lease.step()
    message = await new_page.coroutine(SimpleNamespace(tool_call_id="c1"), url="https://example.com",
)
    assert [call[0] for call in host.calls[-2:]] == ["browser_new_page", "browser_take_snapshot"]
    assert host.calls[-1][2] == {"pageId": 2} and "RootWebArea" in message.content


class Disk(Host):
    """A host whose commands are the file copies' own (native.files.WindowsFiles), carried out on `files`, by full path,
    as PowerShell would: a path that is not absolute is in the user's profile folder."""

    HOME = "C:\\Users\\me"

    def __init__(self, **files: bytes):
        super().__init__()
        self.files = {f"{self.HOME}\\{name}": data for name, data in files.items()}
        self.folders = {self.HOME}

    def full(self, path: str) -> str:
        return path if re.match(r"[A-Za-z]:\\", path) else f"{self.HOME}\\{path}"

    async def call(self, method, target=None, args=None, *, timeout=5):
        if method in ("file.read", "file.write") and not self.fail:
            self.calls.append((method, target, args))
            path = args["path"]
            if method == "file.read":
                if path not in self.files:
                    raise HostError("file_error", f"Cannot read {path}: not found", sent=False)
                data = self.files[path][args["offset"]:args["offset"] + args["length"]]
                return {"size": len(self.files[path]), "offset": args["offset"], "bytes": len(data),
                        "data": base64.b64encode(data).decode()}
            self.files[path] = (self.files[path] if args["append"] else b"") + base64.b64decode(args["data"])
            return {"size": len(self.files[path]), "bytes": len(base64.b64decode(args["data"]))}
        if method != "exec.run" or self.fail:
            return await super().call(method, target, args, timeout=timeout)
        self.calls.append((method, target, args))
        try:
            return RAN | {"output": self.run(args["command"]) + "\r\n"}
        except OSError as error:
            return RAN | {"state": "failed", "exitCode": 1, "output": f"{error}\r\n"}

    def run(self, command: str) -> str:
        unquoted = lambda text: text.replace("''", "'")
        if listed := re.match(r"& \{ foreach \(\$q in @\((.*?)\)\) \{ \$p = .* \| Select-Object -First (\d+)$", command):
            lines = []
            for quoted in re.findall(r"'((?:[^']|'')*)'", listed[1]):
                path = self.full(unquoted(quoted))
                if path in self.files:
                    lines.append(f"{len(self.files[path])}|{path.rsplit(chr(92), 1)[-1]}|{path}")
                elif path in self.folders:
                    top = path.rsplit("\\", 1)[-1]
                    lines += [f"{len(data)}|{top}{name[len(path):]}|{name}"
                              for name, data in sorted(self.files.items()) if name.startswith(path + "\\")]
                else:
                    raise OSError(f"Cannot find path '{path}' because it does not exist.")
            return "\r\n".join(lines[:int(listed[2])])
        if named := re.match(r"\$p = \S+GetUnresolvedProviderPathFromPSPath\('((?:[^']|'')*)'\); (.*)", command):
            path = self.full(unquoted(named[1]))
            if path in self.folders:
                raise OSError("It is a folder: give the file name too.")
            if "CreateDirectory" in named[2]:
                self.files[path] = b""
            return path
        if read := re.match(r"\$f = \[IO.File\]::OpenRead\('((?:[^']|'')*)'\); try \{ \$f.Position = (\d+); \$b = New-Object byte\[\] (\d+);", command):
            data, start, count = self.files[unquoted(read[1])], int(read[2]), int(read[3])
            return base64.b64encode(data[start:start + count]).decode()
        if written := re.match(r"\$b = \[Convert\]::FromBase64String\('([^']*)'\); \$f = \[IO.File\]::Open\('((?:[^']|'')*)', \[IO.FileMode\]::Append\);", command):
            assert len(command) <= 32_000  # the most the host takes
            self.files[unquoted(written[2])] += base64.b64decode(written[1])
            return ""
        if sized := re.match(r"\(Get-Item -LiteralPath '((?:[^']|'')*)'\).Length$", command):
            return str(len(self.files[unquoted(sized[1])]))
        raise AssertionError(f"not a copy's command: {command[:80]}")


async def copies(host, control, executor, code_runner) -> dict:
    run, lease = commands(host, control, executor)
    await lease.step()
    tools = {each.name: each for each in file_tools(WindowsFiles(run), executor, code_runner, "t1", "r1")}

    async def call(name: str, **args):
        return await tools[name].ainvoke({"type": "tool_call", "id": "c1", "name": name,
                                          "args": args})
    return {name: (lambda name=name, **args: call(name, **args)) for name in tools}


async def test_a_file_is_copied_whole_from_the_computer_to_the_working_folder_and_back(executor, control, code_runner):
    report = bytes(range(256)) * 400  # 102,400 bytes: several pieces each way
    host = Disk(**{"Downloads\\it's 2025.pdf": report})
    copy = await copies(host, control, executor, code_runner)

    there = await copy["copy_to_folder"](paths=["Downloads\\it's 2025.pdf"])

    assert there.status == "success", there.content
    assert there.content == ("Copied C:\\Users\\me\\Downloads\\it's 2025.pdf (0.1 MB) to /workspace/t1/it's 2025.pdf "
                             "in the working folder.")
    assert code_runner.files == {"it's 2025.pdf": report} and code_runner.puts == [("it's 2025.pdf", "r1")]
    assert host.sent().count("exec.run") == 1 + -(-len(report) // READ_BYTES)  # its size, then its pieces
    host.calls.clear()

    back = await copy["copy_from_folder"](paths=["it's 2025.pdf"], to="C:\\Reports\\copy.pdf")

    assert back.status == "success", back.content
    assert back.content == "Copied it's 2025.pdf (0.1 MB) to C:\\Reports\\copy.pdf on this computer."
    assert host.files["C:\\Reports\\copy.pdf"] == report
    assert host.sent().count("exec.run") == 2 + -(-len(report) // WRITE_BYTES)  # made empty, its pieces, its size
    assert not executor.approved and executor.unshown  # the screen follows before the next model call


async def test_a_host_with_file_calls_moves_a_file_itself_with_no_command_for_each_piece(
    executor, control, code_runner, monkeypatch,
):
    monkeypatch.setattr("computer_use.native.files.FILE_BYTES", 40_000)
    report = bytes(range(256)) * 400  # 102,400 bytes: three pieces each way
    host = Disk(**{"report.pdf": report, "empty.txt": b""})
    host.capabilities = ["describe", "exec.run", "file.read", "file.write"]
    copy = await copies(host, control, executor, code_runner)

    there = await copy["copy_to_folder"](paths=["report.pdf", "empty.txt"])

    assert there.status == "success", there.content
    assert code_runner.files == {"report.pdf": report, "empty.txt": b""}
    assert host.sent().count("exec.run") == 1 and host.sent().count("file.read") == 3  # the listing, then the pieces
    host.calls.clear()

    back = await copy["copy_from_folder"](paths=["report.pdf", "empty.txt"], to="D:\\out")

    assert back.status == "success", back.content
    assert host.files["D:\\out\\report.pdf"] == report and host.files["D:\\out\\empty.txt"] == b""
    assert host.sent().count("exec.run") == 2 and host.sent().count("file.write") == 4  # each path, then the pieces
    assert [args["append"] for method, _, args in host.calls if method == "file.write"] == [False, True, True, False]


async def test_a_call_takes_more_when_the_host_moves_files_itself_and_its_description_says_how_much(
    executor, control, code_runner, monkeypatch,
):
    monkeypatch.setattr("computer_use.native.files.MAX_PIECED_BYTES", 1000)
    monkeypatch.setattr("computer_use.native.files.MAX_COPY_BYTES", 5000)
    code_runner.files["out.bin"] = b"y" * 3000

    async def tried(capabilities: list[str]) -> tuple:
        host = Disk(**{"big.bin": b"x" * 3000})
        host.capabilities = capabilities
        copy = await copies(host, control, executor, code_runner)
        return await copy["copy_to_folder"](paths=["big.bin"]), await copy["copy_from_folder"](paths=["out.bin"], to="D:\\o.bin")

    assert [each.status for each in await tried(["exec.run", "file.read", "file.write"])] == ["success"] * 2
    for refused in await tried(["exec.run", "file.read"]):  # one of the two is not enough: the other way would crawl
        assert refused.status == "error" and refused.content.endswith("a call takes up to 0.0 MB.")


async def test_the_copy_tools_state_the_limit_of_the_host_the_task_has(executor, control, code_runner):
    async def described(capabilities: list[str]) -> list[str]:
        host = Disk()
        host.capabilities = capabilities
        run, lease = commands(host, control, executor)
        await lease.step()
        return [each.description for each in file_tools(WindowsFiles(run), executor, code_runner, "t1", "r1")]

    assert all("100 files a call, 100.0 MB in all" in text for text in await described(["exec.run", "file.read", "file.write"]))
    assert all("100 files a call, 20.0 MB in all" in text for text in await described(["exec.run"]))

    host = Disk()  # a task that starts while the user has the desktop holds no lease yet, and still knows its host
    host.capabilities = ["exec.run", "file.read", "file.write"]
    control.write("user", "took over")
    run, lease = commands(host, control, executor)
    await lease.start()
    try:
        assert lease.target is None
        assert all("100.0 MB in all" in each.description for each in file_tools(WindowsFiles(run), executor, code_runner, "t1", "r1"))
    finally:
        await lease.close()
    assert (MAX_COPY_BYTES, MAX_PIECED_BYTES) == (100 * 2**20, 20 * 2**20)


async def test_a_copy_that_cannot_be_made_says_why_and_leaves_nothing(executor, control, code_runner, monkeypatch):
    host = Disk(**{"big.bin": b"x" * 2000, "notes.txt": b"notes"})
    host.folders.add("C:\\Users\\me\\Desktop")
    copy = await copies(host, control, executor, code_runner)
    monkeypatch.setattr("computer_use.native.files.MAX_PIECED_BYTES", 1000)
    code_runner.files.update({"big.csv": b"y" * 2000, "small.csv": b"1,2"})

    missing = await copy["copy_to_folder"](paths=["gone.txt"])
    folder = await copy["copy_to_folder"](paths=["Desktop"])
    large = await copy["copy_to_folder"](paths=["big.bin"])
    absent = await copy["copy_from_folder"](paths=["none.csv"], to="none.csv")
    heavy = await copy["copy_from_folder"](paths=["big.csv"], to="big.csv")
    onto = await copy["copy_from_folder"](paths=["small.csv"], to="Desktop")

    assert [each.status for each in (missing, folder, large, absent, heavy, onto)] == ["error"] * 6
    assert "does not exist" in missing.content and folder.content == "Not copied: there are no files there."
    assert large.content.startswith("Not copied: C:\\Users\\me\\big.bin is 0.0 MB; a call takes up to")
    assert absent.content == "Not copied: there is no none.csv in the working folder."
    assert heavy.content.startswith("Not copied: big.csv is 0.0 MB")
    assert "It is a folder: give the file name too." in onto.content
    assert set(code_runner.files) == {"big.csv", "small.csv"} and set(host.files) == {"C:\\Users\\me\\big.bin", "C:\\Users\\me\\notes.txt"}


async def test_several_files_and_a_folder_are_copied_in_one_call_each_way(executor, control, code_runner):
    host = Disk(**{"Reports\\q1.xlsx": b"one", "Reports\\2025\\q2.xlsx": b"two!", "notes.txt": b"notes"})
    host.folders |= {"C:\\Users\\me\\Reports", "C:\\Users\\me\\Reports\\2025"}
    copy = await copies(host, control, executor, code_runner)

    there = await copy["copy_to_folder"](paths=["Reports", "notes.txt"], to="in")

    assert there.status == "success", there.content
    assert there.content == ("Copied 3 files (0.0 MB) to the working folder:\n/workspace/t1/in/Reports/2025/q2.xlsx\n"
                             "/workspace/t1/in/Reports/q1.xlsx\n/workspace/t1/in/notes.txt")
    assert code_runner.files == {"in/Reports/2025/q2.xlsx": b"two!", "in/Reports/q1.xlsx": b"one", "in/notes.txt": b"notes"}

    back = await copy["copy_from_folder"](paths=["in/Reports", "in/notes.txt"], to="D:\\out")

    assert back.status == "success", back.content
    assert back.content == ("Copied 3 files (0.0 MB) to this computer:\nD:\\out\\Reports\\2025\\q2.xlsx\n"
                            "D:\\out\\Reports\\q1.xlsx\nD:\\out\\notes.txt")
    assert host.files["D:\\out\\Reports\\2025\\q2.xlsx"] == b"two!" and host.files["D:\\out\\notes.txt"] == b"notes"


async def test_a_folder_copied_out_keeps_its_name_and_the_working_folder_itself_has_none(executor, control, code_runner):
    host = Disk()
    copy = await copies(host, control, executor, code_runner)
    code_runner.files.update({".config/app/settings.json": b"{}", "notes.txt": b"notes"})

    hidden = await copy["copy_from_folder"](paths=[".config/"], to="D:\\a")
    whole = await copy["copy_from_folder"](paths=["."], to="D:\\b")

    assert hidden.status == "success" and whole.status == "success", (hidden.content, whole.content)
    assert host.files["D:\\a\\.config\\app\\settings.json"] == b"{}"  # not "config"
    assert {name for name in host.files if name.startswith("D:\\b")} == {
        "D:\\b\\.config\\app\\settings.json", "D:\\b\\notes.txt"}


async def test_a_call_copies_nothing_when_the_files_are_too_many_too_large_or_land_on_one_path(
    executor, control, code_runner, monkeypatch,
):
    host = Disk(**{"A\\same.txt": b"a" * 600, "B\\same.txt": b"b" * 700, "C\\1.txt": b"1", "C\\2.txt": b"2", "C\\3.txt": b"3"})
    host.folders |= {"C:\\Users\\me\\A", "C:\\Users\\me\\B", "C:\\Users\\me\\C"}
    copy = await copies(host, control, executor, code_runner)
    monkeypatch.setattr("computer_use.native.files.MAX_PIECED_BYTES", 1000)
    monkeypatch.setattr("computer_use.tools.files.MAX_COPY_FILES", 2)

    heavy = await copy["copy_to_folder"](paths=["A", "B"])
    many = await copy["copy_to_folder"](paths=["C"])
    same = await copy["copy_to_folder"](paths=["C\\1.txt", "C:\\Users\\me\\C\\1.txt"])
    code_runner.files.update({"c/1.txt": b"1", "c/2.txt": b"2", "c/3.txt": b"3"})
    out = await copy["copy_from_folder"](paths=["c"], to="Desktop")

    assert [each.status for each in (heavy, many, same, out)] == ["error"] * 4
    assert heavy.content.startswith("Not copied: they are 2 files, 0.0 MB in all, the largest C:\\Users\\me\\B\\same.txt")
    assert many.content.startswith("Not copied: that is more than 2 files; a call takes up to 2 files,")
    assert "same name" in same.content and many.content == out.content
    assert set(code_runner.files) == {"c/1.txt", "c/2.txt", "c/3.txt"} and len(host.files) == 5


async def test_no_copy_is_made_while_the_user_has_the_desktop_and_an_approval_covers_one(executor, control, code_runner):
    host = Disk(**{"notes.txt": b"notes"})
    copy = await copies(host, control, executor, code_runner)
    executor.approve_next()
    assert (await copy["copy_to_folder"](paths=["notes.txt"])).status == "success"
    assert not executor.approved
    control.write("user", "took over")
    host.calls.clear()

    held = await copy["copy_to_folder"](paths=["notes.txt"], to="again.txt")

    assert held.status == "error" and "the user has control" in held.content
    assert "exec.run" not in host.sent() and "again.txt" not in code_runner.files


async def test_a_task_copies_files_only_with_commands_and_a_working_folder(settings, computer, control, code_runner, monkeypatch):
    windows = Lease(Host(), control)

    async def offered(**more) -> set[str]:
        model, _ = use_script(monkeypatch, [AIMessage(content="Done.")])
        await run_turn(settings, "fetch the report", max_steps=5, computer=computer, **more)
        return {tool.name for tool in model.bindings[0]["tools"]}

    both = {"copy_to_folder", "copy_from_folder"}
    assert both <= await offered(windows=windows, code_runner=code_runner)
    assert not both & await offered(windows=windows)
    assert not both & await offered(code_runner=code_runner)
    assert not both & await offered(windows=windows, code_runner=code_runner, choices=RunChoices(commands=False))


def test_browser_tools_say_what_the_host_leaves_out():
    """The Chrome they drive and that the screen follows a call, in the descriptions of the tools it holds for."""
    listed = [{"name": "browser_new_page", "description": "Open a page."}, {"name": "browser_click", "description": "Click."}]
    tools = {tool.name: tool for tool in browser_tools(listed, None, "windows")}
    assert tools["browser_new_page"].description == f"Open a page. {SNAPSHOT} {CHROME} {RETURNS}"
    assert tools["browser_click"].description == f"Click. {RETURNS}"
