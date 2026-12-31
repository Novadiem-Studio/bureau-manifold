"""`code-review` as a read-only cold audit, on Postgres 17 with a local bare origin (run-local
AC-11, D-8, D-9).

Every test drives a real `StepWorker` with a scripted cold reviewer and a `DeliveryTransport`
whose every method records the call and fails. The mirror is created before the run, so its
`refs/heads/*` have a baseline to stay equal to. Runs are created over MCP `run_create` (branch
target) and `POST /v1/runs` (PR target), and read back over MCP `run_get` and
`GET /v1/runs/{slug}`. The two worker guards are driven last: the merge handler called directly
through its public delegate, and a `shift_workflow` command drained by `step_once`.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.exceptions import InvalidRequestError
from bureau.models import CheckpointOption, Run, TokenUsage, WorkflowId
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.repositories.postgres import PostgresStore
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.runner import LeaseLostError, StepWorker
from bureau.worker.workflows.code_review import (
    EMPTY_DIFF,
    MISSING_TARGET,
    REVIEW_LINE,
    CodeReviewDriver,
)

pytestmark = pytest.mark.postgres

BASE_URL = "https://mcp.thebureau.invalid"
GITHUB_REPO = "acme-org/atlas-service"
PROJECT = "atlas-service"
TARGET_BRANCH = "feat/ledger"
PR_NUMBER = 7
TITLE = "Audit the ledger change"
PROMPT = "Check the ledger module for correctness."
MCP_HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}
BLOCKER_JSON = {
    "code": "missing-test",
    "severity": "blocker",
    "root_domain": "code",
    "anchor_path": "ledger.py",
    "anchor_quote": "LEDGER = 1",
    "summary": "The ledger constant ships with no test.",
}


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def _commit(repo: Path, rel: str, text: str, message: str) -> str:
    (repo / rel).write_text(text, encoding="utf-8")
    _git(repo, "add", rel)
    _git(repo, "commit", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@dataclass
class _Origin:
    bare: Path
    seed: Path
    branch_point: str
    target_tip: str


def _origin(tmp_path: Path) -> _Origin:
    """Origin `main`, `TARGET_BRANCH` one commit ahead of it, then `main` moving on alone."""
    bare = tmp_path / "origin" / "atlas-service.git"
    bare.parent.mkdir(parents=True)
    subprocess.run(
        ["git", "init", "--bare", "--initial-branch=main", str(bare)],
        check=True,
        capture_output=True,
    )
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", str(bare), str(seed)], check=True, capture_output=True)
    _git(seed, "config", "user.name", "Seed")
    _git(seed, "config", "user.email", "worker@bureau.invalid")
    branch_point = _commit(seed, "README.md", "atlas\n", "chore: seed")
    _git(seed, "push", "origin", "HEAD:refs/heads/main")
    _git(seed, "checkout", "-b", TARGET_BRANCH)
    target_tip = _commit(seed, "ledger.py", "LEDGER = 1\n", "feat: ledger")
    _git(seed, "push", "origin", f"HEAD:refs/heads/{TARGET_BRANCH}")
    _git(seed, "checkout", "main")
    _commit(seed, "main_only.txt", "main moves on\n", "chore: main moves on")
    _git(seed, "push", "origin", "HEAD:refs/heads/main")
    return _Origin(bare, seed, branch_point, target_tip)


class _ScriptedReviewer:
    """Each `cold_reviewer` spawn pops one decision and keeps the staged `task.md` and
    `diff.patch`. Any other spawn, or a review with nothing scripted, fails the test."""

    def __init__(self, *decisions: str) -> None:
        self.decisions = list(decisions)
        self.tasks: list[str] = []
        self.diffs: list[str] = []
        self.patches: list[bytes] = []  # each staged `diff.patch`, byte for byte

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        assert spec.role == "cold_reviewer", f"unexpected spawn {spec.role}"
        assert spec.isolated is True and spec.read_only is True
        assert self.decisions, "no cold review was expected here"
        decision = self.decisions.pop(0)
        self.tasks.append((spec.cwd / "task.md").read_text(encoding="utf-8"))
        self.diffs.append((spec.cwd / "diff.patch").read_text(encoding="utf-8"))
        self.patches.append((spec.cwd / "diff.patch").read_bytes())
        files = {
            name: hashlib.sha256((spec.cwd / name).read_bytes()).hexdigest()
            for name in ("diff.patch", "task.md")
        }
        payload = {
            "decision": decision,
            "diff_sha": files["diff.patch"],
            "artifacts_read": files,
            "findings": [BLOCKER_JSON] if decision == "BLOCKED" else [],
        }
        return ProviderResult(
            status="complete", output_text=json.dumps(payload), usage=TokenUsage(turns=1)
        )


@dataclass
class _FailingDelivery:
    """A `DeliveryTransport` that `code-review` must never touch."""

    calls: list[str] = field(default_factory=list)

    def ensure_issue(self, *, github_repo: str, title: str, body: str) -> int:
        self.calls.append("ensure_issue")
        raise AssertionError("code-review must not open an issue")

    def open_draft_pr(
        self,
        *,
        github_repo: str,
        base_branch: str,
        head_branch: str,
        title: str,
        issue_number: int,
    ) -> int:
        self.calls.append("open_draft_pr")
        raise AssertionError("code-review must not open a PR")

    def merge_pr(
        self, *, github_repo: str, pr_number: int, head_sha: str, merge_method: str = "merge"
    ) -> str:
        self.calls.append("merge_pr")
        raise AssertionError("code-review must not merge")


class _NoopHeartbeat:
    def assert_active(self) -> None:
        return None


class _DyingHeartbeat:
    """Passes its first `alive_calls` checks, then raises like a lost lease on every later one."""

    def __init__(self, alive_calls: int) -> None:
        self.alive_calls = alive_calls
        self.calls = 0

    def assert_active(self) -> None:
        self.calls += 1
        if self.calls > self.alive_calls:
            raise LeaseLostError("worker test-worker lost lease on job 1")


@dataclass
class _World:
    store: PostgresStore
    origin: _Origin
    git: GitWorktreeManager
    mirror: Path
    heads_before: str
    reviewer: _ScriptedReviewer
    delivery: _FailingDelivery
    worker: StepWorker
    worktrees_root: Path

    def heads(self) -> str:
        return _git(
            self.mirror, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads/"
        )


def _world(store: PostgresStore, tmp_path: Path, *decisions: str) -> _World:
    origin = _origin(tmp_path)
    worktrees_root = tmp_path / "worktrees"
    git = GitWorktreeManager(
        mirrors_root=tmp_path / "mirrors",
        worktrees_root=worktrees_root,
        repo_url_resolver={GITHUB_REPO: str(origin.bare)},
    )
    mirror = git.ensure_mirror(GITHUB_REPO)
    store.upsert_project(slug=PROJECT, github_repo=GITHUB_REPO)
    stage_root = tmp_path / "stage"
    stage_root.mkdir()
    reviewer = _ScriptedReviewer(*decisions)
    delivery = _FailingDelivery()
    worker = StepWorker(
        worker_id="worker-code-review",
        store=store,
        provider=reviewer,
        git_manager=git,
        delivery=delivery,
        stage_root=stage_root,
    )
    heads = _git(mirror, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads/")
    return _World(
        store, origin, git, mirror, heads, reviewer, delivery, worker, worktrees_root
    )


@contextmanager
def _client(store: PostgresStore) -> Iterator[TestClient]:
    with TestClient(create_app(store), base_url=BASE_URL) as client:
        yield client


def _run_get_mcp(client: TestClient, slug: str) -> dict[str, Any]:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "run_get", "arguments": {"run_slug": slug}},
    }
    resp = client.post("/", content=json.dumps(body), headers=MCP_HEADERS)
    assert resp.status_code == 200, resp.text
    result: dict[str, Any] = resp.json()["result"]
    assert result.get("isError") is not True, json.dumps(result)[:500]
    content: dict[str, Any] = result["structuredContent"]
    return content


def _run_get_rest(client: TestClient, slug: str) -> dict[str, Any]:
    resp = client.get(f"/v1/runs/{slug}")
    assert resp.status_code == 200, resp.text
    detail: dict[str, Any] = resp.json()
    return detail


def _create_over_mcp(client: TestClient, slug: str, target: dict[str, Any]) -> None:
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "run_create",
            "arguments": {
                "slug": slug,
                "project_slug": PROJECT,
                "title": TITLE,
                "workflow": "code-review",
                "initial_prompt": PROMPT,
                **target,
            },
        },
    }
    resp = client.post("/", content=json.dumps(body), headers=MCP_HEADERS)
    assert resp.status_code == 200, resp.text
    assert resp.json()["result"].get("isError") is not True, resp.text


def _create_over_rest(client: TestClient, slug: str, target: dict[str, Any]) -> None:
    resp = client.post(
        "/v1/runs",
        json={
            "slug": slug,
            "project_slug": PROJECT,
            "title": TITLE,
            "workflow": "code-review",
            "initial_prompt": PROMPT,
            **target,
        },
    )
    assert resp.status_code == 201, resp.text


def _expected_task(target: str, base_sha: str, tip: str) -> str:
    return (
        f"# {TITLE}\n\n{PROMPT}\n\n"
        f"Target: {target} (merge base {base_sha[:8]}, tip {tip[:8]})\n\n"
        f"{REVIEW_LINE}\n"
    )


def _assert_read_only(w: _World) -> None:
    assert list(w.worktrees_root.iterdir()) == []
    assert w.heads() == w.heads_before
    assert w.delivery.calls == []


def _assert_reviewed(w: _World, slug: str, *, tip: str, decision: str) -> Run:
    """One `review.patch`, one `code_review` verdict bound to it, run closed `complete`."""
    run = w.store.get_run_by_slug(slug)
    assert run is not None
    assert (run.status, run.phase) == ("complete", "complete")
    assert run.closed_at is not None
    assert (run.base_sha, run.head_sha) == (w.origin.branch_point, tip)
    assert run.worktree_path is None and run.issue_number is None

    patches = [a for a in w.store.list_artifacts(run.id) if a.kind == "diff"]
    assert [a.name for a in patches] == ["review.patch"]
    (patch,) = patches
    assert (patch.git_base_sha, patch.git_head_sha) == (w.origin.branch_point, tip)
    assert "+LEDGER" in patch.content_text and "main_only.txt" not in patch.content_text
    assert w.reviewer.diffs == [patch.content_text]

    (verdict,) = w.store.list_verdicts(run.id)
    assert verdict.review_mode == "code_review"
    assert verdict.decision == decision
    assert verdict.artifact_version_id == patch.id
    assert verdict.git_head_sha == tip
    assert [(s.role, s.phase) for s in w.store.list_spawns(run.id)] == [
        ("cold_reviewer", "code_review")
    ]
    assert w.store.list_checkpoints(run.id, open_only=False) == []
    return run


def _assert_detail(detail: dict[str, Any], *, branch: str | None, pr: int | None) -> None:
    assert detail["run"]["status"] == "complete"
    assert detail["run"]["branch"] == branch
    assert detail["run"]["pr_number"] == pr
    (verdict,) = detail["verdicts"]
    assert verdict["review_mode"] == "code_review"


@pytest.mark.parametrize("decision", ["APPROVED", "BLOCKED"])
def test_branch_target_is_reviewed_read_only_and_closes_complete(
    store: PostgresStore, tmp_path: Path, decision: str
) -> None:
    w = _world(store, tmp_path, decision)
    slug = f"20261229-review-branch-{decision.lower()}"

    with _client(store) as client:
        _create_over_mcp(client, slug, {"target_branch": TARGET_BRANCH})
        assert w.worker.step_once() is True
        assert w.worker.step_once() is False

        _assert_reviewed(w, slug, tip=w.origin.target_tip, decision=decision)
        _assert_read_only(w)
        assert w.reviewer.tasks == [
            _expected_task(f"branch {TARGET_BRANCH}", w.origin.branch_point, w.origin.target_tip)
        ]
        for detail in (_run_get_mcp(client, slug), _run_get_rest(client, slug)):
            _assert_detail(detail, branch=TARGET_BRANCH, pr=None)
            findings = detail["verdicts"][0]["findings"]
            if decision == "BLOCKED":
                assert [(f["code"], f["severity"]) for f in findings] == [
                    ("missing-test", "blocker")
                ]
                assert findings[0]["anchor_path"] == "ledger.py"
            else:
                assert findings == []


def test_pr_target_is_reviewed_from_the_pull_ref(store: PostgresStore, tmp_path: Path) -> None:
    w = _world(store, tmp_path, "BLOCKED")
    # The PR head lives only under GitHub's `refs/pull/<n>/head`; its branch is gone.
    _git(w.origin.seed, "push", "origin", f"{w.origin.target_tip}:refs/pull/{PR_NUMBER}/head")
    _git(w.origin.seed, "push", "origin", "--delete", TARGET_BRANCH)
    slug = "20261229-review-pr"

    with _client(store) as client:
        _create_over_rest(client, slug, {"target_pr_number": PR_NUMBER})
        assert w.worker.step_once() is True

        _assert_reviewed(w, slug, tip=w.origin.target_tip, decision="BLOCKED")
        _assert_read_only(w)
        assert w.reviewer.tasks == [
            _expected_task(f"PR #{PR_NUMBER}", w.origin.branch_point, w.origin.target_tip)
        ]
        for detail in (_run_get_mcp(client, slug), _run_get_rest(client, slug)):
            _assert_detail(detail, branch=None, pr=PR_NUMBER)
            assert [f["code"] for f in detail["verdicts"][0]["findings"]] == ["missing-test"]


def test_stale_clone_copy_is_never_the_reviewed_tip(store: PostgresStore, tmp_path: Path) -> None:
    w = _world(store, tmp_path, "APPROVED")
    stale = _git(w.mirror, "rev-parse", f"refs/heads/{TARGET_BRANCH}")
    assert stale == w.origin.target_tip
    _git(w.origin.seed, "checkout", TARGET_BRANCH)
    new_tip = _commit(w.origin.seed, "ledger.py", "LEDGER = 2\n", "feat: advance ledger")
    _git(w.origin.seed, "push", "origin", f"HEAD:refs/heads/{TARGET_BRANCH}")
    slug = "20261229-review-stale"

    with _client(store) as client:
        _create_over_mcp(client, slug, {"target_branch": TARGET_BRANCH})
        assert w.worker.step_once() is True

    run = _assert_reviewed(w, slug, tip=new_tip, decision="APPROVED")
    assert run.head_sha != stale
    assert "+LEDGER = 2" in w.reviewer.diffs[0]
    assert _git(w.mirror, "rev-parse", f"refs/heads/{TARGET_BRANCH}") == stale
    _assert_read_only(w)


def test_binary_file_with_a_nul_is_reviewed_and_saved(store: PostgresStore, tmp_path: Path) -> None:
    """A target adding a binary file that holds a NUL (beside a text change) is reviewed:
    Postgres text cannot store NUL, so the patch carries U+FFFD in its place, and the saved
    `review.patch` is the staged bytes exactly."""
    w = _world(store, tmp_path, "APPROVED")
    seed = w.origin.seed
    _git(seed, "checkout", "-b", "feat/logo", w.origin.branch_point)
    (seed / "ledger.py").write_text("LEDGER = 1\n", encoding="utf-8")
    (seed / "logo.bin").write_bytes(b"\x89PNG\x00\x01\n")
    _git(seed, "add", "ledger.py", "logo.bin")
    _git(seed, "commit", "-m", "feat: ledger and logo")
    tip = _git(seed, "rev-parse", "HEAD")
    _git(seed, "push", "origin", "HEAD:refs/heads/feat/logo")
    slug = "20261229-review-binary-nul"

    with _client(store) as client:
        _create_over_mcp(client, slug, {"target_branch": "feat/logo"})
        assert w.worker.step_once() is True

    run = _assert_reviewed(w, slug, tip=tip, decision="APPROVED")
    (staged,) = w.reviewer.patches
    (patch,) = [a for a in w.store.list_artifacts(run.id) if a.kind == "diff"]
    assert patch.content_text.encode("utf-8") == staged
    assert "\0" not in patch.content_text
    assert "+\ufffdPNG\ufffd\x01\n" in patch.content_text
    assert "+LEDGER = 1\n" in patch.content_text
    (verdict,) = w.store.list_verdicts(run.id)
    assert verdict.diff_sha == hashlib.sha256(staged).hexdigest()
    _assert_read_only(w)


def _assert_failed_without_review(w: _World, run_id: int) -> None:
    run = w.store.get_run_by_id(run_id)
    assert run is not None
    assert (run.status, run.phase) == ("failed", "failed")
    assert w.store.list_spawns(run_id) == []
    assert w.store.list_verdicts(run_id) == []
    assert [a for a in w.store.list_artifacts(run_id) if a.kind == "diff"] == []
    assert w.reviewer.tasks == []
    _assert_read_only(w)


def _driver(w: _World, tmp_path: Path) -> CodeReviewDriver:
    return CodeReviewDriver(
        w.store,
        GuaranteedSpawnRunner(w.store, w.reviewer),
        w.git,
        tmp_path / "stage",
        lambda _run_id: (None, []),
    )


def test_empty_diff_fails_the_run(store: PostgresStore, tmp_path: Path) -> None:
    w = _world(store, tmp_path)
    _git(w.origin.seed, "push", "origin", f"{w.origin.branch_point}:refs/heads/feat/empty")
    slug = "20261229-review-empty"
    project = store.get_project_by_slug(PROJECT)
    assert project is not None

    with _client(store) as client:
        _create_over_mcp(client, slug, {"target_branch": "feat/empty"})
    queued = store.get_run_by_slug(slug)
    assert queued is not None and queued.phase == "queued"
    assert w.worker.step_once() is True
    _assert_failed_without_review(w, queued.id)

    # The driver's own refusal, by exact text: a failed run alone does not say why it failed.
    with pytest.raises(InvalidRequestError) as exc_info:
        _driver(w, tmp_path).drive(queued, project, _NoopHeartbeat())
    assert str(exc_info.value) == EMPTY_DIFF
    assert w.store.list_spawns(queued.id) == []
    assert [a for a in w.store.list_artifacts(queued.id) if a.kind == "diff"] == []
    assert w.reviewer.tasks == []


def test_run_without_a_target_fails(store: PostgresStore, tmp_path: Path) -> None:
    """An interview-started `code-review` run reaches the worker with no target."""
    w = _world(store, tmp_path)
    project = store.get_project_by_slug(PROJECT)
    assert project is not None
    run = store.create_run(
        slug="20261229-review-untargeted",
        project_id=project.id,
        title=TITLE,
        workflow="code-review",
        initial_prompt=PROMPT,
    )

    assert w.worker.step_once() is True
    _assert_failed_without_review(w, run.id)
    # The driver's own refusal, by exact text: `capture_target_diff` would refuse too, with
    # different words, so only the text proves the driver checks before any git work.
    driver = _driver(w, tmp_path)
    assert run.phase == "queued"  # the row as created, before the worker failed it
    with pytest.raises(InvalidRequestError) as exc_info:
        driver.drive(run, project, _NoopHeartbeat())
    assert str(exc_info.value) == MISSING_TARGET
    assert w.reviewer.tasks == []


@pytest.mark.parametrize(
    ("alive_calls", "stage"),
    [(0, "before-start"), (1, "after-fetch"), (2, "before-review"), (3, "after-review")],
)
def test_lost_lease_stops_the_review_before_its_next_write(
    store: PostgresStore, tmp_path: Path, alive_calls: int, stage: str
) -> None:
    """`drive` checks the lease four times: before the first state write, after the fetch,
    before the spawn and after the review. A lease lost before any check stops the driver
    there: nothing after it is written, and the verdict is never recorded or the run closed."""
    w = _world(store, tmp_path, "APPROVED")
    project = store.get_project_by_slug(PROJECT)
    assert project is not None
    run = store.create_run(
        slug=f"20261229-review-lease-{stage}",
        project_id=project.id,
        title=TITLE,
        workflow="code-review",
        initial_prompt=PROMPT,
        branch=TARGET_BRANCH,
    )
    heartbeat = _DyingHeartbeat(alive_calls)

    with pytest.raises(LeaseLostError):
        _driver(w, tmp_path).drive(run, project, heartbeat)

    assert heartbeat.calls == alive_calls + 1
    after = store.get_run_by_id(run.id)
    assert after is not None
    assert after.closed_at is None
    assert store.list_verdicts(run.id) == []
    patches = [a for a in store.list_artifacts(run.id) if a.kind == "diff"]
    spawns = store.list_spawns(run.id)
    if stage == "before-start":
        assert (after.status, after.phase) == ("queued", "queued")
    else:
        assert (after.status, after.phase) == ("running", "code_review")
    assert len(patches) == (0 if stage in ("before-start", "after-fetch") else 1)
    assert [s.role for s in spawns] == (["cold_reviewer"] if stage == "after-review" else [])
    assert len(w.reviewer.tasks) == (1 if stage == "after-review" else 0)
    _assert_read_only(w)


def test_restarted_job_closes_an_already_reviewed_run_without_a_second_review(
    store: PostgresStore, tmp_path: Path
) -> None:
    """A job that lost its lease after the verdict landed is claimed again: it closes the run."""
    w = _world(store, tmp_path)
    project = store.get_project_by_slug(PROJECT)
    assert project is not None
    run = store.create_run(
        slug="20261229-review-restarted",
        project_id=project.id,
        title=TITLE,
        workflow="code-review",
        branch=TARGET_BRANCH,
    )
    run = store.update_run_state(run.id, status="running", phase="code_review")
    patch = store.save_artifact(
        run_id=run.id,
        kind="diff",
        name="review.patch",
        content_text="diff --git a/ledger.py b/ledger.py\n",
        git_base_sha=w.origin.branch_point,
        git_head_sha=w.origin.target_tip,
    )
    spawn = store.start_spawn(
        run_id=run.id,
        role="cold_reviewer",
        host="claude",
        configured_model="model-alpha-7",
        actual_model="model-alpha-7",
        attempt_no=1,
        phase="code_review",
    )
    store.finish_spawn(spawn.id, status="complete")
    store.record_verdict(
        run_id=run.id,
        spawn_id=spawn.id,
        review_mode="code_review",
        decision="APPROVED",
        artifact_version_id=patch.id,
        git_head_sha=w.origin.target_tip,
        diff_sha="0" * 64,
    )

    assert w.worker.step_once() is True

    after = store.get_run_by_id(run.id)
    assert after is not None
    assert (after.status, after.phase) == ("complete", "complete")
    assert len(store.list_verdicts(run.id)) == 1
    assert len(store.list_spawns(run.id)) == 1
    assert w.reviewer.tasks == []
    _assert_read_only(w)


def test_merge_refused_for_code_review(store: PostgresStore, tmp_path: Path) -> None:
    w = _world(store, tmp_path)
    project = store.get_project_by_slug(PROJECT)
    assert project is not None
    run = store.create_run(
        slug="20261229-review-merge",
        project_id=project.id,
        title=TITLE,
        workflow="code-review",
        branch=TARGET_BRANCH,
        enqueue=False,
    )
    cp = store.create_checkpoint(
        run_id=run.id,
        kind="external_action",
        question="Approve merge commit?",
        options=(
            CheckpointOption(ordinal=1, option_key="approve", label="Approve"),
            CheckpointOption(ordinal=2, option_key="hold", label="Hold"),
        ),
    )
    store.decide_checkpoint(cp.id, decision_text="approve", source="mcp", enqueue=False)
    fresh = store.get_run_by_id(run.id)
    assert fresh is not None

    with pytest.raises(InvalidRequestError) as exc_info:
        w.worker.handle_merge_decision(fresh, project, heartbeat=_NoopHeartbeat())

    assert str(exc_info.value) == "code-review runs never merge"
    assert w.delivery.calls.count("merge_pr") == 0
    _assert_read_only(w)


@pytest.mark.parametrize(
    ("workflow", "shift_to"),
    [("code-review", "build-review-cold"), ("build-review-cold", "code-review")],
    ids=["out-of-code-review", "into-code-review"],
)
def test_worker_refuses_shift_workflow_for_code_review(
    store: PostgresStore, tmp_path: Path, workflow: WorkflowId, shift_to: str
) -> None:
    w = _world(store, tmp_path)
    project = store.get_project_by_slug(PROJECT)
    assert project is not None
    run = store.create_run(
        slug=f"20261229-shift-{workflow}",
        project_id=project.id,
        title=TITLE,
        workflow=workflow,
        branch=TARGET_BRANCH if workflow == "code-review" else None,
    )
    store.append_command(
        run_id=run.id, source="mcp", kind="shift_workflow", body_text=shift_to
    )

    assert w.worker.step_once() is True

    after = store.get_run_by_id(run.id)
    assert after is not None
    assert (after.status, after.phase) == ("failed", "failed")
    assert after.workflow == workflow
    assert store.list_spawns(run.id) == []
    _assert_read_only(w)
