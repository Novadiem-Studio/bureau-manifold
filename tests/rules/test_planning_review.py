"""Per-mode planning cold review briefs (run-local AC-12, D-7)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import pytest

from bureau.rules.planning_review import (
    PACKET_INPUTS,
    PRIMARY_ARTIFACTS,
    PROMPTS_CHECKS,
    ROOT_DOMAINS,
    SEVERITY_RULE,
    SPEC_PLAN_CHECKS,
    build_planning_review_prompt,
    planning_packet_mismatch,
)
from bureau.worker.stager import build_cold_review_prompt, cleanup_staged_packet, stage_cold_packet

SPEC_PLAN_TARGETS = ["spec.md", "plan.md", "task.md"]
PROMPTS_TARGETS = ["prompts.md", "spec.md", "plan.md"]


def _spec_plan() -> str:
    return build_planning_review_prompt("spec_plan", SPEC_PLAN_TARGETS, "spec.md")


def _prompts() -> str:
    return build_planning_review_prompt("prompts", PROMPTS_TARGETS, "prompts.md")


def test_spec_plan_brief_carries_its_checks_severity_domains_and_primary() -> None:
    brief = _spec_plan()
    for check in SPEC_PLAN_CHECKS:
        assert check in brief
    for phrase in (
        "maps to an acceptance criterion",
        "testable as written",
        "exactly what each acceptance criterion asserts",
        "Counts, names and enums agree",
        "Null, empty and oversize inputs",
        "Deferred items are named",
        "simplest that meets the requirements and stays in the existing stack",
        "`[EXTERNAL-ACTION]`",
    ):
        assert phrase in brief
    assert SEVERITY_RULE in brief
    assert '`root_domain` in `"requirements" | "architecture"`' in brief
    assert '"prompts"' not in brief and '"code"' not in brief
    assert "SHA-256 of `spec.md` from `artifacts.sha256`" in brief
    assert "Primary artifact: `spec.md`" in brief
    assert "- plan.md\n- spec.md\n- task.md\n" in brief


def test_prompts_brief_carries_its_checks_severity_domains_and_primary() -> None:
    brief = _prompts()
    for check in PROMPTS_CHECKS:
        assert check in brief
    for phrase in (
        "names its coder, its files, its scope and an exact green checkpoint",
        "cover every plan unit and every acceptance criterion",
        "No prompt adds scope the plan lacks",
        "`[EXTERNAL-ACTION]` marker",
        "buildable without reading the other prompts",
    ):
        assert phrase in brief
    assert SEVERITY_RULE in brief
    assert '`root_domain` in `"prompts" | "architecture"`' in brief
    assert '"requirements"' not in brief and '"code"' not in brief
    assert "SHA-256 of `prompts.md` from `artifacts.sha256`" in brief
    assert "Primary artifact: `prompts.md`" in brief


def test_severity_rule_names_the_three_blocker_causes() -> None:
    assert "build the wrong thing" in SEVERITY_RULE
    assert "unmet or untestable" in SEVERITY_RULE
    assert "unmarked external action" in SEVERITY_RULE
    assert '`"warning"`' in SEVERITY_RULE


def test_root_domains_are_the_two_allowed_per_mode() -> None:
    assert ROOT_DOMAINS == {
        "spec_plan": ("requirements", "architecture"),
        "prompts": ("prompts", "architecture"),
    }


def test_shared_json_rules_match_the_diff_contract() -> None:
    for brief in (_spec_plan(), _prompts()):
        assert "do NOT include `artifacts.sha256` as a key" in brief
        assert "`^[a-z0-9][a-z0-9_-]{0,62}$`" in brief
        assert '`severity` in `"blocker" | "warning"`' in brief
        assert "non-empty `anchor_path`" in brief
        assert "MUST be `\"BLOCKED\"` if any finding has `severity == \"blocker\"`" in brief
        assert '`"APPROVED_WITH_WARNINGS"` if `findings` is non-empty' in brief
        assert re.search(r"[0-9a-f]{64}", brief) is None


def _without_labels(text: str) -> str:
    for label in ("spec_plan", "prompts", "spec.md", "prompts.md", "diff.patch", "diff"):
        text = text.replace(label, "<label>")
    return text


def test_briefs_differ_from_each_other_and_from_the_diff_prompt_beyond_labels(
    tmp_path: Path,
) -> None:
    src = tmp_path / "src"
    src.mkdir()
    diff = src / "diff.patch"
    diff.write_text("--- a/x\n+++ b/x\n", encoding="utf-8")
    task = src / "task.md"
    task.write_text("# T\n", encoding="utf-8")
    stage = tmp_path / "stage"
    stage.mkdir()
    packet = stage_cold_packet({"diff.patch": diff, "task.md": task}, stage_root=stage)
    try:
        diff_prompt = build_cold_review_prompt(packet)
    finally:
        cleanup_staged_packet(packet.packet_dir)

    spec_plan, prompts = _spec_plan(), _prompts()
    assert len({_without_labels(spec_plan), _without_labels(prompts),
                _without_labels(diff_prompt)}) == 3
    # Each mode's own checks appear only in its own brief, never in the other or the diff prompt.
    for check in SPEC_PLAN_CHECKS:
        if check not in PROMPTS_CHECKS:
            assert check not in prompts
        assert check not in diff_prompt
    for check in PROMPTS_CHECKS:
        if check not in SPEC_PLAN_CHECKS:
            assert check not in spec_plan
        assert check not in diff_prompt
    assert SEVERITY_RULE not in diff_prompt


def test_unknown_mode_and_missing_primary_fail_closed() -> None:
    with pytest.raises(ValueError, match="unknown planning review mode"):
        # Deliberately outside the Literal, to prove the runtime guard.
        build_planning_review_prompt("diff", ["diff.patch"], "diff.patch")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="primary artifact"):
        build_planning_review_prompt("spec_plan", ["plan.md"], "spec.md")


def test_packet_table_is_the_ac12_file_sets() -> None:
    assert PRIMARY_ARTIFACTS == {"spec_plan": "spec.md", "prompts": "prompts.md"}
    expected_inputs = {
        "spec_plan": frozenset({"spec.md", "plan.md", "task.md"}),
        "prompts": frozenset({"prompts.md", "spec.md", "plan.md"}),
    }
    assert dict(PACKET_INPUTS) == expected_inputs


@pytest.mark.parametrize(
    ("mode", "names", "primary", "expected"),
    [
        ("spec_plan", SPEC_PLAN_TARGETS, "spec.md", None),
        ("prompts", PROMPTS_TARGETS, "prompts.md", None),
        ("spec_plan", SPEC_PLAN_TARGETS, "plan.md", "spec_plan review requires primary spec.md"),
        ("prompts", PROMPTS_TARGETS, "spec.md", "prompts review requires primary prompts.md"),
        (
            "spec_plan",
            ["spec.md", "plan.md"],
            "spec.md",
            "spec_plan review packet requires task.md",
        ),
        (
            "prompts",
            ["prompts.md", "spec.md"],
            "prompts.md",
            "prompts review packet requires plan.md",
        ),
        (
            "spec_plan",
            [*SPEC_PLAN_TARGETS, "rationale.md"],
            "spec.md",
            "spec_plan review packet does not accept rationale.md",
        ),
        (
            "prompts",
            [*PROMPTS_TARGETS, "task.md"],
            "prompts.md",
            "prompts review packet does not accept task.md",
        ),
    ],
)
def test_planning_packet_mismatch(
    mode: Literal["spec_plan", "prompts"], names: list[str], primary: str, expected: str | None
) -> None:
    assert planning_packet_mismatch(mode, names, primary) == expected


def test_planning_packet_mismatch_refuses_an_unknown_mode() -> None:
    # Deliberately outside the Literal, to prove the runtime guard.
    assert (
        planning_packet_mismatch("diff", ["diff.patch"], "diff.patch")  # type: ignore[arg-type]
        == "unknown planning review mode"
    )
