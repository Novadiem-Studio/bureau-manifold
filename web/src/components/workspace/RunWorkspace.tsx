"use client";

import { useCallback, useMemo, useState } from "react";
import { getRun } from "../../lib/api/endpoints";
import type { Command, Run } from "../../lib/api/types";
import { WORKSPACE_POLL_MS } from "../../lib/config";
import { describeError } from "../../lib/errors";
import { buildTimeline } from "../../lib/timeline";
import { usePoll } from "../../lib/usePoll";
import { Skeleton } from "../ui/Skeleton";
import { ArtifactPanel } from "./ArtifactPanel";
import { CheckpointsPanel } from "./CheckpointsPanel";
import { EventTimeline } from "./EventTimeline";
import { Findings } from "./Findings";
import { GateResults } from "./GateResults";
import { SteeringChat } from "./SteeringChat";
import { TokenLedger } from "./TokenLedger";

interface RunWorkspaceProps {
  // The run picked on the board; null shows the empty state and polls nothing.
  slug: string | null;
  onGrillRevise: (slug: string) => void;
}

function RunHeader({ run }: { run: Run }) {
  const facts: [string, string | null][] = [
    ["Project", run.project_slug],
    ["Status", run.status],
    ["Workflow", run.workflow],
    ["Runtime", run.runtime],
    ["Full tilt", run.full_tilt ? "on" : "off"],
    ["Branch", run.branch],
    ["Head", run.head_sha],
    ["Issue", run.issue_number === null ? null : `#${run.issue_number}`],
    ["PR", run.pr_number === null ? null : `#${run.pr_number}`],
  ];
  return (
    <header className="flex flex-col gap-2">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="text-base font-semibold text-ink">{run.title}</h3>
        <span className="font-mono text-ink">{run.slug}</span>
        <span
          aria-label="Current phase"
          className="rounded-full border border-accent px-2 py-0.5 font-mono text-xs text-accent"
        >
          {run.phase}
        </span>
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 text-xs sm:grid-cols-[auto_1fr_auto_1fr]">
        {facts
          .filter(([, value]) => value !== null)
          .map(([label, value]) => (
            <div key={label} className="contents">
              <dt>{label}</dt>
              <dd className="break-all font-mono text-ink">{value}</dd>
            </div>
          ))}
        <dt>Updated</dt>
        <dd>
          <time dateTime={run.updated_at}>{new Date(run.updated_at).toLocaleString()}</time>
        </dd>
      </dl>
    </header>
  );
}

/** Zone 3: the selected run's detail, polled while it stays selected. */
export function RunWorkspace({ slug, onGrillRevise }: RunWorkspaceProps) {
  const { data, error, refresh } = usePoll((signal) => getRun(slug ?? "", signal), {
    intervalMs: WORKSPACE_POLL_MS,
    enabled: slug !== null,
    resetKey: slug,
  });
  // Steering messages this tab sent, per run slug. Lives here, above the per-run panels, so a
  // run's list is still there after looking at another run. Never persisted.
  const [sentBySlug, setSentBySlug] = useState<Readonly<Record<string, readonly string[]>>>({});
  const onSent = useCallback((runSlug: string, command: Command) => {
    setSentBySlug((prev) => ({ ...prev, [runSlug]: [...(prev[runSlug] ?? []), command.body_text] }));
  }, []);
  const timeline = useMemo(() => (data === null ? [] : buildTimeline(data)), [data]);

  if (slug === null) {
    return <p className="text-ink-muted">Select a run on the board to open its workspace.</p>;
  }

  const failure = error === null ? null : describeError(error);
  return (
    <section aria-label={`Run workspace for ${slug}`} className="flex flex-col gap-5 text-ink-muted">
      {failure !== null && (
        <div role="alert" className="flex flex-col items-start gap-1 text-danger">
          <p>
            Could not load the run. {failure.message}
            {data !== null && " Showing the last detail received."}
          </p>
          <button
            type="button"
            onClick={refresh}
            className="rounded-md border border-line px-3 py-1 text-sm text-ink"
          >
            Retry
          </button>
        </div>
      )}
      {data === null && error === null && <Skeleton label="Loading the run" lines={8} />}
      {data !== null && (
        <>
          <RunHeader run={data.run} />
          <CheckpointsPanel
            key={`checkpoints:${slug}`}
            slug={slug}
            detail={data}
            onRefresh={refresh}
            onGrillRevise={onGrillRevise}
          />
          <EventTimeline events={timeline} />
          <TokenLedger spawns={data.spawns} />
          <GateResults gateRuns={data.gate_runs} />
          <Findings verdicts={data.verdicts} />
          <ArtifactPanel key={`artifacts:${slug}`} slug={slug} artifacts={data.artifacts} />
        </>
      )}
      <SteeringChat
        key={`steering:${slug}`}
        slug={slug}
        sent={sentBySlug[slug] ?? []}
        onSent={onSent}
      />
    </section>
  );
}
