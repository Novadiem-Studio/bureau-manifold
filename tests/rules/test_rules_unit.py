"""Unit tests for pure rules: routing, fixer escalation, reviewer floor, risk surfaces, pairing."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from bureau.exceptions import GatePairingError, InvalidRequestError
from bureau.models import (
    FindingRecord,
    GateRun,
    RolePolicyConfig,
    RoutingPolicySnapshot,
    VerdictRecord,
)
from bureau.rules.pairing import verify_terminal_pairing
from bureau.rules.risk_surfaces import classify_risk_surfaces
from bureau.rules.routing import resolve_role_model


def _sample_snapshot() -> RoutingPolicySnapshot:
    return RoutingPolicySnapshot(
        tier_models={
            ("claude", "cheap"): "haiku",
            ("claude", "standard"): "sonnet",
            ("claude", "strong"): "opus",
            ("claude", "frontier"): "opus",
            ("claude", "escalated"): "fable",
        },
        roles={
            "mage": RolePolicyConfig("mage", "standard", True, "standard"),
            "cold_reviewer": RolePolicyConfig("cold_reviewer", "strong", True, "strong"),
        },
        escalation_rungs={
            ("claude", 1): "strong",
            ("claude", 2): "escalated",
        },
    )


def test_fixer_escalation_rungs_and_locked_reviewer_floor() -> None:
    snap = _sample_snapshot()

    r0 = resolve_role_model(snap, runtime="claude", role="mage", bounce_no=0)
    assert r0.configured_model == "sonnet"
    assert r0.actual_model == "sonnet"
    assert r0.override_reason is None

    r1 = resolve_role_model(snap, runtime="claude", role="mage", bounce_no=1)
    assert r1.configured_model == "sonnet"
    assert r1.actual_model == "opus"
    assert r1.override_reason == "fixer_escalation_bounce_1"

    r2 = resolve_role_model(snap, runtime="claude", role="mage", bounce_no=2)
    assert r2.actual_model == "fable"
    assert r2.override_reason == "fixer_escalation_bounce_2"

    rev = resolve_role_model(snap, runtime="claude", role="cold_reviewer")
    assert rev.actual_model == "opus"

    with pytest.raises(InvalidRequestError, match="floor tier strong"):
        resolve_role_model(
            snap, runtime="claude", role="cold_reviewer", requested_tier="standard"
        )


def test_risk_surface_classifier_detects_s1_through_s5() -> None:
    surfaces = classify_risk_surfaces(
        changed_paths=[
            "migrations/0002_add_index.sql",
            "src/billing/invoices.py",
            "src/auth/jwt_verifier.py",
            ".github/workflows/ci.yml",
            "src/worker/leases.py",
        ],
        diff_text="+ALTER TABLE widgets ADD COLUMN price integer;\n",
    )
    assert surfaces == ("S1", "S2", "S3", "S4", "S5")


def test_terminal_pairing_requires_matching_green_gate_and_approved_verdict() -> None:
    now = datetime.now(UTC)
    sha_a = "a" * 40
    sha_b = "b" * 40

    gate_ok = GateRun(
        id=1,
        run_id=1,
        checkpoint_id=None,
        mode="local",
        head_sha=sha_a,
        gate_name="unit",
        exit_code=0,
        duration_ms=120,
        log_text="ok",
        surfaces=(),
        created_at=now,
    )
    verdict_ok = VerdictRecord(
        id=1,
        run_id=1,
        checkpoint_id=None,
        spawn_id=10,
        review_mode="build_diff",
        artifact_version_id=1,
        git_head_sha=sha_a,
        diff_sha="c" * 64,
        decision="APPROVED",
        findings=(),
        created_at=now,
    )

    # Matching green gate + APPROVED verdict at sha_a passes
    verify_terminal_pairing(
        head_sha=sha_a,
        required_gate_names=["unit"],
        gate_runs=[gate_ok],
        verdicts=[verdict_ok],
    )

    # Drifted HEAD sha_b fails
    with pytest.raises(GatePairingError, match="missing gate runs"):
        verify_terminal_pairing(
            head_sha=sha_b,
            required_gate_names=["unit"],
            gate_runs=[gate_ok],
            verdicts=[verdict_ok],
        )

    # Open blocker finding fails even if decision was tampered
    blocker = FindingRecord(
        id=1,
        verdict_id=1,
        code="f1",
        severity="blocker",
        root_domain="code",
        anchor_path="x.py",
        anchor_quote="",
        summary="broken",
        status="raised",
        closed_by_spawn_id=None,
        overrule_reason=None,
        created_at=now,
    )
    verdict_with_blocker = VerdictRecord(
        id=2,
        run_id=1,
        checkpoint_id=None,
        spawn_id=11,
        review_mode="build_diff",
        artifact_version_id=1,
        git_head_sha=sha_a,
        diff_sha="c" * 64,
        decision="APPROVED_WITH_WARNINGS",
        findings=(blocker,),
        created_at=now,
    )
    with pytest.raises(GatePairingError, match="unresolved blocker"):
        verify_terminal_pairing(
            head_sha=sha_a,
            required_gate_names=["unit"],
            gate_runs=[gate_ok],
            verdicts=[verdict_with_blocker],
        )
