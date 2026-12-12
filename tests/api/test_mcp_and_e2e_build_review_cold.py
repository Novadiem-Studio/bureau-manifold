"""Bare-root MCP Streamable HTTP + full `build-review-cold` end-to-end verification (AC-3).

Exercises:
1. Bare-root `POST /` Streamable HTTP MCP protocol (`initialize`, `tools/list`, `tools/call`) with
   `guide_get` listed first, `INSTRUCTIONS <= 2,000` chars, every tool covered in `guide_get`,
   `405` on `GET /`, `403` on cross-origin `Origin`, and fixed error strings that never echo
   invalid caller input.
2. Full `build-review-cold` lifecycle driven over bare-root `POST /` MCP against a real local bare
   Git repository + live Postgres 17:
   - `project_upsert` + `run_create` over `POST /`
   - Coder round 1 fails `unittest` gate -> automatic bounce 1 (`sonnet -> opus`)
   - Coder round 2 passes `unittest` gate -> clean-room Cold Challenger approves diff
   - Run parks at `external_action` checkpoint with 0 active/leased `worker_jobs`
   - Squash merge (`merge_method="squash"`) is unconditionally refused
   - `checkpoint_decide(decision="approve")` over `POST /` (including idempotent repeat call)
   - Worker merges via `--no-ff` merge commit onto `main` (2 parents on `main` HEAD), prunes the
     worktree, closes all spawns, and preserves both Round-1 and Round-2 immutable diff artifacts
     (`artifact_diff(from_version=1, to_version=2)`).
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from bureau.api.app import create_app
from bureau.api.mcp_server import guide, tools
from bureau.exceptions import InvalidRequestError
from bureau.models import Checkpoint, Run, TokenUsage
from bureau.providers.base import ProviderResult, RuntimeProvider, SpawnSpec
from bureau.repositories.postgres import PostgresStore
from bureau.worker.git_ops import (
    DEFAULT_GATE_TIMEOUT_SECONDS,
    GateCommandResult,
    GitWorktreeManager,
)
from bureau.worker.github_delivery import (
    LocalBareRepoDeliveryTransport,
    enforce_merge_commit_only,
)
from bureau.worker.runner import StepWorker
from bureau.worker.sandbox import LocalSubprocessSandbox

MCP_HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
}


def _mcp_call(
    client: TestClient,
    method: str,
    params: dict[str, Any] | None = None,
    *,
    path: str = "/",
    req_id: int = 1,
) -> dict[str, Any]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        body["params"] = params
    resp = client.post(path, content=json.dumps(body), headers=MCP_HEADERS)
    assert resp.status_code == 200, f"HTTP {resp.status_code}: {resp.text}"
    parsed: dict[str, Any] = resp.json()
    return parsed


def test_mcp_guide_and_tool_surface_invariants() -> None:
    assert len(tools.INSTRUCTIONS) <= 2000
    assert tools.TOOLS[0].name == "guide_get"

    # Object-first tool naming check (no verb-first tool names)
    verb_prefixes = ("list_", "get_", "create_", "upsert_", "update_", "decide_", "diff_", "send_")
    for defn in tools.TOOLS:
        assert not defn.name.startswith(verb_prefixes), f"tool {defn.name} must be object-first"

    # Every listed tool is documented in guide_get
    guide_words = set().union(
        *(set(re.findall(r"[a-z_]+", text)) for text in guide.GUIDE_TEXT.values())
    )
    listed_names = {d.name for d in tools.TOOLS if d.name != "guide_get"}
    assert listed_names <= guide_words


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_interview_is_documented_as_optional_with_run_create_the_direct_path() -> None:
    """AC-13 / S-1: the interview docs are rewritten (not appended to) to say it is optional."""
    assert len(tools.INSTRUCTIONS) <= 2000
    assert tools.TOOLS[0].name == "guide_get"
    for name in ("interview_start", "interview_answer", "interview_finish"):
        assert name in tools.INSTRUCTIONS
    assert "optional" in tools.INSTRUCTIONS
    assert "run_create" in tools.INSTRUCTIONS

    topic = guide.GUIDE_TEXT["interviews"]
    assert "optional" in topic
    assert "run_create" in topic
    assert "interviews" in guide.TOPICS

    spec_text = (REPO_ROOT / "docs" / "spec.md").read_text(encoding="utf-8")
    fr11 = [line for line in spec_text.splitlines() if line.startswith("- **FR-11 ")]
    assert len(fr11) == 1
    assert "optional" in fr11[0]
    assert "run_create" in fr11[0]
    assert "Mandatory Written Ratification" not in fr11[0]
    assert "always parks" not in fr11[0]
    assert "Build sessions normally begin" not in fr11[0]

    agents_text = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    section_4 = agents_text.split("\n## 4.", 1)[1].split("\n## 5.", 1)[0]
    assert "optional" in section_4
    assert "run_create" in section_4
    assert "Mandatory written spec ratification" not in agents_text


def _init_bare_repo_with_seed_code(tmp_path: Path) -> Path:
    bare_repo = tmp_path / "origin" / "atlas-service.git"
    bare_repo.parent.mkdir(parents=True)
    subprocess.run(
        ["git", "init", "--bare", "--initial-branch=main", str(bare_repo)],
        check=True,
        capture_output=True,
    )

    seed = tmp_path / "seed_work"
    subprocess.run(["git", "clone", str(bare_repo), str(seed)], check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Seed"], cwd=str(seed), check=True)
    subprocess.run(
        ["git", "config", "user.email", "seed@example.invalid"], cwd=str(seed), check=True
    )

    (seed / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    (seed / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    (seed / "test_calc.py").write_text(
        "import unittest\nfrom calc import add\n\n"
        "class CalcTests(unittest.TestCase):\n"
        "    def test_add(self) -> None:\n"
        "        self.assertEqual(add(2, 3), 5)\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=str(seed), check=True)
    subprocess.run(
        ["git", "commit", "-m", "chore: initial seed"],
        cwd=str(seed),
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "push", "origin", "HEAD:refs/heads/main"],
        cwd=str(seed),
        check=True,
        capture_output=True,
    )
    return bare_repo


class _ScriptedBuildAndColdReviewProvider:
    """Deterministic provider:
    - Coder attempt 1 (`sonnet`) commits a buggy `multiply` function that fails `unittest`.
    - Coder attempt 2 (`opus`, escalated on bounce 1) fixes `multiply` so `unittest` passes.
    - Cold Challenger (`opus`, isolated `/tmp` packet) hashes staged packet files and approves.
    """

    def __init__(self) -> None:
        self.coder_models_seen: list[str] = []

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        if spec.role == "mage":
            self.coder_models_seen.append(spec.actual_model)
            if spec.attempt_no == 1:
                (spec.cwd / "calc.py").write_text(
                    "def add(a: int, b: int) -> int:\n    return a + b\n\n"
                    "def multiply(a: int, b: int) -> int:\n    return a + b  # bug\n",
                    encoding="utf-8",
                )
                (spec.cwd / "test_calc.py").write_text(
                    "import unittest\nfrom calc import add, multiply\n\n"
                    "class CalcTests(unittest.TestCase):\n"
                    "    def test_add(self) -> None:\n"
                    "        self.assertEqual(add(2, 3), 5)\n"
                    "    def test_multiply(self) -> None:\n"
                    "        self.assertEqual(multiply(3, 4), 12)\n",
                    encoding="utf-8",
                )
                subprocess.run(["git", "add", "."], cwd=str(spec.cwd), check=True)
                subprocess.run(
                    ["git", "commit", "-m", "feat: add multiply (round 1)"],
                    cwd=str(spec.cwd),
                    check=True,
                    capture_output=True,
                )
            else:
                (spec.cwd / "calc.py").write_text(
                    "def add(a: int, b: int) -> int:\n    return a + b\n\n"
                    "def multiply(a: int, b: int) -> int:\n    return a * b\n",
                    encoding="utf-8",
                )
                subprocess.run(["git", "add", "calc.py"], cwd=str(spec.cwd), check=True)
                subprocess.run(
                    ["git", "commit", "-m", "fix: multiply implementation (round 2)"],
                    cwd=str(spec.cwd),
                    check=True,
                    capture_output=True,
                )
            return ProviderResult(
                status="complete",
                output_text="coder step complete",
                usage=TokenUsage(turns=2, input_tokens=800, output_tokens=220),
            )

        if spec.role == "cold_reviewer":
            assert spec.isolated is True
            assert spec.read_only is True
            assert not (spec.cwd / ".git").exists()
            files = {
                name: hashlib.sha256((spec.cwd / name).read_bytes()).hexdigest()
                for name in ("diff.patch", "task.md")
            }
            verdict = {
                "decision": "APPROVED",
                "diff_sha": files["diff.patch"],
                "artifacts_read": files,
                "findings": [],
            }
            return ProviderResult(
                status="complete",
                output_text=json.dumps(verdict),
                usage=TokenUsage(turns=1, input_tokens=600, output_tokens=90),
            )

        raise AssertionError(f"unexpected role {spec.role}")


class _RecordingSandbox:
    """AC-11: wraps the default sandbox and records every gate command and spawn role."""

    def __init__(self, inner: LocalSubprocessSandbox) -> None:
        self._inner = inner
        self.gate_commands: list[str] = []
        self.spawn_roles: list[str] = []

    def run_gate(
        self,
        worktree_path: Path,
        command: str,
        *,
        timeout_seconds: float = DEFAULT_GATE_TIMEOUT_SECONDS,
    ) -> GateCommandResult:
        self.gate_commands.append(command)
        return self._inner.run_gate(worktree_path, command, timeout_seconds=timeout_seconds)

    def invoke_runtime(self, provider: RuntimeProvider, spec: SpawnSpec) -> ProviderResult:
        self.spawn_roles.append(spec.role)
        return self._inner.invoke_runtime(provider, spec)


@pytest.mark.postgres
def test_bare_root_mcp_and_build_review_cold_end_to_end(
    store: PostgresStore,
    tmp_path: Path,
) -> None:
    bare_repo = _init_bare_repo_with_seed_code(tmp_path)
    github_repo = "acme-org/atlas-service"

    git_manager = GitWorktreeManager(
        mirrors_root=tmp_path / "mirrors",
        worktrees_root=tmp_path / "worktrees",
        repo_url_resolver={github_repo: str(bare_repo)},
    )
    delivery = LocalBareRepoDeliveryTransport({github_repo: bare_repo})
    provider = _ScriptedBuildAndColdReviewProvider()
    stage_root = tmp_path / "cold_stage"
    stage_root.mkdir()
    sandbox = _RecordingSandbox(LocalSubprocessSandbox(git_manager))

    worker = StepWorker(
        worker_id="worker-e2e-1",
        store=store,
        provider=provider,
        git_manager=git_manager,
        delivery=delivery,
        stage_root=stage_root,
        sandbox=sandbox,
    )

    app = create_app(store)
    with TestClient(app, base_url="https://mcp.thebureau.invalid") as client:
        # 1. Bare-root HTTP gate checks: GET / -> 405, cross-origin Origin -> 403
        get_resp = client.get("/")
        assert get_resp.status_code == 405
        assert get_resp.headers.get("allow") == "POST"

        bad_origin_resp = client.post(
            "/",
            content='{"jsonrpc":"2.0","id":1,"method":"tools/list"}',
            headers={**MCP_HEADERS, "origin": "https://evil.example"},
        )
        assert bad_origin_resp.status_code == 403

        # 2. Bare-root POST / initialize, tools/list, and guide_get
        init_res = _mcp_call(
            client,
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0"},
            },
        )
        assert "guide_get" in init_res["result"]["instructions"]

        tools_res = _mcp_call(client, "tools/list")
        listed_tools = [t["name"] for t in tools_res["result"]["tools"]]
        assert listed_tools[0] == "guide_get"

        guide_res = _mcp_call(
            client, "tools/call", {"name": "guide_get", "arguments": {}}
        )
        assert guide_res["result"]["isError"] is not True
        assert guide_res["result"]["structuredContent"]["topic"] == "overview"

        # Invalid arguments never echo caller secret/input back
        sentinel = "SECRET_CALLER_VALUE_9912"
        bad_arg_res = _mcp_call(
            client,
            "tools/call",
            {"name": "run_get", "arguments": {"unexpected_field": sentinel}},
        )
        assert bad_arg_res["result"]["isError"] is True
        assert bad_arg_res["result"]["structuredContent"] == {"error": "invalid_request"}
        assert sentinel not in json.dumps(bad_arg_res)

        # 3. Register project & create build-review-cold run via bare-root POST /
        proj_res = _mcp_call(
            client,
            "tools/call",
            {
                "name": "project_upsert",
                "arguments": {
                    "slug": "atlas-service",
                    "github_repo": github_repo,
                    "default_base_branch": "main",
                    "gates": [{"name": "unittest", "command": "python3 -m unittest"}],
                    "stack_tags": ["python"],
                },
            },
        )
        assert proj_res["result"]["isError"] is not True

        run_res = _mcp_call(
            client,
            "tools/call",
            {
                "name": "run_create",
                "arguments": {
                    "slug": "20261206-add-multiply",
                    "project_slug": "atlas-service",
                    "title": "Add multiply helper and unit test",
                    "workflow": "build-review-cold",
                    "initial_prompt": "Add multiply(a, b) to calc.py with unit test coverage.",
                },
            },
        )
        assert run_res["result"]["structuredContent"]["run"]["status"] == "queued"

        # 4. Worker bursts through setup -> coder round 1 (fail) -> bounce 1 coder round 2 (pass)
        #    -> cold review (APPROVED) -> parks at awaiting_human external_action checkpoint
        assert worker.step_once() is True
        #Parked run holds 0 pending jobs!
        assert worker.step_once() is False

        # Verify fixer escalation kicked in (sonnet -> opus)
        assert provider.coder_models_seen == ["sonnet", "opus"]
        # AC-11: both gate rounds and every coder and cold-reviewer spawn went via the sandbox.
        assert sandbox.gate_commands == ["python3 -m unittest", "python3 -m unittest"]
        assert sandbox.spawn_roles == ["mage", "mage", "cold_reviewer"]

        detail_parked = _mcp_call(
            client,
            "tools/call",
            {"name": "run_get", "arguments": {"run_slug": "20261206-add-multiply"}},
        )["result"]["structuredContent"]
        assert detail_parked["run"]["status"] == "awaiting_human"
        assert detail_parked["run"]["phase"] == "awaiting_merge_approval"
        assert detail_parked["run"]["issue_number"] == 1
        assert detail_parked["run"]["pr_number"] == 1
        worktree_while_parked = Path(detail_parked["run"]["worktree_path"])
        assert worktree_while_parked.exists()

        # 5. Squash merge is strictly forbidden in code
        with pytest.raises(InvalidRequestError, match="forbidden"):
            enforce_merge_commit_only("squash")
        with pytest.raises(InvalidRequestError, match="forbidden"):
            delivery.merge_pr(
                github_repo=github_repo,
                pr_number=1,
                head_sha=detail_parked["run"]["head_sha"],
                merge_method="squash",
            )

        # 6. Read open checkpoint, test 'hold' -> 'approve' wake-up, & approve via bare-root POST /
        cp_list = _mcp_call(
            client,
            "tools/call",
            {"name": "checkpoint_list", "arguments": {"run_slug": "20261206-add-multiply"}},
        )["result"]["structuredContent"]["checkpoints"]
        assert len(cp_list) == 1
        cp_id = cp_list[0]["id"]
        assert cp_list[0]["kind"] == "external_action"

        # Verify sibling worktree creation succeeds while Run 1 has local commits ahead of origin
        sibling_wt = git_manager.create_worktree(
            github_repo=github_repo,
            base_branch="main",
            run_slug="20261206-sibling-check",
            issue_number=99,
        )
        git_manager.remove_worktree(github_repo=github_repo, worktree_path=sibling_wt.worktree_path)

        # Invalid option typo ('approved' vs 'approve') is refused without closing checkpoint
        bad_decide = _mcp_call(
            client,
            "tools/call",
            {
                "name": "checkpoint_decide",
                "arguments": {"checkpoint_id": cp_id, "decision": "approved"},
            },
        )["result"]
        assert bad_decide["isError"] is True
        assert bad_decide["structuredContent"] == {"error": "invalid_request"}

        # First choose 'hold': parks run in held_before_merge and opens a fresh merge checkpoint
        hold_res = _mcp_call(
            client,
            "tools/call",
            {
                "name": "checkpoint_decide",
                "arguments": {"checkpoint_id": cp_id, "decision": "hold"},
            },
        )["result"]["structuredContent"]
        assert hold_res["applied"] is True
        assert worker.step_once() is True

        cp_after_hold = _mcp_call(
            client,
            "tools/call",
            {"name": "checkpoint_list", "arguments": {"run_slug": "20261206-add-multiply"}},
        )["result"]["structuredContent"]["checkpoints"]
        assert len(cp_after_hold) == 1
        cp2_id = cp_after_hold[0]["id"]
        assert cp2_id != cp_id

        # Now approve the held run's open checkpoint: wakes held_before_merge and merges cleanly
        decide_1 = _mcp_call(
            client,
            "tools/call",
            {
                "name": "checkpoint_decide",
                "arguments": {"checkpoint_id": cp2_id, "decision": "approve"},
            },
        )["result"]["structuredContent"]
        assert decide_1["applied"] is True

        # Idempotent duplicate click returns applied=False
        decide_2 = _mcp_call(
            client,
            "tools/call",
            {
                "name": "checkpoint_decide",
                "arguments": {"checkpoint_id": cp2_id, "decision": "approve"},
            },
        )["result"]["structuredContent"]
        assert decide_2["applied"] is False

        # 7. Worker wakes up, verifies terminal pairing, merges with --no-ff merge commit, prunes
        assert worker.step_once() is True
        assert worker.step_once() is False

        detail_done = _mcp_call(
            client,
            "tools/call",
            {"name": "run_get", "arguments": {"run_slug": "20261206-add-multiply"}},
        )["result"]["structuredContent"]
        assert detail_done["run"]["status"] == "complete"
        assert detail_done["run"]["phase"] == "complete"
        assert detail_done["run"]["worktree_path"] is None
        assert not worktree_while_parked.exists(), "worktree must be pruned after merge"
        assert all(s["status"] == "complete" for s in detail_done["spawns"])

        # Verify real merge commit (2 parents) landed on main in the bare repository!
        parents_line = subprocess.run(
            ["git", "rev-list", "--parents", "-n", "1", "refs/heads/main"],
            cwd=str(bare_repo),
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        shas_on_merge = parents_line.split()
        assert len(shas_on_merge) == 3, "main HEAD must be a 2-parent merge commit (never squash)"

        # 8. Verify immutable Round-1 and Round-2 diff artifacts and artifact_diff over MCP
        diff_v1_v2 = _mcp_call(
            client,
            "tools/call",
            {
                "name": "artifact_diff",
                "arguments": {
                    "run_slug": "20261206-add-multiply",
                    "kind": "diff",
                    "name": "diff.patch",
                    "from_version": 1,
                    "to_version": 2,
                },
            },
        )["result"]["structuredContent"]
        assert "a * b" in diff_v1_v2["unified_diff"]

        # 9. Verify REST /v1/health and gate env scrubbing + awaiting_adjudication cancel
        health_resp = client.get("/v1/health")
        assert health_resp.status_code == 200
        assert health_resp.json() == {"status": "ok", "release": "manifold"}

        # Gate environment scrubbing check: worker secrets never leak to gate commands
        import os

        os.environ["BUREAU_SECRET_CANARY"] = "canary_99182"
        try:
            gate_check = git_manager.run_gate_command(tmp_path, "env")
            assert "canary_99182" not in gate_check.log_text
        finally:
            os.environ.pop("BUREAU_SECRET_CANARY", None)

        # Verify awaiting_adjudication ('cancel') cancels cleanly without another coder spawn
        class _AlwaysDirtyCoder:
            def __init__(self) -> None:
                self.calls = 0

            def invoke(self, spec: SpawnSpec) -> ProviderResult:
                self.calls += 1
                (spec.cwd / "untracked.txt").write_text("dirty\n", encoding="utf-8")
                return ProviderResult(
                    status="complete", output_text="dirty", usage=TokenUsage(turns=1)
                )

        dirty_provider = _AlwaysDirtyCoder()
        dirty_worker = StepWorker(
            worker_id="worker-e2e-2",
            store=store,
            provider=dirty_provider,
            git_manager=git_manager,
            delivery=delivery,
            stage_root=stage_root,
            sandbox=sandbox,
        )
        _mcp_call(
            client,
            "tools/call",
            {
                "name": "run_create",
                "arguments": {
                    "slug": "20261206-dirty-escalation",
                    "project_slug": "atlas-service",
                    "title": "Trigger genuine_fork escalation",
                    "workflow": "build-review-cold",
                },
            },
        )
        assert dirty_worker.step_once() is True
        assert dirty_provider.calls == 3  # initial + 2 bounces -> parks at awaiting_adjudication
        assert sandbox.spawn_roles == ["mage", "mage", "cold_reviewer"] + ["mage"] * 3
        assert len(sandbox.gate_commands) == 2, "a dirty worktree never reaches the gates"

        fork_cps = _mcp_call(
            client,
            "tools/call",
            {
                "name": "checkpoint_list",
                "arguments": {"run_slug": "20261206-dirty-escalation"},
            },
        )["result"]["structuredContent"]["checkpoints"]
        assert len(fork_cps) == 1
        assert fork_cps[0]["kind"] == "genuine_fork"

        _mcp_call(
            client,
            "tools/call",
            {
                "name": "checkpoint_decide",
                "arguments": {"checkpoint_id": fork_cps[0]["id"], "decision": "cancel"},
            },
        )
        assert dirty_worker.step_once() is True
        assert dirty_provider.calls == 3, "cancel at awaiting_adjudication must not spawn coder"
        cancelled_detail = _mcp_call(
            client,
            "tools/call",
            {"name": "run_get", "arguments": {"run_slug": "20261206-dirty-escalation"}},
        )["result"]["structuredContent"]
        assert cancelled_detail["run"]["status"] == "cancelled"
        assert cancelled_detail["run"]["worktree_path"] is None


class _RecordingNotifier:
    """Project AC-6: records every checkpoint card the worker sends."""

    def __init__(self) -> None:
        self.cards: list[tuple[Run, Checkpoint]] = []

    def checkpoint_opened(self, run: Run, checkpoint: Checkpoint) -> None:
        self.cards.append((run, checkpoint))


@pytest.mark.postgres
def test_merge_gate_park_sends_one_checkpoint_card(
    store: PostgresStore,
    tmp_path: Path,
) -> None:
    """Project AC-6, merge-gate site: one card, after the run reads awaiting_merge_approval."""
    bare_repo = _init_bare_repo_with_seed_code(tmp_path)
    github_repo = "acme-org/atlas-service"
    run_slug = "20261207-merge-gate-card"

    git_manager = GitWorktreeManager(
        mirrors_root=tmp_path / "mirrors",
        worktrees_root=tmp_path / "worktrees",
        repo_url_resolver={github_repo: str(bare_repo)},
    )
    stage_root = tmp_path / "cold_stage"
    stage_root.mkdir()
    notifier = _RecordingNotifier()
    worker = StepWorker(
        worker_id="worker-e2e-card",
        store=store,
        provider=_ScriptedBuildAndColdReviewProvider(),
        git_manager=git_manager,
        delivery=LocalBareRepoDeliveryTransport({github_repo: bare_repo}),
        stage_root=stage_root,
        notifier=notifier,
    )

    with TestClient(create_app(store), base_url="https://mcp.thebureau.invalid") as client:
        proj_res = _mcp_call(
            client,
            "tools/call",
            {
                "name": "project_upsert",
                "arguments": {
                    "slug": "atlas-service",
                    "github_repo": github_repo,
                    "default_base_branch": "main",
                    "gates": [{"name": "unittest", "command": "python3 -m unittest"}],
                    "stack_tags": ["python"],
                },
            },
        )
        assert proj_res["result"]["isError"] is not True
        run_res = _mcp_call(
            client,
            "tools/call",
            {
                "name": "run_create",
                "arguments": {
                    "slug": run_slug,
                    "project_slug": "atlas-service",
                    "title": "Add multiply helper and unit test",
                    "workflow": "build-review-cold",
                    "initial_prompt": "Add multiply(a, b) to calc.py with unit test coverage.",
                },
            },
        )
        assert run_res["result"]["structuredContent"]["run"]["status"] == "queued"

        assert notifier.cards == []
        assert worker.step_once() is True

    [(carded_run, carded_cp)] = notifier.cards
    assert carded_run.slug == run_slug
    assert (carded_run.status, carded_run.phase) == ("awaiting_human", "awaiting_merge_approval")
    assert carded_run.pr_number == 1

    stored = store.get_run_by_id(carded_run.id)
    assert stored is not None
    assert (stored.status, stored.phase, stored.head_sha) == (
        carded_run.status,
        carded_run.phase,
        carded_run.head_sha,
    )

    [open_cp] = store.list_checkpoints(carded_run.id, open_only=True)
    assert (carded_cp.id, carded_cp.status) == (open_cp.id, "open")
    assert carded_cp.kind == "external_action"
    assert [o.option_key for o in carded_cp.options] == ["approve", "hold"]
    assert carded_cp.question.startswith("Approve merge commit (--merge) for PR #1")
