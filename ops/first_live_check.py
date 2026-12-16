"""Check one finished run against the first-live-run exit criteria (R-11, D-13).

    BUREAU_DATABASE_URL=... .venv/bin/python -m ops.first_live_check --run-slug <slug>
    BUREAU_DATABASE_URL=... .venv/bin/python -m ops.first_live_check --run-slug <slug> --report

Reads three sources and writes nothing: the database (one read-only session), the pushed
branch head (`git ls-remote`) with the diff hash (`git diff` in the run worktree), and the
process table (`ps`). Prints one `PASS <name>` or `FAIL <name>: <reason>` line per criterion
and exits 0 only if all seven pass. With `--report` it prints the six sections of
`ops/run_report.sql` instead.

The output is pasted into a public run card, so every reason is a fixed constant from this
module plus counts, spawn or job ids and pids. Git stderr is discarded; the remote URL,
worktree path, branch name and DSN are never printed, and no exception text is either.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

ENV_DATABASE_URL = "BUREAU_DATABASE_URL"
DB_URL_REFUSED_MESSAGE = "Refused: BUREAU_DATABASE_URL is not set."
CONNECT_FAILED_MESSAGE = "Could not connect ({name})."
CHECK_FAILED_MESSAGE = "Check failed ({name})."
REPORT_FAILED_MESSAGE = "Report failed ({name})."
RUN_NOT_FOUND_MESSAGE = "Run not found."

REPORT_SQL = Path(__file__).resolve().parent / "run_report.sql"
REPORT_SECTIONS = ("run", "spawns", "spawn_totals", "verdicts", "gate_runs", "checkpoints")

CRITERIA = (
    "run_state",
    "no_started_spawns",
    "spawn_tokens",
    "verdict_head",
    "verdict_diff",
    "no_leased_job",
    "no_leftover_process",
)

GIT_TIMEOUT_SECONDS = 60
PS_TIMEOUT_SECONDS = 60

# Fixed reasons (D-13). Nothing else but counts and ids ever follows "FAIL <name>: ".
RUN_NOT_FOUND = "run not found"
NO_RUN = "no run"
RUN_QUEUED = "run is queued"
RUN_RUNNING = "run is running"
STARTED_SPAWNS = "started spawns"
NO_MAGE_SPAWN = "no mage spawn"
NO_COLD_REVIEWER_SPAWN = "no cold_reviewer spawn"
MISSING_TOKENS = "missing or zero token counts"
NO_BUILD_DIFF_VERDICT = "no build_diff verdict"
NO_BRANCH = "run has no branch"
NO_RUN_HEAD = "run has no head"
VERDICT_HEAD_DIFFERS = "verdict head differs from run head"
BRANCH_NOT_ON_REMOTE = "branch not on remote"
REMOTE_UNREADABLE = "remote unreadable"
NO_PUSHED_HEAD = "no pushed head"
PUSHED_HEAD_DIFFERS = "pushed head differs"
WORKTREE_MISSING = "worktree missing"
DIFF_UNAVAILABLE = "diff unavailable"
DIFF_HASH_DIFFERS = "diff hash differs"
ARTIFACT_HASH_DIFFERS = "artifact hash differs"
LEASED_JOBS = "leased jobs"
LEFTOVER_PROCESSES = "leftover processes"
PROCESS_TABLE_UNREADABLE = "process table unreadable"
CHECK_ERROR = "check error ({name})"

KIND_WORKER = "worker"
KIND_CLAUDE = "claude"

_SHA1 = re.compile(r"^[0-9a-f]{40}$")
_TOKEN_COLUMNS = (
    "turns",
    "input_tokens",
    "cache_create_tokens",
    "cache_read_tokens",
    "output_tokens",
    "advisor_tokens",
)


class CriterionFailed(Exception):
    """Carries a fixed reason; never built from exception text or a configured value."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def read_process_table() -> str:
    # check=True: a failing `ps` must not read as an empty, all-clear process table.
    completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
        # -ww: an unwidened COMMAND is cut at the terminal width and can hide a fingerprint.
        ["ps", "-A", "-ww", "-o", "pid=,command="],  # noqa: S607 - fixed argv, no shell
        capture_output=True,
        text=True,
        timeout=PS_TIMEOUT_SECONDS,
        check=True,
    )
    return completed.stdout


def run_git(args: list[str], *, cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    """The single git seam. Raises `OSError`/`TimeoutExpired`; callers discard stderr."""
    return subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", *args],  # noqa: S607 - fixed argv, no shell
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_SECONDS,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        check=False,
    )


def lists_pid(ps_text: str, pid: int) -> bool:
    """True if `pid` leads one line of `ps_text`; a table missing it is not the whole host."""
    for line in ps_text.splitlines():
        parts = line.strip().split(None, 1)
        if parts and parts[0].isdigit() and int(parts[0]) == pid:
            return True
    return False


def find_leftover_processes(ps_text: str, self_pid: int) -> list[tuple[int, str]]:
    """Host-wide worker and run-started `claude` fingerprints (D-13, AC-15); pid and kind only.

    The check runs after the worker exited, so its children can no longer be told apart by
    parent pid or process group; an unrelated headless `claude -p` is a fail-safe false FAIL.
    """
    found: list[tuple[int, str]] = []
    for line in ps_text.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2 or not parts[0].isdigit():
            continue
        pid, command = int(parts[0]), parts[1]
        if pid == self_pid:
            continue
        tokens = command.split()
        if Path(tokens[0]).name == "grep":
            continue
        if "bureau.worker.main" in command:
            found.append((pid, KIND_WORKER))
        elif (
            "claude" in command
            and "-p" in tokens
            and "--no-session-persistence" in tokens
            and "--output-format json" in " ".join(tokens)
        ):
            found.append((pid, KIND_CLAUDE))
    return found


def run_report(
    conn: psycopg.Connection[Any], run_id: int
) -> list[tuple[list[str], list[tuple[Any, ...]]]]:
    """Execute `ops/run_report.sql` for one run and return (column names, rows) per section.

    `set_config(..., false)` lasts for the whole session, so it is set on every call; the
    caller passes a fresh connection opened for this check, never a pooled one.
    """
    sql_text = REPORT_SQL.read_text(encoding="utf-8")
    sections: list[tuple[list[str], list[tuple[Any, ...]]]] = []
    with conn.cursor() as cur:
        cur.execute("select set_config('bureau_report.run_id', %s, false)", (str(run_id),))
        cur.execute(sql_text.encode("utf-8"))
        while True:
            if cur.description is None:
                raise RuntimeError("report statement returned no result set")
            names = [col.name for col in cur.description]
            sections.append((names, [tuple(row) for row in cur.fetchall()]))
            if not cur.nextset():
                break
    return sections


@dataclass(frozen=True)
class _Run:
    id: int
    status: str
    branch: str | None
    base_sha: str | None
    head_sha: str | None
    worktree_path: str | None
    github_repo: str


_RUN_QUERY = (
    "select r.id, r.status, r.branch, r.base_sha, r.head_sha, r.worktree_path, p.github_repo"
    " from bureau.runs r join bureau.projects p on p.id = r.project_id where r.slug = %s"
)


def _load_run(conn: psycopg.Connection[Any], slug: str) -> _Run | None:
    row = conn.execute(_RUN_QUERY, (slug,)).fetchone()
    if row is None:
        return None
    return _Run(
        id=int(row[0]),
        status=str(row[1]),
        branch=row[2],
        base_sha=row[3],
        head_sha=row[4],
        worktree_path=row[5],
        github_repo=str(row[6]),
    )


def _ids(label: str, ids: list[int]) -> str:
    return f"{label} {len(ids)} ({', '.join(str(i) for i in ids)})"


@dataclass(frozen=True)
class _Verdict:
    git_head_sha: str | None
    diff_sha: str | None
    artifact_sha256: str | None


class _Checker:
    def __init__(
        self,
        conn: psycopg.Connection[Any],
        run: _Run,
        remote_url: str,
        ps_reader: Callable[[], str],
    ) -> None:
        self._conn = conn
        self._run = run
        self._remote_url = remote_url
        self._ps_reader = ps_reader
        self._verdict_loaded = False
        self._verdict: _Verdict | None = None
        self._pushed_done = False
        self._pushed: str | None = None

    def run_state(self) -> None:
        if self._run.status == "queued":
            raise CriterionFailed(RUN_QUEUED)
        if self._run.status == "running":
            raise CriterionFailed(RUN_RUNNING)

    def no_started_spawns(self) -> None:
        rows = self._conn.execute(
            "select id from bureau.spawns where run_id = %s and status = 'started' order by id",
            (self._run.id,),
        ).fetchall()
        if rows:
            raise CriterionFailed(_ids(STARTED_SPAWNS, [int(r[0]) for r in rows]))

    def spawn_tokens(self) -> None:
        rows = self._conn.execute(
            "select id, role, turns, input_tokens, cache_create_tokens, cache_read_tokens,"
            " output_tokens, advisor_tokens from bureau.spawns where run_id = %s order by id",
            (self._run.id,),
        ).fetchall()
        reasons: list[str] = []
        roles = {str(r[1]) for r in rows}
        if "mage" not in roles:
            reasons.append(NO_MAGE_SPAWN)
        if "cold_reviewer" not in roles:
            reasons.append(NO_COLD_REVIEWER_SPAWN)
        bad: list[int] = []
        for row in rows:
            counts = dict(zip(_TOKEN_COLUMNS, row[2:], strict=True))
            if (
                any(value is None for value in counts.values())
                or counts["output_tokens"] <= 0
                or counts["input_tokens"]
                + counts["cache_create_tokens"]
                + counts["cache_read_tokens"]
                <= 0
            ):
                bad.append(int(row[0]))
        if bad:
            reasons.append(_ids(MISSING_TOKENS, bad))
        if reasons:
            raise CriterionFailed("; ".join(reasons))

    def _latest_verdict(self) -> _Verdict | None:
        if not self._verdict_loaded:
            row = self._conn.execute(
                "select v.git_head_sha, v.diff_sha, a.sha256"
                " from bureau.verdicts v"
                " left join bureau.artifact_versions a on a.id = v.artifact_version_id"
                " where v.run_id = %s and v.review_mode = 'build_diff'"
                " order by v.id desc limit 1",
                (self._run.id,),
            ).fetchone()
            self._verdict = None if row is None else _Verdict(row[0], row[1], row[2])
            self._verdict_loaded = True
        return self._verdict

    def _pushed_head(self) -> str:
        """One `git ls-remote` per check; `verdict_diff` reuses its result."""
        if not self._pushed_done:
            self._pushed_done = True
            if self._run.branch is None:
                raise CriterionFailed(NO_BRANCH)
            ref = f"refs/heads/{self._run.branch}"
            try:
                completed = run_git(["ls-remote", self._remote_url, ref])
            except (OSError, subprocess.TimeoutExpired):
                raise CriterionFailed(REMOTE_UNREADABLE) from None
            if completed.returncode != 0:
                raise CriterionFailed(REMOTE_UNREADABLE)
            heads = [
                fields[0]
                for fields in (line.split("\t") for line in completed.stdout.splitlines())
                if len(fields) == 2 and fields[1] == ref
            ]
            if not heads:
                raise CriterionFailed(BRANCH_NOT_ON_REMOTE)
            if len(heads) != 1 or not _SHA1.match(heads[0]):
                raise CriterionFailed(REMOTE_UNREADABLE)
            self._pushed = heads[0]
        if self._pushed is None:
            raise CriterionFailed(NO_PUSHED_HEAD)
        return self._pushed

    def verdict_head(self) -> None:
        verdict = self._latest_verdict()
        pushed = self._pushed_head()
        if verdict is None:
            raise CriterionFailed(NO_BUILD_DIFF_VERDICT)
        if self._run.head_sha is None:
            raise CriterionFailed(NO_RUN_HEAD)
        if verdict.git_head_sha != self._run.head_sha:
            raise CriterionFailed(VERDICT_HEAD_DIFFERS)
        if pushed != self._run.head_sha:
            raise CriterionFailed(PUSHED_HEAD_DIFFERS)

    def verdict_diff(self) -> None:
        verdict = self._latest_verdict()
        if verdict is None:
            raise CriterionFailed(NO_BUILD_DIFF_VERDICT)
        try:
            pushed = self._pushed_head()
        except CriterionFailed:
            raise CriterionFailed(NO_PUSHED_HEAD) from None
        worktree = self._run.worktree_path
        if worktree is None or not Path(worktree).is_dir():
            raise CriterionFailed(WORKTREE_MISSING)
        if self._run.base_sha is None:
            raise CriterionFailed(DIFF_UNAVAILABLE)
        try:
            completed = run_git(
                ["diff", "--binary", f"{self._run.base_sha}..{pushed}"], cwd=worktree
            )
        except (OSError, subprocess.TimeoutExpired):
            raise CriterionFailed(DIFF_UNAVAILABLE) from None
        if completed.returncode != 0:
            raise CriterionFailed(DIFF_UNAVAILABLE)
        # Same recipe as `GitWorktreeManager.capture_diff`.
        diff_sha = hashlib.sha256(completed.stdout.encode("utf-8")).hexdigest()
        if diff_sha != verdict.diff_sha:
            raise CriterionFailed(DIFF_HASH_DIFFERS)
        if diff_sha != verdict.artifact_sha256:
            raise CriterionFailed(ARTIFACT_HASH_DIFFERS)

    def no_leased_job(self) -> None:
        rows = self._conn.execute(
            "select id from bureau.worker_jobs where run_id = %s and status = 'leased'"
            " order by id",
            (self._run.id,),
        ).fetchall()
        if rows:
            raise CriterionFailed(_ids(LEASED_JOBS, [int(r[0]) for r in rows]))

    def no_leftover_process(self) -> None:
        ps_text = self._ps_reader()
        self_pid = os.getpid()
        # A sandboxed or filtered `ps` that cannot see this process must not read as all-clear.
        if not lists_pid(ps_text, self_pid):
            raise CriterionFailed(PROCESS_TABLE_UNREADABLE)
        leftovers = find_leftover_processes(ps_text, self_pid)
        if leftovers:
            listed = ", ".join(f"{pid} {kind}" for pid, kind in leftovers)
            raise CriterionFailed(f"{LEFTOVER_PROCESSES} {len(leftovers)} ({listed})")


def _check_lines(checker: _Checker) -> list[tuple[str, str | None]]:
    results: list[tuple[str, str | None]] = []
    for name in CRITERIA:
        criterion: Callable[[], None] = getattr(checker, name)
        try:
            criterion()
        except CriterionFailed as failed:
            results.append((name, failed.reason))
        except Exception as exc:
            # Class name only: driver, git and OS errors can quote a DSN, URL or path.
            results.append((name, CHECK_ERROR.format(name=type(exc).__name__)))
        else:
            results.append((name, None))
    return results


def _print_results(results: Sequence[tuple[str, str | None]]) -> int:
    for name, reason in results:
        print(f"PASS {name}" if reason is None else f"FAIL {name}: {reason}")
    return 0 if all(reason is None for _, reason in results) else 1


def _cell(value: Any) -> str:
    if value is None:
        return ""
    # One row per line, one cell per tab: free-text cells must not break the layout.
    return str(value).replace("\t", " ").replace("\r", " ").replace("\n", " ")


def _print_report(sections: list[tuple[list[str], list[tuple[Any, ...]]]]) -> None:
    if len(sections) != len(REPORT_SECTIONS):
        raise RuntimeError("report returned an unexpected number of sections")
    lines: list[str] = []
    for title, (names, rows) in zip(REPORT_SECTIONS, sections, strict=True):
        lines.append(f"## {title}")
        lines.append("\t".join(names))
        lines.extend("\t".join(_cell(value) for value in row) for row in rows)
    print("\n".join(lines))


def main(
    argv: list[str] | None = None,
    environ: Mapping[str, str] | None = None,
    *,
    ps_reader: Callable[[], str] = read_process_table,
) -> int:
    parser = argparse.ArgumentParser(
        description="Check one Manifold run against the first-live-run exit criteria."
    )
    parser.add_argument("--run-slug", required=True)
    parser.add_argument(
        "--remote-url",
        default=None,
        help="default: https://github.com/<projects.github_repo>.git",
    )
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args(argv)

    env: Mapping[str, str] = environ if environ is not None else os.environ
    dsn = env.get(ENV_DATABASE_URL, "")
    if not dsn.strip():
        print(DB_URL_REFUSED_MESSAGE, file=sys.stderr)
        return 2

    try:
        # autocommit: one failed criterion query must not abort the session for the rest.
        conn = psycopg.connect(
            dsn,
            connect_timeout=5,
            options="-c default_transaction_read_only=on",
            autocommit=True,
        )
    except Exception as exc:
        # Class name only: a conninfo error can quote the DSN, host or password.
        print(CONNECT_FAILED_MESSAGE.format(name=type(exc).__name__), file=sys.stderr)
        return 1

    try:
        try:
            run = _load_run(conn, args.run_slug)
        except Exception as exc:
            print(CHECK_FAILED_MESSAGE.format(name=type(exc).__name__), file=sys.stderr)
            return 1

        if args.report:
            if run is None:
                print(RUN_NOT_FOUND_MESSAGE, file=sys.stderr)
                return 1
            try:
                sections = run_report(conn, run.id)
                _print_report(sections)
            except Exception as exc:
                print(REPORT_FAILED_MESSAGE.format(name=type(exc).__name__), file=sys.stderr)
                return 1
            return 0

        if run is None:
            return _print_results(
                [(CRITERIA[0], RUN_NOT_FOUND)] + [(name, NO_RUN) for name in CRITERIA[1:]]
            )

        remote_url = args.remote_url or f"https://github.com/{run.github_repo}.git"
        return _print_results(_check_lines(_Checker(conn, run, remote_url, ps_reader)))
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main(environ=os.environ))
