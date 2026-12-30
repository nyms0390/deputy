"""The check that a change to model-facing text records its A/B or waiver, run on small repositories of its own."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = Path(".agents/skills/computer-use-dev/scripts/ab-record")
WAIVERS = ".agents/skills/computer-use-dev/playbooks/ab-waivers.md"
SOURCE = "runtime/src/computer_use"
FILES = {
    WAIVERS: "| Pull request | Text | Waived |\n| --- | --- | --- |\n| #1 | the first | 2026-01-01 |\n",
    f"{SOURCE}/prompts/main.py": '"""Prompts."""\nMAIN = "You work."\n',
    f"{SOURCE}/tools/look.py": '@tool\ndef look():\n    """Look at it."""\n    return 1\n',
    f"{SOURCE}/memory/tools.py": "",
    f"{SOURCE}/agent/answer.py": 'plain = Field(description="Whether it is plain")\nlimit = 1\n',
    f"{SOURCE}/skills/main/one/SKILL.md": "A skill.\n",
}


@pytest.fixture
def check(tmp_path):
    """Commit `changes` (path to text, None to delete) on a branch with `message`, then run the check against main."""
    def git(*args):
        subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@example.com", "-c", "commit.gpgsign=false", *args],
                       cwd=tmp_path, check=True, capture_output=True)

    def commit(files, message):
        for name, text in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink() if text is None else path.write_text(text)
        git("add", "-A")
        git("commit", "-m", message)

    git("init", "-b", "main")
    for name in (SCRIPT, Path("runtime/tests/prompt_text.py")):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    commit(FILES, "start")
    git("checkout", "-b", "change")

    def run(changes, message="feat: a change"):
        commit(changes, message)
        # From runtime/, as CI runs it.
        return subprocess.run([sys.executable, tmp_path / SCRIPT], cwd=tmp_path / "runtime", capture_output=True, text=True)

    return run


PROMPT = {f"{SOURCE}/prompts/main.py": 'MAIN = "You work well."\n'}


@pytest.mark.parametrize("changes", [
    PROMPT,
    {f"{SOURCE}/tools/look.py": '@tool\ndef look():\n    """Look at it well."""\n    return 1\n'},
    {f"{SOURCE}/agent/answer.py": 'plain = Field(description="Whether it is clear")\nlimit = 1\n'},
    {f"{SOURCE}/skills/main/one/SKILL.md": None},
])
def test_a_change_to_what_a_model_reads_fails_without_a_record(check, changes):
    ended = check(changes, "feat: a change\n\nNo eval A/B was run for this.")

    assert ended.returncode == 1 and "No evidence" in ended.stdout


def test_code_beside_the_text_needs_no_record(check):
    ended = check({
        f"{SOURCE}/prompts/main.py": '"""Prompts, documented."""\n# why\nMAIN = "You work."\n',
        f"{SOURCE}/tools/look.py": '@tool\ndef look():\n    """Look at it."""\n    return 2\n',
        f"{SOURCE}/agent/answer.py": 'plain = Field(description="Whether it is plain")\nlimit = 2\n',
    })

    assert ended.returncode == 0, ended.stdout + ended.stderr


@pytest.mark.parametrize("changes", [
    {f"{SOURCE}/prompts/main.py": 'WORK = "You work."\n'},
    {f"{SOURCE}/prompts/main.py": "", f"{SOURCE}/prompts/work.py": 'MAIN = "You work."\n'},
])
def test_a_text_renamed_or_moved_needs_no_record(check, changes):
    ended = check(changes)

    assert ended.returncode == 0, ended.stdout + ended.stderr


def test_a_new_row_in_the_waivers_file_is_a_record(check):
    row = check(PROMPT | {WAIVERS: FILES[WAIVERS] + "| #2 | the second | 2026-01-02 |\n"})
    assert row.returncode == 0, row.stdout + row.stderr


def test_a_result_in_the_commit_message_is_a_record(check):
    result = check(PROMPT, "feat: a change\n\nA/B result: look 3/3 on both, 3 trials.")
    assert result.returncode == 0, result.stdout + result.stderr


def test_rewording_an_old_row_is_no_record(check):
    ended = check(PROMPT | {WAIVERS: FILES[WAIVERS].replace("the first", "the first one")})
    assert ended.returncode == 1 and "No evidence" in ended.stdout
