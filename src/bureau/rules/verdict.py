"""Strict schema and manifest validation for Cold Challenger verdicts (FR-5, AC-2)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from bureau.exceptions import PacketIntegrityError
from bureau.models import FindingDomain, FindingInput, FindingSeverity, VerdictDecision

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n\s*```\s*$", re.DOTALL)


class FindingPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    code: str = Field(min_length=1, max_length=63, pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")
    severity: FindingSeverity
    root_domain: FindingDomain
    anchor_path: str = Field(min_length=1, max_length=512)
    anchor_quote: str = Field(default="", max_length=2000)
    summary: str = Field(min_length=1, max_length=2000)

    def to_input(self) -> FindingInput:
        return FindingInput(
            code=self.code,
            severity=self.severity,
            root_domain=self.root_domain,
            anchor_path=self.anchor_path,
            anchor_quote=self.anchor_quote,
            summary=self.summary,
        )


class ColdVerdictPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    decision: Literal["APPROVED", "APPROVED_WITH_WARNINGS", "BLOCKED"]
    diff_sha: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")
    artifacts_read: dict[str, str]
    findings: list[FindingPayload] = Field(default_factory=list)


COLD_VERDICT_JSON_SCHEMA: str = json.dumps(
    {
        "type": "object",
        "additionalProperties": False,
        "required": ["decision", "diff_sha", "artifacts_read", "findings"],
        "properties": {
            "decision": {
                "type": "string",
                "enum": ["APPROVED", "APPROVED_WITH_WARNINGS", "BLOCKED"],
            },
            "diff_sha": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "artifacts_read": {
                "type": "object",
                "additionalProperties": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            },
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "code",
                        "severity",
                        "root_domain",
                        "anchor_path",
                        "anchor_quote",
                        "summary",
                    ],
                    "properties": {
                        "code": {
                            "type": "string",
                            "pattern": "^[a-z0-9][a-z0-9_-]{0,62}$",
                        },
                        "severity": {"type": "string", "enum": ["blocker", "warning"]},
                        "root_domain": {
                            "type": "string",
                            "enum": ["requirements", "architecture", "prompts", "code"],
                        },
                        "anchor_path": {"type": "string", "minLength": 1},
                        "anchor_quote": {"type": "string"},
                        "summary": {"type": "string", "minLength": 1},
                    },
                },
            },
        },
    },
    separators=(",", ":"),
)


def _strip_optional_json_fence(raw_text: str) -> str:
    match = _FENCE_RE.match(raw_text)
    return match.group(1) if match is not None else raw_text


def parse_and_verify_cold_verdict(
    raw_json: str,
    *,
    expected_manifest: Mapping[str, str],
    expected_diff_sha: str,
) -> tuple[VerdictDecision, tuple[FindingInput, ...]]:
    """Validate cold Challenger JSON output and enforce two-way SHA-256 manifest coverage."""
    cleaned = _strip_optional_json_fence(raw_json)
    try:
        decoded = json.loads(cleaned)
    except ValueError as exc:
        raise PacketIntegrityError("cold verdict is not valid JSON") from exc

    try:
        payload = ColdVerdictPayload.model_validate(decoded)
    except ValidationError as exc:
        raise PacketIntegrityError("cold verdict failed schema validation") from exc

    if payload.diff_sha != expected_diff_sha:
        raise PacketIntegrityError(
            f"cold verdict diff_sha mismatch: got {payload.diff_sha}, want {expected_diff_sha}"
        )

    expected_keys = set(expected_manifest.keys())
    reported_keys = set(payload.artifacts_read.keys())
    missing = sorted(expected_keys - reported_keys)
    extra = sorted(reported_keys - expected_keys)
    if missing or extra:
        raise PacketIntegrityError(
            f"cold verdict artifacts_read mismatch (missing={missing}, extra={extra})"
        )

    for rel_path, expected_sha in expected_manifest.items():
        if payload.artifacts_read[rel_path] != expected_sha:
            raise PacketIntegrityError(f"cold verdict sha256 mismatch on {rel_path}")

    seen_codes: set[str] = set()
    for f in payload.findings:
        if f.code in seen_codes:
            raise PacketIntegrityError(f"duplicate finding code in cold verdict: {f.code}")
        seen_codes.add(f.code)

    has_blocker = any(f.severity == "blocker" for f in payload.findings)
    if has_blocker:
        expected_decision = "BLOCKED"
    elif payload.findings:
        expected_decision = "APPROVED_WITH_WARNINGS"
    else:
        expected_decision = "APPROVED"

    if payload.decision != expected_decision:
        raise PacketIntegrityError(
            f"cold verdict decision {payload.decision} contradicts findings"
            f" (expected {expected_decision})"
        )

    return payload.decision, tuple(f.to_input() for f in payload.findings)
