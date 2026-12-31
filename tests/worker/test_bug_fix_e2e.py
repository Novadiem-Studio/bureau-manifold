"""`bug-fix` through `StepWorker.step_once` on Postgres 17 (run-local AC-9, AC-10).

A local bare origin, a real worktree and the real sandbox: the repro command runs through
`LocalSubprocessSandbox.run_gate`, so its red and green results are real exits. The Analizer,
the coder and the cold reviewer are a scripted provider; any other spawn fails the test.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from bureau.models import TokenUsage
from bureau.providers.base import ProviderResult, SpawnSpec
from bureau.repositories.postgres import PostgresStore
from bureau.rules.bug_fix import compose_red_green_md, is_red, parse_repro_md
from bureau.worker.git_ops import GitWorktreeManager
from bureau.worker.github_delivery import LocalBareRepoDeliveryTransport
from bureau.worker.runner import StepWorker
from bureau.worker.workflows.bug_fix import REVIEW_RULES

pytestmark = pytest.mark.postgres

GITHUB_REPO = "acme-org/atlas-service"
TOTAL_PATH = "src/atlas/total.txt"
# Shell built-ins only: it reads the file, prints the value and writes nothing.
REPRO_COMMAND = f'read v < {TOTAL_PATH}; echo "total is $v"; test "$v" = 42'
EXPECTED_FAILURE = "total is 41"
REGRESSION_TEST = "tests/test_total.sh"
PY_PATH = "src/atlas/total.py"
PY_LINE = "TOTAL = 42"
PACKET_FILES = {"artifacts.sha256", "diff.patch", "task.md", "repro.md", "red_green.md"}


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True)
    return out.stdout.decode("utf-8").strip()


def _init_bare_repo(tmp_path: Path) -> Path:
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
    _git(seed, "config", "user.email", "seed@example.invalid")
    (seed / "README.md").write_text("atlas\n", encoding="utf-8")
    (seed / "src" / "atlas").mkdir(parents=True)
    (seed / TOTAL_PATH).write_text("41\n", encoding="utf-8")
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "chore: seed")
    _git(seed, "push", "origin", "HEAD:refs/heads/main")
    return bare


class _ScriptedBugFixProvider:
    """One Analizer reply, one coder pass (the fix plus a regression test), one review. Keeps
    each spawn spec and the review packet's files, read while the packet still exists."""

    def __init__(self, command: str = REPRO_COMMAND, *, textconv: bool = False) -> None:
        self.command = command
        # The coder also commits `*.py diff=x` plus a Python file and sets a repo-level
        # `diff.x.textconv` (shared through the mirror), which rewrites a plain `git diff`.
        self.textconv = textconv
        self.specs: list[SpawnSpec] = []
        self.packets: list[dict[str, str]] = []

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        self.specs.append(spec)
        if spec.role == "analizer":
            assert [s.role for s in self.specs] == ["analizer"]
            reply = {"command": self.command, "expected_failure": EXPECTED_FAILURE, "notes": ""}
            return self._done(json.dumps(reply))
        if spec.role == "mage":
            assert [s.role for s in self.specs].count("mage") == 1, "one coder pass expected"
            (spec.cwd / TOTAL_PATH).write_text("42\n", encoding="utf-8")
            (spec.cwd / "tests").mkdir()
            (spec.cwd / REGRESSION_TEST).write_text(
                f'read v < {TOTAL_PATH}\ntest "$v" = 42\n', encoding="utf-8"
            )
            if self.textconv:
                (spec.cwd / ".gitattributes").write_text("*.py diff=x\n", encoding="utf-8")
                (spec.cwd / PY_PATH).write_text(f"{PY_LINE}\n", encoding="utf-8")
                _git(spec.cwd, "config", "diff.x.textconv", "echo rewritten")
            _git(spec.cwd, "add", "-A")
            _git(spec.cwd, "commit", "-m", "fix: report total off by one")
            return self._done("fixed")
        if spec.role == "cold_reviewer":
            assert spec.isolated is True and spec.read_only is True
            assert not self.packets, "one cold review expected"
            self.packets.append(
                {p.name: p.read_text(encoding="utf-8") for p in spec.cwd.iterdir()}
            )
            files = {
                p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                for p in spec.cwd.iterdir()
                if p.name != "artifacts.sha256"
            }
            payload = {
                "decision": "APPROVED",
                "diff_sha": files["diff.patch"],
                "artifacts_read": files,
                "findings": [],
            }
            return self._done(json.dumps(payload))
        raise AssertionError(f"unexpected spawn {spec.role}")

    @staticmethod
    def _done(text: str) -> ProviderResult:
        return ProviderResult(status="complete", output_text=text, usage=TokenUsage(turns=1))


class _RecordingDelivery(LocalBareRepoDeliveryTransport):
    def __init__(self, repos: Mapping[str, Path]) -> None:
        super().__init__(dict(repos))
        self.merge_calls: list[tuple[int, str, str]] = []

    def merge_pr(
        self, *, github_repo: str, pr_number: int, head_sha: str, merge_method: str = "merge"
    ) -> str:
        self.merge_calls.append((pr_number, head_sha, merge_method))
        return super().merge_pr(
            github_repo=github_repo,
            pr_number=pr_number,
            head_sha=head_sha,
            merge_method=merge_method,
        )


def _worker(
    store: PostgresStore, tmp_path: Path, provider: _ScriptedBugFixProvider
) -> tuple[StepWorker, _RecordingDelivery, int]:
    bare = _init_bare_repo(tmp_path)
    git = GitWorktreeManager(
        mirrors_root=tmp_path / "mirrors",
        worktrees_root=tmp_path / "worktrees",
        repo_url_resolver={GITHUB_REPO: str(bare)},
    )
    delivery = _RecordingDelivery({GITHUB_REPO: bare})
    # No project gates: the local gate is `git diff --check`, recorded as `git-diff-check`.
    project = store.upsert_project(slug="atlas-service", github_repo=GITHUB_REPO)
    run = store.create_run(
        slug="20261229-bugfix-e2e",
        project_id=project.id,
        title="Fix report total",
        workflow="bug-fix",
        initial_prompt="The report total is 41; it should be 42.",
    )
    stage_root = tmp_path / "stage"
    stage_root.mkdir()
    worker = StepWorker(
        worker_id="worker-bugfix-e2e",
        store=store,
        provider=provider,
        git_manager=git,
        delivery=delivery,
        stage_root=stage_root,
    )
    return worker, delivery, run.id


def test_bug_fix_red_fix_green_review_and_merge(store: PostgresStore, tmp_path: Path) -> None:
    provider = _ScriptedBugFixProvider()
    worker, delivery, run_id = _worker(store, tmp_path, provider)

    assert worker.step_once() is True
    assert worker.step_once() is False  # parked at the merge checkpoint: no job left
    run = store.get_run_by_id(run_id)
    assert run is not None
    assert (run.status, run.phase) == ("awaiting_human", "awaiting_merge_approval")
    assert run.worktree_path is not None and run.base_sha is not None
    head = run.head_sha
    assert head is not None
    start, fix = _git(
        Path(run.worktree_path), "rev-list", "--reverse", f"{run.base_sha}..HEAD"
    ).splitlines()
    assert fix == head

    # AC-9: the Analizer first, read-only in the worktree; zero coder spawns before the red run.
    analizer, coder, reviewer = provider.specs
    assert (analizer.role, analizer.read_only, analizer.isolated, analizer.phase) == (
        "analizer",
        True,
        False,
        "repro",
    )
    assert [(s.role, s.phase) for s in store.list_spawns(run_id)] == [
        ("analizer", "repro"),
        ("mage", "coding"),
        ("cold_reviewer", "cold_review"),
    ]
    repro_art = store.get_artifact(run_id, kind="repro", name="repro.md")
    assert repro_art is not None
    spec = parse_repro_md(repro_art.content_text)
    assert (spec.command, spec.expected_failure) == (REPRO_COMMAND, EXPECTED_FAILURE)

    # Red at the starting commit, then the project gate and a green repro at the fix commit.
    red, gate, green = store.list_gate_runs(run_id)
    assert (red.gate_name, red.head_sha, red.exit_code) == ("repro", start, 1)
    assert red.log_text == "total is 41" and is_red(red.exit_code, red.log_text)
    assert (gate.gate_name, gate.head_sha, gate.exit_code) == ("git-diff-check", head, 0)
    assert (green.gate_name, green.head_sha, green.exit_code) == ("repro", head, 0)
    assert green.log_text == "total is 42"

    # AC-10: the coder prompt carries the repro; the fix commit adds the regression test.
    assert "=== repro ===" in coder.prompt and REPRO_COMMAND in coder.prompt
    changed = _git(Path(run.worktree_path), "show", "--name-only", "--format=", head)
    assert set(changed.splitlines()) == {TOTAL_PATH, REGRESSION_TEST}

    # The packet: exactly the four files, with `red_green.md` built from the stored runs.
    [packet] = provider.packets
    assert set(packet) == PACKET_FILES
    diff = store.get_artifact(run_id, kind="diff", name="diff.patch")
    assert diff is not None and diff.git_head_sha == head
    assert packet["diff.patch"] == diff.content_text
    assert packet["repro.md"] == repro_art.content_text
    assert packet["task.md"].endswith(f"\n\n{REVIEW_RULES}")
    assert packet["red_green.md"] == compose_red_green_md(
        command=spec.command,
        expected_failure=spec.expected_failure,
        red_sha=red.head_sha,
        red_exit=red.exit_code,
        red_log=red.log_text,
        green_sha=green.head_sha,
        green_exit=green.exit_code,
        green_log=green.log_text,
    )
    assert reviewer.cwd != Path(run.worktree_path)

    (verdict,) = store.list_verdicts(run_id)
    assert (verdict.review_mode, verdict.decision, verdict.git_head_sha) == (
        "build_diff",
        "APPROVED",
        head,
    )
    assert verdict.artifact_version_id == diff.id
    (merge_cp,) = [cp for cp in store.list_checkpoints(run_id) if cp.kind == "external_action"]
    assert merge_cp.status == "open" and merge_cp.artifact_version_id == diff.id
    assert delivery.merge_calls == []

    # The approved merge: terminal pairing with `repro` passes, one merge commit.
    store.decide_checkpoint(merge_cp.id, decision_text="approve", source="mcp")
    assert worker.step_once() is True
    assert worker.step_once() is False
    assert delivery.merge_calls == [(run.pr_number, head, "merge")]
    done = store.get_run_by_id(run_id)
    assert done is not None
    assert (done.status, done.phase, done.worktree_path) == ("complete", "complete", None)
    assert not Path(run.worktree_path).exists()
    assert len(provider.specs) == 3


def test_repro_that_writes_a_file_fails_the_run(store: PostgresStore, tmp_path: Path) -> None:
    """The real tree check after a red repro run: an untracked file it left fails the run
    before any coder spawn."""
    provider = _ScriptedBugFixProvider(command=f"echo stray > stray.txt; {REPRO_COMMAND}")
    worker, delivery, run_id = _worker(store, tmp_path, provider)

    assert worker.step_once() is True
    failed = store.get_run_by_id(run_id)
    assert failed is not None
    assert (failed.status, failed.phase) == ("failed", "failed")
    (red,) = store.list_gate_runs(run_id)
    assert (red.gate_name, red.exit_code) == ("repro", 1)
    assert [s.role for s in store.list_spawns(run_id)] == ["analizer"]
    assert store.list_verdicts(run_id) == [] and delivery.merge_calls == []


def test_reviewer_reads_the_real_lines_whatever_a_textconv_driver_says(
    store: PostgresStore, tmp_path: Path
) -> None:
    """B4: the coder commits `*.py diff=x` and sets `diff.x.textconv` in the shared repo
    config. A plain `capture_diff` shows the textconv output; the staged review patch is the
    isolated range read, saved as the `diff.patch` the verdict and the merge checkpoint bind."""
    provider = _ScriptedBugFixProvider(textconv=True)
    worker, delivery, run_id = _worker(store, tmp_path, provider)

    assert worker.step_once() is True
    assert worker.step_once() is False
    run = store.get_run_by_id(run_id)
    assert run is not None and run.worktree_path is not None and run.base_sha is not None
    assert (run.status, run.phase) == ("awaiting_human", "awaiting_merge_approval")
    head = run.head_sha
    assert head is not None
    worktree = Path(run.worktree_path)
    assert _git(worktree, "config", "diff.x.textconv") == "echo rewritten"

    # Control: the trick works on the plain read, and the coder pass saved that read.
    git = GitWorktreeManager(
        mirrors_root=tmp_path / "mirrors", worktrees_root=tmp_path / "worktrees"
    )
    plain = git.capture_diff(worktree, base_sha=run.base_sha).diff_text
    assert f"+{PY_LINE}\n" not in plain and "rewritten" in plain
    coder_patch = store.get_artifact(run_id, kind="diff", name="diff.patch", version_no=1)
    assert coder_patch is not None and coder_patch.git_head_sha == head
    assert f"+{PY_LINE}\n" not in coder_patch.content_text
    assert "rewritten" in coder_patch.content_text

    [packet] = provider.packets
    assert f"+{PY_LINE}\n" in packet["diff.patch"] and "rewritten" not in packet["diff.patch"]
    reviewed = store.get_artifact(run_id, kind="diff", name="diff.patch")
    assert reviewed is not None and reviewed.version_no == 2
    assert (reviewed.git_base_sha, reviewed.git_head_sha) == (run.base_sha, head)
    assert reviewed.content_text == packet["diff.patch"]
    (verdict,) = store.list_verdicts(run_id)
    assert (verdict.artifact_version_id, verdict.git_head_sha) == (reviewed.id, head)
    (merge_cp,) = [cp for cp in store.list_checkpoints(run_id) if cp.kind == "external_action"]
    assert merge_cp.artifact_version_id == reviewed.id

    # The merge path still binds: artifact at HEAD, pairing with `repro`, one merge commit.
    store.decide_checkpoint(merge_cp.id, decision_text="approve", source="mcp")
    assert worker.step_once() is True
    assert delivery.merge_calls == [(run.pr_number, head, "merge")]


@pytest.mark.parametrize("moved", ["worktree_head", "run_head"])
def test_merge_refuses_once_head_moves_past_the_reviewed_artifact(
    store: PostgresStore, tmp_path: Path, moved: str
) -> None:
    """With the checkpoint bound to the reviewed `diff.patch` version, the merge handler still
    refuses a commit made after the park: in the worktree only (HEAD drift), or recorded as the
    run's head too (the bound artifact no longer matches HEAD). No merge either way."""
    provider = _ScriptedBugFixProvider(textconv=True)
    worker, delivery, run_id = _worker(store, tmp_path, provider)
    assert worker.step_once() is True
    run = store.get_run_by_id(run_id)
    assert run is not None and run.worktree_path is not None
    assert run.phase == "awaiting_merge_approval"
    worktree = Path(run.worktree_path)
    (worktree / "late.txt").write_text("late\n", encoding="utf-8")
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-m", "feat: late")
    if moved == "run_head":
        store.update_run_state(run_id, head_sha=_git(worktree, "rev-parse", "HEAD"))
    (merge_cp,) = [cp for cp in store.list_checkpoints(run_id) if cp.kind == "external_action"]
    reviewed = store.get_artifact(run_id, kind="diff", name="diff.patch")
    assert reviewed is not None and merge_cp.artifact_version_id == reviewed.id

    store.decide_checkpoint(merge_cp.id, decision_text="approve", source="mcp")
    assert worker.step_once() is True
    failed = store.get_run_by_id(run_id)
    assert failed is not None and (failed.status, failed.phase) == ("failed", "failed")
    assert delivery.merge_calls == []
