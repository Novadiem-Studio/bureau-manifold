"""`ops/run_report.sql`: six read-only result sets over exactly one run (AC-14)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest

from bureau.models import FindingInput, TokenUsage
from bureau.repositories.postgres import PostgresStore

pytestmark = pytest.mark.postgres

REPORT_SQL = Path(__file__).resolve().parents[2] / "ops" / "run_report.sql"

SECTION_COLUMNS: list[tuple[str, list[str]]] = [
    (
        "run",
        ["run_id", "slug", "workflow", "status", "phase", "created_at", "closed_at", "elapsed"],
    ),
    (
        "spawns",
        [
            "spawn_id",
            "role",
            "host",
            "configured_model",
            "actual_model",
            "override_reason",
            "attempt_no",
            "is_rework",
            "status",
            "turns",
            "input_tokens",
            "cache_create_tokens",
            "cache_read_tokens",
            "output_tokens",
            "advisor_tokens",
            "started_at",
            "ended_at",
            "wall_time",
        ],
    ),
    (
        "spawn_totals",
        [
            "role",
            "spawns",
            "turns",
            "input_tokens",
            "cache_create_tokens",
            "cache_read_tokens",
            "output_tokens",
            "advisor_tokens",
            "wall_time",
        ],
    ),
    (
        "verdicts",
        [
            "verdict_id",
            "review_mode",
            "decision",
            "spawn_id",
            "git_head_sha",
            "diff_sha",
            "blockers",
            "warnings",
            "findings_open",
        ],
    ),
    (
        "gate_runs",
        [
            "gate_run_id",
            "gate_name",
            "mode",
            "head_sha",
            "exit_code",
            "duration_ms",
            "outcome_tag",
            "created_at",
        ],
    ),
    (
        "checkpoints",
        [
            "checkpoint_id",
            "seq_no",
            "kind",
            "status",
            "raised_at",
            "resolved_at",
            "parked",
            "decided_source",
            "decision_text",
        ],
    ),
]

HEAD_SHA = "a" * 40
DIFF_SHA = "b" * 64


def _execute_report(dsn: str, run_id: int) -> list[tuple[list[str], list[dict[str, Any]]]]:
    """Run the whole file once in a read-only session and walk every result set."""
    sql_text = REPORT_SQL.read_text(encoding="utf-8")
    sections: list[tuple[list[str], list[dict[str, Any]]]] = []
    with (
        psycopg.connect(
            dsn, autocommit=True, options="-c default_transaction_read_only=on"
        ) as conn,
        conn.cursor() as cur,
    ):
        cur.execute("select set_config('bureau_report.run_id', %s, false)", (str(run_id),))
        cur.execute(sql_text)
        while True:
            assert cur.description is not None
            names = [col.name for col in cur.description]
            rows = [dict(zip(names, row, strict=True)) for row in cur.fetchall()]
            sections.append((names, rows))
            if not cur.nextset():
                break
    return sections


def _seed_run(store: PostgresStore, *, slug: str, project_id: int) -> dict[str, Any]:
    run = store.create_run(
        slug=slug,
        project_id=project_id,
        title=f"Report fixture {slug}",
        workflow="build-review-cold",
    )
    builder = store.start_spawn(
        run_id=run.id,
        role="systemsmith",
        host="claude",
        configured_model="opus",
        actual_model="opus",
        attempt_no=1,
    )
    builder = store.finish_spawn(
        builder.id,
        status="complete",
        usage=TokenUsage(
            turns=7,
            input_tokens=1100,
            cache_create_tokens=2200,
            cache_read_tokens=33000,
            output_tokens=440,
            advisor_tokens=55,
        ),
    )
    reviewer = store.start_spawn(
        run_id=run.id,
        role="cold_reviewer",
        host="claude",
        configured_model="opus",
        actual_model="opus",
        attempt_no=2,
        override_reason="bounce escalation",
        is_rework=True,
    )
    reviewer = store.finish_spawn(
        reviewer.id,
        status="complete",
        usage=TokenUsage(
            turns=3,
            input_tokens=900,
            cache_create_tokens=1200,
            cache_read_tokens=8000,
            output_tokens=310,
            advisor_tokens=0,
        ),
    )
    verdict = store.record_verdict(
        run_id=run.id,
        spawn_id=reviewer.id,
        review_mode="build_diff",
        decision="BLOCKED",
        git_head_sha=HEAD_SHA,
        diff_sha=DIFF_SHA,
        findings=[
            FindingInput(
                code="missing-guard",
                severity="blocker",
                root_domain="code",
                anchor_path="src/atlas/service.py",
                anchor_quote="def handle",
                summary="The handler drops its null check.",
            ),
            FindingInput(
                code="loose-name",
                severity="warning",
                root_domain="code",
                anchor_path="src/atlas/service.py",
                anchor_quote="tmp",
                summary="A variable name is unclear.",
            ),
        ],
    )
    gate = store.record_gate_run(
        run_id=run.id,
        mode="local",
        head_sha=HEAD_SHA,
        gate_name="pytest",
        exit_code=0,
        duration_ms=4321,
        log_text="ok",
    )
    checkpoint = store.create_checkpoint(
        run_id=run.id, kind="routine", question="Ship the atlas change?"
    )
    decided, applied = store.decide_checkpoint(
        checkpoint.id, decision_text="approve", source="mcp", enqueue=False
    )
    assert applied
    return {
        "run": run,
        "spawns": [builder, reviewer],
        "verdict": verdict,
        "gate": gate,
        "checkpoint": decided,
    }


def test_report_returns_six_sections_for_one_run_only(
    migrated_db_urls: dict[str, str], store: PostgresStore
) -> None:
    project = store.upsert_project(slug="atlas-service", github_repo="acme-org/atlas-service")
    seeded_a = _seed_run(store, slug="20261214-report-run-a", project_id=project.id)
    seeded_b = _seed_run(store, slug="20261214-report-run-b", project_id=project.id)
    run_a = seeded_a["run"]
    # No store method closes a finding yet, so close run A's warning directly as the owner role
    # (setup only); the report must then count it in warnings but not in findings_open.
    with psycopg.connect(migrated_db_urls["owner"], autocommit=True) as owner_conn:
        closed = owner_conn.execute(
            "update bureau.findings set status = 'closed'"
            " where verdict_id = %s and code = 'loose-name'",
            (seeded_a["verdict"].id,),
        )
        assert closed.rowcount == 1
    b_ids = {
        "run": {seeded_b["run"].id},
        "spawns": {s.id for s in seeded_b["spawns"]},
        "verdicts": {seeded_b["verdict"].id},
        "gate_runs": {seeded_b["gate"].id},
        "checkpoints": {seeded_b["checkpoint"].id},
    }

    sections = _execute_report(migrated_db_urls["service"], run_a.id)

    assert [names for names, _ in sections] == [cols for _, cols in SECTION_COLUMNS]
    run_rows, spawn_rows, total_rows, verdict_rows, gate_rows, cp_rows = (
        rows for _, rows in sections
    )

    # 1. run
    assert len(run_rows) == 1
    run_row = run_rows[0]
    assert run_row["run_id"] == run_a.id
    assert run_row["slug"] == "20261214-report-run-a"
    assert run_row["workflow"] == "build-review-cold"
    assert run_row["closed_at"] is None
    assert isinstance(run_row["elapsed"], timedelta)
    assert run_row["elapsed"] >= timedelta(0)

    # 2. spawns: two rows, five token counts each, non-null wall time
    assert [r["spawn_id"] for r in spawn_rows] == [s.id for s in seeded_a["spawns"]]
    builder_row, reviewer_row = spawn_rows
    assert (
        builder_row["role"],
        builder_row["host"],
        builder_row["configured_model"],
        builder_row["actual_model"],
        builder_row["attempt_no"],
        builder_row["is_rework"],
        builder_row["status"],
    ) == ("systemsmith", "claude", "opus", "opus", 1, False, "complete")
    assert (
        builder_row["turns"],
        builder_row["input_tokens"],
        builder_row["cache_create_tokens"],
        builder_row["cache_read_tokens"],
        builder_row["output_tokens"],
        builder_row["advisor_tokens"],
    ) == (7, 1100, 2200, 33000, 440, 55)
    assert (
        reviewer_row["role"],
        reviewer_row["override_reason"],
        reviewer_row["attempt_no"],
        reviewer_row["is_rework"],
    ) == ("cold_reviewer", "bounce escalation", 2, True)
    assert (
        reviewer_row["turns"],
        reviewer_row["input_tokens"],
        reviewer_row["cache_create_tokens"],
        reviewer_row["cache_read_tokens"],
        reviewer_row["output_tokens"],
        reviewer_row["advisor_tokens"],
    ) == (3, 900, 1200, 8000, 310, 0)
    for row in spawn_rows:
        assert row["wall_time"] is not None
        assert row["wall_time"] == row["ended_at"] - row["started_at"]

    # 3. spawn_totals: one row per role, summed from run A only
    assert [r["role"] for r in total_rows] == ["cold_reviewer", "systemsmith"]
    totals = {r["role"]: r for r in total_rows}
    assert totals["systemsmith"]["spawns"] == 1
    assert totals["systemsmith"]["turns"] == 7
    assert totals["systemsmith"]["cache_read_tokens"] == 33000
    assert totals["cold_reviewer"]["output_tokens"] == 310
    assert totals["systemsmith"]["wall_time"] == builder_row["wall_time"]

    # 4. verdicts: finding counts by severity and still-raised
    assert len(verdict_rows) == 1
    verdict_row = verdict_rows[0]
    assert verdict_row["verdict_id"] == seeded_a["verdict"].id
    assert verdict_row["review_mode"] == "build_diff"
    assert verdict_row["decision"] == "BLOCKED"
    assert verdict_row["spawn_id"] == seeded_a["spawns"][1].id
    assert verdict_row["git_head_sha"] == HEAD_SHA
    assert verdict_row["diff_sha"] == DIFF_SHA
    # Two findings, the warning closed in setup: findings_open is one below the total.
    assert (verdict_row["blockers"], verdict_row["warnings"], verdict_row["findings_open"]) == (
        1,
        1,
        1,
    )
    assert verdict_row["findings_open"] == verdict_row["blockers"] + verdict_row["warnings"] - 1

    # 5. gate_runs: duration reported, outcome_tag null (nothing writes it yet)
    assert len(gate_rows) == 1
    gate_row = gate_rows[0]
    assert gate_row["gate_run_id"] == seeded_a["gate"].id
    assert (gate_row["gate_name"], gate_row["mode"], gate_row["head_sha"]) == (
        "pytest",
        "local",
        HEAD_SHA,
    )
    assert (gate_row["exit_code"], gate_row["duration_ms"]) == (0, 4321)
    assert gate_row["outcome_tag"] is None
    assert gate_row["created_at"] is not None

    # 6. checkpoints: parked is resolved_at - raised_at for a decided checkpoint
    assert len(cp_rows) == 1
    cp_row = cp_rows[0]
    assert cp_row["checkpoint_id"] == seeded_a["checkpoint"].id
    assert (cp_row["seq_no"], cp_row["kind"], cp_row["status"]) == (1, "routine", "resolved")
    assert cp_row["resolved_at"] is not None
    assert cp_row["parked"] == cp_row["resolved_at"] - cp_row["raised_at"]
    assert cp_row["decided_source"] == "mcp"
    assert cp_row["decision_text"] == "approve"

    # No run B row in any section.
    assert run_row["run_id"] not in b_ids["run"]
    assert not {r["spawn_id"] for r in spawn_rows} & b_ids["spawns"]
    assert not {r["verdict_id"] for r in verdict_rows} & b_ids["verdicts"]
    assert not {r["gate_run_id"] for r in gate_rows} & b_ids["gate_runs"]
    assert not {r["checkpoint_id"] for r in cp_rows} & b_ids["checkpoints"]

    # The session the report ran in refuses writes, so the file cannot have written anything;
    # and with the setting unset the report errors instead of returning some other run.
    with psycopg.connect(
        migrated_db_urls["service"],
        autocommit=True,
        options="-c default_transaction_read_only=on",
    ) as conn:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("update bureau.runs set phase = 'tampered' where id = %s", (run_a.id,))
        with pytest.raises(psycopg.errors.UndefinedObject):
            conn.execute(REPORT_SQL.read_text(encoding="utf-8"))
