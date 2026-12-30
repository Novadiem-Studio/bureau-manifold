"""No planning test reaches a live provider (run-local AC-15).

By AST, never by text search: `tests/worker/test_conductor_unit.py` holds forbidden import lines
as string literals for its own boundary check. `tests/providers/test_claude_argv_modes.py` is
left out on purpose: it imports the pure argv builder and runs no provider.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
LIVE_MODULE = "bureau.providers.claude_cli"

PLANNING_TEST_MODULES: tuple[str, ...] = (
    "tests/rules/test_ast_preflight.py",
    "tests/rules/test_conductor_schemas.py",
    "tests/rules/test_planning_rules.py",
    "tests/rules/test_planning_review.py",
    "tests/worker/test_conductor_unit.py",
    "tests/worker/test_cold_artifact_review.py",
    "tests/worker/test_readonly_checkout.py",
    "tests/worker/test_planning_producer_unit.py",
    "tests/worker/test_planning_review_unit.py",
    "tests/worker/test_planning_e2e.py",
    "tests/repositories/test_planning_store.py",
    "tests/worker/test_spawn_phase_build_review_cold.py",
    "tests/rules/test_risk_scan.py",
    "tests/rules/test_phase_coverage.py",
    "tests/repositories/test_commit_scan_store.py",
    "tests/worker/test_git_commit_ops.py",
    "tests/worker/test_build_steps_seam.py",
    "tests/worker/test_bureau_lite_unit.py",
    "tests/worker/test_bureau_lite_e2e.py",
    "tests/worker/test_workflow_dispatch.py",
    "tests/api/test_run_create_targets.py",
    "tests/worker/test_code_review_e2e.py",
    "tests/rules/test_bug_fix_rules.py",
    "tests/worker/test_bug_fix_unit.py",
    "tests/worker/test_bug_fix_e2e.py",
    "tests/providers/test_third_party_gate.py",
    "tests/worker/test_third_party_policy_pg.py",
    "tests/repositories/test_spawn_actual_model.py",
    "tests/repositories/test_token_totals.py",
    "tests/worker/test_conductor_token_share.py",
)


def _names_live_module(name: str) -> bool:
    return name == LIVE_MODULE or name.startswith(f"{LIVE_MODULE}.")


def _str_arg(call: ast.Call, index: int, keyword: str) -> str | None:
    """The string constant passed at `index` or as `keyword`, else None."""
    node: ast.expr | None = call.args[index] if len(call.args) > index else None
    if node is None:
        node = next((k.value for k in call.keywords if k.arg == keyword), None)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _str_list_arg(call: ast.Call, index: int, keyword: str) -> list[str]:
    """The string constants in a list/tuple passed at `index` or as `keyword`."""
    node: ast.expr | None = call.args[index] if len(call.args) > index else None
    if node is None:
        node = next((k.value for k in call.keywords if k.arg == keyword), None)
    if not isinstance(node, ast.List | ast.Tuple):
        return []
    return [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]


def _dynamic_live_import(call: ast.Call) -> str | None:
    """`importlib.import_module(...)` (any spelling of the callee ending in `import_module`) or
    `__import__(...)` whose constant module name resolves to the live module."""
    func = call.func
    callee = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
    if callee == "import_module":
        name = _str_arg(call, 0, "name")
        package = _str_arg(call, 1, "package")
        if name is not None and name.startswith(".") and package is not None:
            depth = len(name) - len(name.lstrip("."))
            parts = package.split(".")
            anchor = parts[: len(parts) - (depth - 1)]
            name = ".".join([*anchor, name.lstrip(".")] if name.lstrip(".") else anchor)
        return name if name is not None and _names_live_module(name) else None
    if callee == "__import__":
        name = _str_arg(call, 0, "name")
        if name is None:
            return None
        if _names_live_module(name):
            return name
        for item in _str_list_arg(call, 3, "fromlist"):
            if _names_live_module(f"{name}.{item}"):
                return f"{name}.{item}"
    return None


def _live_imports(source: str, module_path: str) -> list[str]:
    """Every import that names `bureau.providers.claude_cli`, relative imports resolved against
    `module_path` (a dotted module name such as `tests.worker.test_x`), plus constant-named
    `import_module` / `__import__` calls. A string literal anywhere else is not an import."""
    package = module_path.split(".")[:-1]
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            dynamic = _dynamic_live_import(node)
            if dynamic is not None:
                found.append(dynamic)
        elif isinstance(node, ast.Import):
            found.extend(a.name for a in node.names if _names_live_module(a.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                anchor = package[: len(package) - (node.level - 1)]
                base = ".".join([*anchor, node.module] if node.module else anchor)
            else:
                base = node.module or ""
            if _names_live_module(base):
                found.append(base)
                continue
            # `from bureau.providers import claude_cli` binds the module through its alias.
            found.extend(
                f"{base}.{a.name}" for a in node.names if _names_live_module(f"{base}.{a.name}")
            )
    return found


def _live_markers(source: str) -> list[int]:
    """Line numbers of every `live` marker (decorator, pytestmark, param): `<anything>.mark.live`
    (so `pytest.mark.live` under any `import pytest as` alias), `<m>.live` where `m` is bound by
    `from pytest import mark [as m]`, and `getattr(<either mark>, "live")`.

    shortcut: a mark bound by assignment (`m = pytest.mark`) or a computed marker name is not
    followed; add it here if a planning test ever needs that spelling."""
    tree = ast.parse(source)
    mark_names = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "pytest" and not node.level
        for alias in node.names
        if alias.name == "mark"
    }

    def is_mark(node: ast.expr) -> bool:
        if isinstance(node, ast.Attribute):
            return node.attr == "mark"
        return isinstance(node, ast.Name) and node.id in mark_names

    def is_live(node: ast.expr) -> bool:
        if isinstance(node, ast.Attribute):
            return node.attr == "live" and is_mark(node.value)
        return (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and is_mark(node.args[0])
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value == "live"
        )

    return sorted(
        node.lineno for node in ast.walk(tree) if isinstance(node, ast.expr) and is_live(node)
    )


def _dotted(rel_path: str) -> str:
    return rel_path.removesuffix(".py").replace("/", ".")


def test_every_listed_planning_module_exists() -> None:
    missing = [rel for rel in PLANNING_TEST_MODULES if not (REPO_ROOT / rel).is_file()]
    assert missing == []


@pytest.mark.parametrize("rel_path", PLANNING_TEST_MODULES)
def test_planning_module_has_no_live_provider_import_or_marker(rel_path: str) -> None:
    source = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
    assert _live_imports(source, _dotted(rel_path)) == []
    assert _live_markers(source) == []


@pytest.mark.parametrize(
    "snippet",
    [
        "import bureau.providers.claude_cli",
        "import bureau.providers.claude_cli as cli",
        "from bureau.providers import claude_cli",
        "from bureau.providers.claude_cli import ClaudeCliProvider",
        "from bureau import providers\nfrom bureau.providers import base, claude_cli",
        'import importlib\nimportlib.import_module("bureau.providers.claude_cli")',
        'from importlib import import_module\nimport_module("bureau.providers.claude_cli")',
        'import importlib\nimportlib.import_module(name="bureau.providers.claude_cli")',
        'import importlib\nimportlib.import_module(".claude_cli", "bureau.providers")',
        '__import__("bureau.providers.claude_cli")',
        '__import__("bureau.providers", None, None, ["claude_cli"])',
        '__import__("bureau.providers", fromlist=("claude_cli",))',
    ],
)
def test_live_import_detector_catches(snippet: str) -> None:
    assert _live_imports(snippet, "tests.worker.test_x") != []


def test_live_import_detector_resolves_relative_imports() -> None:
    assert _live_imports("from ...providers import claude_cli", "bureau.worker.x.y") != []
    assert _live_imports("from ..providers.claude_cli import f", "bureau.worker.y") != []


@pytest.mark.parametrize(
    "snippet",
    [
        "from bureau.providers.base import SpawnSpec",
        "import bureau.providers.base",
        'TEXT = "import bureau.providers.claude_cli"',
        "from bureau.providers import claude_cli_notes",
        'NAME = "bureau.providers.claude_cli"',
        'import importlib\nimportlib.import_module("bureau.providers.base")',
        '__import__("bureau.providers", fromlist=["base"])',
        'print("bureau.providers.claude_cli")',
    ],
)
def test_live_import_detector_allows(snippet: str) -> None:
    assert _live_imports(snippet, "tests.worker.test_x") == []


@pytest.mark.parametrize(
    "snippet",
    [
        "import pytest\n@pytest.mark.live\ndef test_x() -> None: ...\n",
        "import pytest\npytestmark = [pytest.mark.live]\n",
        "from pytest import mark\n@mark.live\ndef test_x() -> None: ...\n",
        "from pytest import mark as m\npytestmark = m.live\n",
        "import pytest as pt\npytestmark = pt.mark.live\n",
        'import pytest\npytestmark = getattr(pytest.mark, "live")\n',
        'from pytest import mark\npytestmark = getattr(mark, "live")\n',
    ],
)
def test_live_marker_detector_catches(snippet: str) -> None:
    assert _live_markers(snippet) == [2]


@pytest.mark.parametrize(
    "snippet",
    [
        "import pytest\npytestmark = pytest.mark.postgres\n",
        "from pytest import mark\npytestmark = mark.postgres\n",
        'import pytest\npytestmark = getattr(pytest.mark, "postgres")\n',
        'TEXT = "pytest.mark.live"\n',
        "live = object()\nvalue = settings.live\n",
    ],
)
def test_live_marker_detector_allows(snippet: str) -> None:
    assert _live_markers(snippet) == []
