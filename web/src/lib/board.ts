// Run board columns. Pure: which column a run sits in follows from its status and phase alone.
import type { Run, RunStatus } from "./api/types";
import { BOARD_ACTIVE_LIMIT, BOARD_TERMINAL_LIMIT } from "./config";
import { INTERVIEW_PHASE } from "./runPhases";

export type BoardColumnId = "queued" | "running" | "awaiting";

// Insertion order is the left-to-right column order.
export const BOARD_COLUMNS: Readonly<Record<BoardColumnId, string>> = {
  queued: "Queued / Interviewing",
  running: "Running",
  awaiting: "Awaiting Human / Complete",
};

export interface BoardPlacement {
  column: BoardColumnId;
  // Shown on the card next to its status when the column alone does not say it.
  badge: string | null;
}

export function boardColumn(run: Pick<Run, "status" | "phase">): BoardPlacement {
  const status: RunStatus = run.status;
  switch (status) {
    case "queued":
      return { column: "queued", badge: null };
    case "awaiting_human":
      return run.phase === INTERVIEW_PHASE
        ? { column: "queued", badge: null }
        : { column: "awaiting", badge: null };
    case "running":
      return { column: "running", badge: null };
    case "paused":
      return { column: "awaiting", badge: "paused" };
    case "complete":
    case "failed":
    case "cancelled":
      return { column: "awaiting", badge: status };
    default: {
      const unreachable: never = status;
      throw new Error(`unknown run status: ${String(unreachable)}`);
    }
  }
}

// One list request per status, in this order; a Record so a new RunStatus fails typecheck here.
export const BOARD_LIMITS: Readonly<Record<RunStatus, number>> = {
  queued: BOARD_ACTIVE_LIMIT,
  running: BOARD_ACTIVE_LIMIT,
  awaiting_human: BOARD_ACTIVE_LIMIT,
  paused: BOARD_ACTIVE_LIMIT,
  complete: BOARD_TERMINAL_LIMIT,
  failed: BOARD_TERMINAL_LIMIT,
  cancelled: BOARD_TERMINAL_LIMIT,
};

/** True when a run can go back to the interview form. */
export function canResumeInterview(run: Pick<Run, "status" | "phase">): boolean {
  return run.status === "awaiting_human" && run.phase === INTERVIEW_PHASE;
}
