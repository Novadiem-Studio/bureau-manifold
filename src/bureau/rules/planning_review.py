"""Per-mode Cold Challenger briefs for planning artifact reviews (FR-5, run-local AC-12, D-7).

The JSON rules are the same contract as `build_cold_review_prompt` in `bureau.worker.stager`,
with `diff_sha` bound to the review's primary artifact instead of `diff.patch`. The allowed
`root_domain` lists are guidance for the reviewer only: `parse_and_verify_cold_verdict` still
accepts all four domains, so there is one verdict schema.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

PlanningReviewMode = Literal["spec_plan", "prompts"]

SEVERITY_RULE = (
    "Severity rule: use `\"blocker\"` when shipping the artifact as written would build the "
    "wrong thing, leave an acceptance criterion unmet or untestable, or run an unmarked "
    "external action; otherwise use `\"warning\"`."
)

SPEC_PLAN_CHECKS: tuple[str, ...] = (
    "Every requirement maps to an acceptance criterion, and each criterion is testable as "
    "written.",
    "The architecture produces exactly what each acceptance criterion asserts.",
    "Counts, names and enums agree between `spec.md` and `plan.md`.",
    "Null, empty and oversize inputs each have a stated rule.",
    "Deferred items are named.",
    "The design is the simplest that meets the requirements and stays in the existing stack.",
    "Every external or irreversible step is marked `[EXTERNAL-ACTION]`.",
)

PROMPTS_CHECKS: tuple[str, ...] = (
    "Each prompt names its coder, its files, its scope and an exact green checkpoint.",
    "Together the prompts cover every plan unit and every acceptance criterion.",
    "No prompt adds scope the plan lacks.",
    "Every external or irreversible step carries the `[EXTERNAL-ACTION]` marker.",
    "Each prompt is buildable without reading the other prompts.",
)

ROOT_DOMAINS: dict[PlanningReviewMode, tuple[str, ...]] = {
    "spec_plan": ("requirements", "architecture"),
    "prompts": ("prompts", "architecture"),
}

PRIMARY_ARTIFACTS: dict[PlanningReviewMode, str] = {
    "spec_plan": "spec.md",
    "prompts": "prompts.md",
}

# Caller inputs only: the stager writes `artifacts.sha256` itself and refuses it as an input,
# so each AC-12 packet is exactly these files plus that manifest.
PACKET_INPUTS: dict[PlanningReviewMode, frozenset[str]] = {
    "spec_plan": frozenset({"spec.md", "plan.md", "task.md"}),
    "prompts": frozenset({"prompts.md", "spec.md", "plan.md"}),
}


def planning_packet_mismatch(
    review_mode: PlanningReviewMode, input_names: Iterable[str], primary_name: str
) -> str | None:
    """Return why the inputs and primary do not match `review_mode`'s packet, or None."""
    expected_primary = PRIMARY_ARTIFACTS.get(review_mode)
    expected_inputs = PACKET_INPUTS.get(review_mode)
    if expected_primary is None or expected_inputs is None:
        return "unknown planning review mode"
    if primary_name != expected_primary:
        return f"{review_mode} review requires primary {expected_primary}"
    names = set(input_names)
    missing = sorted(expected_inputs - names)
    if missing:
        return f"{review_mode} review packet requires {', '.join(missing)}"
    extra = sorted(names - expected_inputs)
    if extra:
        return f"{review_mode} review packet does not accept {', '.join(extra)}"
    return None


_MODE_TITLES: dict[PlanningReviewMode, str] = {
    "spec_plan": "a clean-room cold review of a spec and plan",
    "prompts": "a clean-room cold review of build prompts",
}

_MODE_CHECKS: dict[PlanningReviewMode, tuple[str, ...]] = {
    "spec_plan": SPEC_PLAN_CHECKS,
    "prompts": PROMPTS_CHECKS,
}


def build_planning_review_prompt(
    review_mode: PlanningReviewMode,
    target_files: Iterable[str],
    primary_name: str,
) -> str:
    """Return the cold review brief for `review_mode`; names files only, never their digests."""
    if review_mode not in _MODE_CHECKS:
        raise ValueError(f"unknown planning review mode: {review_mode!r}")
    files = sorted(target_files)
    if primary_name not in files:
        raise ValueError("primary artifact must be one of the target files")

    domains = " | ".join(f'"{d}"' for d in ROOT_DOMAINS[review_mode])
    checks = "\n".join(f"- {line}" for line in _MODE_CHECKS[review_mode])
    files_list = "\n".join(f"- {name}" for name in files)
    return (
        f"You are The Challenger running {_MODE_TITLES[review_mode]}.\n"
        f"Review mode: {review_mode}. Primary artifact: `{primary_name}`.\n"
        "Read `artifacts.sha256` and every target file listed below in the current directory.\n"
        "Check the artifacts against each of these points:\n"
        f"{checks}\n"
        f"{SEVERITY_RULE}\n\n"
        "Return ONLY a single JSON object (no prose) satisfying ALL of these rules:\n"
        f"1. `diff_sha`: exact 64-char lowercase hex SHA-256 of `{primary_name}` from "
        "`artifacts.sha256`.\n"
        "2. `artifacts_read`: object mapping ONLY the target files listed below (do NOT include "
        "`artifacts.sha256` as a key) to their 64-char lowercase hex SHA-256 from "
        "`artifacts.sha256`.\n"
        "3. `findings`: array of objects, each with unique `code` matching "
        "`^[a-z0-9][a-z0-9_-]{0,62}$`, `severity` in `\"blocker\" | \"warning\"`, "
        f"`root_domain` in `{domains}`, non-empty `anchor_path`, `anchor_quote`, and non-empty "
        "`summary`.\n"
        "4. `decision`: MUST be `\"BLOCKED\"` if any finding has `severity == \"blocker\"`, else "
        "`\"APPROVED_WITH_WARNINGS\"` if `findings` is non-empty, else `\"APPROVED\"` when "
        "`findings` is empty.\n\n"
        f"Target files to review and include in `artifacts_read`:\n{files_list}\n"
    )
