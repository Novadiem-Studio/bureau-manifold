"use client";

import { useState } from "react";
import { getTelemetry } from "../../lib/api/endpoints";
import { INBOX_POLL_MS } from "../../lib/config";
import { describeError } from "../../lib/errors";
import { loadInboxRows, type InboxRow } from "../../lib/inbox";
import { usePoll } from "../../lib/usePoll";
import { OptionButtons, type DecideResult } from "../checkpoints/OptionButtons";
import { RatificationView } from "../intake/RatificationView";
import { Skeleton } from "../ui/Skeleton";

interface CheckpointInboxProps {
  // Called after "Request Edits" on a grill checkpoint was applied: reopen that run's interview.
  onGrillRevise: (slug: string) => void;
}

interface InboxData {
  rows: InboxRow[];
  // queue.open_checkpoints from telemetry: every open checkpoint, not just the ones loaded here.
  openCount: number;
}

async function loadInbox(signal: AbortSignal): Promise<InboxData> {
  const [rows, telemetry] = await Promise.all([loadInboxRows(signal), getTelemetry(signal)]);
  return { rows, openCount: telemetry.queue.open_checkpoints };
}

const smallButton = "rounded-md border border-line px-3 py-1 text-sm text-ink";

/** Open checkpoints across awaiting-human runs, most urgent kind first. */
export function CheckpointInbox({ onGrillRevise }: CheckpointInboxProps) {
  const { data, error, refresh } = usePoll(loadInbox, { intervalMs: INBOX_POLL_MS });
  // Held here, not in a row: the refresh after a decision drops the decided row.
  const [reviewSlug, setReviewSlug] = useState<string | null>(null);
  // `pending` while the reload that follows the decide is still to land: the notice outlives that
  // load (which drops the row) and clears on the next successful one.
  const [notice, setNotice] = useState<{ text: string; pending: boolean } | null>(null);
  const [seenData, setSeenData] = useState(data);
  if (seenData !== data) {
    setSeenData(data);
    if (data !== null && notice !== null) {
      setNotice(notice.pending ? { ...notice, pending: false } : null);
    }
  }

  const afterDecide = (slug: string, result: DecideResult) => {
    setNotice(result.applied ? null : { text: `Already decided elsewhere: ${slug}`, pending: true });
    // Supersedes any load in flight, so the next result is the post-decide one.
    refresh();
  };

  const onReviewDecided = (slug: string) => (optionKey: string, result: DecideResult) => {
    afterDecide(slug, result);
    // Only an applied revise on the grill reopens the interview; RatificationView shows only grills.
    if (result.applied && optionKey === "revise") {
      setReviewSlug(null);
      onGrillRevise(slug);
    }
  };

  const failure = error === null ? null : describeError(error);

  return (
    <section aria-label="Checkpoint inbox" className="flex flex-col gap-3">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-ink">Checkpoint inbox</h3>
        {data !== null && (
          <p className="text-xs text-ink-muted">
            {data.rows.length} shown of {data.openCount} open
          </p>
        )}
      </div>
      {failure !== null && (
        <div role="alert" className="flex flex-col items-start gap-1 text-danger">
          <p>
            Could not load the inbox. {failure.message}
            {data !== null && " Showing the last list received."}
          </p>
          <button type="button" onClick={refresh} className={smallButton}>
            Retry inbox
          </button>
        </div>
      )}
      {notice !== null && (
        <div className="flex items-baseline gap-2">
          <p role="status" className="text-warn">
            {notice.text}
          </p>
          <button type="button" onClick={() => setNotice(null)} className={smallButton}>
            Dismiss
          </button>
        </div>
      )}
      {reviewSlug !== null && (
        <div
          aria-label={`Spec review for ${reviewSlug}`}
          role="region"
          className="rounded-md border border-accent p-3"
        >
          <RatificationView
            key={reviewSlug}
            runSlug={reviewSlug}
            onDecided={onReviewDecided(reviewSlug)}
            onClose={() => setReviewSlug(null)}
          />
        </div>
      )}
      {data === null && error === null && <Skeleton label="Loading checkpoints" lines={4} />}
      {data !== null && data.rows.length === 0 && (
        <p className="text-ink-muted">No open checkpoints</p>
      )}
      {data !== null && data.rows.length > 0 && (
        <ul aria-label="Open checkpoints" className="flex flex-col gap-2">
          {data.rows.map(({ run, checkpoint }) => (
            <li
              key={checkpoint.id}
              aria-label={`${checkpoint.kind} checkpoint on ${run.slug}`}
              className="flex flex-col gap-2 rounded-md border border-line bg-panel-raised p-3"
            >
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="font-mono text-ink">{run.slug}</span>
                <span className="text-ink">{run.title}</span>
                <span className="rounded border border-line px-1 font-mono text-xs">
                  {checkpoint.kind}
                </span>
              </div>
              <p className="whitespace-pre-wrap break-words text-ink">{checkpoint.question}</p>
              {checkpoint.kind === "grill" ? (
                <div>
                  <button
                    type="button"
                    onClick={() => setReviewSlug(run.slug)}
                    className={smallButton}
                  >
                    Review spec
                  </button>
                </div>
              ) : (
                <OptionButtons
                  checkpoint={checkpoint}
                  onDecided={(_optionKey, result) => afterDecide(run.slug, result)}
                  onRefresh={refresh}
                />
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
