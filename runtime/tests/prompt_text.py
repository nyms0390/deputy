"""The text a model reads, as the runtime's source writes it: for the prompt rules' tests (unit/test_prompt_rules.py) and
the check that a change to it has its evidence (.agents/skills/computer-use-dev/scripts/ab-record)."""

import ast
from dataclasses import dataclass
from pathlib import Path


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


def texts(source: Path) -> list[Text]:
    """Each model-facing string literal in prompts/, tools/ and memory/tools.py of `source`, f-strings in pieces,
    without docstrings that only document code."""
    found = []
    documented = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    files = [*sorted(source.glob("prompts/*.py")), *sorted(source.glob("tools/*.py")), source / "memory" / "tools.py"]
    for path in files:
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
                        found.append(Text(f"{path.relative_to(source)} {name}".strip(), node.value))
    return found


def skills(source: Path) -> list[Text]:
    """Each file of the skills an agent can read."""
    return [Text(str(path.relative_to(source)), path.read_text())
            for path in sorted(source.glob("skills/**/*")) if path.is_file()]


def answer_fields(source: Path) -> list[Text]:
    """The descriptions of what a model answers with or passes, where agent/ and middleware/ write them."""
    return [Text(str(path.relative_to(source)), node.value)
            for path in [*sorted(source.glob("agent/*.py")), *sorted(source.glob("middleware/*.py"))]
            for keyword in ast.walk(ast.parse(path.read_text()))
            if isinstance(keyword, ast.keyword) and keyword.arg == "description"
            for node in ast.walk(keyword.value) if isinstance(node, ast.Constant) and isinstance(node.value, str)]
