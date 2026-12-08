"""The prompt rules (.agents/skills/computer-use-dev/playbooks/prompt-rules.md) that a test can check, run on the text a
model reads as the source writes it: every string in prompts/, and in tools/ and memory/tools.py each tool's
docstring, the descriptions passed to it and the module's string constants. The rules that need judgment (describe,
do not prescribe; true in the code; no rule from one case) are left to review.

A finding already recorded is listed in KNOWN with where the rule is broken; the prompt changes that fix it remove
its entry, and a listed finding that is gone fails until they do, so the list stays the open findings."""

import ast
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path


from computer_use.prompts import computer, review

SOURCE = Path(__file__).parents[2] / "src" / "computer_use"
FILES = [*sorted(SOURCE.glob("prompts/*.py")), *sorted(SOURCE.glob("tools/*.py")), SOURCE / "memory" / "tools.py"]
SKILLS = sorted(SOURCE.glob("skills/*/*/SKILL.md"))

# The texts in every turn of an agent, with the most words each may have: rule 6 asks to remove or reword before
# adding, so a change that grows one raises its number here, where review sees it.
SYSTEM_PROMPTS = {
    "prompts/main.py MAIN_PROMPT": 310,
    "prompts/computer.py RULES": 598,
    "prompts/computer.py BROWSER": 106,
    "prompts/coding.py CODING_PROMPT": 280,
    "prompts/memory.py REMEMBER": 241,
    "prompts/memory.py RECALLED": 42,
    "prompts/review.py REVIEW_PROMPT": 705,
    "prompts/title.py TITLE_PROMPT": 133,
    "prompts/skills.py SKILLS": 17,
}

# Rule 4: numbers a text may spell out, as they are no limit kept in a constant; any other comes from its constant.
SPELLED = {
    "prompts/coding.py CODING_PROMPT": {"3", "20"},  # Python 3; a reply's length to aim for, which nothing enforces
    "prompts/main.py STEP_ID": {"1", "2"},  # example ids
    "prompts/main.py STEP_TITLE": {"7"},  # lengths to aim for, which nothing enforces
    "prompts/main.py TITLE": {"5"},
    "prompts/title.py TITLE_PROMPT": {"2", "5"},
    "prompts/notes.py bad_plan": {"1"},  # the fewest steps a plan has
    "tools/desktop.py press_while": {"1042"},  # an example invoice number
    "tools/ocr.py PagesArg": {"1"},  # page numbering starts at 1
}

# Rule 7: names of model providers and their models, which no model-facing text names.
PROVIDERS = re.compile(r"\b(openai|anthropic|claude|gpt|gemini|azure|foundry|mistral|llama|codex|chatgpt)\b", re.I)

# Rule 9: the steps that need the user's approval, which computer.RULES and review.REVIEW_PROMPT both list. Each
# phrase names one item; every item of either list holds one of them, and each phrase is in both lists.
APPROVAL_STEPS = [
    "acting as the user toward others",
    "buying or paying",
    "deleting",
    "overwriting",
    "moving",
    "renaming",
    "uploading files",
    "signing in to a site",
    "downloading files or software",
    "installing or running downloaded software or scripts",
    "changing permissions, sharing, accounts",
    "subscribing or unsubscribing",
    "medical-care actions",
    "personal or sensitive data",
    "opening a url that carries it",
]

# Rule 3: this many words in a row, written in a system prompt and again elsewhere, say the same thing twice.
REPEAT_WORDS = 8

# Findings recorded and not yet fixed, by rule: where the rule is broken.
KNOWN = {
    # Rule 4: MAX_IMAGE_SIDE (files/media.py) and MAX_MEDIA_BYTES retyped as numbers.
    "limits": {
        "prompts/coding.py CODING_PROMPT: 2048",
        "tools/coding.py view_image: 2048",
        "tools/coding.py view_image: 5",
    },
    # Rule 3: the same words in a system prompt and in a tool's description, a note or another prompt.
    "repeated": {
        "prompts/computer.py RULES + tools/desktop.py ConsequenceArg",  # how to word consequence
        "prompts/computer.py RULES + prompts/computer.py BATCHED",  # an approval step goes in a call of its own
        "prompts/main.py MAIN_PROMPT + prompts/main.py WRITE_PLAN_TOOL",  # the first plan goes with start_task
        "prompts/memory.py REMEMBER + memory/tools.py remember",  # what a rule's why says
    },
    # Rule 9: an item in one list only. Passwords: the computer-use agent hears of them in request_takeover.
    "approval": {"review.REVIEW_PROMPT: Typing passwords or sign-in codes, which the user types themselves"},
}


@dataclass(frozen=True)
class Text:
    where: str  # file and the top-level name it is written in, such as "prompts/main.py MAIN_PROMPT"
    text: str


def is_tool(function: ast.AST) -> bool:
    for decorator in getattr(function, "decorator_list", []):
        called = decorator.func if isinstance(decorator, ast.Call) else decorator
        if getattr(called, "id", None) == "tool" or getattr(called, "attr", None) == "tool":
            return True
    return False


def top_name(statement: ast.stmt) -> str:
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return statement.name
    targets = statement.targets if isinstance(statement, ast.Assign) else [getattr(statement, "target", None)]
    return next((target.id for target in targets if isinstance(target, ast.Name)), "")


def model_facing(statement: ast.stmt, prompts: bool) -> list[tuple[str, ast.AST]]:
    """The parts of a top-level statement that hold what a model reads, each with the name it is written under: all
    of it in prompts/; elsewhere a string constant, and each tool's docstring and the descriptions given to it, under
    the tool's name."""
    name = top_name(statement)
    if prompts or isinstance(statement, ast.Assign) and isinstance(statement.value, (ast.Constant, ast.JoinedStr)):
        return [(name, statement)]
    found = []

    def visit(node: ast.AST, name: str) -> None:
        if is_tool(node):
            name = node.name
            if ast.get_docstring(node):
                found.append((name, node.body[0]))
        if isinstance(node, ast.keyword) and node.arg == "description":
            found.append((name, node.value))
        for child in ast.iter_child_nodes(node):
            visit(child, name)

    visit(statement, name)
    return found


def texts() -> list[Text]:
    """Each model-facing string literal in FILES, f-strings in pieces, without docstrings that only document code."""
    found = []
    documented = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for path in FILES:
        tree = ast.parse(path.read_text())
        skipped = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.FormattedValue) and node.format_spec:
                skipped.update(id(each) for each in ast.walk(node.format_spec))
            if isinstance(node, documented) and ast.get_docstring(node) is not None and not is_tool(node):
                skipped.add(id(node.body[0].value))
        for statement in tree.body:
            for name, part in model_facing(statement, path.parent.name == "prompts"):
                for node in ast.walk(part):
                    if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skipped:
                        found.append(Text(f"{path.relative_to(SOURCE)} {name}".strip(), node.value))
    return found


TEXTS = texts()


def words(text: str) -> list[str]:
    return re.sub(r"[^\w\s'-]", " ", text.lower()).split()


def assert_known(rule: str, found: set[str]) -> None:
    """The findings of a rule are those recorded in KNOWN, no more and no fewer."""
    new, fixed = found - KNOWN.get(rule, set()), KNOWN.get(rule, set()) - found
    assert not new and not fixed, f"new findings: {sorted(new)}; fixed, so drop from KNOWN[{rule!r}]: {sorted(fixed)}"


def test_the_scan_finds_the_text_models_read():
    """A guard on the scan itself: a system prompt, a tool docstring, an argument's description and a description
    held in a constant are each found."""
    places = {text.where for text in TEXTS}
    assert {*SYSTEM_PROMPTS, "tools/coding.py view_image", "tools/desktop.py PointArg", "tools/tasks.py RULES"} <= places
    assert not any("Look at an image" in text.text and "tools/" not in text.where for text in TEXTS)


def test_limits_come_from_their_constants():
    """Rule 4: a number a model reads is interpolated from the constant that enforces it, so the two cannot drift."""
    found = set()
    for text in TEXTS:
        for number in re.findall(r"(?<![\w.+-])\d+(?:[.,]\d+)?(?!\w)", text.text):
            if number not in SPELLED.get(text.where, set()):
                found.add(f"{text.where}: {number}")
    assert_known("limits", found)


def test_system_prompts_say_nothing_said_elsewhere():
    """Rule 3: what holds on every turn is in the system prompt, and a tool's or an event's facts in its description
    or note, each once. The approval lists two agents share (rule 9) are exempt."""
    shared = {"prompts/computer.py RULES", "prompts/review.py REVIEW_PROMPT"}
    runs = defaultdict(set)
    for text in TEXTS:
        each = words(text.text)
        for start in range(len(each) - REPEAT_WORDS + 1):
            runs[" ".join(each[start:start + REPEAT_WORDS])].add(text.where)
    found = set()
    for places in runs.values():
        for prompt in sorted(places & set(SYSTEM_PROMPTS)):
            found.update(f"{prompt} + {other}" for other in places - {prompt} if {prompt, other} != shared)
    assert_known("repeated", found)


def test_system_prompts_stay_within_their_words():
    """Rule 6: a system prompt grows only by a change that raises its budget here."""
    counts = defaultdict(int)
    for text in TEXTS:
        if text.where in SYSTEM_PROMPTS:
            counts[text.where] += len(text.text.split())
    over = {where: count for where, count in counts.items() if count > SYSTEM_PROMPTS[where]}
    assert not over, f"over budget (words): {over}"


def test_no_provider_is_named():
    """Rule 7: no text names a model provider or model, so it holds whichever one runs."""
    skills = [Text(str(path.relative_to(SOURCE)), path.read_text()) for path in SKILLS]
    named = {f"{text.where}: {match}" for text in TEXTS + skills for match in PROVIDERS.findall(text.text)}
    assert not named


def approval_items(prompt: str) -> list[str]:
    """The items of the approval lists in computer.RULES or review.REVIEW_PROMPT: the text between each list's
    anchors, split at semicolons and bullets."""
    anchors = {
        "computer": [("since they have not seen this exact step: ", ".\n"),
                     ("does not ask for that very step: ", ". Saving")],
        "review": [("Always ask:\n", "\n- Anything that follows")],
    }[prompt]
    text = {"computer": computer.RULES, "review": review.REVIEW_PROMPT}[prompt]
    items = []
    for start, end in anchors:
        assert start in text and end in text, f"the anchors of {prompt}'s list moved: {start!r}, {end!r}"
        part = text.split(start, 1)[1].split(end, 1)[0]
        part = part.replace("Unless the user's own words ask for that very step, done to what they name:", ";")
        items += [item.strip(" -.\n") for item in re.split(r";|\n- ", part) if item.strip(" -.\n")]
    return items


def test_the_approval_lists_match_item_by_item():
    """Rule 9: the steps the computer-use agent flags and those auto review always asks about are the same list."""
    lists = {prompt: approval_items(prompt) for prompt in ("computer", "review")}
    joined = {prompt: " ".join(" ".join(items).lower().split()) for prompt, items in lists.items()}
    found = {f"{prompt}: missing {phrase}" for prompt in lists for phrase in APPROVAL_STEPS if phrase not in joined[prompt]}
    prefix = {"computer": "computer.RULES", "review": "review.REVIEW_PROMPT"}
    found |= {
        f"{prefix[prompt]}: {item}" for prompt, items in lists.items() for item in items
        if not any(phrase in " ".join(item.lower().split()) for phrase in APPROVAL_STEPS)
    }
    assert_known("approval", found)
