"""Apply migrations/NNNN_*.sql to the Bureau database, forward-only, one transaction per file.

    BUREAU_MIGRATE_DATABASE_URL=... uv run python -m ops.migrate [--dir PATH]

Connect as `bureau_owner` (non-superuser). Superuser logins, top-level transaction-control
statements inside SQL files, checksum drift on applied migrations, and out-of-order pending
files are refused before any migration runs.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TextIO

import psycopg
from psycopg.pq import TransactionStatus

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
URL_ENV = "BUREAU_MIGRATE_DATABASE_URL"
LOCK_KEY = 8_402_514_829_102

FILE_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
CREATE_ROLE_LINE = re.compile(
    r"^[ \t]*create[ \t]+role[ \t]+([a-z_][a-z0-9_]*)\b[^;\n]*;[ \t]*(--[^\n]*)?$",
    re.IGNORECASE | re.MULTILINE,
)

SETUP = (
    "create schema if not exists bureau_migrate",
    "revoke all on schema bureau_migrate from public",
    "create table if not exists bureau_migrate.applied_versions ("
    " version integer primary key,"
    " name text not null unique,"
    " sha256 text not null,"
    " applied_at timestamptz not null default now())",
)

ROLE_ATTRIBUTES = (
    "select r.rolcanlogin, r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb,"
    " r.rolreplication,"
    " exists (select 1 from pg_auth_members m where m.member = r.oid)"
    " from pg_roles r where r.rolname = %s"
)

_TXN_WORDS = frozenset(
    {"begin", "start", "commit", "end", "rollback", "abort", "savepoint", "release"}
)


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    text: str
    sha256: str


class MigrationError(Exception):
    def __init__(self, message: str, *, rolled_back: bool = True) -> None:
        super().__init__(message)
        self.rolled_back = rolled_back


def _dollar_tag(sql: str, i: int) -> str | None:
    j = i + 1
    while j < len(sql) and (sql[j].isalnum() or sql[j] == "_"):
        j += 1
    if j >= len(sql) or sql[j] != "$":
        return None
    tag = sql[i : j + 1]
    if len(tag) > 2 and tag[1].isdigit():
        return None
    return tag


def transaction_control(sql: str) -> str | None:
    """Return the first top-level transaction-control keyword in `sql`, or None."""
    n = len(sql)
    i = 0
    words: list[str] = []
    while i < n:
        c = sql[i]
        if c == "-" and sql.startswith("--", i):
            nl = sql.find("\n", i)
            i = n if nl < 0 else nl + 1
        elif c == "/" and sql.startswith("/*", i):
            depth, i = 1, i + 2
            while i < n and depth:
                if sql.startswith("/*", i):
                    depth, i = depth + 1, i + 2
                elif sql.startswith("*/", i):
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
        elif c == "'":
            escapes = i > 0 and sql[i - 1] in "eE"
            i += 1
            while i < n:
                if (escapes and sql[i] == "\\") or sql.startswith("''", i):
                    i += 2
                elif sql[i] == "'":
                    i += 1
                    break
                else:
                    i += 1
        elif c == '"':
            i += 1
            while i < n:
                if sql.startswith('""', i):
                    i += 2
                elif sql[i] == '"':
                    i += 1
                    break
                else:
                    i += 1
        elif (
            c == "$"
            and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] in "_$"))
            and (tag := _dollar_tag(sql, i))
        ):
            close = sql.find(tag, i + len(tag))
            i = n if close < 0 else close + len(tag)
        elif c == ";":
            words = []
            i += 1
        elif c.isalpha() or c == "_":
            j = i
            while j < n and (sql[j].isalnum() or sql[j] in "_$"):
                j += 1
            if len(words) < 2:
                words.append(sql[i:j].lower())
                if len(words) == 1 and words[0] in _TXN_WORDS:
                    return words[0].upper()
                if words == ["prepare", "transaction"]:
                    return "PREPARE TRANSACTION"
            i = j
        else:
            i += 1
    return None


def load_migrations(directory: Path) -> list[Migration]:
    if not directory.is_dir():
        raise MigrationError(f"{directory} is not a directory.")
    found: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        match = FILE_NAME.match(path.name)
        if match is None:
            raise MigrationError(f"{path.name}: invalid migration filename (want NNNN_name.sql).")
        data = path.read_bytes()
        text = data.decode("utf-8")
        keyword = transaction_control(text)
        if keyword is not None:
            raise MigrationError(f"{path.name} contains top-level {keyword}.")
        found.append(
            Migration(
                version=int(match.group(1)),
                name=path.name,
                text=text,
                sha256=hashlib.sha256(data).hexdigest(),
            )
        )
    if not found:
        raise MigrationError(f"no migration files in {directory}.")
    found.sort(key=lambda m: m.version)
    for earlier, later in zip(found, found[1:], strict=False):
        if earlier.version == later.version:
            raise MigrationError(
                f"{earlier.name} and {later.name} share version {earlier.version}."
            )
    return found


def applied_versions(conn: psycopg.Connection[Any]) -> dict[int, tuple[str, str]]:
    rows = conn.execute(
        "select version, name, sha256 from bureau_migrate.applied_versions order by version"
    ).fetchall()
    return {int(v): (str(n), str(s)) for v, n, s in rows}


def check_applied(files: list[Migration], applied: dict[int, tuple[str, str]]) -> None:
    by_version = {m.version: m for m in files}
    for version, (name, sha) in applied.items():
        current = by_version.get(version)
        if current is None:
            raise MigrationError(f"{name} is applied but missing from migrations directory.")
        if current.name != name or current.sha256 != sha:
            raise MigrationError(f"{current.name}: checksum differs from applied {name}.")


def check_order(pending: list[Migration], applied: dict[int, tuple[str, str]]) -> None:
    if not applied:
        return
    latest = max(applied)
    for migration in pending:
        if migration.version < latest:
            raise MigrationError(
                f"{migration.name} is numbered below latest applied version {latest:04d}."
            )


def role_problem(conn: psycopg.Connection[Any], role: str) -> str | None:
    row = conn.execute(ROLE_ATTRIBUTES, (role,)).fetchone()
    if row is None:
        return None
    login, superuser, bypassrls, createrole, createdb, replication, member = (
        bool(v) for v in row
    )
    wrong = [
        label
        for label, bad in (
            ("cannot log in", not login),
            ("is a superuser", superuser),
            ("has BYPASSRLS", bypassrls),
            ("has CREATEROLE", createrole),
            ("has CREATEDB", createdb),
            ("has REPLICATION", replication),
            ("is a member of another role", member),
        )
        if bad
    ]
    if not wrong:
        return None
    return f"role {role} already exists ({', '.join(wrong)})"


def check_roles(conn: psycopg.Connection[Any], pending: list[Migration]) -> None:
    for migration in pending:
        for match in CREATE_ROLE_LINE.finditer(migration.text):
            problem = role_problem(conn, match.group(1).lower())
            if problem is not None:
                raise MigrationError(f"{migration.name}: {problem}")


def skip_existing_roles(conn: psycopg.Connection[Any], text: str) -> tuple[str, list[str]]:
    skipped: list[str] = []

    def replace(match: re.Match[str]) -> str:
        role = match.group(1).lower()
        if conn.execute(ROLE_ATTRIBUTES, (role,)).fetchone() is None:
            return match.group(0)
        problem = role_problem(conn, role)
        if problem is not None:
            raise MigrationError(problem)
        skipped.append(role)
        return f"-- ops.migrate skipped existing role {role}"

    return CREATE_ROLE_LINE.sub(replace, text), skipped


def _rollback(conn: psycopg.Connection[Any]) -> bool:
    try:
        conn.rollback()
    except psycopg.Error:
        return False
    return not conn.broken


def apply_one(conn: psycopg.Connection[Any], migration: Migration, out: TextIO) -> None:
    try:
        text, skipped = skip_existing_roles(conn, migration.text)
        conn.execute(text.encode("utf-8"))
        if conn.info.transaction_status != TransactionStatus.INTRANS:
            raise MigrationError(
                f"{migration.name} terminated its own transaction.", rolled_back=False
            )
        conn.execute("reset role")
        conn.execute(
            "insert into bureau_migrate.applied_versions (version, name, sha256)"
            " values (%s, %s, %s)",
            (migration.version, migration.name, migration.sha256),
        )
    except MigrationError:
        _rollback(conn)
        raise
    except psycopg.Error as exc:
        detail = exc.diag.message_primary or type(exc).__name__
        _rollback(conn)
        raise MigrationError(f"{migration.name} failed: {detail}") from exc

    conn.commit()
    for role in skipped:
        print(f"{migration.name}: role {role} already exists, skipped", file=out)
    print(f"{migration.name} applied", file=out)


def run(conn: psycopg.Connection[Any], files: list[Migration], out: TextIO) -> int:
    conn.execute("select pg_advisory_lock(%s)", (LOCK_KEY,))
    conn.commit()
    try:
        row = conn.execute("select rolsuper from pg_roles where rolname = current_user").fetchone()
        if row is None or bool(row[0]):
            _rollback(conn)
            print("Refused: connected login is a superuser; run as bureau_owner.", file=out)
            return 1
        for required_role in ("bureau_owner", "bureau_service"):
            if conn.execute(ROLE_ATTRIBUTES, (required_role,)).fetchone() is None:
                _rollback(conn)
                print(
                    f"Refused: missing role {required_role}; run ops/bootstrap_roles.sql first.",
                    file=out,
                )
                return 1
            prob = role_problem(conn, required_role)
            if prob is not None:
                _rollback(conn)
                print(f"Refused: {prob}", file=out)
                return 1
        for statement in SETUP:
            conn.execute(statement.encode("utf-8"))
        conn.commit()
        applied = applied_versions(conn)
        check_applied(files, applied)
        pending = [m for m in files if m.version not in applied]
        check_order(pending, applied)
        check_roles(conn, pending)
        conn.commit()
        if not pending:
            print(f"Nothing to apply: {len(applied)} file(s) already applied.", file=out)
            return 0
        for migration in pending:
            apply_one(conn, migration, out)
        print(f"Applied {len(pending)} file(s).", file=out)
        return 0
    except (MigrationError, psycopg.Error) as exc:
        _rollback(conn)
        print(f"Refused: {exc}", file=out)
        return 1
    finally:
        try:
            conn.rollback()
            conn.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))
            conn.commit()
        except psycopg.Error:
            pass


def main(argv: list[str] | None = None, out: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply Bureau migrations forward-only.")
    parser.add_argument("--dir", type=Path, default=MIGRATIONS_DIR)
    args = parser.parse_args(argv)
    out = out if out is not None else sys.stdout
    url = os.environ.get(URL_ENV)
    if not url:
        print(f"{URL_ENV} is not set.", file=sys.stderr)
        return 2
    try:
        files = load_migrations(args.dir)
    except MigrationError as exc:
        print(f"Refused: {exc}", file=out)
        return 1
    try:
        conn = psycopg.connect(url, connect_timeout=5)
    except psycopg.Error as exc:
        print(f"Could not connect ({type(exc).__name__}).", file=sys.stderr)
        return 1
    try:
        return run(conn, files, out)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
