"""Strict SHA pairing for terminal merge readiness (FR-7, AC-3).

Unlocking merge requires:
1. At least one recorded gate run for `head_sha`, and every required gate run at `head_sha`
   exited `0`. This half is `verify_gates_at_head`, which `bureau-lite` calls alone: its phase
   coverage check replaces rule 2 (D-13).
2. Latest `build_diff` cold verdict at `head_sha` has `decision` in
   `{'APPROVED', 'APPROVED_WITH_WARNINGS'}` and zero open `blocker` findings.
"""

from __future__ import annotations

from collections.abc import Sequence

from bureau.exceptions import GatePairingError
from bureau.models import GateRun, VerdictRecord

PASSING_DECISIONS = frozenset({"APPROVED", "APPROVED_WITH_WARNINGS"})


def verify_terminal_pairing(
    *,
    head_sha: str,
    required_gate_names: Sequence[str],
    gate_runs: Sequence[GateRun],
    verdicts: Sequence[VerdictRecord],
) -> None:
    verify_gates_at_head(
        head_sha=head_sha, required_gate_names=required_gate_names, gate_runs=gate_runs
    )

    matching_verdicts = [
        v
        for v in verdicts
        if v.git_head_sha == head_sha and v.review_mode == "build_diff"
    ]
    if not matching_verdicts:
        raise GatePairingError(f"missing cold review verdict bound to HEAD {head_sha[:8]}")

    latest_verdict = matching_verdicts[-1]
    if latest_verdict.decision not in PASSING_DECISIONS:
        raise GatePairingError(
            f"cold review decision at HEAD {head_sha[:8]} is {latest_verdict.decision}"
        )

    open_blockers = [
        f.code
        for f in latest_verdict.findings
        if f.severity == "blocker" and f.status == "raised"
    ]
    if open_blockers:
        raise GatePairingError(f"unresolved blocker findings: {open_blockers}")


def verify_gates_at_head(
    *,
    head_sha: str,
    required_gate_names: Sequence[str],
    gate_runs: Sequence[GateRun],
) -> None:
    if len(head_sha) != 40:
        raise GatePairingError("invalid branch HEAD SHA")

    matching_gates = [g for g in gate_runs if g.head_sha == head_sha]
    if required_gate_names:
        latest_by_name: dict[str, GateRun] = {}
        for g in matching_gates:
            latest_by_name[g.gate_name] = g
        missing = [name for name in required_gate_names if name not in latest_by_name]
        if missing:
            raise GatePairingError(f"missing gate runs at HEAD {head_sha[:8]}: {missing}")
        failing = [
            name for name in required_gate_names if latest_by_name[name].exit_code != 0
        ]
        if failing:
            raise GatePairingError(f"failing gates at HEAD {head_sha[:8]}: {failing}")
    elif not matching_gates or any(g.exit_code != 0 for g in matching_gates):
        raise GatePairingError(f"no green gate evidence at HEAD {head_sha[:8]}")
