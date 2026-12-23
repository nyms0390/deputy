"""What the core may import: the session, its tasks and its log stay apart from what a runtime could be without."""

import ast
from graphlib import TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

import pytest

import computer_use

SOURCE = Path(computer_use.__file__).parent
CORE = {
    "agent.background", "agent.blackboard", "agent.catalog", "agent.failures", "agent.handover", "agent.history", "agent.inbox", "agent.plan",
    "agent.session", "agent.subagent", "agent.trajectory", "agent.usage", "events", "middleware.chat",
    "middleware.common", "middleware.subagent", "runner", "streaming", "tools.ask_user", "tools.common", "tools.conversations", "tools.plan",
    "tools.task_actions", "tools.tasks",
}
OPTIONAL = (
    "agent.coding_agent", "agent.computer_agent", "agent.review", "computers", "desktop", "memory",
    "middleware.approvals", "middleware.desktop", "middleware.memory", "middleware.skills", "prompts.coding", "prompts.computer",
    "prompts.memory", "prompts.review", "sandbox", "tools.coding", "tools.desktop",
)


def imported(path: Path, package: str, modules: set[str]) -> set[str]:
    """Explicit local import edges, including imports inside a function or a type-checking block."""
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            parent = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                child = f"{parent}.{alias.name}"
                names.add(child if child in modules else parent)
    return names & modules


@pytest.fixture(scope="module")
def graph() -> dict[str, set[str]]:
    files = {
        ".".join(path.relative_to(SOURCE.parent).with_suffix("").parts).removesuffix(".__init__"): path
        for path in SOURCE.rglob("*.py")
    }
    modules = set(files)
    graph = {}
    for name, path in files.items():
        package = name if path.name == "__init__.py" else name.rpartition(".")[0]
        graph[name] = imported(path, package, modules)
    return graph


def reached(graph: dict[str, set[str]], module: str) -> set[str]:
    """Importing a submodule runs each of its package initializers too."""
    seen, waiting = set(), [f"computer_use.{module}"]
    while waiting:
        name = waiting.pop()
        if name in seen:
            continue
        seen.add(name)
        waiting.extend(graph[name] - seen)
        parent = name.rpartition(".")[0]
        while parent:
            if parent in graph and parent not in seen:
                waiting.append(parent)
            parent = parent.rpartition(".")[0]
    return {name.removeprefix("computer_use.") for name in seen if name != "computer_use"}


def is_optional(module: str) -> bool:
    return any(module == each or module.startswith(f"{each}.") for each in OPTIONAL)


def test_the_core_loads_nothing_optional(graph):
    found = {(module, name) for module in CORE for name in reached(graph, module) if is_optional(name)}

    assert found == set(), "go through a port or an argument instead"


def test_windows_tools_load_no_desktop_connection(graph):
    native = ("native", "native.execution", "native.lease", "native.mcp")
    assert {name for module in native for name in reached(graph, module) if name.startswith("computers.")} == set()


def test_accepting_uploads_loads_no_agent_tools(graph):
    assert {name for name in reached(graph, "attachments") if name.startswith("tools.")} == set()


def test_runtime_imports_are_acyclic(graph):
    TopologicalSorter(graph).prepare()  # CycleError reports the import path that closes the loop.


def test_import_edges_include_aliases_packages_and_relative_imports(tmp_path):
    source = tmp_path / "example.py"
    source.write_text(
        "import computer_use.config as settings\n"
        "from computer_use import storage\n"
        "from . import history\n"
        "def later():\n"
        "    from ..memory import Memory\n"
    )
    modules = {"computer_use", "computer_use.storage", "computer_use.config", "computer_use.agent.history", "computer_use.memory"}
    assert imported(source, "computer_use.agent", modules) == modules - {"computer_use"}


def test_importing_a_leaf_reaches_what_its_package_initializes():
    graph = {
        "computer_use": set(),
        "computer_use.core": {"computer_use.files.media"},
        "computer_use.files": {"computer_use.optional"},
        "computer_use.files.media": set(),
        "computer_use.optional": set(),
    }
    assert "optional" in reached(graph, "core")
