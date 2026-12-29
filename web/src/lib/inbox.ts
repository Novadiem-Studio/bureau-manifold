// The checkpoint inbox's bounded fan-out and its display order.
import { listCheckpoints, listRuns } from "./api/endpoints";
import type { Checkpoint, CheckpointKind, Run } from "./api/types";
import { INBOX_CONCURRENCY, INBOX_RUN_LIMIT } from "./config";

export interface InboxRow {
  run: Run;
  checkpoint: Checkpoint;
}

// Kinds listed here come first, in this order; every other kind follows them.
const KIND_PRIORITY: readonly CheckpointKind[] = ["external_action", "grill", "genuine_fork"];

function kindRank(kind: CheckpointKind): number {
  const rank = KIND_PRIORITY.indexOf(kind);
  return rank === -1 ? KIND_PRIORITY.length : rank;
}

/** Display order of fetched rows: kind priority, then oldest `raised_at` first. A new array. */
export function sortInboxRows(rows: readonly InboxRow[]): InboxRow[] {
  return [...rows].sort(
    (a, b) =>
      kindRank(a.checkpoint.kind) - kindRank(b.checkpoint.kind) ||
      Date.parse(a.checkpoint.raised_at) - Date.parse(b.checkpoint.raised_at),
  );
}

/** Runs `task` over `items` with at most `limit` in flight; results keep the items' order. */
async function mapBounded<T, R>(
  items: readonly T[],
  limit: number,
  task: (item: T) => Promise<R>,
): Promise<R[]> {
  const results = new Array<R>(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const index = next;
      next += 1;
      results[index] = await task(items[index]!);
    }
  };
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
  return results;
}

/**
 * One awaiting-human run list, then each run's open checkpoints, never more than
 * INBOX_RUN_LIMIT runs and INBOX_CONCURRENCY checkpoint requests in flight. Any failed request
 * fails the whole load.
 */
export async function loadInboxRows(signal: AbortSignal): Promise<InboxRow[]> {
  const { runs } = await listRuns({ status: "awaiting_human", limit: INBOX_RUN_LIMIT }, signal);
  const bounded = runs.slice(0, INBOX_RUN_LIMIT);
  const perRun = await mapBounded(bounded, INBOX_CONCURRENCY, async (run) => {
    const { checkpoints } = await listCheckpoints(run.slug, signal);
    return checkpoints.map((checkpoint) => ({ run, checkpoint }));
  });
  return sortInboxRows(perRun.flat());
}
