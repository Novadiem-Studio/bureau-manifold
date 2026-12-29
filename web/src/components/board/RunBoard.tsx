"use client";

import { listRuns } from "../../lib/api/endpoints";
import type { Run, RunStatus } from "../../lib/api/types";
import {
  BOARD_COLUMNS,
  BOARD_LIMITS,
  boardColumn,
  canResumeInterview,
  type BoardColumnId,
} from "../../lib/board";
import { BOARD_POLL_MS } from "../../lib/config";
import { describeError } from "../../lib/errors";
import { INTERVIEW_PHASE } from "../../lib/runPhases";
import { usePoll } from "../../lib/usePoll";
import { Skeleton } from "../ui/Skeleton";

interface RunBoardProps {
  selectedSlug: string | null;
  onSelect: (slug: string) => void;
  onResumeInterview: (slug: string) => void;
}

interface StatusList {
  status: RunStatus;
  runs: Run[];
  // The API returned as many runs as asked for, so there may be more.
  full: boolean;
}

const STATUSES = Object.keys(BOARD_LIMITS) as RunStatus[];
const COLUMN_IDS = Object.keys(BOARD_COLUMNS) as BoardColumnId[];

function loadBoard(signal: AbortSignal): Promise<StatusList[]> {
  return Promise.all(
    STATUSES.map(async (status) => {
      const limit = BOARD_LIMITS[status];
      const { runs } = await listRuns({ status, limit }, signal);
      return { status, runs, full: runs.length >= limit };
    }),
  );
}

interface Column {
  id: BoardColumnId;
  cards: { run: Run; badge: string | null }[];
  full: boolean;
}

function toColumns(lists: readonly StatusList[]): Column[] {
  const columns = new Map<BoardColumnId, Column>(
    COLUMN_IDS.map((id) => [id, { id, cards: [], full: false }]),
  );
  // A run whose status changed between two list calls can come back twice; show it once.
  const seen = new Set<string>();
  for (const list of lists) {
    for (const run of list.runs) {
      if (!seen.has(run.slug)) {
        seen.add(run.slug);
        const { column, badge } = boardColumn(run);
        columns.get(column)!.cards.push({ run, badge });
      }
    }
    if (list.full) {
      // A capped list may hide runs for every column its status feeds (awaiting_human feeds two).
      for (const phase of [INTERVIEW_PHASE, ""]) {
        columns.get(boardColumn({ status: list.status, phase }).column)!.full = true;
      }
    }
  }
  return COLUMN_IDS.map((id) => columns.get(id)!);
}

/** Every run in seven bounded status lists, in three columns. */
export function RunBoard({ selectedSlug, onSelect, onResumeInterview }: RunBoardProps) {
  const { data, error, refresh } = usePoll(loadBoard, { intervalMs: BOARD_POLL_MS });

  const failure = error === null ? null : describeError(error);
  const columns = data === null ? null : toColumns(data);
  const empty = columns !== null && columns.every((c) => c.cards.length === 0);

  return (
    <section aria-label="Run board" className="flex flex-col gap-3">
      <h3 className="text-sm font-semibold text-ink">Run board</h3>
      {failure !== null && (
        <div role="alert" className="flex flex-col items-start gap-1 text-danger">
          <p>
            Could not load the board. {failure.message}
            {data !== null && " Showing the last board received."}
          </p>
          <button
            type="button"
            onClick={refresh}
            className="rounded-md border border-line px-3 py-1 text-sm text-ink"
          >
            Retry board
          </button>
        </div>
      )}
      {data === null && error === null && <Skeleton label="Loading runs" lines={4} />}
      {empty && <p className="text-ink-muted">No runs yet</p>}
      {columns !== null && !empty && (
        <div className="grid gap-3 md:grid-cols-3">
          {columns.map((column) => (
            <section
              key={column.id}
              aria-label={BOARD_COLUMNS[column.id]}
              className="flex flex-col gap-2"
            >
              <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
                {BOARD_COLUMNS[column.id]}
                {column.full && (
                  <span className="ml-1 font-normal normal-case">
                    (showing {column.cards.length})
                  </span>
                )}
              </h4>
              <ul className="flex flex-col gap-2">
                {column.cards.map(({ run, badge }) => (
                  <li
                    key={run.slug}
                    aria-label={`Run ${run.slug}`}
                    className={`flex flex-col gap-2 rounded-md border bg-panel-raised p-2 ${
                      run.slug === selectedSlug ? "border-accent ring-1 ring-accent" : "border-line"
                    }`}
                  >
                    <button
                      type="button"
                      aria-pressed={run.slug === selectedSlug}
                      onClick={() => onSelect(run.slug)}
                      className="flex flex-col items-start gap-1 text-left aria-pressed:text-accent"
                    >
                      <span className="font-mono text-ink">{run.slug}</span>
                      <span className="text-ink">{run.title}</span>
                    </button>
                    <dl className="grid grid-cols-[auto_1fr] gap-x-2 text-xs">
                      <dt>Status</dt>
                      <dd className="font-mono">
                        {run.status}
                        {badge !== null && (
                          <span className="ml-1 rounded border border-line px-1">{badge}</span>
                        )}
                      </dd>
                      <dt>Phase</dt>
                      <dd className="font-mono">{run.phase}</dd>
                      <dt>Workflow</dt>
                      <dd className="font-mono">{run.workflow}</dd>
                      <dt>Updated</dt>
                      <dd>
                        <time dateTime={run.updated_at}>
                          {new Date(run.updated_at).toLocaleString()}
                        </time>
                      </dd>
                      {run.pr_number !== null && (
                        <>
                          <dt>PR</dt>
                          <dd className="font-mono">#{run.pr_number}</dd>
                        </>
                      )}
                    </dl>
                    {canResumeInterview(run) && (
                      <div>
                        <button
                          type="button"
                          onClick={() => onResumeInterview(run.slug)}
                          className="rounded-md border border-accent px-3 py-1 text-sm text-accent"
                        >
                          Resume interview
                        </button>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </section>
  );
}
