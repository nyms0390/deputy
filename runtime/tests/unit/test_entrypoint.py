"""Run the launchers with fake service executables; no desktop or network is opened."""

import contextlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest


pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the launchers run in Linux containers")
RUNTIME = Path(__file__).resolve().parents[2]


@pytest.fixture
def launch(tmp_path):
    binaries = tmp_path / "bin"
    binaries.mkdir()

    def executable(name, body):
        path = binaries / name
        path.write_text("#!/bin/sh\nset -eu\n" + body)
        path.chmod(0o755)

    executable("hostname", "echo 127.0.0.1\n")
    for name in ("xdotool", "python", "flock"):
        executable(name, "exit 0\n")
    # Xvfb -displayfd N writes the display it took to descriptor N.
    executable("Xvfb", 'echo 91 >&3\nexec sleep 30\n')
    executable("turnserver", 'printf "%s\\n" "$@" > "$CAPTURE/turn.args"\n')
    executable("xfreerdp3", '''
printf "%s\\n" "$@" > "$CAPTURE/rdp.argv"
cat > "$CAPTURE/rdp.args.part"
mv "$CAPTURE/rdp.args.part" "$CAPTURE/rdp.args"  # whole, or not there: tests wait for it to exist
echo attempt >> "$CAPTURE/attempts"
[ -z "${RDP_ERROR:-}" ] || echo "[ERROR][com.freerdp.core] - [nla_recv_pdu]: $RDP_ERROR" >&2
[ -z "${RDP_EXIT:-}" ] || exit "$RDP_EXIT"
exec sleep 30
''')
    executable("computer-use-runtime", '''
test -n "$CU_TURN_PASSWORD"
until [ -s "$CAPTURE/turn.args" ]; do sleep 0.01; done
printf "%s\\n" "$@" > "$CAPTURE/api.args"
echo "$$" > "$CAPTURE/api.pid"
exit 7
''')

    def run(name):
        env = {**os.environ, "PATH": f"{binaries}:{os.defpath}", "CAPTURE": str(tmp_path)}
        with (tmp_path / "output").open("w+") as output:
            process = subprocess.Popen(["bash", str(RUNTIME / name), "--port", "8123"], env=env,
                                       stdout=output, stderr=output, start_new_session=True)
            try:
                code = process.wait(timeout=5)
            finally:
                if process.poll() is None:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=5)
            output.seek(0)
            return code, process.pid, output.read()

    return run, tmp_path


def test_common_entrypoint_needs_no_rdp_configuration_and_execs_the_api(launch):
    run, captured = launch
    code, pid, _ = run("entrypoint.sh")
    assert code == 7
    assert (captured / "api.pid").read_text().strip() == str(pid)
    assert (captured / "api.args").read_text().splitlines() == ["--host", "0.0.0.0", "--port", "8123"]
    assert not (captured / "rdp.args").exists()
    relay = (captured / "turn.args").read_text().splitlines()
    assert "--no-tcp-relay" in relay  # a TCP relay would reach the API's port from the container's own address


@pytest.mark.parametrize("display, starts", [
    (":0", True), (":89", True), (":99", True), ("auto", True),
    (":100", False), (":1000", False), (":08", False), ("99", False), (":", False), ("host:99", False),
])
def test_a_linux_desktop_starts_only_on_a_display_whose_users_files_it_can_clear(tmp_path, display, starts):
    # The first commands after the check of the display stand in: the script ends there and touches nothing.
    for name, code in (("mkdir", 0), ("chmod", 3)):
        (tmp_path / name).write_text(f"#!/bin/sh\nexit {code}\n")
        (tmp_path / name).chmod(0o755)

    ended = subprocess.run(["bash", str(RUNTIME / "linux-desktop" / "start.sh")], capture_output=True, text=True,
                           env={"PATH": f"{tmp_path}:{os.defpath}", "DISPLAY": display}, timeout=5)

    assert ended.returncode == (3 if starts else 1)
    assert ("from :0 to :99" in ended.stderr) != starts


def session(tmp_path, password: str, *args: str, until, **settings) -> str:
    """Run rdp-session.sh until `until(folder)` holds, then stop it: its output."""
    folder = tmp_path / "session"
    folder.mkdir()
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.defpath}", "CAPTURE": str(tmp_path), **settings}
    with (tmp_path / "output").open("w+") as output:
        process = subprocess.Popen(["bash", str(RUNTIME / "rdp-session.sh"), str(folder), *args], env=env,
                                   stdin=subprocess.PIPE, stdout=output, stderr=output, start_new_session=True)
        process.stdin.write(f"{password}\n".encode())
        process.stdin.close()
        try:
            deadline = time.monotonic() + 5
            while not until(folder) and time.monotonic() < deadline:
                time.sleep(0.02)
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        output.seek(0)
        return output.read()


def test_a_session_takes_its_password_on_stdin_and_names_its_display(launch):
    _, captured = launch
    session(captured, "pa ss/word", "test-host", "test-user", "test-domain",
            until=lambda folder: (captured / "rdp.args").exists() and (folder / "display").exists())
    folder = captured / "session"
    assert (folder / "display").read_text().strip() == ":91"
    assert (captured / "rdp.argv").read_text().splitlines() == ["/args-from:stdin"]  # nothing for `ps` to show
    args = (captured / "rdp.args").read_text().splitlines()
    assert {"/v:test-host", "/u:test-user", "/p:pa ss/word", "/d:test-domain", "/cert:tofu,deny"} <= set(args)
    assert f"/kbd:layout:0x00000409,lang:0x0409,pipe:{folder / 'keyboard'},unicode:on" in args


def test_a_session_without_a_domain_sends_none(launch):
    _, captured = launch
    session(captured, "pw", "test-host", "test-user", until=lambda _: (captured / "rdp.args").exists())
    assert not [arg for arg in (captured / "rdp.args").read_text().splitlines() if arg.startswith("/d:")]


@pytest.mark.parametrize(("exit_code", "error", "line", "attempts"), [
    # Wrong user or password.
    (134, "ERRCONNECT_LOGON_FAILURE [0x00020014]", "RDP sign-in failed (ERRCONNECT_LOGON_FAILURE)", 1),
    (134, "", "RDP session ended; reconnecting in 5s", None),  # an abort exits 134 too, without the error
    (141, "ERRCONNECT_CONNECT_FAILED [0x00020006]", "RDP session ended; reconnecting in 5s", None),  # refused
])
def test_a_session_stops_retrying_only_when_windows_refuses_the_sign_in(launch, exit_code, error, line, attempts):
    _, captured = launch
    output = session(captured, "wrong", "test-host", "test-user", RDP_EXIT=str(exit_code), RDP_ERROR=error,
                     until=lambda _: line in (captured / "output").read_text())
    assert line in output and error in output  # FreeRDP's own lines stay in the log
    if attempts:
        assert (captured / "attempts").read_text().count("attempt") == attempts
        assert (captured / "session" / "rdp-signin-failed").read_text().strip() == "ERRCONNECT_LOGON_FAILURE"
    else:
        assert not (captured / "session" / "rdp-signin-failed").exists()
