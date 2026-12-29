"use client";

import { useState } from "react";
import type { Checkpoint, RunDetail } from "../../lib/api/types";
import { OptionButtons, type DecideResult } from "../checkpoints/OptionButtons";
import { RatificationView } from "../intake/RatificationView";

interface CheckpointsPanelProps {
  slug: string;
  detail: RunDetail;
  // Reload the run: after a decide, or from OptionButtons' Refresh.
  onRefresh: () => void;
  // The Console callback the inbox uses: an applied "Request Edits" reopens the run's interview.
  onGrillRevise: (slug: string) => void;
}

const smallButton = "rounded-md border border-line px-3 py-1 text-sm text-ink";

function Resolution({ checkpoint }: { checkpoint: Checkpoint }) {
  if (checkpoint.status === "open") {
    return null;
  }
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-2 text-xs">
      <dt>Decision</dt>
      <dd className="whitespace-pre-wrap break-words font-mono text-ink">
        {checkpoint.decision_text ?? "n/a"}
      </dd>
      <dt>Decided by</dt>
      <dd className="font-mono">{checkpoint.decided_source ?? "n/a"}</dd>
      {checkpoint.resolved_at !== null && (
        <>
          <dt>Resolved</dt>
          <dd>
            <time dateTime={checkpoint.resolved_at}>
              {new Date(checkpoint.resolved_at).toLocaleString()}
            </time>
          </dd>
        </>
      )}
    </dl>
  );
}

/**
 * Every checkpoint on the run. An open grill only offers "Review spec", which opens the written
 * spec with its options; any other open kind decides inline, a `revise` option included.
 */
export function CheckpointsPanel({ slug, detail, onRefresh, onGrillRevise }: CheckpointsPanelProps) {
  // The panel is remounted per run, so this never carries over to another run.
  const [reviewing, setReviewing] = useState(false);

  const onInlineDecided = (_optionKey: string, result: DecideResult) => {
    // A decide someone else beat keeps OptionButtons' "Already decided" and its Refresh.
    if (result.applied) {
      onRefresh();
    }
  };

  const onReviewDecided = (optionKey: string, result: DecideResult) => {
    if (result.applied) {
      onRefresh();
    }
    // RatificationView shows only grills, so this is the grill's Request Edits.
    if (result.applied && optionKey === "revise") {
      setReviewing(false);
      onGrillRevise(slug);
    }
  };

  return (
    <section aria-label="Run checkpoints" className="flex flex-col gap-2">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">Checkpoints</h4>
      {reviewing && (
        <div
          role="region"
          aria-label={`Spec review for ${slug}`}
          className="rounded-md border border-accent p-3"
        >
          <RatificationView
            runSlug={slug}
            runDetail={detail}
            onDecided={onReviewDecided}
            onClose={() => setReviewing(false)}
          />
        </div>
      )}
      {detail.checkpoints.length === 0 ? (
        <p className="text-ink-muted">No checkpoints yet</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {detail.checkpoints.map((checkpoint) => (
            <li
              key={checkpoint.id}
              aria-label={`${checkpoint.kind} checkpoint ${checkpoint.seq_no}`}
              className="flex flex-col gap-2 rounded-md border border-line bg-panel-raised p-3"
            >
              <div className="flex flex-wrap items-baseline gap-x-2 text-xs">
                <span className="rounded border border-line px-1 font-mono">{checkpoint.kind}</span>
                <span className="font-mono">{checkpoint.status}</span>
                <time dateTime={checkpoint.raised_at}>
                  {new Date(checkpoint.raised_at).toLocaleString()}
                </time>
              </div>
              <p className="whitespace-pre-wrap break-words text-ink">{checkpoint.question}</p>
              <Resolution checkpoint={checkpoint} />
              {checkpoint.status === "open" &&
                (checkpoint.kind === "grill" ? (
                  <div>
                    <button
                      type="button"
                      onClick={() => setReviewing(true)}
                      className={smallButton}
                    >
                      Review spec
                    </button>
                  </div>
                ) : (
                  <OptionButtons
                    key={checkpoint.id}
                    checkpoint={checkpoint}
                    onDecided={onInlineDecided}
                    onRefresh={onRefresh}
                  />
                ))}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
