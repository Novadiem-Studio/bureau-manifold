"""Postgres 17 implementation of `Store` using `psycopg` + `psycopg_pool`."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from contextlib import contextmanager
from typing import Any, Literal, cast

import psycopg
from psycopg import sql
from psycopg.errors import (
    CheckViolation,
    DataError,
    ForeignKeyViolation,
    NotNullViolation,
    UniqueViolation,
)
from psycopg_pool import ConnectionPool

from bureau.exceptions import (
    ConflictError,
    DuplicateDeliveryError,
    InvalidRequestError,
    NotFoundError,
    StorageUnavailableError,
    WrongPhaseError,
)
from bureau.models import (
    ArtifactKind,
    ArtifactVersion,
    Checkpoint,
    CheckpointKind,
    CheckpointOption,
    CheckpointStatus,
    Command,
    CommandKind,
    CommandSource,
    CommitScan,
    DecidedSource,
    FindingDomain,
    FindingInput,
    FindingRecord,
    FindingSeverity,
    FindingStatus,
    GateRun,
    HealthProbe,
    LeasedJob,
    OpsSnapshot,
    ProbeOutcome,
    Project,
    ProjectGate,
    ReviewMode,
    RolePolicyConfig,
    RoutingPolicySnapshot,
    Run,
    RunDecision,
    RunStatus,
    RuntimeId,
    RunTokenTotals,
    SpawnRecord,
    SpawnStatus,
    SurfaceCode,
    TierName,
    TokenUsage,
    VerdictDecision,
    VerdictRecord,
    WorkflowId,
)


def _must_row(row: tuple[Any, ...] | None) -> tuple[Any, ...]:
    if row is None:
        raise RuntimeError("expected RETURNING row")
    return row


def _row_to_run(row: tuple[Any, ...]) -> Run:
    return Run(
        id=int(row[0]),
        slug=str(row[1]),
        project_id=int(row[2]),
        project_slug=str(row[3]),
        campaign_id=int(row[4]) if row[4] is not None else None,
        title=str(row[5]),
        workflow=cast(WorkflowId, str(row[6])),
        status=cast(RunStatus, str(row[7])),
        phase=str(row[8]),
        runtime=cast(RuntimeId, str(row[9])),
        full_tilt=bool(row[10]),
        worktree_path=str(row[11]) if row[11] is not None else None,
        branch=str(row[12]) if row[12] is not None else None,
        base_sha=str(row[13]) if row[13] is not None else None,
        head_sha=str(row[14]) if row[14] is not None else None,
        issue_number=int(row[15]) if row[15] is not None else None,
        pr_number=int(row[16]) if row[16] is not None else None,
        created_at=row[17],
        updated_at=row[18],
        closed_at=row[19],
    )


def _row_to_spawn(row: tuple[Any, ...]) -> SpawnRecord:
    return SpawnRecord(
        id=int(row[0]),
        run_id=int(row[1]),
        role=str(row[2]),
        host=str(row[3]),
        configured_model=str(row[4]),
        actual_model=str(row[5]),
        override_reason=str(row[6]) if row[6] is not None else None,
        attempt_no=int(row[7]),
        is_rework=bool(row[8]),
        status=cast(SpawnStatus, str(row[9])),
        turns=int(row[10]) if row[10] is not None else None,
        input_tokens=int(row[11]) if row[11] is not None else None,
        cache_create_tokens=int(row[12]) if row[12] is not None else None,
        cache_read_tokens=int(row[13]) if row[13] is not None else None,
        output_tokens=int(row[14]) if row[14] is not None else None,
        advisor_tokens=int(row[15]) if row[15] is not None else None,
        started_at=row[16],
        ended_at=row[17],
        phase=str(row[18]) if row[18] is not None else None,
    )


def _row_to_finding(row: tuple[Any, ...]) -> FindingRecord:
    return FindingRecord(
        id=int(row[0]),
        verdict_id=int(row[1]),
        code=str(row[2]),
        severity=cast(FindingSeverity, str(row[3])),
        root_domain=cast(FindingDomain, str(row[4])),
        anchor_path=str(row[5]),
        anchor_quote=str(row[6]),
        summary=str(row[7]),
        status=cast(FindingStatus, str(row[8])),
        closed_by_spawn_id=int(row[9]) if row[9] is not None else None,
        overrule_reason=str(row[10]) if row[10] is not None else None,
        created_at=row[11],
    )


def _row_to_probe(row: tuple[Any, ...]) -> HealthProbe:
    return HealthProbe(
        id=int(row[0]),
        slug=str(row[1]),
        display_name=str(row[2]),
        target_url=str(row[3]),
        expected_status=int(row[4]),
        enabled=bool(row[5]),
        created_at=row[6],
        last_checked_at=row[7],
        last_outcome=cast(ProbeOutcome, str(row[8])) if row[8] is not None else None,
        last_status=int(row[9]) if row[9] is not None else None,
        last_latency_ms=int(row[10]) if row[10] is not None else None,
        last_error_class=str(row[11]) if row[11] is not None else None,
    )


def _row_to_artifact(row: tuple[Any, ...]) -> ArtifactVersion:
    return ArtifactVersion(
        id=int(row[0]),
        run_id=int(row[1]),
        kind=cast(ArtifactKind, str(row[2])),
        name=str(row[3]),
        version_no=int(row[4]),
        sha256=str(row[5]),
        content_text=str(row[6]),
        git_base_sha=str(row[7]) if row[7] is not None else None,
        git_head_sha=str(row[8]) if row[8] is not None else None,
        created_by_spawn_id=int(row[9]) if row[9] is not None else None,
        created_at=row[10],
    )


_RUN_SELECT = """
    select r.id, r.slug, r.project_id, p.slug, r.campaign_id, r.title, r.workflow,
           r.status, r.phase, r.runtime, r.full_tilt, r.worktree_path, r.branch,
           r.base_sha, r.head_sha, r.issue_number, r.pr_number,
           r.created_at, r.updated_at, r.closed_at
      from bureau.runs r
      join bureau.projects p on p.id = r.project_id
"""


class PostgresStore:
    def __init__(self, conninfo: str, *, min_size: int = 1, max_size: int = 8) -> None:
        self._pool: ConnectionPool[psycopg.Connection[Any]] = ConnectionPool(
            conninfo=conninfo,
            min_size=min_size,
            max_size=max_size,
            open=True,
        )

    def close(self) -> None:
        self._pool.close()

    @contextmanager
    def _tx(self) -> Iterator[psycopg.Connection[Any]]:
        try:
            with self._pool.connection() as conn:
                try:
                    yield conn
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
        except UniqueViolation as exc:
            raise ConflictError("duplicate key") from exc
        except (CheckViolation, ForeignKeyViolation, NotNullViolation, DataError) as exc:
            raise InvalidRequestError("database constraint violation") from exc
        except psycopg.Error as exc:
            raise StorageUnavailableError(type(exc).__name__) from exc

    def _load_project(self, conn: psycopg.Connection[Any], row: tuple[Any, ...]) -> Project:
        project_id = int(row[0])
        gate_rows = conn.execute(
            "select name, command, local_only from bureau.project_gates"
            " where project_id = %s order by name",
            (project_id,),
        ).fetchall()
        tag_rows = conn.execute(
            "select tag from bureau.project_stack_tags where project_id = %s order by tag",
            (project_id,),
        ).fetchall()
        return Project(
            id=project_id,
            slug=str(row[1]),
            github_repo=str(row[2]),
            default_base_branch=str(row[3]),
            allow_third_party_review=bool(row[4]),
            ci_covers_full_suite=bool(row[5]),
            gates=tuple(ProjectGate(str(n), str(c), bool(lo)) for n, c, lo in gate_rows),
            stack_tags=tuple(str(t[0]) for t in tag_rows),
            created_at=row[6],
        )

    def upsert_project(
        self,
        *,
        slug: str,
        github_repo: str,
        default_base_branch: str = "main",
        allow_third_party_review: bool = False,
        ci_covers_full_suite: bool = False,
        gates: Sequence[ProjectGate] = (),
        stack_tags: Sequence[str] = (),
    ) -> Project:
        with self._tx() as conn:
            row = _must_row(
                conn.execute(
                    """
                    insert into bureau.projects (
                        slug, github_repo, default_base_branch,
                        allow_third_party_review, ci_covers_full_suite
                    ) values (%s, %s, %s, %s, %s)
                    on conflict (slug) do update set
                        github_repo = excluded.github_repo,
                        default_base_branch = excluded.default_base_branch,
                        allow_third_party_review = excluded.allow_third_party_review,
                        ci_covers_full_suite = excluded.ci_covers_full_suite
                    returning id, slug, github_repo, default_base_branch,
                              allow_third_party_review, ci_covers_full_suite, created_at
                    """,
                    (
                        slug,
                        github_repo,
                        default_base_branch,
                        allow_third_party_review,
                        ci_covers_full_suite,
                    ),
                ).fetchone()
            )
            project_id = int(row[0])
            conn.execute("delete from bureau.project_gates where project_id = %s", (project_id,))
            for gate in gates:
                conn.execute(
                    "insert into bureau.project_gates (project_id, name, command, local_only)"
                    " values (%s, %s, %s, %s)",
                    (project_id, gate.name, gate.command, gate.local_only),
                )
            conn.execute(
                "delete from bureau.project_stack_tags where project_id = %s", (project_id,)
            )
            for tag in stack_tags:
                conn.execute(
                    "insert into bureau.project_stack_tags (project_id, tag) values (%s, %s)",
                    (project_id, tag),
                )
            return self._load_project(conn, row)

    def get_project_by_slug(self, slug: str) -> Project | None:
        with self._tx() as conn:
            row = conn.execute(
                "select id, slug, github_repo, default_base_branch,"
                " allow_third_party_review, ci_covers_full_suite, created_at"
                " from bureau.projects where slug = %s",
                (slug,),
            ).fetchone()
            return self._load_project(conn, row) if row is not None else None

    def list_projects(self, limit: int = 50) -> list[Project]:
        with self._tx() as conn:
            rows = conn.execute(
                "select id, slug, github_repo, default_base_branch,"
                " allow_third_party_review, ci_covers_full_suite, created_at"
                " from bureau.projects order by slug limit %s",
                (limit,),
            ).fetchall()
            return [self._load_project(conn, r) for r in rows]

    def get_routing_snapshot(self) -> RoutingPolicySnapshot:
        with self._tx() as conn:
            tier_rows = conn.execute(
                "select runtime, tier, model_slug from bureau.routing_tiers"
            ).fetchall()
            role_rows = conn.execute(
                "select role_key, default_tier, fresh_context_required, floor_tier"
                " from bureau.role_policies"
            ).fetchall()
            rung_rows = conn.execute(
                "select runtime, bounce_no, target_tier from bureau.escalation_rungs"
            ).fetchall()
            return RoutingPolicySnapshot(
                tier_models={
                    (cast(RuntimeId, str(rt)), cast(TierName, str(t))): str(ms)
                    for rt, t, ms in tier_rows
                },
                roles={
                    str(rk): RolePolicyConfig(
                        role_key=str(rk),
                        default_tier=cast(TierName, str(dt)),
                        fresh_context_required=bool(fc),
                        floor_tier=cast(TierName, str(ft)),
                    )
                    for rk, dt, fc, ft in role_rows
                },
                escalation_rungs={
                    (cast(RuntimeId, str(rt)), int(bn)): cast(TierName, str(tt))
                    for rt, bn, tt in rung_rows
                },
            )

    def _enqueue_job_tx(self, conn: psycopg.Connection[Any], run_id: int) -> bool:
        row = conn.execute(
            """
            insert into bureau.worker_jobs (run_id, status)
            values (%s, 'pending')
            on conflict (run_id) where status in ('pending', 'leased') do nothing
            returning id
            """,
            (run_id,),
        ).fetchone()
        return row is not None

    def _claim_delivery_tx(self, conn: psycopg.Connection[Any], delivery_key: str) -> None:
        # A concurrent claimant blocks on the unique index until the first commits or rolls
        # back, so exactly one transaction gets the row back.
        row = conn.execute(
            """
            insert into bureau.webhook_deliveries (delivery_key)
            values (%s)
            on conflict (delivery_key) do nothing
            returning id
            """,
            (delivery_key,),
        ).fetchone()
        if row is None:
            raise DuplicateDeliveryError("delivery already applied")

    def _insert_run_tx(
        self,
        conn: psycopg.Connection[Any],
        *,
        slug: str,
        project_id: int,
        title: str,
        workflow: WorkflowId,
        runtime: RuntimeId,
        full_tilt: bool,
        issue_number: int | None,
        initial_prompt: str,
        source: CommandSource,
        actor: str,
        status: RunStatus,
        phase: str,
        branch: str | None = None,
        pr_number: int | None = None,
    ) -> int:
        inserted = _must_row(
            conn.execute(
                """
                insert into bureau.runs (
                    slug, project_id, title, workflow, status, phase,
                    runtime, full_tilt, issue_number, branch, pr_number
                ) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                returning id
                """,
                (
                    slug,
                    project_id,
                    title,
                    workflow,
                    status,
                    phase,
                    runtime,
                    full_tilt,
                    issue_number,
                    branch,
                    pr_number,
                ),
            ).fetchone()
        )
        run_id = int(inserted[0])
        conn.execute(
            """
            insert into bureau.commands (run_id, source, kind, actor, body_text)
            values (%s, %s, 'dispatch', %s, %s)
            """,
            (run_id, source, actor, initial_prompt or title),
        )
        return run_id

    def _lock_run_phase_tx(self, conn: psycopg.Connection[Any], run_id: int) -> str:
        """Lock the run row (`for no key update`) and return its phase; lock order is run first."""
        locked = conn.execute(
            "select phase from bureau.runs where id = %s for no key update", (run_id,)
        ).fetchone()
        if locked is None:
            raise NotFoundError("run not found")
        return str(locked[0])

    def _set_run_status_phase_tx(
        self,
        conn: psycopg.Connection[Any],
        run_id: int,
        *,
        status: RunStatus | None,
        phase: str | None,
    ) -> None:
        conn.execute(
            "update bureau.runs set status = coalesce(%s, status), phase = coalesce(%s, phase),"
            " updated_at = now() where id = %s",
            (status, phase, run_id),
        )

    def create_run(
        self,
        *,
        slug: str,
        project_id: int,
        title: str,
        workflow: WorkflowId,
        runtime: RuntimeId = "claude",
        full_tilt: bool = False,
        issue_number: int | None = None,
        initial_prompt: str = "",
        source: CommandSource = "mcp",
        actor: str = "operator",
        enqueue: bool = True,
        branch: str | None = None,
        pr_number: int | None = None,
    ) -> Run:
        with self._tx() as conn:
            run_id = self._insert_run_tx(
                conn,
                slug=slug,
                project_id=project_id,
                title=title,
                workflow=workflow,
                runtime=runtime,
                full_tilt=full_tilt,
                issue_number=issue_number,
                initial_prompt=initial_prompt,
                source=source,
                actor=actor,
                status="queued",
                phase="queued",
                branch=branch,
                pr_number=pr_number,
            )
            if enqueue:
                self._enqueue_job_tx(conn, run_id)
            full_row = _must_row(
                conn.execute(_RUN_SELECT + " where r.id = %s", (run_id,)).fetchone()
            )
            return _row_to_run(full_row)

    def create_interview_run(
        self,
        *,
        slug: str,
        project_id: int,
        title: str,
        workflow: WorkflowId,
        runtime: RuntimeId = "claude",
        full_tilt: bool = False,
        issue_number: int | None = None,
        initial_prompt: str = "",
        source: CommandSource = "mcp",
        actor: str = "operator",
    ) -> Run:
        # No enqueue path: only approving the run's grill checkpoint can hand it to a worker.
        with self._tx() as conn:
            run_id = self._insert_run_tx(
                conn,
                slug=slug,
                project_id=project_id,
                title=title,
                workflow=workflow,
                runtime=runtime,
                full_tilt=full_tilt,
                issue_number=issue_number,
                initial_prompt=initial_prompt,
                source=source,
                actor=actor,
                status="awaiting_human",
                phase="interview",
            )
            full_row = _must_row(
                conn.execute(_RUN_SELECT + " where r.id = %s", (run_id,)).fetchone()
            )
            return _row_to_run(full_row)

    def upsert_run_decisions(
        self,
        run_id: int,
        *,
        decisions: Mapping[str, str],
        turn_text: str,
        source: CommandSource,
        actor: str,
        require_run_phase: str,
    ) -> list[RunDecision]:
        with self._tx() as conn:
            if self._lock_run_phase_tx(conn, run_id) != require_run_phase:
                raise WrongPhaseError("run is not in the required phase")
            for key, value in decisions.items():
                conn.execute(
                    """
                    insert into bureau.run_decisions (run_id, decision_key, decision_value)
                    values (%s, %s, %s)
                    on conflict (run_id, decision_key)
                    do update set decision_value = excluded.decision_value
                    """,
                    (run_id, key, value),
                )
            conn.execute(
                """
                insert into bureau.commands (run_id, source, kind, actor, body_text)
                values (%s, %s, 'interview_turn', %s, %s)
                """,
                (run_id, source, actor, turn_text),
            )
            return self._list_run_decisions_tx(conn, run_id)

    def _list_run_decisions_tx(
        self, conn: psycopg.Connection[Any], run_id: int
    ) -> list[RunDecision]:
        rows = conn.execute(
            "select id, run_id, decision_key, decision_value, created_at"
            " from bureau.run_decisions where run_id = %s order by id",
            (run_id,),
        ).fetchall()
        return [
            RunDecision(
                id=int(r[0]),
                run_id=int(r[1]),
                decision_key=str(r[2]),
                decision_value=str(r[3]),
                created_at=r[4],
            )
            for r in rows
        ]

    def list_run_decisions(self, run_id: int) -> list[RunDecision]:
        with self._tx() as conn:
            return self._list_run_decisions_tx(conn, run_id)

    def cancel_intake_run(
        self,
        run_id: int,
        *,
        intake_phases: AbstractSet[str],
        source: CommandSource,
        actor: str,
    ) -> Run | None:
        with self._tx() as conn:
            if self._lock_run_phase_tx(conn, run_id) not in intake_phases:
                return None
            conn.execute(
                """
                insert into bureau.commands (run_id, source, kind, actor, body_text, processed_at)
                values (%s, %s, 'cancel', %s, 'cancel', now())
                """,
                (run_id, source, actor),
            )
            conn.execute(
                "update bureau.runs set status = 'cancelled', phase = 'cancelled',"
                " closed_at = coalesce(closed_at, now()), updated_at = now() where id = %s",
                (run_id,),
            )
            # Same supersede update_run_state applies on a cancel; run row is already locked.
            conn.execute(
                "update bureau.checkpoints set status = 'superseded', resolved_at = now()"
                " where run_id = %s and status = 'open'",
                (run_id,),
            )
            full_row = _must_row(
                conn.execute(_RUN_SELECT + " where r.id = %s", (run_id,)).fetchone()
            )
            return _row_to_run(full_row)

    def get_run_by_slug(self, slug: str) -> Run | None:
        with self._tx() as conn:
            row = conn.execute(_RUN_SELECT + " where r.slug = %s", (slug,)).fetchone()
            return _row_to_run(row) if row is not None else None

    def get_run_by_id(self, run_id: int) -> Run | None:
        with self._tx() as conn:
            row = conn.execute(_RUN_SELECT + " where r.id = %s", (run_id,)).fetchone()
            return _row_to_run(row) if row is not None else None

    def list_runs(
        self,
        *,
        status: RunStatus | None = None,
        project_slug: str | None = None,
        limit: int = 50,
    ) -> list[Run]:
        clauses: list[sql.Composable] = []
        params: list[Any] = []
        if status is not None:
            clauses.append(sql.SQL("r.status = %s"))
            params.append(status)
        if project_slug is not None:
            clauses.append(sql.SQL("p.slug = %s"))
            params.append(project_slug)
        where_part = (
            sql.SQL(" where ") + sql.SQL(" and ").join(clauses) if clauses else sql.SQL("")
        )
        params.append(limit)
        query = (
            sql.SQL(_RUN_SELECT)
            + where_part
            + sql.SQL(" order by r.updated_at desc, r.id desc limit %s")
        )
        with self._tx() as conn:
            rows = conn.execute(query, tuple(params)).fetchall()
            return [_row_to_run(r) for r in rows]

    def update_run_state(
        self,
        run_id: int,
        *,
        status: RunStatus | None = None,
        phase: str | None = None,
        workflow: WorkflowId | None = None,
        full_tilt: bool | None = None,
        worktree_path: str | None = None,
        clear_worktree_path: bool = False,
        branch: str | None = None,
        base_sha: str | None = None,
        head_sha: str | None = None,
        issue_number: int | None = None,
        pr_number: int | None = None,
        closed: bool = False,
    ) -> Run:
        sets: list[sql.Composable] = [sql.SQL("updated_at = now()")]
        params: list[Any] = []
        if status is not None:
            sets.append(sql.SQL("status = %s"))
            params.append(status)
        if phase is not None:
            sets.append(sql.SQL("phase = %s"))
            params.append(phase)
        if workflow is not None:
            sets.append(sql.SQL("workflow = %s"))
            params.append(workflow)
        if full_tilt is not None:
            sets.append(sql.SQL("full_tilt = %s"))
            params.append(full_tilt)
        if clear_worktree_path:
            sets.append(sql.SQL("worktree_path = null"))
        elif worktree_path is not None:
            sets.append(sql.SQL("worktree_path = %s"))
            params.append(worktree_path)
        if branch is not None:
            sets.append(sql.SQL("branch = %s"))
            params.append(branch)
        if base_sha is not None:
            sets.append(sql.SQL("base_sha = %s"))
            params.append(base_sha)
        if head_sha is not None:
            sets.append(sql.SQL("head_sha = %s"))
            params.append(head_sha)
        if issue_number is not None:
            sets.append(sql.SQL("issue_number = %s"))
            params.append(issue_number)
        if pr_number is not None:
            sets.append(sql.SQL("pr_number = %s"))
            params.append(pr_number)
        if closed:
            sets.append(sql.SQL("closed_at = coalesce(closed_at, now())"))
        params.append(run_id)
        stmt = sql.SQL("update bureau.runs set {} where id = %s returning id").format(
            sql.SQL(", ").join(sets)
        )
        with self._tx() as conn:
            updated = conn.execute(stmt, tuple(params)).fetchone()
            if updated is None:
                raise NotFoundError("run not found")
            if closed and status in ("cancelled", "failed"):
                conn.execute(
                    "update bureau.checkpoints set status = 'superseded', resolved_at = now()"
                    " where run_id = %s and status = 'open'",
                    (run_id,),
                )
            full_row = _must_row(
                conn.execute(_RUN_SELECT + " where r.id = %s", (run_id,)).fetchone()
            )
            return _row_to_run(full_row)

    def append_command(
        self,
        *,
        run_id: int,
        source: CommandSource,
        kind: CommandKind,
        body_text: str,
        actor: str = "operator",
        enqueue: bool = True,
        delivery_key: str | None = None,
    ) -> Command:
        with self._tx() as conn:
            if delivery_key is not None:
                self._claim_delivery_tx(conn, delivery_key)
            row = _must_row(
                conn.execute(
                    """
                    insert into bureau.commands (run_id, source, kind, actor, body_text)
                    values (%s, %s, %s, %s, %s)
                    returning id, run_id, source, kind, actor, body_text, processed_at, created_at
                    """,
                    (run_id, source, kind, actor, body_text),
                ).fetchone()
            )
            if enqueue:
                self._enqueue_job_tx(conn, run_id)
            return Command(
                id=int(row[0]),
                run_id=int(row[1]),
                source=cast(CommandSource, str(row[2])),
                kind=cast(CommandKind, str(row[3])),
                actor=str(row[4]),
                body_text=str(row[5]),
                processed_at=row[6],
                created_at=row[7],
            )

    def list_commands(self, run_id: int, *, unprocessed_only: bool = False) -> list[Command]:
        with self._tx() as conn:
            if unprocessed_only:
                rows = conn.execute(
                    "select id, run_id, source, kind, actor, body_text, processed_at, created_at"
                    " from bureau.commands where run_id = %s and processed_at is null order by id",
                    (run_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "select id, run_id, source, kind, actor, body_text, processed_at, created_at"
                    " from bureau.commands where run_id = %s order by id",
                    (run_id,),
                ).fetchall()
            return [
                Command(
                    id=int(r[0]),
                    run_id=int(r[1]),
                    source=cast(CommandSource, str(r[2])),
                    kind=cast(CommandKind, str(r[3])),
                    actor=str(r[4]),
                    body_text=str(r[5]),
                    processed_at=r[6],
                    created_at=r[7],
                )
                for r in rows
            ]

    def mark_commands_processed(self, command_ids: Sequence[int]) -> None:
        if not command_ids:
            return
        with self._tx() as conn:
            conn.execute(
                "update bureau.commands set processed_at = now()"
                " where id = any(%s) and processed_at is null",
                (list(command_ids),),
            )

    def enqueue_job(self, run_id: int) -> bool:
        with self._tx() as conn:
            return self._enqueue_job_tx(conn, run_id)

    def claim_next_job(self, *, worker_id: str, lease_seconds: int = 300) -> LeasedJob | None:
        with self._tx() as conn:
            row = conn.execute(
                """
                with candidate as (
                    select id
                      from bureau.worker_jobs
                     where status = 'pending'
                     order by id
                       for update skip locked
                     limit 1
                )
                update bureau.worker_jobs j
                   set status = 'leased',
                       leased_by = %s,
                       lease_expires_at = now() + make_interval(secs => %s),
                       attempts = j.attempts + 1
                  from candidate c
                 where j.id = c.id
                returning j.id, j.run_id, j.leased_by, j.lease_expires_at, j.attempts
                """,
                (worker_id, lease_seconds),
            ).fetchone()
            if row is None:
                return None
            return LeasedJob(
                job_id=int(row[0]),
                run_id=int(row[1]),
                leased_by=str(row[2]),
                lease_expires_at=row[3],
                attempts=int(row[4]),
            )

    def renew_job_lease(self, job_id: int, *, worker_id: str, lease_seconds: int = 300) -> bool:
        with self._tx() as conn:
            row = conn.execute(
                """
                update bureau.worker_jobs
                   set lease_expires_at = now() + make_interval(secs => %s)
                 where id = %s and status = 'leased' and leased_by = %s
                returning id
                """,
                (lease_seconds, job_id, worker_id),
            ).fetchone()
            return row is not None

    def release_job_lease(self, job_id: int, *, worker_id: str) -> bool:
        with self._tx() as conn:
            row = conn.execute(
                """
                update bureau.worker_jobs
                   set status = 'pending',
                       leased_by = null,
                       lease_expires_at = null
                 where id = %s and status = 'leased' and leased_by = %s
                returning run_id
                """,
                (job_id, worker_id),
            ).fetchone()
            if row is None:
                return False
            conn.execute(
                "update bureau.spawns set status = 'terminated', ended_at = now()"
                " where run_id = %s and status = 'started'",
                (int(row[0]),),
            )
            return True

    def complete_job(
        self, job_id: int, *, worker_id: str, requeue_unprocessed: bool = True
    ) -> bool:
        with self._tx() as conn:
            row = conn.execute(
                """
                update bureau.worker_jobs
                   set status = 'done',
                       lease_expires_at = null
                 where id = %s and status = 'leased' and leased_by = %s
                returning run_id
                """,
                (job_id, worker_id),
            ).fetchone()
            if row is None:
                return False
            if not requeue_unprocessed:
                # Parking an intake run: its dispatch stays unprocessed until grill approval.
                return True
            run_id = int(row[0])
            has_unprocessed = conn.execute(
                "select 1 from bureau.commands where run_id = %s and processed_at is null limit 1",
                (run_id,),
            ).fetchone()
            if has_unprocessed is not None:
                self._enqueue_job_tx(conn, run_id)
            return True

    def fail_job(self, job_id: int, error_message: str, *, worker_id: str) -> bool:
        with self._tx() as conn:
            row = conn.execute(
                """
                update bureau.worker_jobs
                   set status = 'failed',
                       last_error = %s,
                       lease_expires_at = null
                 where id = %s and status = 'leased' and leased_by = %s
                returning run_id
                """,
                (error_message, job_id, worker_id),
            ).fetchone()
            if row is None:
                return False
            run_id = int(row[0])
            conn.execute(
                "update bureau.spawns set status = 'terminated', ended_at = now()"
                " where run_id = %s and status = 'started'",
                (run_id,),
            )
            return True

    def reap_expired_leases(self) -> int:
        with self._tx() as conn:
            rows = conn.execute(
                """
                update bureau.worker_jobs
                   set status = 'pending',
                       leased_by = null,
                       lease_expires_at = null
                 where status = 'leased' and lease_expires_at < now()
                returning run_id
                """
            ).fetchall()
            for (run_id,) in rows:
                conn.execute(
                    "update bureau.spawns set status = 'terminated', ended_at = now()"
                    " where run_id = %s and status = 'started'",
                    (int(run_id),),
                )
            return len(rows)

    def start_spawn(
        self,
        *,
        run_id: int,
        role: str,
        host: str,
        configured_model: str,
        actual_model: str,
        attempt_no: int,
        override_reason: str | None = None,
        is_rework: bool = False,
        phase: str | None = None,
    ) -> SpawnRecord:
        with self._tx() as conn:
            row = _must_row(
                conn.execute(
                    """
                    insert into bureau.spawns (
                        run_id, role, host, configured_model, actual_model,
                        override_reason, attempt_no, is_rework, status, phase
                    ) values (%s, %s, %s, %s, %s, %s, %s, %s, 'started', %s)
                    returning id, run_id, role, host, configured_model, actual_model,
                              override_reason, attempt_no, is_rework, status, turns,
                              input_tokens, cache_create_tokens, cache_read_tokens,
                              output_tokens, advisor_tokens, started_at, ended_at, phase
                    """,
                    (
                        run_id,
                        role,
                        host,
                        configured_model,
                        actual_model,
                        override_reason,
                        attempt_no,
                        is_rework,
                        phase,
                    ),
                ).fetchone()
            )
            return _row_to_spawn(row)

    def finish_spawn(
        self,
        spawn_id: int,
        *,
        status: SpawnStatus,
        usage: TokenUsage | None = None,
        actual_model: str | None = None,
    ) -> SpawnRecord:
        with self._tx() as conn:
            row = conn.execute(
                """
                update bureau.spawns
                   set status = %s,
                       actual_model = coalesce(%s::text, actual_model),
                       turns = %s,
                       input_tokens = %s,
                       cache_create_tokens = %s,
                       cache_read_tokens = %s,
                       output_tokens = %s,
                       advisor_tokens = %s,
                       ended_at = now()
                 where id = %s and status = 'started'
                returning id, run_id, role, host, configured_model, actual_model,
                          override_reason, attempt_no, is_rework, status, turns,
                          input_tokens, cache_create_tokens, cache_read_tokens,
                          output_tokens, advisor_tokens, started_at, ended_at, phase
                """,
                (
                    status,
                    actual_model,
                    usage.turns if usage else None,
                    usage.input_tokens if usage else None,
                    usage.cache_create_tokens if usage else None,
                    usage.cache_read_tokens if usage else None,
                    usage.output_tokens if usage else None,
                    usage.advisor_tokens if usage else None,
                    spawn_id,
                ),
            ).fetchone()
            if row is not None:
                return _row_to_spawn(row)
            existing = conn.execute(
                """
                select id, run_id, role, host, configured_model, actual_model,
                       override_reason, attempt_no, is_rework, status, turns,
                       input_tokens, cache_create_tokens, cache_read_tokens,
                       output_tokens, advisor_tokens, started_at, ended_at, phase
                  from bureau.spawns
                 where id = %s
                """,
                (spawn_id,),
            ).fetchone()
            if existing is None:
                raise NotFoundError("spawn not found")
            return _row_to_spawn(existing)

    def terminate_open_spawns(self, run_id: int) -> int:
        with self._tx() as conn:
            rows = conn.execute(
                "update bureau.spawns set status = 'terminated', ended_at = now()"
                " where run_id = %s and status = 'started' returning id",
                (run_id,),
            ).fetchall()
            return len(rows)

    def list_spawns(self, run_id: int) -> list[SpawnRecord]:
        with self._tx() as conn:
            rows = conn.execute(
                """
                select id, run_id, role, host, configured_model, actual_model,
                       override_reason, attempt_no, is_rework, status, turns,
                       input_tokens, cache_create_tokens, cache_read_tokens,
                       output_tokens, advisor_tokens, started_at, ended_at, phase
                  from bureau.spawns
                 where run_id = %s
                 order by id
                """,
                (run_id,),
            ).fetchall()
            return [_row_to_spawn(r) for r in rows]

    def get_run_token_totals(self, run_id: int) -> RunTokenTotals:
        with self._tx() as conn:
            row = _must_row(
                conn.execute(
                    """
                    with t as (
                        select role,
                               coalesce(input_tokens, 0) + coalesce(cache_create_tokens, 0)
                             + coalesce(cache_read_tokens, 0) + coalesce(output_tokens, 0)
                             + coalesce(advisor_tokens, 0) as tokens
                          from bureau.spawns
                         where run_id = %s
                    )
                    select coalesce(sum(tokens) filter (where role = 'conductor'), 0),
                           coalesce(sum(tokens), 0)
                      from t
                    """,
                    (run_id,),
                ).fetchone()
            )
            # sum() over bigint comes back as numeric (Decimal).
            return RunTokenTotals(conductor_tokens=int(row[0]), total_tokens=int(row[1]))

    def upsert_health_probe(
        self,
        *,
        slug: str,
        display_name: str,
        target_url: str,
        expected_status: int,
        enabled: bool,
    ) -> HealthProbe:
        # A result checked against another URL or expected status is stale, and the row has no
        # updated_at to show it, so changing either clears last_*. SET reads the old row (`p`).
        with self._tx() as conn:
            row = _must_row(
                conn.execute(
                    """
                    insert into bureau.health_probes as p (
                        slug, display_name, target_url, expected_status, enabled
                    ) values (%s, %s, %s, %s, %s)
                    on conflict (slug) do update set
                        display_name = excluded.display_name,
                        target_url = excluded.target_url,
                        expected_status = excluded.expected_status,
                        enabled = excluded.enabled,
                        last_checked_at = case when (p.target_url, p.expected_status)
                            is distinct from (excluded.target_url, excluded.expected_status)
                            then null else p.last_checked_at end,
                        last_outcome = case when (p.target_url, p.expected_status)
                            is distinct from (excluded.target_url, excluded.expected_status)
                            then null else p.last_outcome end,
                        last_status = case when (p.target_url, p.expected_status)
                            is distinct from (excluded.target_url, excluded.expected_status)
                            then null else p.last_status end,
                        last_latency_ms = case when (p.target_url, p.expected_status)
                            is distinct from (excluded.target_url, excluded.expected_status)
                            then null else p.last_latency_ms end,
                        last_error_class = case when (p.target_url, p.expected_status)
                            is distinct from (excluded.target_url, excluded.expected_status)
                            then null else p.last_error_class end
                    returning id, slug, display_name, target_url, expected_status, enabled,
                              created_at, last_checked_at, last_outcome, last_status,
                              last_latency_ms, last_error_class
                    """,
                    (slug, display_name, target_url, expected_status, enabled),
                ).fetchone()
            )
            return _row_to_probe(row)

    def list_health_probes(
        self, *, enabled_only: bool = False, limit: int = 200
    ) -> list[HealthProbe]:
        with self._tx() as conn:
            rows = conn.execute(
                """
                select id, slug, display_name, target_url, expected_status, enabled,
                       created_at, last_checked_at, last_outcome, last_status,
                       last_latency_ms, last_error_class
                  from bureau.health_probes
                 where (not %s or enabled)
                 order by slug
                 limit %s
                """,
                (enabled_only, limit),
            ).fetchall()
            return [_row_to_probe(r) for r in rows]

    def delete_health_probe(self, slug: str) -> bool:
        with self._tx() as conn:
            row = conn.execute(
                "delete from bureau.health_probes where slug = %s returning id", (slug,)
            ).fetchone()
            return row is not None

    def record_probe_result(
        self,
        probe_id: int,
        *,
        checked_url: str,
        checked_expected_status: int,
        outcome: ProbeOutcome,
        status: int | None,
        latency_ms: int | None,
        error_class: str | None,
    ) -> None:
        # Match on what was checked: an upsert that edits the URL or expected status mid-run
        # clears last_*, and a result for the old target must not land on the edited row.
        with self._tx() as conn:
            conn.execute(
                """
                update bureau.health_probes
                   set last_checked_at = now(),
                       last_outcome = %s,
                       last_status = %s,
                       last_latency_ms = %s,
                       last_error_class = %s
                 where id = %s and target_url = %s and expected_status = %s
                """,
                (
                    outcome,
                    status,
                    latency_ms,
                    error_class,
                    probe_id,
                    checked_url,
                    checked_expected_status,
                ),
            )

    def get_ops_snapshot(self) -> OpsSnapshot:
        with self._tx() as conn:
            row = _must_row(
                conn.execute(
                    """
                    select
                        (select count(*) from bureau.worker_jobs where status = 'pending'),
                        (select count(*) from bureau.worker_jobs
                          where status = 'leased' and lease_expires_at > now()),
                        (select count(*) from bureau.checkpoints where status = 'open'),
                        (select count(*) from bureau.spawns where status = 'started'),
                        coalesce(sum(s.turns), 0),
                        coalesce(sum(s.input_tokens), 0),
                        coalesce(sum(s.cache_create_tokens), 0),
                        coalesce(sum(s.cache_read_tokens), 0),
                        coalesce(sum(s.output_tokens), 0),
                        coalesce(sum(s.advisor_tokens), 0)
                      from bureau.spawns s
                     where s.started_at >= now() - interval '24 hours'
                    """
                ).fetchone()
            )
            # sum() over bigint comes back as numeric (Decimal); every field is a plain int.
            counts = [int(v) for v in row]
            return OpsSnapshot(
                pending_jobs=counts[0],
                active_leases=counts[1],
                open_checkpoints=counts[2],
                open_spawns=counts[3],
                tokens_24h=TokenUsage(
                    turns=counts[4],
                    input_tokens=counts[5],
                    cache_create_tokens=counts[6],
                    cache_read_tokens=counts[7],
                    output_tokens=counts[8],
                    advisor_tokens=counts[9],
                ),
            )

    def save_artifact(
        self,
        *,
        run_id: int,
        kind: ArtifactKind,
        name: str,
        content_text: str,
        git_base_sha: str | None = None,
        git_head_sha: str | None = None,
        created_by_spawn_id: int | None = None,
    ) -> ArtifactVersion:
        with self._tx() as conn:
            self._lock_run_phase_tx(conn, run_id)
            return self._insert_artifact_tx(
                conn,
                run_id=run_id,
                kind=kind,
                name=name,
                content_text=content_text,
                git_base_sha=git_base_sha,
                git_head_sha=git_head_sha,
                created_by_spawn_id=created_by_spawn_id,
            )

    def _insert_artifact_tx(
        self,
        conn: psycopg.Connection[Any],
        *,
        run_id: int,
        kind: ArtifactKind,
        name: str,
        content_text: str,
        git_base_sha: str | None,
        git_head_sha: str | None,
        created_by_spawn_id: int | None,
    ) -> ArtifactVersion:
        """Insert the next version; the caller already holds the run row lock."""
        digest = hashlib.sha256(content_text.encode("utf-8")).hexdigest()
        next_row = _must_row(
            conn.execute(
                "select coalesce(max(version_no), 0) + 1 from bureau.artifact_versions"
                " where run_id = %s and kind = %s and name = %s",
                (run_id, kind, name),
            ).fetchone()
        )
        version_no = int(next_row[0])
        row = _must_row(
            conn.execute(
                """
                insert into bureau.artifact_versions (
                    run_id, kind, name, version_no, sha256, content_text,
                    git_base_sha, git_head_sha, created_by_spawn_id
                ) values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                returning id, run_id, kind, name, version_no, sha256, content_text,
                          git_base_sha, git_head_sha, created_by_spawn_id, created_at
                """,
                (
                    run_id,
                    kind,
                    name,
                    version_no,
                    digest,
                    content_text,
                    git_base_sha,
                    git_head_sha,
                    created_by_spawn_id,
                ),
            ).fetchone()
        )
        return _row_to_artifact(row)

    def get_artifact(
        self,
        run_id: int,
        *,
        kind: ArtifactKind,
        name: str,
        version_no: int | None = None,
    ) -> ArtifactVersion | None:
        with self._tx() as conn:
            if version_no is not None:
                row = conn.execute(
                    """
                    select id, run_id, kind, name, version_no, sha256, content_text,
                           git_base_sha, git_head_sha, created_by_spawn_id, created_at
                      from bureau.artifact_versions
                     where run_id = %s and kind = %s and name = %s and version_no = %s
                    """,
                    (run_id, kind, name, version_no),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    select id, run_id, kind, name, version_no, sha256, content_text,
                           git_base_sha, git_head_sha, created_by_spawn_id, created_at
                      from bureau.artifact_versions
                     where run_id = %s and kind = %s and name = %s
                     order by version_no desc limit 1
                    """,
                    (run_id, kind, name),
                ).fetchone()
            return _row_to_artifact(row) if row is not None else None

    def get_artifact_by_id(self, artifact_id: int) -> ArtifactVersion | None:
        with self._tx() as conn:
            row = conn.execute(
                """
                select id, run_id, kind, name, version_no, sha256, content_text,
                       git_base_sha, git_head_sha, created_by_spawn_id, created_at
                  from bureau.artifact_versions
                 where id = %s
                """,
                (artifact_id,),
            ).fetchone()
            return _row_to_artifact(row) if row is not None else None

    def list_artifacts(self, run_id: int) -> list[ArtifactVersion]:
        with self._tx() as conn:
            rows = conn.execute(
                """
                select id, run_id, kind, name, version_no, sha256, content_text,
                       git_base_sha, git_head_sha, created_by_spawn_id, created_at
                  from bureau.artifact_versions
                 where run_id = %s
                 order by id
                """,
                (run_id,),
            ).fetchall()
            return [_row_to_artifact(r) for r in rows]

    def _load_checkpoint(self, conn: psycopg.Connection[Any], row: tuple[Any, ...]) -> Checkpoint:
        cp_id = int(row[0])
        opt_rows = conn.execute(
            "select ordinal, option_key, label from bureau.checkpoint_options"
            " where checkpoint_id = %s order by ordinal",
            (cp_id,),
        ).fetchall()
        sig_rows = conn.execute(
            "select signal_code from bureau.checkpoint_signals"
            " where checkpoint_id = %s order by signal_code",
            (cp_id,),
        ).fetchall()
        return Checkpoint(
            id=cp_id,
            run_id=int(row[1]),
            seq_no=int(row[2]),
            kind=cast(CheckpointKind, str(row[3])),
            status=cast(CheckpointStatus, str(row[4])),
            artifact_version_id=int(row[5]) if row[5] is not None else None,
            question=str(row[6]),
            options=tuple(CheckpointOption(int(o), str(k), str(lbl)) for o, k, lbl in opt_rows),
            signals=tuple(int(s[0]) for s in sig_rows),
            decision_text=str(row[7]) if row[7] is not None else None,
            decided_source=cast(DecidedSource, str(row[8])) if row[8] is not None else None,
            raised_at=row[9],
            resolved_at=row[10],
        )

    def create_checkpoint(
        self,
        *,
        run_id: int,
        kind: CheckpointKind,
        question: str,
        options: Sequence[CheckpointOption] = (),
        signals: Sequence[int] = (),
        artifact_version_id: int | None = None,
    ) -> Checkpoint:
        with self._tx() as conn:
            self._lock_run_phase_tx(conn, run_id)
            return self._insert_checkpoint_tx(
                conn,
                run_id=run_id,
                kind=kind,
                question=question,
                options=options,
                signals=signals,
                artifact_version_id=artifact_version_id,
            )

    def _insert_checkpoint_tx(
        self,
        conn: psycopg.Connection[Any],
        *,
        run_id: int,
        kind: CheckpointKind,
        question: str,
        options: Sequence[CheckpointOption],
        signals: Sequence[int],
        artifact_version_id: int | None,
    ) -> Checkpoint:
        """Insert the next checkpoint and its options; the caller already holds the run lock."""
        seq_row = _must_row(
            conn.execute(
                "select coalesce(max(seq_no), 0) + 1 from bureau.checkpoints where run_id = %s",
                (run_id,),
            ).fetchone()
        )
        seq_no = int(seq_row[0])
        row = _must_row(
            conn.execute(
                """
                insert into bureau.checkpoints (
                    run_id, seq_no, kind, status, artifact_version_id, question
                ) values (%s, %s, %s, 'open', %s, %s)
                returning id, run_id, seq_no, kind, status, artifact_version_id,
                          question, decision_text, decided_source, raised_at, resolved_at
                """,
                (run_id, seq_no, kind, artifact_version_id, question),
            ).fetchone()
        )
        cp_id = int(row[0])
        for opt in options:
            conn.execute(
                "insert into bureau.checkpoint_options"
                " (checkpoint_id, ordinal, option_key, label) values (%s, %s, %s, %s)",
                (cp_id, opt.ordinal, opt.option_key, opt.label),
            )
        for sig in signals:
            conn.execute(
                "insert into bureau.checkpoint_signals (checkpoint_id, signal_code)"
                " values (%s, %s)",
                (cp_id, sig),
            )
        return self._load_checkpoint(conn, row)

    def open_ratification_checkpoint(
        self,
        run_id: int,
        *,
        artifact_kind: ArtifactKind,
        artifact_name: str,
        content_text: str,
        checkpoint_kind: CheckpointKind,
        question: str,
        options: Sequence[CheckpointOption],
        require_run_phase: str,
        set_run_phase: str,
    ) -> tuple[ArtifactVersion, Checkpoint]:
        with self._tx() as conn:
            if self._lock_run_phase_tx(conn, run_id) != require_run_phase:
                raise WrongPhaseError("run is not in the required phase")
            artifact = self._insert_artifact_tx(
                conn,
                run_id=run_id,
                kind=artifact_kind,
                name=artifact_name,
                content_text=content_text,
                git_base_sha=None,
                git_head_sha=None,
                created_by_spawn_id=None,
            )
            checkpoint = self._insert_checkpoint_tx(
                conn,
                run_id=run_id,
                kind=checkpoint_kind,
                question=question,
                options=options,
                signals=(),
                artifact_version_id=artifact.id,
            )
            self._set_run_status_phase_tx(conn, run_id, status=None, phase=set_run_phase)
            return artifact, checkpoint

    def list_checkpoints(self, run_id: int, *, open_only: bool = False) -> list[Checkpoint]:
        with self._tx() as conn:
            if open_only:
                rows = conn.execute(
                    """
                    select id, run_id, seq_no, kind, status, artifact_version_id,
                           question, decision_text, decided_source, raised_at, resolved_at
                      from bureau.checkpoints
                     where run_id = %s and status = 'open'
                     order by seq_no
                    """,
                    (run_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    select id, run_id, seq_no, kind, status, artifact_version_id,
                           question, decision_text, decided_source, raised_at, resolved_at
                      from bureau.checkpoints
                     where run_id = %s
                     order by seq_no
                    """,
                    (run_id,),
                ).fetchall()
            return [self._load_checkpoint(conn, r) for r in rows]

    def get_checkpoint(self, checkpoint_id: int) -> Checkpoint | None:
        with self._tx() as conn:
            row = conn.execute(
                """
                select id, run_id, seq_no, kind, status, artifact_version_id,
                       question, decision_text, decided_source, raised_at, resolved_at
                  from bureau.checkpoints
                 where id = %s
                """,
                (checkpoint_id,),
            ).fetchone()
            return self._load_checkpoint(conn, row) if row is not None else None

    def decide_checkpoint(
        self,
        checkpoint_id: int,
        *,
        decision_text: str,
        source: DecidedSource,
        actor: str = "operator",
        enqueue: bool = True,
        require_run_phase: str | None = None,
        set_run_status: RunStatus | None = None,
        set_run_phase: str | None = None,
        delivery_key: str | None = None,
    ) -> tuple[Checkpoint, bool]:
        with self._tx() as conn:
            # Lock order on every write path: delivery key (when given), then run row, then
            # checkpoint row. The run_id is read unlocked first; a checkpoint never moves to
            # another run. The claim shares this transaction, so any failure below rolls it
            # back and leaves the key free for a retry.
            if delivery_key is not None:
                self._claim_delivery_tx(conn, delivery_key)
            owner = conn.execute(
                "select run_id from bureau.checkpoints where id = %s", (checkpoint_id,)
            ).fetchone()
            if owner is None:
                raise NotFoundError("checkpoint not found")
            run_phase = self._lock_run_phase_tx(conn, int(owner[0]))
            row = conn.execute(
                """
                select id, run_id, seq_no, kind, status, artifact_version_id,
                       question, decision_text, decided_source, raised_at, resolved_at
                  from bureau.checkpoints
                 where id = %s
                   for update
                """,
                (checkpoint_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError("checkpoint not found")
            loaded = self._load_checkpoint(conn, row)
            if str(row[4]) != "open":
                return loaded, False
            if require_run_phase is not None and run_phase != require_run_phase:
                raise WrongPhaseError("run is not in the required phase")

            canonical_decision = decision_text.strip()
            if loaded.options:
                by_lower = {opt.option_key.lower(): opt.option_key for opt in loaded.options}
                matched = by_lower.get(canonical_decision.lower())
                if matched is None:
                    allowed = [opt.option_key for opt in loaded.options]
                    raise InvalidRequestError(
                        f"decision must match one of checkpoint options: {allowed}"
                    )
                canonical_decision = matched

            run_id = int(row[1])
            updated = _must_row(
                conn.execute(
                    """
                    update bureau.checkpoints
                       set status = 'resolved',
                           decision_text = %s,
                           decided_source = %s,
                           resolved_at = now()
                     where id = %s
                    returning id, run_id, seq_no, kind, status, artifact_version_id,
                              question, decision_text, decided_source, raised_at, resolved_at
                    """,
                    (canonical_decision, source, checkpoint_id),
                ).fetchone()
            )
            cmd_source: CommandSource = (
                "system" if source == "cold_reviewer" else cast(CommandSource, source)
            )
            conn.execute(
                """
                insert into bureau.commands (run_id, source, kind, actor, body_text)
                values (%s, %s, 'checkpoint_decide', %s, %s)
                """,
                (run_id, cmd_source, actor, canonical_decision),
            )
            if set_run_status is not None or set_run_phase is not None:
                self._set_run_status_phase_tx(
                    conn, run_id, status=set_run_status, phase=set_run_phase
                )
            if enqueue:
                self._enqueue_job_tx(conn, run_id)
            return self._load_checkpoint(conn, updated), True

    def record_gate_run(
        self,
        *,
        run_id: int,
        mode: Literal["local", "ci"],
        head_sha: str,
        gate_name: str,
        exit_code: int,
        duration_ms: int,
        log_text: str,
        surfaces: Sequence[SurfaceCode] = (),
        checkpoint_id: int | None = None,
    ) -> GateRun:
        with self._tx() as conn:
            row = _must_row(
                conn.execute(
                    """
                    insert into bureau.gate_runs (
                        run_id, checkpoint_id, mode, head_sha, gate_name,
                        exit_code, duration_ms, log_text
                    ) values (%s, %s, %s, %s, %s, %s, %s, %s)
                    returning id, run_id, checkpoint_id, mode, head_sha, gate_name,
                              exit_code, duration_ms, log_text, created_at
                    """,
                    (
                        run_id,
                        checkpoint_id,
                        mode,
                        head_sha,
                        gate_name,
                        exit_code,
                        duration_ms,
                        log_text,
                    ),
                ).fetchone()
            )
            gate_run_id = int(row[0])
            for s in surfaces:
                conn.execute(
                    "insert into bureau.gate_run_surfaces (gate_run_id, surface_code)"
                    " values (%s, %s)",
                    (gate_run_id, s),
                )
            return GateRun(
                id=gate_run_id,
                run_id=int(row[1]),
                checkpoint_id=int(row[2]) if row[2] is not None else None,
                mode=cast(Literal["local", "ci"], str(row[3])),
                head_sha=str(row[4]),
                gate_name=str(row[5]),
                exit_code=int(row[6]),
                duration_ms=int(row[7]),
                log_text=str(row[8]),
                surfaces=tuple(surfaces),
                created_at=row[9],
            )

    def list_gate_runs(self, run_id: int, *, head_sha: str | None = None) -> list[GateRun]:
        with self._tx() as conn:
            if head_sha is not None:
                rows = conn.execute(
                    """
                    select id, run_id, checkpoint_id, mode, head_sha, gate_name,
                           exit_code, duration_ms, log_text, created_at
                      from bureau.gate_runs
                     where run_id = %s and head_sha = %s
                     order by id
                    """,
                    (run_id, head_sha),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    select id, run_id, checkpoint_id, mode, head_sha, gate_name,
                           exit_code, duration_ms, log_text, created_at
                      from bureau.gate_runs
                     where run_id = %s
                     order by id
                    """,
                    (run_id,),
                ).fetchall()
            out: list[GateRun] = []
            for r in rows:
                s_rows = conn.execute(
                    "select surface_code from bureau.gate_run_surfaces"
                    " where gate_run_id = %s order by surface_code",
                    (int(r[0]),),
                ).fetchall()
                out.append(
                    GateRun(
                        id=int(r[0]),
                        run_id=int(r[1]),
                        checkpoint_id=int(r[2]) if r[2] is not None else None,
                        mode=cast(Literal["local", "ci"], str(r[3])),
                        head_sha=str(r[4]),
                        gate_name=str(r[5]),
                        exit_code=int(r[6]),
                        duration_ms=int(r[7]),
                        log_text=str(r[8]),
                        surfaces=tuple(cast(SurfaceCode, str(s[0])) for s in s_rows),
                        created_at=r[9],
                    )
                )
            return out

    def record_commit_scan(
        self,
        *,
        run_id: int,
        commit_sha: str,
        surfaces: Sequence[SurfaceCode],
        risk_tags: Sequence[str],
    ) -> CommitScan:
        with self._tx() as conn:
            inserted = conn.execute(
                """
                insert into bureau.commit_scans (run_id, commit_sha)
                values (%s, %s)
                on conflict (run_id, commit_sha) do nothing
                returning id
                """,
                (run_id, commit_sha),
            ).fetchone()
            if inserted is not None:
                # Children only for a new scan: a repeat scan keeps what was first stored.
                scan_id = int(inserted[0])
                for code in dict.fromkeys(surfaces):
                    conn.execute(
                        "insert into bureau.commit_scan_surfaces (commit_scan_id, surface_code)"
                        " values (%s, %s)",
                        (scan_id, code),
                    )
                for tag in dict.fromkeys(risk_tags):
                    conn.execute(
                        "insert into bureau.commit_scan_tags (commit_scan_id, tag_id)"
                        " values (%s, %s)",
                        (scan_id, tag),
                    )
            row = _must_row(
                conn.execute(
                    """
                    select id, run_id, commit_sha, scanned_at
                      from bureau.commit_scans
                     where run_id = %s and commit_sha = %s
                    """,
                    (run_id, commit_sha),
                ).fetchone()
            )
            return self._load_commit_scans(conn, [row])[0]

    def list_commit_scans(self, run_id: int) -> list[CommitScan]:
        with self._tx() as conn:
            rows = conn.execute(
                """
                select id, run_id, commit_sha, scanned_at
                  from bureau.commit_scans
                 where run_id = %s
                 order by id
                """,
                (run_id,),
            ).fetchall()
            return self._load_commit_scans(conn, rows)

    def _load_commit_scans(
        self, conn: psycopg.Connection[Any], rows: Sequence[tuple[Any, ...]]
    ) -> list[CommitScan]:
        """Attach children with one query per child table; sorted in Python, not by the
        database collation, so the order matches the rules layer's own sort."""
        scan_ids = [int(r[0]) for r in rows]
        surfaces: dict[int, list[SurfaceCode]] = {i: [] for i in scan_ids}
        tags: dict[int, list[str]] = {i: [] for i in scan_ids}
        if scan_ids:
            for scan_id, code in conn.execute(
                "select commit_scan_id, surface_code from bureau.commit_scan_surfaces"
                " where commit_scan_id = any(%s)",
                (scan_ids,),
            ).fetchall():
                surfaces[int(scan_id)].append(cast(SurfaceCode, str(code)))
            for scan_id, tag in conn.execute(
                "select commit_scan_id, tag_id from bureau.commit_scan_tags"
                " where commit_scan_id = any(%s)",
                (scan_ids,),
            ).fetchall():
                tags[int(scan_id)].append(str(tag))
        return [
            CommitScan(
                id=int(r[0]),
                run_id=int(r[1]),
                commit_sha=str(r[2]),
                surfaces=tuple(sorted(surfaces[int(r[0])])),
                risk_tags=tuple(sorted(tags[int(r[0])])),
                scanned_at=r[3],
            )
            for r in rows
        ]

    def _load_verdict(self, conn: psycopg.Connection[Any], row: tuple[Any, ...]) -> VerdictRecord:
        verdict_id = int(row[0])
        f_rows = conn.execute(
            """
            select id, verdict_id, code, severity, root_domain, anchor_path,
                   anchor_quote, summary, status, closed_by_spawn_id,
                   overrule_reason, created_at
              from bureau.findings
             where verdict_id = %s
             order by id
            """,
            (verdict_id,),
        ).fetchall()
        findings = tuple(_row_to_finding(f) for f in f_rows)
        return VerdictRecord(
            id=verdict_id,
            run_id=int(row[1]),
            checkpoint_id=int(row[2]) if row[2] is not None else None,
            spawn_id=int(row[3]),
            review_mode=cast(ReviewMode, str(row[4])),
            artifact_version_id=int(row[5]) if row[5] is not None else None,
            git_head_sha=str(row[6]) if row[6] is not None else None,
            diff_sha=str(row[7]) if row[7] is not None else None,
            decision=cast(VerdictDecision, str(row[8])),
            findings=findings,
            created_at=row[9],
        )

    def record_verdict(
        self,
        *,
        run_id: int,
        spawn_id: int,
        review_mode: ReviewMode,
        decision: VerdictDecision,
        findings: Sequence[FindingInput] = (),
        checkpoint_id: int | None = None,
        artifact_version_id: int | None = None,
        git_head_sha: str | None = None,
        diff_sha: str | None = None,
    ) -> VerdictRecord:
        with self._tx() as conn:
            row = _must_row(
                conn.execute(
                    """
                    insert into bureau.verdicts (
                        run_id, checkpoint_id, spawn_id, review_mode,
                        artifact_version_id, git_head_sha, diff_sha, decision
                    ) values (%s, %s, %s, %s, %s, %s, %s, %s)
                    returning id, run_id, checkpoint_id, spawn_id, review_mode,
                              artifact_version_id, git_head_sha, diff_sha, decision, created_at
                    """,
                    (
                        run_id,
                        checkpoint_id,
                        spawn_id,
                        review_mode,
                        artifact_version_id,
                        git_head_sha,
                        diff_sha,
                        decision,
                    ),
                ).fetchone()
            )
            verdict_id = int(row[0])
            for finding in findings:
                conn.execute(
                    """
                    insert into bureau.findings (
                        verdict_id, code, severity, root_domain,
                        anchor_path, anchor_quote, summary
                    ) values (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        verdict_id,
                        finding.code,
                        finding.severity,
                        finding.root_domain,
                        finding.anchor_path,
                        finding.anchor_quote,
                        finding.summary,
                    ),
                )
            return self._load_verdict(conn, row)

    def overrule_findings(
        self, verdict_id: int, reasons: Mapping[str, str]
    ) -> list[FindingRecord]:
        """Overrule this verdict's `raised` findings by code; an unknown code or a blank reason
        writes nothing."""
        if any(not reason.strip() for reason in reasons.values()):
            raise InvalidRequestError("overrule reason must be non-empty")
        with self._tx() as conn:
            owner = conn.execute(
                "select run_id from bureau.verdicts where id = %s", (verdict_id,)
            ).fetchone()
            if owner is None:
                raise NotFoundError("verdict not found")
            self._lock_run_phase_tx(conn, int(owner[0]))
            known = {
                str(r[0])
                for r in conn.execute(
                    "select code from bureau.findings where verdict_id = %s", (verdict_id,)
                ).fetchall()
            }
            if any(code not in known for code in reasons):
                raise InvalidRequestError("unknown finding code for this verdict")
            updated: list[FindingRecord] = []
            for code in sorted(reasons):
                row = conn.execute(
                    """
                    update bureau.findings
                       set status = 'overruled',
                           overrule_reason = %s
                     where verdict_id = %s and code = %s and status = 'raised'
                    returning id, verdict_id, code, severity, root_domain, anchor_path,
                              anchor_quote, summary, status, closed_by_spawn_id,
                              overrule_reason, created_at
                    """,
                    (reasons[code], verdict_id, code),
                ).fetchone()
                if row is not None:
                    updated.append(_row_to_finding(row))
            return sorted(updated, key=lambda finding: finding.id)

    def replace_run_scope_paths(self, run_id: int, globs: Sequence[str]) -> list[str]:
        """Replace the run's scope globs wholesale, deduped; returns them sorted."""
        # Sorted in Python, as in list_run_scope_paths, so both agree whatever the DB collation.
        distinct = sorted(set(globs))
        with self._tx() as conn:
            self._lock_run_phase_tx(conn, run_id)
            conn.execute("delete from bureau.run_scope_paths where run_id = %s", (run_id,))
            for glob in distinct:
                conn.execute(
                    "insert into bureau.run_scope_paths (run_id, path_glob) values (%s, %s)",
                    (run_id, glob),
                )
            return distinct

    def list_run_scope_paths(self, run_id: int) -> list[str]:
        with self._tx() as conn:
            rows = conn.execute(
                "select path_glob from bureau.run_scope_paths where run_id = %s", (run_id,)
            ).fetchall()
            return sorted(str(r[0]) for r in rows)

    def list_verdicts(
        self, run_id: int, *, git_head_sha: str | None = None
    ) -> list[VerdictRecord]:
        with self._tx() as conn:
            if git_head_sha is not None:
                rows = conn.execute(
                    """
                    select id, run_id, checkpoint_id, spawn_id, review_mode,
                           artifact_version_id, git_head_sha, diff_sha, decision, created_at
                      from bureau.verdicts
                     where run_id = %s and git_head_sha = %s
                     order by id
                    """,
                    (run_id, git_head_sha),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    select id, run_id, checkpoint_id, spawn_id, review_mode,
                           artifact_version_id, git_head_sha, diff_sha, decision, created_at
                      from bureau.verdicts
                     where run_id = %s
                     order by id
                    """,
                    (run_id,),
                ).fetchall()
            return [self._load_verdict(conn, r) for r in rows]
