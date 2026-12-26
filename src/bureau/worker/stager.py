"""Clean-room Cold Challenger packet stager and post-run immutability verifier (FR-5, AC-2).

Invariants enforced:
1. Packet directory `<tempdir>/bureau-pkt-<hex>` resolves outside every Git repository/worktree
   (zero `.git` directories or files in `packet_dir` or any ancestor).
2. Warm logs, manifests, and transcripts (`log.md`, `artifacts.sha256`, `*.jsonl`, `*transcript*`)
   are forbidden as caller inputs.
3. Every staged input is opened with `O_RDONLY | O_NOFOLLOW` and verified with `lstat` + `fstat`
   before and after read so symlinks, FIFOs, and TOCTOU file swaps fail closed with
   `PacketIntegrityError`.
4. Staged files are written `0400` read-only and `packet_dir` is sealed `0500` before launch;
   after the cold reviewer returns, every file on disk (`artifacts.sha256` included) is re-hashed
   and checked for unexpected files or 1-byte post-stage mutations before accepting the verdict.
"""

from __future__ import annotations

import errno
import hashlib
import os
import secrets
import shutil
import stat
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from bureau.exceptions import PacketIntegrityError
from bureau.models import FindingInput, VerdictDecision
from bureau.providers.base import CompletedSpawn, GuaranteedSpawnRunner, SpawnSpec
from bureau.rules.planning_review import build_planning_review_prompt, planning_packet_mismatch
from bureau.rules.verdict import COLD_VERDICT_JSON_SCHEMA, parse_and_verify_cold_verdict

FORBIDDEN_PACKET_NAMES = frozenset(
    {"log.md", "delegate-state.json", "state.json", "artifacts.sha256"}
)


@dataclass(frozen=True)
class StagedPacket:
    packet_dir: Path
    manifest: dict[str, str]
    diff_sha: str
    manifest_sha: str


@dataclass(frozen=True)
class ColdReviewOutcome:
    spawn: CompletedSpawn
    decision: VerdictDecision
    findings: tuple[FindingInput, ...]
    diff_sha: str
    manifest: dict[str, str]


def assert_outside_git_trees(directory: Path) -> None:
    """Refuse staging if `directory` or any parent directory contains `.git`."""
    resolved = directory.resolve()
    for candidate in (resolved, *resolved.parents):
        git_marker = candidate / ".git"
        try:
            os.lstat(git_marker)
        except FileNotFoundError:
            continue
        raise PacketIntegrityError(
            f"staging path {resolved} sits inside a Git tree ({git_marker})"
        )


def _validate_relative_packet_name(rel_name: str) -> None:
    if not rel_name or "/" in rel_name or "\\" in rel_name or rel_name in (".", ".."):
        raise PacketIntegrityError(f"packet entry must be a flat filename: {rel_name!r}")
    lowered = rel_name.lower()
    if (
        lowered in FORBIDDEN_PACKET_NAMES
        or lowered.endswith(".jsonl")
        or "transcript" in lowered
    ):
        raise PacketIntegrityError(
            f"warm log or reserved name forbidden in cold packet: {rel_name}"
        )


def read_regular_file_nofollow(path: Path) -> bytes:
    """Read `path` strictly as a non-symlink regular file with pre/post stat identity check."""
    try:
        st_before = os.lstat(path)
    except OSError as exc:
        raise PacketIntegrityError(f"cannot stat packet input {path.name}") from exc

    if stat.S_ISLNK(st_before.st_mode) or not stat.S_ISREG(st_before.st_mode):
        raise PacketIntegrityError(f"packet input {path.name} is a symlink or non-regular file")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PacketIntegrityError(f"symlink rejected via O_NOFOLLOW: {path.name}") from exc
        raise PacketIntegrityError(f"cannot open packet input {path.name}") from exc

    try:
        st_fd = os.fstat(fd)
        if not stat.S_ISREG(st_fd.st_mode):
            raise PacketIntegrityError(f"opened descriptor for {path.name} is not a regular file")
        if (st_fd.st_dev, st_fd.st_ino) != (st_before.st_dev, st_before.st_ino):
            raise PacketIntegrityError(f"TOCTOU inode swap detected on {path.name}")

        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
        data = b"".join(chunks)

        st_after = os.lstat(path)
        if (
            (st_after.st_dev, st_after.st_ino) != (st_fd.st_dev, st_fd.st_ino)
            or st_after.st_size != len(data)
        ):
            raise PacketIntegrityError(
                f"concurrent modification detected while staging {path.name}"
            )
        return data
    finally:
        os.close(fd)


def stage_cold_packet(
    inputs: Mapping[str, Path],
    *,
    stage_root: Path | None = None,
    primary_name: str = "diff.patch",
) -> StagedPacket:
    """Materialize declared review inputs + `artifacts.sha256` into an isolated temp packet."""
    if primary_name not in inputs:
        raise PacketIntegrityError(f"cold diff packet requires {primary_name}")

    resolved_root = (stage_root or Path(tempfile.gettempdir())).resolve()
    assert_outside_git_trees(resolved_root)

    packet_dir = resolved_root / f"bureau-pkt-{secrets.token_hex(8)}"
    os.mkdir(packet_dir, 0o700)
    assert_outside_git_trees(packet_dir)

    manifest: dict[str, str] = {}
    try:
        for rel_name in sorted(inputs.keys()):
            _validate_relative_packet_name(rel_name)
            raw_bytes = read_regular_file_nofollow(inputs[rel_name])
            digest = hashlib.sha256(raw_bytes).hexdigest()
            dest = packet_dir / rel_name
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
            try:
                os.write(fd, raw_bytes)
            finally:
                os.close(fd)
            manifest[rel_name] = digest

        manifest_lines = [f"{sha}  {name}\n" for name, sha in sorted(manifest.items())]
        manifest_bytes = "".join(manifest_lines).encode("utf-8")
        manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
        manifest_path = packet_dir / "artifacts.sha256"
        m_fd = os.open(manifest_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        try:
            os.write(m_fd, manifest_bytes)
        finally:
            os.close(m_fd)
        os.chmod(packet_dir, 0o500)
    except Exception:
        cleanup_staged_packet(packet_dir)
        raise

    return StagedPacket(
        packet_dir=packet_dir,
        manifest=manifest,
        diff_sha=manifest[primary_name],
        manifest_sha=manifest_sha,
    )


def verify_staged_packet_unchanged(packet: StagedPacket) -> None:
    """Verify zero symlinks, zero unexpected files, and byte-identical SHA-256 on all files."""
    expected_hashes = {**packet.manifest, "artifacts.sha256": packet.manifest_sha}
    actual_entries = {entry.name for entry in os.scandir(packet.packet_dir)}
    if actual_entries != set(expected_hashes.keys()):
        raise PacketIntegrityError(
            f"staged packet directory entries changed: got {sorted(actual_entries)},"
            f" want {sorted(expected_hashes.keys())}"
        )

    for rel_name, expected_sha in expected_hashes.items():
        data = read_regular_file_nofollow(packet.packet_dir / rel_name)
        actual_sha = hashlib.sha256(data).hexdigest()
        if actual_sha != expected_sha:
            raise PacketIntegrityError(
                f"post-stage mutation detected on {rel_name}: got {actual_sha}, want {expected_sha}"
            )


def cleanup_staged_packet(packet_dir: Path) -> None:
    if not packet_dir.exists():
        return
    try:
        os.chmod(packet_dir, 0o700)
        for entry in os.scandir(packet_dir):
            if not entry.is_symlink():
                os.chmod(entry.path, 0o600)
    except OSError:
        pass
    shutil.rmtree(packet_dir, ignore_errors=True)


def build_cold_review_prompt(packet: StagedPacket) -> str:
    """List staged filenames without embedding SHA-256 digests so the reviewer must read disk."""
    target_files = sorted(packet.manifest.keys())
    files_list = "\n".join(f"- {name}" for name in target_files)
    return (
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
        "`findings` is empty.\n\n"
        f"Target files to review and include in `artifacts_read`:\n{files_list}\n"
    )


def run_cold_diff_review(
    *,
    run_id: int,
    inputs: Mapping[str, Path],
    spawn_runner: GuaranteedSpawnRunner,
    host: Literal["claude", "openai", "openrouter"],
    configured_model: str,
    actual_model: str,
    attempt_no: int = 1,
    override_reason: str | None = None,
    stage_root: Path | None = None,
    phase: str | None = None,
) -> ColdReviewOutcome:
    """Stage clean-room packet, run isolated read-only Challenger, and verify packet + verdict."""
    packet = stage_cold_packet(inputs, stage_root=stage_root)
    try:
        prompt = build_cold_review_prompt(packet)
        completed = spawn_runner.execute(
            SpawnSpec(
                run_id=run_id,
                role="cold_reviewer",
                host=host,
                configured_model=configured_model,
                actual_model=actual_model,
                attempt_no=attempt_no,
                override_reason=override_reason,
                prompt=prompt,
                cwd=packet.packet_dir,
                isolated=True,
                read_only=True,
                json_schema=COLD_VERDICT_JSON_SCHEMA,
                phase=phase,
            )
        )
        verify_staged_packet_unchanged(packet)
        if completed.record.status != "complete":
            raise PacketIntegrityError(
                f"cold reviewer spawn ended with status {completed.record.status}"
            )
        decision, findings = parse_and_verify_cold_verdict(
            completed.output_text,
            expected_manifest=packet.manifest,
            expected_diff_sha=packet.diff_sha,
        )
        return ColdReviewOutcome(
            spawn=completed,
            decision=decision,
            findings=findings,
            diff_sha=packet.diff_sha,
            manifest=packet.manifest,
        )
    finally:
        cleanup_staged_packet(packet.packet_dir)


def run_cold_artifact_review(
    *,
    run_id: int,
    review_mode: Literal["spec_plan", "prompts"],
    inputs: Mapping[str, Path],
    primary_name: str,
    phase: str,
    spawn_runner: GuaranteedSpawnRunner,
    host: Literal["claude", "openai", "openrouter"],
    configured_model: str,
    actual_model: str,
    attempt_no: int = 1,
    override_reason: str | None = None,
    stage_root: Path | None = None,
) -> ColdReviewOutcome:
    """Cold-review planning artifacts (spec/plan or prompts) through the clean-room packet."""
    # shortcut: the verdict's `diff_sha` binds the primary artifact only; the other inputs are
    # identified by their SHA-256 in `artifacts.sha256`. Add per-artifact verdict binding if a
    # review ever needs to attest a non-primary file on its own.
    mismatch = planning_packet_mismatch(review_mode, inputs.keys(), primary_name)
    if mismatch is not None:
        raise PacketIntegrityError(mismatch)
    packet = stage_cold_packet(inputs, stage_root=stage_root, primary_name=primary_name)
    try:
        prompt = build_planning_review_prompt(
            review_mode, packet.manifest.keys(), primary_name
        )
        completed = spawn_runner.execute(
            SpawnSpec(
                run_id=run_id,
                role="cold_reviewer",
                host=host,
                configured_model=configured_model,
                actual_model=actual_model,
                attempt_no=attempt_no,
                override_reason=override_reason,
                prompt=prompt,
                cwd=packet.packet_dir,
                isolated=True,
                read_only=True,
                json_schema=COLD_VERDICT_JSON_SCHEMA,
                phase=phase,
            )
        )
        verify_staged_packet_unchanged(packet)
        if completed.record.status != "complete":
            raise PacketIntegrityError(
                f"cold reviewer spawn ended with status {completed.record.status}"
            )
        decision, findings = parse_and_verify_cold_verdict(
            completed.output_text,
            expected_manifest=packet.manifest,
            expected_diff_sha=packet.diff_sha,
        )
        return ColdReviewOutcome(
            spawn=completed,
            decision=decision,
            findings=findings,
            diff_sha=packet.diff_sha,
            manifest=packet.manifest,
        )
    finally:
        cleanup_staged_packet(packet.packet_dir)
