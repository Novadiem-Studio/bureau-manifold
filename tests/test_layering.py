"""Architectural layering checks (novadiem-engineering Rule 15, Spec Section 2.2, AC-1).

Enforces:
1. Only `src/bureau/repositories/` (and `ops/migrate.py`) may import `psycopg` or `psycopg_pool`
   or embed SQL DML/DDL statements.
2. `src/bureau/rules/` is pure: zero database, subprocess, socket, HTTP, or FastAPI/MCP imports.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "bureau"

FORBIDDEN_DB_MODULES = frozenset({"psycopg", "psycopg_pool"})
FORBIDDEN_RULES_MODULES = frozenset(
    {
        "psycopg",
        "psycopg_pool",
        "subprocess",
        "socket",
        "http",
        "urllib",
        "httpx",
        "httpx2",
        "fastapi",
        "starlette",
        "uvicorn",
        "mcp",
    }
)

SQL_STATEMENT_RE = re.compile(
    r"^\s*(select|insert\s+into|update\s+\w+\s+set|delete\s+from|create\s+table|alter\s+table)\b",
    re.IGNORECASE | re.MULTILINE,
)


def _imported_roots(tree: ast.AST) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".", 1)[0])
    return roots


def _string_literals(tree: ast.AST) -> list[str]:
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append(node.value)
    return out


def test_only_repositories_import_psycopg_or_embed_sql() -> None:
    violations: list[str] = []
    for py_file in sorted(SRC_ROOT.rglob("*.py")):
        rel = py_file.relative_to(SRC_ROOT)
        if rel.parts[0] == "repositories":
            continue
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))
        bad_imports = _imported_roots(tree) & FORBIDDEN_DB_MODULES
        if bad_imports:
            violations.append(f"{rel}: imports forbidden DB module(s) {sorted(bad_imports)}")
        for literal in _string_literals(tree):
            if "bureau." in literal.lower() and SQL_STATEMENT_RE.search(literal):
                violations.append(f"{rel}: embeds SQL statement touching schema bureau.*")
    assert violations == []


def test_rules_package_is_pure() -> None:
    rules_dir = SRC_ROOT / "rules"
    if not rules_dir.exists():
        return
    violations: list[str] = []
    for py_file in sorted(rules_dir.rglob("*.py")):
        rel = py_file.relative_to(SRC_ROOT)
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        roots = _imported_roots(tree)
        bad = roots & FORBIDDEN_RULES_MODULES
        if bad:
            violations.append(f"{rel}: imports non-pure module(s) {sorted(bad)}")
        for node in ast.walk(tree):
            outer_prefixes = (
                "bureau.repositories",
                "bureau.providers",
                "bureau.services",
                "bureau.api",
                "bureau.worker",
            )
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith(outer_prefixes)
            ):
                violations.append(f"{rel}: imports outer layer {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(outer_prefixes):
                        violations.append(f"{rel}: imports outer layer {alias.name}")
    assert violations == []
