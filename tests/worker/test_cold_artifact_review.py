"""Clean-room cold review of planning artifacts (run-local AC-12, FR-5, D-7).

Pins `run_cold_artifact_review` (packet contents, integrity failures, the returned verdict)
and that the diff review's prompt text and signatures stay as they were at `390a945`.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest

from bureau.exceptions import PacketIntegrityError
from bureau.models import SpawnRecord, SpawnStatus, TokenUsage
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.rules.planning_review import build_planning_review_prompt
from bureau.rules.verdict import COLD_VERDICT_JSON_SCHEMA
from bureau.worker.stager import (
    ColdReviewOutcome,
    build_cold_review_prompt,
    cleanup_staged_packet,
    run_cold_artifact_review,
    run_cold_diff_review,
    stage_cold_packet,
)

NOW = datetime(2026, 12, 26, tzinfo=UTC)

SPEC_PLAN_FILES = {
    "spec.md": "# Spec\n\n## Requirements\n- R-1 greet the user\n",
    "plan.md": "# Plan\n\n## Units\n- U-1 add greet()\n",
    "task.md": "# Task\n\nAdd a greeting helper.\n",
}
PROMPTS_FILES = {
    "prompts.md": "# Prompts\n\n## 01 add greet()\n",
    "spec.md": "# Spec\n\n## Requirements\n- R-1 greet the user\n",
    "plan.md": "# Plan\n\n## Units\n- U-1 add greet()\n",
}


class _MemoryStore:
    """Spawn rows only; the runner reaches nothing else of the Store surface."""

    def __init__(self) -> None:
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
        rec = SpawnRecord(
            id=len(self.spawns) + 1,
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
            started_at=NOW,
            ended_at=None,
            phase=phase,
        )
        self.spawns[rec.id] = rec
        return rec

    def finish_spawn(
        self,
        spawn_id: int,
        *,
        status: SpawnStatus,
        usage: TokenUsage | None = None,
        actual_model: str | None = None,
    ) -> SpawnRecord:
        rec = replace(self.spawns[spawn_id], status=status, ended_at=NOW)
        self.spawns[spawn_id] = rec
        return rec


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _approve(primary: str) -> Callable[[SpawnSpec, dict[str, str]], dict[str, object]]:
    def verdict(_spec: SpawnSpec, hashes: dict[str, str]) -> dict[str, object]:
        return {
            "decision": "APPROVED",
            "diff_sha": hashes[primary],
            "artifacts_read": hashes,
            "findings": [],
        }

    return verdict


class _ReadingProvider:
    """Reads the packet like a reviewer would, optionally tampers, then answers a verdict."""

    def __init__(
        self,
        verdict: Callable[[SpawnSpec, dict[str, str]], dict[str, object]],
        *,
        tamper: str | None = None,
        status: Literal["complete", "failed", "timed_out", "terminated"] = "complete",
    ) -> None:
        self._verdict = verdict
        self._tamper = tamper
        self._status = status
        self.specs: list[SpawnSpec] = []
        self.packet_entries: list[set[str]] = []

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        self.specs.append(spec)
        entries = {entry.name for entry in os.scandir(spec.cwd)}
        self.packet_entries.append(entries)
        hashes = {
            name: _sha((spec.cwd / name).read_bytes())
            for name in entries
            if name != "artifacts.sha256"
        }
        if self._tamper is not None:
            target = spec.cwd / self._tamper
            os.chmod(spec.cwd, 0o700)
            os.chmod(target, 0o600)
            target.write_bytes(target.read_bytes() + b" ")
        return ProviderResult(
            status=self._status,
            output_text=json.dumps(self._verdict(spec, hashes)),
            usage=TokenUsage(turns=1, input_tokens=100, output_tokens=20),
        )


def _write_inputs(root: Path, files: dict[str, str]) -> dict[str, Path]:
    root.mkdir()
    paths: dict[str, Path] = {}
    for name, text in files.items():
        path = root / name
        path.write_text(text, encoding="utf-8")
        paths[name] = path
    return paths


def _stage_root(tmp_path: Path) -> Path:
    root = tmp_path / "stage"
    root.mkdir()
    return root


def _review(
    provider: _ReadingProvider,
    *,
    review_mode: Literal["spec_plan", "prompts"],
    inputs: dict[str, Path],
    primary_name: str,
    stage_root: Path,
    phase: str = "spec_plan_review",
) -> ColdReviewOutcome:
    return run_cold_artifact_review(
        run_id=7,
        review_mode=review_mode,
        inputs=inputs,
        primary_name=primary_name,
        phase=phase,
        spawn_runner=GuaranteedSpawnRunner(_MemoryStore(), provider),
        host="claude",
        configured_model="opus",
        actual_model="opus",
        stage_root=stage_root,
    )


def test_spec_plan_review_stages_exactly_its_packet_and_binds_spec_md(tmp_path: Path) -> None:
    inputs = _write_inputs(tmp_path / "src", SPEC_PLAN_FILES)
    stage_root = _stage_root(tmp_path)
    provider = _ReadingProvider(_approve("spec.md"))

    outcome = _review(
        provider,
        review_mode="spec_plan",
        inputs=inputs,
        primary_name="spec.md",
        stage_root=stage_root,
    )

    assert provider.packet_entries == [{"spec.md", "plan.md", "task.md", "artifacts.sha256"}]
    assert outcome.decision == "APPROVED"
    assert outcome.findings == ()
    assert outcome.diff_sha == _sha(SPEC_PLAN_FILES["spec.md"].encode("utf-8"))
    assert outcome.manifest == {
        name: _sha(text.encode("utf-8")) for name, text in SPEC_PLAN_FILES.items()
    }
    assert list(stage_root.iterdir()) == [], "staged packet must be cleaned up"

    spec = provider.specs[0]
    assert spec.prompt == build_planning_review_prompt(
        "spec_plan", ["plan.md", "spec.md", "task.md"], "spec.md"
    )
    assert spec.role == "cold_reviewer"
    assert spec.isolated is True
    assert spec.read_only is True
    assert spec.json_schema == COLD_VERDICT_JSON_SCHEMA
    assert spec.phase == "spec_plan_review"
    assert spec.run_id == 7


def test_prompts_review_stages_exactly_its_packet_and_binds_prompts_md(tmp_path: Path) -> None:
    inputs = _write_inputs(tmp_path / "src", PROMPTS_FILES)
    stage_root = _stage_root(tmp_path)
    provider = _ReadingProvider(_approve("prompts.md"))

    outcome = _review(
        provider,
        review_mode="prompts",
        inputs=inputs,
        primary_name="prompts.md",
        stage_root=stage_root,
        phase="prompts_review",
    )

    assert provider.packet_entries == [{"prompts.md", "spec.md", "plan.md", "artifacts.sha256"}]
    assert outcome.decision == "APPROVED"
    assert outcome.diff_sha == _sha(PROMPTS_FILES["prompts.md"].encode("utf-8"))
    spec = provider.specs[0]
    assert spec.prompt == build_planning_review_prompt(
        "prompts", ["plan.md", "prompts.md", "spec.md"], "prompts.md"
    )
    assert spec.prompt != build_planning_review_prompt(
        "spec_plan", ["plan.md", "prompts.md", "spec.md"], "prompts.md"
    )
    assert spec.phase == "prompts_review"


def test_blocking_findings_come_back_on_the_outcome(tmp_path: Path) -> None:
    inputs = _write_inputs(tmp_path / "src", SPEC_PLAN_FILES)

    def blocked(_spec: SpawnSpec, hashes: dict[str, str]) -> dict[str, object]:
        return {
            "decision": "BLOCKED",
            "diff_sha": hashes["spec.md"],
            "artifacts_read": hashes,
            "findings": [
                {
                    "code": "ac-untestable",
                    "severity": "blocker",
                    "root_domain": "requirements",
                    "anchor_path": "spec.md",
                    "anchor_quote": "R-1 greet the user",
                    "summary": "R-1 has no acceptance criterion.",
                }
            ],
        }

    outcome = _review(
        _ReadingProvider(blocked),
        review_mode="spec_plan",
        inputs=inputs,
        primary_name="spec.md",
        stage_root=_stage_root(tmp_path),
    )
    assert outcome.decision == "BLOCKED"
    assert [(f.code, f.severity, f.root_domain) for f in outcome.findings] == [
        ("ac-untestable", "blocker", "requirements")
    ]


@pytest.mark.parametrize("tampered", ["plan.md", "spec.md", "artifacts.sha256"])
def test_one_byte_post_stage_edit_fails_closed(tmp_path: Path, tampered: str) -> None:
    inputs = _write_inputs(tmp_path / "src", SPEC_PLAN_FILES)
    stage_root = _stage_root(tmp_path)
    # The verdict carries the pre-tamper hashes, so only the post-run re-hash can catch it.
    provider = _ReadingProvider(_approve("spec.md"), tamper=tampered)

    with pytest.raises(PacketIntegrityError, match="post-stage mutation"):
        _review(
            provider,
            review_mode="spec_plan",
            inputs=inputs,
            primary_name="spec.md",
            stage_root=stage_root,
        )
    assert list(stage_root.iterdir()) == []


def test_symlink_input_fails_closed_before_any_spawn(tmp_path: Path) -> None:
    inputs = _write_inputs(tmp_path / "src", SPEC_PLAN_FILES)
    link = tmp_path / "plan-link.md"
    link.symlink_to(inputs["plan.md"])
    provider = _ReadingProvider(_approve("spec.md"))

    with pytest.raises(PacketIntegrityError, match="symlink"):
        _review(
            provider,
            review_mode="spec_plan",
            inputs={**inputs, "plan.md": link},
            primary_name="spec.md",
            stage_root=_stage_root(tmp_path),
        )
    assert provider.specs == []


def test_missing_primary_artifact_is_refused(tmp_path: Path) -> None:
    inputs = _write_inputs(tmp_path / "src", SPEC_PLAN_FILES)
    provider = _ReadingProvider(_approve("prompts.md"))

    with pytest.raises(PacketIntegrityError, match=r"requires prompts\.md"):
        _review(
            provider,
            review_mode="prompts",
            inputs=inputs,
            primary_name="prompts.md",
            stage_root=_stage_root(tmp_path),
        )
    assert provider.specs == []


def _drop(name: str) -> Callable[[SpawnSpec, dict[str, str]], dict[str, object]]:
    def verdict(_spec: SpawnSpec, hashes: dict[str, str]) -> dict[str, object]:
        read = {k: v for k, v in hashes.items() if k != name}
        return {
            "decision": "APPROVED",
            "diff_sha": hashes["spec.md"],
            "artifacts_read": read,
            "findings": [],
        }

    return verdict


def _extra(_spec: SpawnSpec, hashes: dict[str, str]) -> dict[str, object]:
    return {
        "decision": "APPROVED",
        "diff_sha": hashes["spec.md"],
        "artifacts_read": {**hashes, "log.md": "0" * 64},
        "findings": [],
    }


def _non_primary_sha(_spec: SpawnSpec, hashes: dict[str, str]) -> dict[str, object]:
    return {
        "decision": "APPROVED",
        "diff_sha": hashes["plan.md"],
        "artifacts_read": hashes,
        "findings": [],
    }


@pytest.mark.parametrize(
    ("verdict", "message"),
    [
        (_drop("task.md"), r"artifacts_read mismatch \(missing=\['task\.md'\], extra=\[\]\)"),
        (_drop("plan.md"), r"artifacts_read mismatch \(missing=\['plan\.md'\], extra=\[\]\)"),
        (_extra, r"artifacts_read mismatch \(missing=\[\], extra=\['log\.md'\]\)"),
        (_non_primary_sha, "diff_sha mismatch"),
    ],
    ids=["missing-task", "missing-plan", "extra-key", "diff-sha-of-non-primary"],
)
def test_manifest_coverage_and_primary_binding_are_enforced(
    tmp_path: Path,
    verdict: Callable[[SpawnSpec, dict[str, str]], dict[str, object]],
    message: str,
) -> None:
    inputs = _write_inputs(tmp_path / "src", SPEC_PLAN_FILES)
    stage_root = _stage_root(tmp_path)

    with pytest.raises(PacketIntegrityError, match=message):
        _review(
            _ReadingProvider(verdict),
            review_mode="spec_plan",
            inputs=inputs,
            primary_name="spec.md",
            stage_root=stage_root,
        )
    assert list(stage_root.iterdir()) == []


def test_non_complete_spawn_is_refused(tmp_path: Path) -> None:
    inputs = _write_inputs(tmp_path / "src", SPEC_PLAN_FILES)

    with pytest.raises(PacketIntegrityError, match="status timed_out"):
        _review(
            _ReadingProvider(_approve("spec.md"), status="timed_out"),
            review_mode="spec_plan",
            inputs=inputs,
            primary_name="spec.md",
            stage_root=_stage_root(tmp_path),
        )


def test_stage_cold_packet_binds_the_named_primary(tmp_path: Path) -> None:
    inputs = _write_inputs(tmp_path / "src", SPEC_PLAN_FILES)
    packet = stage_cold_packet(inputs, stage_root=_stage_root(tmp_path), primary_name="spec.md")
    try:
        assert packet.diff_sha == packet.manifest["spec.md"]
        assert packet.diff_sha != packet.manifest["plan.md"]
    finally:
        cleanup_staged_packet(packet.packet_dir)

    # Default behaviour: a packet without diff.patch is still refused with today's message.
    with pytest.raises(PacketIntegrityError) as excinfo:
        stage_cold_packet(inputs, stage_root=tmp_path)
    assert str(excinfo.value) == "cold diff packet requires diff.patch"


# Literal copy of `build_cold_review_prompt` output at `390a945` for a diff.patch + task.md packet.
DIFF_PROMPT_390A945 = (
    "You are The Challenger running a clean-room cold diff review.\n"
    "Read `artifacts.sha256` and every target file listed below in the current directory.\n"
    "Return ONLY a single JSON object (no prose) satisfying ALL of these rules:\n"
    "1. `diff_sha`: exact 64-char lowercase hex SHA-256 of `diff.patch` from "
    "`artifacts.sha256`.\n"
    "2. `artifacts_read`: object mapping ONLY the target files listed below (do NOT include "
    "`artifacts.sha256` as a key) to their 64-char lowercase hex SHA-256 from "
    "`artifacts.sha256`.\n"
    "3. `findings`: array of objects, each with unique `code` matching "
    "`^[a-z0-9][a-z0-9_-]{0,62}$`, `severity` in `\"blocker\" | \"warning\"`, `root_domain` in "
    "`\"requirements\" | \"architecture\" | \"prompts\" | \"code\"`, non-empty `anchor_path`, "
    "`anchor_quote`, and non-empty `summary`.\n"
    "4. `decision`: MUST be `\"BLOCKED\"` if any finding has `severity == \"blocker\"`, else "
    "`\"APPROVED_WITH_WARNINGS\"` if `findings` is non-empty, else `\"APPROVED\"` when "
    "`findings` is empty.\n"
    "\n"
    "Target files to review and include in `artifacts_read`:\n"
    "- diff.patch\n"
    "- task.md\n"
)


def test_diff_review_prompt_is_byte_identical_to_390a945(tmp_path: Path) -> None:
    inputs = _write_inputs(
        tmp_path / "src",
        {"diff.patch": "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n", "task.md": "# T\n"},
    )
    packet = stage_cold_packet(inputs, stage_root=_stage_root(tmp_path))
    try:
        assert build_cold_review_prompt(packet) == DIFF_PROMPT_390A945
        assert packet.diff_sha == packet.manifest["diff.patch"]
    finally:
        cleanup_staged_packet(packet.packet_dir)


def test_diff_review_signatures_are_unchanged_apart_from_phase() -> None:
    assert str(inspect.signature(build_cold_review_prompt)) == (
        "(packet: 'StagedPacket') -> 'str'"
    )
    assert str(inspect.signature(run_cold_diff_review)) == (
        "(*, run_id: 'int', inputs: 'Mapping[str, Path]', "
        "spawn_runner: 'GuaranteedSpawnRunner', "
        "host: \"Literal['claude', 'openai', 'openrouter']\", configured_model: 'str', "
        "actual_model: 'str', attempt_no: 'int' = 1, override_reason: 'str | None' = None, "
        "stage_root: 'Path | None' = None, phase: 'str | None' = None) -> 'ColdReviewOutcome'"
    )


def test_run_cold_artifact_review_signature_is_the_shared_contract() -> None:
    # Prompt 07 binds to this keyword-only signature.
    assert str(inspect.signature(run_cold_artifact_review)) == (
        "(*, run_id: 'int', review_mode: \"Literal['spec_plan', 'prompts']\", "
        "inputs: 'Mapping[str, Path]', primary_name: 'str', phase: 'str', "
        "spawn_runner: 'GuaranteedSpawnRunner', "
        "host: \"Literal['claude', 'openai', 'openrouter']\", configured_model: 'str', "
        "actual_model: 'str', attempt_no: 'int' = 1, override_reason: 'str | None' = None, "
        "stage_root: 'Path | None' = None) -> 'ColdReviewOutcome'"
    )
    params = inspect.signature(run_cold_artifact_review).parameters
    assert not any("ExternalContext" in str(p.annotation) for p in params.values())


_MODE_FILES: dict[str, dict[str, str]] = {"spec_plan": SPEC_PLAN_FILES, "prompts": PROMPTS_FILES}
_MODE_PRIMARY = {"spec_plan": "spec.md", "prompts": "prompts.md"}


@pytest.mark.parametrize(
    ("review_mode", "case", "match"),
    [
        ("spec_plan", "wrong_primary", r"spec_plan review requires primary spec\.md"),
        ("spec_plan", "extra_file", r"spec_plan review packet does not accept rationale\.md"),
        ("spec_plan", "missing_file", r"spec_plan review packet requires task\.md"),
        ("prompts", "wrong_primary", r"prompts review requires primary prompts\.md"),
        ("prompts", "extra_file", r"prompts review packet does not accept rationale\.md"),
        ("prompts", "missing_file", r"prompts review packet requires plan\.md"),
    ],
)
def test_packet_must_match_the_review_mode_before_staging_or_spawning(
    tmp_path: Path,
    review_mode: Literal["spec_plan", "prompts"],
    case: str,
    match: str,
) -> None:
    files = dict(_MODE_FILES[review_mode])
    primary = _MODE_PRIMARY[review_mode]
    if case == "wrong_primary":
        primary = "plan.md"
    elif case == "extra_file":
        files["rationale.md"] = "# Why\n"
    else:
        del files["task.md" if review_mode == "spec_plan" else "plan.md"]
    inputs = _write_inputs(tmp_path / "src", files)
    stage_root = _stage_root(tmp_path)
    # The stub would approve this packet, so only the mode check can refuse it.
    provider = _ReadingProvider(_approve(primary))
    store = _MemoryStore()

    with pytest.raises(PacketIntegrityError, match=match):
        run_cold_artifact_review(
            run_id=7,
            review_mode=review_mode,
            inputs=inputs,
            primary_name=primary,
            phase="spec_plan_review",
            spawn_runner=GuaranteedSpawnRunner(store, provider),
            host="claude",
            configured_model="opus",
            actual_model="opus",
            stage_root=stage_root,
        )
    assert provider.specs == []
    assert store.spawns == {}
    assert list(stage_root.iterdir()) == []
