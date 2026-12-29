// The run workspace's event timeline. Pure: it only orders rows the API returned, by each row's
// own timestamps. The API keeps no phase history, so there are no phase events here.
import type {
  CheckpointKind,
  GateRun,
  RunDetail,
  Spawn,
  Verdict,
  VerdictDecision,
} from "./api/types";

// Which list an event came from. Not a checkpoint's own `kind`, which an event carries separately.
export type TimelineSource = "spawn" | "checkpoint" | "gate" | "verdict";

// Ties on time are broken by source in this order, then by row id, then start before end.
export const TIMELINE_SOURCE_ORDER: readonly TimelineSource[] = [
  "spawn",
  "checkpoint",
  "gate",
  "verdict",
];

export type TimelineEdge = "start" | "end";

interface EventBase {
  // Unique within one list: `${source}:${id}:${edge}`.
  key: string;
  id: number;
  at: string;
}

export type TimelineEvent =
  | (EventBase & { source: "spawn"; edge: TimelineEdge; role: Spawn["role"] })
  | (EventBase & { source: "checkpoint"; edge: TimelineEdge; checkpointKind: CheckpointKind })
  | (EventBase & {
      source: "gate";
      edge: "start";
      gateName: GateRun["gate_name"];
      exitCode: GateRun["exit_code"];
    })
  | (EventBase & { source: "verdict"; edge: "start"; decision: VerdictDecision });

export type TimelineInput = Pick<RunDetail, "spawns" | "checkpoints" | "gate_runs"> & {
  verdicts: readonly Pick<Verdict, "id" | "created_at" | "decision">[];
};

function compareEvents(a: TimelineEvent, b: TimelineEvent): number {
  const byTime = Date.parse(a.at) - Date.parse(b.at);
  if (byTime !== 0) {
    return byTime;
  }
  const bySource = TIMELINE_SOURCE_ORDER.indexOf(a.source) - TIMELINE_SOURCE_ORDER.indexOf(b.source);
  if (bySource !== 0) {
    return bySource;
  }
  if (a.id !== b.id) {
    return a.id - b.id;
  }
  return a.edge === b.edge ? 0 : a.edge === "start" ? -1 : 1;
}

/**
 * Every spawn start and end, checkpoint raise and resolve, gate run and verdict, as one list in
 * time order. A null end time (a spawn still running, an open checkpoint) yields only the start.
 */
export function buildTimeline(input: TimelineInput): TimelineEvent[] {
  const events: TimelineEvent[] = [];
  for (const s of input.spawns) {
    const base = { source: "spawn" as const, id: s.id, role: s.role };
    events.push({ ...base, key: `spawn:${s.id}:start`, edge: "start", at: s.started_at });
    if (s.ended_at !== null) {
      events.push({ ...base, key: `spawn:${s.id}:end`, edge: "end", at: s.ended_at });
    }
  }
  for (const c of input.checkpoints) {
    const base = { source: "checkpoint" as const, id: c.id, checkpointKind: c.kind };
    events.push({ ...base, key: `checkpoint:${c.id}:start`, edge: "start", at: c.raised_at });
    if (c.resolved_at !== null) {
      events.push({ ...base, key: `checkpoint:${c.id}:end`, edge: "end", at: c.resolved_at });
    }
  }
  for (const g of input.gate_runs) {
    events.push({
      key: `gate:${g.id}:start`,
      source: "gate",
      edge: "start",
      id: g.id,
      at: g.created_at,
      gateName: g.gate_name,
      exitCode: g.exit_code,
    });
  }
  for (const v of input.verdicts) {
    events.push({
      key: `verdict:${v.id}:start`,
      source: "verdict",
      edge: "start",
      id: v.id,
      at: v.created_at,
      decision: v.decision,
    });
  }
  return events.sort(compareEvents);
}
