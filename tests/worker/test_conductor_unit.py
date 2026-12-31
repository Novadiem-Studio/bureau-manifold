"""Conductor adapter unit tests with a recording stub provider (run-local AC-5; AC-18 parser part).

No database and no real CLI: an in-memory spawn store backs `GuaranteedSpawnRunner`, and the
provider only records the `SpawnSpec` it was handed.
"""

from __future__ import annotations

import ast
import json
import os
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

import pytest

from bureau.exceptions import BureauError, ConductorOutputError, PacketIntegrityError
from bureau.models import (
    FindingRecord,
    FindingSeverity,
    RolePolicyConfig,
    RoutingPolicySnapshot,
    Run,
    SpawnRecord,
    SpawnStatus,
    TokenUsage,
)
from bureau.providers.base import GuaranteedSpawnRunner, ProviderResult, SpawnSpec
from bureau.repositories.protocols import Store
from bureau.rules.conductor_schemas import (
    ADJUDICATE_JSON_SCHEMA,
    CONVERSE_JSON_SCHEMA,
    ESCALATION_SIGNALS,
    TRIAGE_JSON_SCHEMA,
    AdjudicateReply,
    ConverseReply,
    TriageReply,
)
from bureau.worker.conductor import Conductor

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
CONDUCTOR_PY = Path(__file__).resolve().parents[2] / "src" / "bureau" / "worker" / "conductor.py"


def _run(phase: str = "triage") -> Run:
    return Run(
        id=11,
        slug="20261226-atlas-usage-export",
        project_id=1,
        project_slug="atlas-service",
        campaign_id=None,
        title="Usage export",
        workflow="feature",
        status="running",
        phase=phase,
        runtime="claude",
        full_tilt=False,
        worktree_path=None,
        branch=None,
        base_sha=None,
        head_sha=None,
        issue_number=None,
        pr_number=None,
        created_at=NOW,
        updated_at=NOW,
        closed_at=None,
    )


def _finding(code: str, severity: FindingSeverity, idx: int) -> FindingRecord:
    return FindingRecord(
        id=idx,
        verdict_id=5,
        code=code,
        severity=severity,
        root_domain="architecture",
        anchor_path="plan.md",
        anchor_quote="",
        summary=f"summary for {code}",
        status="raised",
        closed_by_spawn_id=None,
        overrule_reason=None,
        created_at=NOW,
    )


class _MemoryStore:
    """Spawn rows and the routing snapshot; nothing else of the Store surface is reachable."""

    def __init__(self) -> None:
        self.spawns: dict[int, SpawnRecord] = {}

    def get_routing_snapshot(self) -> RoutingPolicySnapshot:
        return RoutingPolicySnapshot(
            tier_models={("claude", "standard"): "sonnet", ("claude", "strong"): "opus"},
            roles={
                "conductor": RolePolicyConfig(
                    role_key="conductor",
                    default_tier="strong",
                    fresh_context_required=False,
                    floor_tier="standard",
                )
            },
            escalation_rungs={},
        )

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
        used = usage or TokenUsage()
        rec = replace(
            self.spawns[spawn_id],
            status=status,
            turns=used.turns,
            input_tokens=used.input_tokens,
            output_tokens=used.output_tokens,
            ended_at=NOW,
        )
        self.spawns[spawn_id] = rec
        return rec


def _has_git_ancestor(directory: Path) -> bool:
    resolved = directory.resolve()
    return any(os.path.lexists(c / ".git") for c in (resolved, *resolved.parents))


@dataclass
class _Seen:
    spec: SpawnSpec
    cwd_was_dir: bool
    cwd_in_git_tree: bool


class _RecordingProvider:
    def __init__(
        self,
        output_text: str,
        status: Literal["complete", "failed", "timed_out", "terminated"] = "complete",
    ) -> None:
        self._output_text = output_text
        self._status = status
        self.seen: list[_Seen] = []

    def invoke(self, spec: SpawnSpec) -> ProviderResult:
        # The temp dir is gone after the call, so check it while the spawn is live.
        self.seen.append(
            _Seen(
                spec=spec,
                cwd_was_dir=spec.cwd.is_dir(),
                cwd_in_git_tree=_has_git_ancestor(spec.cwd),
            )
        )
        return ProviderResult(
            status=self._status,
            output_text=self._output_text,
            usage=TokenUsage(turns=1, input_tokens=100, output_tokens=20),
        )


def _conductor(provider: _RecordingProvider, stage_root: Path) -> tuple[Conductor, _MemoryStore]:
    store = _MemoryStore()
    runner = GuaranteedSpawnRunner(store, provider)
    return Conductor(runner, cast(Store, store), stage_root), store


FINDINGS = (
    _finding("b1", "blocker", 1),
    _finding("w1", "warning", 2),
    _finding("b2", "blocker", 3),
)

_TRIAGE_OK = json.dumps({"workflow": "execute-plan", "scope_globs": ["src/**"]})
_ADJUDICATE_OK = json.dumps(
    {
        "routes": [
            {"code": "b1", "route": "overrule", "overrule_reason": "AC-3 covers it", "signals": []},
            {"code": "b2", "route": "fork", "overrule_reason": None, "signals": [2, 7]},
        ]
    }
)
_CONVERSE_OK = json.dumps({"answer": None, "command": "pause", "argument": None})

Call = Callable[[Conductor, Run], object]

MODES: list[tuple[str, str, str, Call, type[object]]] = [
    (
        "triage",
        _TRIAGE_OK,
        TRIAGE_JSON_SCHEMA,
        lambda c, r: c.triage(r, "Add a CSV usage export."),
        TriageReply,
    ),
    (
        "adjudicate",
        _ADJUDICATE_OK,
        ADJUDICATE_JSON_SCHEMA,
        lambda c, r: c.adjudicate(r, "spec_plan", FINDINGS),
        AdjudicateReply,
    ),
    (
        "converse",
        _CONVERSE_OK,
        CONVERSE_JSON_SCHEMA,
        lambda c, r: c.converse(r, "hold on for now", "phase triage, no open checkpoint"),
        ConverseReply,
    ),
]


@pytest.mark.parametrize(
    ("mode", "reply", "schema", "call", "reply_type"), MODES, ids=[m[0] for m in MODES]
)
def test_each_mode_is_one_isolated_read_only_conductor_spawn(
    tmp_path: Path,
    mode: str,
    reply: str,
    schema: str,
    call: Call,
    reply_type: type[object],
) -> None:
    stage_root = tmp_path / "stage"
    stage_root.mkdir()
    provider = _RecordingProvider(reply)
    conductor, store = _conductor(provider, stage_root)
    run = _run(phase="spec_plan_review")

    result = call(conductor, run)

    assert isinstance(result, reply_type)
    assert len(provider.seen) == 1
    seen = provider.seen[0]
    spec = seen.spec
    assert spec.role == "conductor"
    assert spec.run_id == run.id
    assert spec.host == "claude"
    assert (spec.configured_model, spec.actual_model, spec.override_reason) == (
        "opus",
        "opus",
        None,
    )
    assert spec.attempt_no == 1
    assert spec.phase == "spec_plan_review"
    assert spec.isolated is True
    assert spec.read_only is True
    assert spec.json_schema is not None
    assert spec.json_schema == schema
    assert spec.timeout_seconds == 180
    assert f"Conductor mode: {mode}." in spec.prompt
    assert seen.cwd_was_dir
    assert not seen.cwd_in_git_tree
    assert spec.cwd.parent == stage_root.resolve() or spec.cwd.parent == stage_root
    assert not spec.cwd.exists(), "the Conductor's temp dir is removed after the call"

    rows = list(store.spawns.values())
    assert len(rows) == 1
    assert rows[0].role == "conductor"
    assert rows[0].phase == "spec_plan_review"
    assert rows[0].status == "complete"
    assert rows[0].ended_at is not None


def test_triage_returns_the_typed_reply(tmp_path: Path) -> None:
    conductor, _ = _conductor(_RecordingProvider(_TRIAGE_OK), tmp_path)
    reply = conductor.triage(_run(), "Add a CSV usage export.")
    assert reply.workflow == "execute-plan"
    assert reply.scope_globs == ["src/**"]


def test_adjudicate_routes_blockers_only_and_shows_every_finding_and_signal(
    tmp_path: Path,
) -> None:
    provider = _RecordingProvider(_ADJUDICATE_OK)
    conductor, _ = _conductor(provider, tmp_path)
    reply = conductor.adjudicate(_run(), "prompts", FINDINGS)

    assert [(r.code, r.route) for r in reply.routes] == [("b1", "overrule"), ("b2", "fork")]
    assert reply.routes[0].overrule_reason == "AC-3 covers it"
    assert reply.routes[1].signals == [2, 7]
    prompt = provider.seen[0].spec.prompt
    assert "cold prompts review" in prompt
    for f in FINDINGS:
        assert f"code={f.code} severity={f.severity}" in prompt
        assert f.summary in prompt
        assert f"anchor={f.anchor_path}" in prompt
    for n, label in ESCALATION_SIGNALS.items():
        assert f"{n}: {label}" in prompt


def test_adjudicate_reply_routing_a_warning_is_a_conductor_output_error(
    tmp_path: Path,
) -> None:
    reply = json.loads(_ADJUDICATE_OK)
    reply["routes"].append({"code": "w1", "route": "fix", "overrule_reason": None, "signals": []})
    conductor, store = _conductor(_RecordingProvider(json.dumps(reply)), tmp_path)
    with pytest.raises(ConductorOutputError):
        conductor.adjudicate(_run(), "spec_plan", FINDINGS)
    assert len(store.spawns) == 1


def test_adjudicate_overrule_with_blank_reason_is_a_conductor_output_error(
    tmp_path: Path,
) -> None:
    reply = json.loads(_ADJUDICATE_OK)
    reply["routes"][0]["overrule_reason"] = "  "
    conductor, _ = _conductor(_RecordingProvider(json.dumps(reply)), tmp_path)
    with pytest.raises(ConductorOutputError):
        conductor.adjudicate(_run(), "spec_plan", FINDINGS)


def test_converse_returns_the_command_without_executing_it(tmp_path: Path) -> None:
    provider = _RecordingProvider(
        json.dumps({"answer": None, "command": "cancel", "argument": "operator asked"})
    )
    conductor, store = _conductor(provider, tmp_path)
    reply = conductor.converse(_run(), "stop this run", "phase triage")
    assert (reply.command, reply.argument, reply.answer) == ("cancel", "operator asked", None)
    assert "stop this run" in provider.seen[0].spec.prompt
    # Only the spawn row was written: the in-memory store has no other surface to touch.
    assert len(store.spawns) == 1


@pytest.mark.parametrize("status", ["failed", "timed_out", "terminated"])
@pytest.mark.parametrize(("mode", "reply", "schema", "call", "reply_type"), MODES)
def test_non_complete_spawn_raises_bureau_error_not_output_error(
    tmp_path: Path,
    status: Literal["failed", "timed_out", "terminated"],
    mode: str,
    reply: str,
    schema: str,
    call: Call,
    reply_type: type[object],
) -> None:
    _ = (mode, schema, reply_type)
    conductor, store = _conductor(_RecordingProvider(reply, status=status), tmp_path)
    with pytest.raises(BureauError) as caught:
        call(conductor, _run())
    assert not isinstance(caught.value, ConductorOutputError)
    assert [r.status for r in store.spawns.values()] == [status]


@pytest.mark.parametrize(("mode", "reply", "schema", "call", "reply_type"), MODES)
def test_malformed_reply_raises_output_error_after_one_spawn(
    tmp_path: Path,
    mode: str,
    reply: str,
    schema: str,
    call: Call,
    reply_type: type[object],
) -> None:
    _ = (mode, reply, schema, reply_type)
    provider = _RecordingProvider("this is not JSON")
    conductor, store = _conductor(provider, tmp_path)
    with pytest.raises(ConductorOutputError):
        call(conductor, _run())
    assert len(provider.seen) == 1, "the retry loop belongs to the driver"
    assert [r.status for r in store.spawns.values()] == ["complete"]


def test_stage_root_inside_a_git_tree_is_refused_before_any_spawn(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    stage_root = repo / "stage"
    stage_root.mkdir()
    provider = _RecordingProvider(_TRIAGE_OK)
    conductor, store = _conductor(provider, stage_root)
    with pytest.raises(PacketIntegrityError):
        conductor.triage(_run(), "brief")
    assert provider.seen == []
    assert store.spawns == {}


# --- import boundary ----------------------------------------------------------------------------


def _forbidden_imports(source: str, module: str = "bureau.worker.conductor") -> list[str]:
    """Imports of `subprocess` or of `bureau.providers` (or below) other than `.base`."""
    package_parts = module.split(".")[:-1]

    def forbidden(name: str) -> bool:
        if name == "subprocess" or name.startswith("subprocess."):
            return True
        if name == "bureau.providers.base" or name.startswith("bureau.providers.base."):
            return False
        return name == "bureau.providers" or name.startswith("bureau.providers.")

    bad: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            bad.extend(alias.name for alias in node.names if forbidden(alias.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                anchor = package_parts[: len(package_parts) - (node.level - 1)]
                base = ".".join([*anchor, node.module] if node.module else anchor)
            else:
                base = node.module or ""
            # `from bureau.providers import base` is the one allowed form naming the package.
            if base != "bureau.providers" and forbidden(base):
                bad.append(base)
                continue
            # `from X import Y` may bind the module X.Y, so check what each alias names.
            bad.extend(
                f"{base}.{alias.name}" for alias in node.names if forbidden(f"{base}.{alias.name}")
            )
    return bad


def test_conductor_module_imports_only_providers_base_and_no_subprocess() -> None:
    assert _forbidden_imports(CONDUCTOR_PY.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    "snippet",
    [
        "import subprocess",
        "from subprocess import run",
        "import bureau.providers",
        "import bureau.providers.claude_cli",
        "from bureau.providers import claude_cli",
        "from bureau.providers.claude_cli import build_claude_argv",
        "from bureau import providers",
        "from ..providers import claude_cli",
        "from ..providers.claude_cli import build_claude_argv",
    ],
)
def test_import_boundary_check_catches(snippet: str) -> None:
    assert _forbidden_imports(snippet) != []


@pytest.mark.parametrize(
    "snippet",
    [
        "from bureau.providers.base import SpawnSpec",
        "from bureau.providers import base",
        "import bureau.providers.base",
        "from ..providers.base import SpawnSpec",
        "from bureau.worker.stager import assert_outside_git_trees",
    ],
)
def test_import_boundary_check_allows(snippet: str) -> None:
    assert _forbidden_imports(snippet) == []
