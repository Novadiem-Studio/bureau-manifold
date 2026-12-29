"use client";

import { useCallback, useEffect, type ReactNode } from "react";
import { getRun } from "../../lib/api/endpoints";
import type { Run, RunDecision, RunDetail } from "../../lib/api/types";
import { VOICE_POLL_DEADLINE_MS, VOICE_POLL_MS } from "../../lib/config";
import { describeError } from "../../lib/errors";
import { usePoll } from "../../lib/usePoll";

// The run phase while sections are collected (src/bureau/rules/interview.py). The voice agent's
// interview_finish moves the run on to spec_ratification.
const INTERVIEW_PHASE = "interview";
const STOPPED_STATUSES: readonly string[] = ["cancelled", "failed"];

export type WidgetState = "loading" | "ready" | "error";

/** Nothing left to poll for: the run left the interview, or it was cancelled or failed. */
function voiceDone(detail: RunDetail): boolean {
  return detail.run.phase !== INTERVIEW_PHASE || STOPPED_STATUSES.includes(detail.run.status);
}

interface VoiceInterviewProps {
  open: boolean;
  agentId: string;
  // The run interview_start created, and the decisions it came back with.
  run: Run;
  initialDecisions: RunDecision[];
  widget: WidgetState;
  onRetryWidget: () => void;
  // Leaves voice for the text form on the same run. The caller rereads the run first, since the
  // agent may have saved more (or finished) since the last poll.
  onFinishByText: () => void;
  // The shared written-spec ratification for this run, given the run as just read.
  renderRatification: (detail: RunDetail) => ReactNode;
  // Nothing is left to do here (the run was cancelled or failed): the next close resets the drawer.
  onEnded: () => void;
}

const secondaryButton =
  "rounded-md border border-line px-3 py-2 text-sm text-ink disabled:opacity-50";

/**
 * The voice half of the interview drawer. The ElevenLabs agent writes the spec sections through
 * MCP; this view only watches the run until the agent finishes, then hands over to the same
 * written ratification as the text path. Nothing here decides a checkpoint or creates a run.
 */
export function VoiceInterview({
  open,
  agentId,
  run,
  initialDecisions,
  widget,
  onRetryWidget,
  onFinishByText,
  renderRatification,
  onEnded,
}: VoiceInterviewProps) {
  const slug = run.slug;
  const load = useCallback((signal: AbortSignal) => getRun(slug, signal), [slug]);
  // Polls only while the drawer is open; stops for good once the run is past the interview.
  const poll = usePoll(load, {
    intervalMs: VOICE_POLL_MS,
    deadlineMs: VOICE_POLL_DEADLINE_MS,
    stopWhen: voiceDone,
    resetKey: slug,
    enabled: open,
  });
  const detail = poll.data;
  // Checked before the phase: a cancelled or failed run carries a phase of the same name.
  const stopped = detail !== null && STOPPED_STATUSES.includes(detail.run.status);

  useEffect(() => {
    if (stopped) {
      onEnded();
    }
  }, [stopped, onEnded]);

  if (detail !== null && stopped) {
    return (
      <p role="status" className="text-ink-muted">
        Run <span className="font-mono text-ink">{slug}</span> has status{" "}
        <span className="font-mono">{detail.run.status}</span>, so the voice interview has stopped.
      </p>
    );
  }
  // At spec_ratification (or past it, decided elsewhere) the shared view takes over: it shows the
  // written spec, or its own empty state when no grill is open. The widget is not rendered from
  // here on, which ends the voice session.
  if (detail !== null && detail.run.phase !== INTERVIEW_PHASE) {
    return renderRatification(detail);
  }

  const decisions = detail?.decisions ?? initialDecisions;
  // Only what the agent needs to address this run. Never a bearer or any other credential.
  const dynamicVariables = JSON.stringify({
    run_slug: slug,
    project_slug: run.project_slug,
    run_title: run.title,
  });

  return (
    <div className="flex flex-col gap-4">
      <p className="text-ink-muted">
        Voice interview for run <span className="font-mono text-ink">{slug}</span>. Talk the spec
        through with the agent; the sections it saves show up below. When it finishes, the written
        spec appears here for you to ratify.
      </p>
      {widget === "loading" && (
        <p role="status" className="text-ink-muted">
          Loading the voice widget...
        </p>
      )}
      {widget === "error" && (
        <div className="flex flex-col items-start gap-2">
          <p role="alert" className="text-danger">
            The voice widget did not load. Try again, or finish by text.
          </p>
          <button type="button" onClick={onRetryWidget} className={secondaryButton}>
            Retry voice widget
          </button>
        </div>
      )}
      {/* Rendered only while the drawer is open: closing it ends the call, so no minutes run unseen. */}
      {widget === "ready" && open && (
        <elevenlabs-convai agent-id={agentId} dynamic-variables={dynamicVariables} />
      )}
      <section aria-label="Captured so far" className="rounded-md border border-line p-3">
        <h4 className="text-sm font-semibold text-ink-muted">Captured so far</h4>
        {decisions.length === 0 ? (
          <p className="mt-1 text-ink-muted">Nothing captured yet.</p>
        ) : (
          <ul aria-label="Captured decisions" className="mt-1 flex flex-col gap-1 font-mono text-xs">
            {decisions.map((d) => (
              <li key={d.key} className="whitespace-pre-wrap break-words text-ink">
                {d.key} -&gt; {d.value}
              </li>
            ))}
          </ul>
        )}
      </section>
      {poll.expired ? (
        <div className="flex flex-col items-start gap-2">
          <p className="text-ink-muted">
            Stopped checking for the written spec after a long wait.
          </p>
          <button type="button" onClick={poll.refresh} className={secondaryButton}>
            Check again
          </button>
        </div>
      ) : (
        poll.error !== null && (
          <p role="alert" className="text-danger">
            Could not check the run. {describeError(poll.error).message} Still trying.
          </p>
        )
      )}
      <div>
        <button
          type="button"
          onClick={onFinishByText}
          className={secondaryButton}
        >
          Finish by text
        </button>
      </div>
    </div>
  );
}
