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
)


def _names_live_module(name: str) -> bool:
    return name == LIVE_MODULE or name.startswith(f"{LIVE_MODULE}.")


def _live_imports(source: str, module_path: str) -> list[str]:
    """Every import that names `bureau.providers.claude_cli`, relative imports resolved against
    `module_path` (a dotted module name such as `tests.worker.test_x`)."""
    package = module_path.split(".")[:-1]
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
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
    """Line numbers of every `<anything>.mark.live` attribute (decorator, pytestmark, param)."""
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Attribute)
        and node.attr == "live"
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "mark"
    ]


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
    ],
)
def test_live_import_detector_allows(snippet: str) -> None:
    assert _live_imports(snippet, "tests.worker.test_x") == []


def test_live_marker_detector() -> None:
    assert _live_markers("import pytest\n@pytest.mark.live\ndef test_x() -> None: ...\n") == [2]
    assert _live_markers("import pytest\npytestmark = [pytest.mark.live]\n") == [2]
    assert _live_markers("import pytest\npytestmark = pytest.mark.postgres\n") == []
