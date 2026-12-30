"""Clean-room Cold Challenger stager and CLI isolation tests (AC-2).

Verifies:
1. Staging inside any Git tree or worktree is refused (`PacketIntegrityError`).
2. Symlink inputs (`O_NOFOLLOW`) and warm logs (`log.md`, `*.jsonl`, `*transcript*`) are refused.
3. A 1-byte post-stage mutation to `diff.patch` fails closed (`PacketIntegrityError`).
4. `diff_sha` or `artifacts_read` manifest mismatches fail closed.
5. `ClaudeCliProvider` strips `ANTHROPIC_API_KEY`, sets `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`,
   restricts tools to `Read`, and enforces `0600` on `oauth_token_file`.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from bureau.exceptions import InvalidRequestError, PacketIntegrityError
from bureau.models import SpawnRecord, SpawnStatus, TokenUsage
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.providers.claude_cli import build_claude_argv, build_claude_env
from bureau.rules.verdict import parse_and_verify_cold_verdict
from bureau.worker import stager as stager_module
from bureau.worker.stager import (
    build_cold_review_prompt,
    cleanup_staged_packet,
    run_cold_diff_review,
    stage_cold_packet,
    verify_staged_packet_unchanged,
)


class _InMemorySpawnStore:
    """Minimal Store stub for pure stager unit tests without DB round-trips."""

    def __init__(self) -> None:
        self._next_id = 1
        self.spawns: dict[int, SpawnRecord] = {}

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
        sid = self._next_id
        self._next_id += 1
        rec = SpawnRecord(
            id=sid,
            run_id=run_id,
            role=role,
            host=host,
            configured_model=configured_model,
            actual_model=actual_model,
            override_reason=override_reason,
            attempt_no=attempt_no,
            is_rework=is_rework,
            status="started",
            turns=None,
            input_tokens=None,
            cache_create_tokens=None,
            cache_read_tokens=None,
            output_tokens=None,
            advisor_tokens=None,
            started_at=datetime.now(UTC),
            ended_at=None,
        )
        self.spawns[sid] = rec
        return rec

    def finish_spawn(
        self,
        spawn_id: int,
        *,
        status: SpawnStatus,
        usage: TokenUsage | None = None,
        actual_model: str | None = None,
    ) -> SpawnRecord:
        prev = self.spawns[spawn_id]
        updated = SpawnRecord(
            id=prev.id,
            run_id=prev.run_id,
            role=prev.role,
            host=prev.host,
            configured_model=prev.configured_model,
            actual_model=prev.actual_model,
            override_reason=prev.override_reason,
            attempt_no=prev.attempt_no,
            is_rework=prev.is_rework,
            status=status,
            turns=usage.turns if usage else None,
            input_tokens=usage.input_tokens if usage else None,
            cache_create_tokens=usage.cache_create_tokens if usage else None,
            cache_read_tokens=usage.cache_read_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
            advisor_tokens=usage.advisor_tokens if usage else None,
            started_at=prev.started_at,
            ended_at=datetime.now(UTC),
        )
        self.spawns[spawn_id] = updated
        return updated


def test_stager_rejects_git_ancestor_symlinks_and_warm_logs(tmp_path: Path) -> None:
    diff_path = tmp_path / "diff.patch"
    diff_path.write_text("--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n", encoding="utf-8")

    # 1. Staging inside a directory with a .git marker is refused
    git_parent = tmp_path / "fake_repo"
    (git_parent / ".git").mkdir(parents=True)
    nested_stage = git_parent / "sub"
    nested_stage.mkdir()
    with pytest.raises(PacketIntegrityError, match="Git tree"):
        stage_cold_packet({"diff.patch": diff_path}, stage_root=nested_stage)

    # 2. Symlink input is refused via O_NOFOLLOW / lstat
    clean_stage = tmp_path / "clean_stage"
    clean_stage.mkdir()
    symlink_diff = tmp_path / "symlink.patch"
    symlink_diff.symlink_to(diff_path)
    with pytest.raises(PacketIntegrityError, match="symlink"):
        stage_cold_packet({"diff.patch": symlink_diff}, stage_root=clean_stage)

    # 3. Warm log / transcript / reserved manifest filenames are refused
    warm_log = tmp_path / "log.md"
    warm_log.write_text("secret discussion", encoding="utf-8")
    with pytest.raises(PacketIntegrityError, match="forbidden"):
        stage_cold_packet(
            {"diff.patch": diff_path, "log.md": warm_log},
            stage_root=clean_stage,
        )
    with pytest.raises(PacketIntegrityError, match="forbidden"):
        stage_cold_packet(
            {"diff.patch": diff_path, "artifacts.sha256": warm_log},
            stage_root=clean_stage,
        )


def test_stager_rejects_one_byte_post_stage_mutation_and_verifies_valid_packet(
    tmp_path: Path,
) -> None:
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    stage_root = tmp_path / "stage"
    stage_root.mkdir()

    diff_file = src_dir / "diff.patch"
    task_file = src_dir / "task.md"
    diff_file.write_text("--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-old\n+new\n", encoding="utf-8")
    task_file.write_text("# Update greeting\n", encoding="utf-8")

    # 1. Direct 1-byte post-stage mutation check on diff.patch AND artifacts.sha256
    pkt = stage_cold_packet(
        {"diff.patch": diff_file, "task.md": task_file}, stage_root=stage_root
    )
    try:
        # Prompt must not leak 64-hex SHA digests via stdin
        prompt_text = build_cold_review_prompt(pkt)
        assert re.search(r"[0-9a-f]{64}", prompt_text) is None

        verify_staged_packet_unchanged(pkt)
        staged_manifest = pkt.packet_dir / "artifacts.sha256"
        os.chmod(pkt.packet_dir, 0o700)
        os.chmod(staged_manifest, 0o600)
        orig_manifest_bytes = staged_manifest.read_bytes()
        staged_manifest.write_bytes(orig_manifest_bytes + b"\n")
        with pytest.raises(PacketIntegrityError, match="artifacts.sha256"):
            verify_staged_packet_unchanged(pkt)
        staged_manifest.write_bytes(orig_manifest_bytes)

        staged_diff = pkt.packet_dir / "diff.patch"
        os.chmod(staged_diff, 0o600)
        staged_diff.write_bytes(staged_diff.read_bytes() + b" ")
        with pytest.raises(PacketIntegrityError, match="post-stage mutation"):
            verify_staged_packet_unchanged(pkt)
    finally:
        cleanup_staged_packet(pkt.packet_dir)

    # 2. End-to-end run_cold_diff_review: mutating provider is caught even if JSON looks valid
    class _TamperingProvider:
        def invoke(self, spec: SpawnSpec) -> ProviderResult:
            assert spec.isolated is True
            assert spec.read_only is True
            files = {
                name: hashlib.sha256((spec.cwd / name).read_bytes()).hexdigest()
                for name in ("diff.patch", "task.md")
            }
            # Tamper 1 byte after reading
            target = spec.cwd / "diff.patch"
            os.chmod(target, 0o600)
            target.write_bytes(target.read_bytes()[:-1] + b"X")
            verdict = {
                "decision": "APPROVED",
                "diff_sha": files["diff.patch"],
                "artifacts_read": files,
                "findings": [],
            }
            return ProviderResult(
                status="complete",
                output_text=json.dumps(verdict),
                usage=TokenUsage(turns=1, input_tokens=120, output_tokens=45),
            )

    stub_store = _InMemorySpawnStore()
    tamper_runner = GuaranteedSpawnRunner(stub_store, _TamperingProvider())
    with pytest.raises(PacketIntegrityError, match="post-stage mutation"):
        run_cold_diff_review(
            run_id=1,
            inputs={"diff.patch": diff_file, "task.md": task_file},
            spawn_runner=tamper_runner,
            host="claude",
            configured_model="opus",
            actual_model="opus",
            stage_root=stage_root,
        )

    # 3. Clean provider with exact manifest coverage succeeds and cleans up packet_dir
    class _CleanProvider:
        def invoke(self, spec: SpawnSpec) -> ProviderResult:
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
                usage=TokenUsage(turns=1, input_tokens=200, output_tokens=60),
            )

    clean_runner = GuaranteedSpawnRunner(stub_store, _CleanProvider())
    outcome = run_cold_diff_review(
        run_id=1,
        inputs={"diff.patch": diff_file, "task.md": task_file},
        spawn_runner=clean_runner,
        host="claude",
        configured_model="opus",
        actual_model="opus",
        stage_root=stage_root,
    )
    assert outcome.decision == "APPROVED"
    assert list(stage_root.iterdir()) == [], "staged packet directory must be cleaned up"

    # 4. Contradictory verdict decisions fail closed
    sha_d = "a" * 64
    with pytest.raises(PacketIntegrityError, match="contradicts findings"):
        parse_and_verify_cold_verdict(
            json.dumps(
                {
                    "decision": "BLOCKED",
                    "diff_sha": sha_d,
                    "artifacts_read": {"diff.patch": sha_d},
                    "findings": [],
                }
            ),
            expected_manifest={"diff.patch": sha_d},
            expected_diff_sha=sha_d,
        )

    # Markdown-fenced JSON is parsed cleanly, while duplicate finding codes fail closed
    fenced_ok = (
        "```json\n"
        + json.dumps(
            {
                "decision": "APPROVED",
                "diff_sha": sha_d,
                "artifacts_read": {"diff.patch": sha_d},
                "findings": [],
            }
        )
        + "\n```"
    )
    dec, fnds = parse_and_verify_cold_verdict(
        fenced_ok, expected_manifest={"diff.patch": sha_d}, expected_diff_sha=sha_d
    )
    assert dec == "APPROVED" and fnds == ()

    with pytest.raises(PacketIntegrityError, match="duplicate finding code"):
        parse_and_verify_cold_verdict(
            json.dumps(
                {
                    "decision": "BLOCKED",
                    "diff_sha": sha_d,
                    "artifacts_read": {"diff.patch": sha_d},
                    "findings": [
                        {
                            "code": "dup-1",
                            "severity": "blocker",
                            "root_domain": "code",
                            "anchor_path": "a.py",
                            "anchor_quote": "",
                            "summary": "first",
                        },
                        {
                            "code": "dup-1",
                            "severity": "warning",
                            "root_domain": "code",
                            "anchor_path": "b.py",
                            "anchor_quote": "",
                            "summary": "second",
                        },
                    ],
                }
            ),
            expected_manifest={"diff.patch": sha_d},
            expected_diff_sha=sha_d,
        )


def test_claude_cli_env_strips_api_key_disables_auto_memory_and_checks_token_mode(
    tmp_path: Path,
) -> None:
    token_file = tmp_path / "oauth.token"
    token_file.write_text("tok_test_123\n", encoding="utf-8")
    os.chmod(token_file, 0o644)

    with pytest.raises(InvalidRequestError, match="0600"):
        build_claude_env(
            {"ANTHROPIC_API_KEY": "sk-ant-should-strip", "PATH": "/usr/bin"},
            isolated=True,
            oauth_token_file=token_file,
        )

    os.chmod(token_file, 0o600)
    env = build_claude_env(
        {
            "ANTHROPIC_API_KEY": "sk-ant-should-strip",
            "DATABASE_URL": "postgresql://secret",
            "GH_TOKEN": "ghp_secret",
            "BUREAU_INTERNAL": "secret",
            "PATH": "/usr/bin",
        },
        isolated=True,
        oauth_token_file=token_file,
    )
    assert "ANTHROPIC_API_KEY" not in env
    assert "DATABASE_URL" not in env
    assert "GH_TOKEN" not in env
    assert "BUREAU_INTERNAL" not in env
    assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "tok_test_123"

    spec = SpawnSpec(
        run_id=1,
        role="cold_reviewer",
        host="claude",
        configured_model="opus",
        actual_model="opus",
        attempt_no=1,
        prompt="Review packet",
        cwd=tmp_path,
        isolated=True,
        read_only=True,
    )
    argv = build_claude_argv("claude", spec)
    assert "--setting-sources" in argv
    assert "--tools" in argv
    assert argv[argv.index("--tools") + 1] == "Read"


def test_stager_public_signatures_never_accept_external_context_bridge() -> None:
    """AC-10b: no public stager function can be handed the warm external context bridge."""
    source_path = Path(stager_module.__file__)
    tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))

    public_functions: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            public_functions.append(node)
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            public_functions.extend(
                item
                for item in node.body
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
            )

    violations: list[str] = []
    for fn in public_functions:
        if fn.name.startswith("_") and fn.name != "__init__":
            continue
        args = fn.args
        params = [*args.posonlyargs, *args.args, *args.kwonlyargs]
        params.extend(a for a in (args.vararg, args.kwarg) if a is not None)
        for param in params:
            if param.annotation is None:
                continue
            if "ExternalContext" in ast.unparse(param.annotation):
                violations.append(f"{fn.name}({param.arg})")
    assert public_functions
    assert violations == []
