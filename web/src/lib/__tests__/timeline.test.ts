import { describe, expect, it } from "vitest";
import type { Checkpoint, GateRun, Spawn, Verdict } from "../api/types";
import { buildTimeline, type TimelineInput } from "../timeline";

function spawn(id: number, role: string, startedAt: string, endedAt: string | null): Spawn {
  return {
    id,
    run_id: 1,
    role,
    host: "worker-a",
    configured_model: "model-a",
    actual_model: "model-a",
    override_reason: null,
    attempt_no: 1,
    is_rework: false,
    status: endedAt === null ? "started" : "complete",
    turns: null,
    input_tokens: null,
    cache_create_tokens: null,
    cache_read_tokens: null,
    output_tokens: null,
    advisor_tokens: null,
    started_at: startedAt,
    ended_at: endedAt,
  };
}

function checkpoint(id: number, kind: Checkpoint["kind"], raisedAt: string, resolvedAt: string | null): Checkpoint {
  return {
    id,
    run_id: 1,
    seq_no: id,
    kind,
    status: resolvedAt === null ? "open" : "resolved",
    artifact_version_id: null,
    question: "Continue?",
    options: [],
    signals: [],
    decision_text: null,
    decided_source: null,
    raised_at: raisedAt,
    resolved_at: resolvedAt,
  };
}

function gate(id: number, name: string, createdAt: string, exitCode = 0): GateRun {
  return {
    id,
    run_id: 1,
    checkpoint_id: null,
    mode: "local",
    head_sha: "a".repeat(40),
    gate_name: name,
    exit_code: exitCode,
    duration_ms: 10,
    surfaces: [],
    created_at: createdAt,
  };
}

function verdict(id: number, decision: Verdict["decision"], createdAt: string): Verdict {
  return {
    id,
    run_id: 1,
    checkpoint_id: null,
    spawn_id: 1,
    review_mode: "build_diff",
    artifact_version_id: null,
    git_head_sha: null,
    diff_sha: null,
    decision,
    findings: [],
    created_at: createdAt,
  };
}

const empty: TimelineInput = { spawns: [], checkpoints: [], gate_runs: [], verdicts: [] };
const keys = (input: TimelineInput) => buildTimeline(input).map((e) => e.key);

describe("buildTimeline (AC-23(i))", () => {
  it("orders interleaved rows by each row's own timestamps", () => {
    const input: TimelineInput = {
      spawns: [spawn(1, "architect", "2026-12-21T10:00:00+00:00", "2026-12-21T10:30:00+00:00")],
      checkpoints: [checkpoint(5, "routine", "2026-12-21T10:10:00+00:00", "2026-12-21T10:40:00+00:00")],
      gate_runs: [gate(7, "GW", "2026-12-21T10:20:00+00:00", 1)],
      verdicts: [verdict(9, "APPROVED", "2026-12-21T10:35:00+00:00")],
    };
    expect(keys(input)).toEqual([
      "spawn:1:start",
      "checkpoint:5:start",
      "gate:7:start",
      "spawn:1:end",
      "verdict:9:start",
      "checkpoint:5:end",
    ]);
  });

  it("compares instants, not strings, across offsets", () => {
    // 10:00+05:00 is 05:00 UTC, before 09:00 UTC though its text sorts after.
    const input: TimelineInput = {
      ...empty,
      gate_runs: [gate(1, "late", "2026-12-21T09:00:00+00:00"), gate(2, "early", "2026-12-21T10:00:00+05:00")],
    };
    expect(keys(input)).toEqual(["gate:2:start", "gate:1:start"]);
  });

  it("breaks a tie on time by source, then by id, then start before end", () => {
    const t = "2026-12-21T12:00:00+00:00";
    const input: TimelineInput = {
      spawns: [spawn(4, "critic", t, t), spawn(2, "mage", t, null)],
      checkpoints: [checkpoint(3, "grill", t, null)],
      gate_runs: [gate(8, "G6", t), gate(6, "G1", t)],
      // Listed first, sorts last: verdicts come after every other source on a tie.
      verdicts: [verdict(1, "BLOCKED", t)],
    };
    expect(keys(input)).toEqual([
      "spawn:2:start",
      "spawn:4:start",
      "spawn:4:end",
      "checkpoint:3:start",
      "gate:6:start",
      "gate:8:start",
      "verdict:1:start",
    ]);
  });

  it("yields only the start event for a null end time", () => {
    const events = buildTimeline({
      ...empty,
      spawns: [spawn(1, "mage", "2026-12-21T10:00:00+00:00", null)],
      checkpoints: [checkpoint(2, "integration", "2026-12-21T10:05:00+00:00", null)],
    });
    expect(events.map((e) => [e.key, e.edge])).toEqual([
      ["spawn:1:start", "start"],
      ["checkpoint:2:start", "start"],
    ]);
  });

  it("carries each row's own label fields and leaves the inputs untouched", () => {
    const input: TimelineInput = {
      ...empty,
      gate_runs: [gate(2, "GW", "2026-12-21T11:00:00+00:00", 3)],
      verdicts: [verdict(1, "REVISE", "2026-12-21T10:00:00+00:00")],
    };
    const before = JSON.stringify(input);
    const events = buildTimeline(input);
    expect(events[0]).toMatchObject({ source: "verdict", decision: "REVISE" });
    expect(events[1]).toMatchObject({ source: "gate", gateName: "GW", exitCode: 3 });
    expect(JSON.stringify(input)).toBe(before);
  });
});
