"use client";

import { useEffect, useId, useRef, useState } from "react";
import { getArtifact, getRun } from "../../lib/api/endpoints";
import type { Artifact, Checkpoint, RunDecision, RunDetail } from "../../lib/api/types";
import { describeError } from "../../lib/errors";
import { OptionButtons, type DecideResult } from "../checkpoints/OptionButtons";
import { Skeleton } from "../ui/Skeleton";
import { SpecMarkdown } from "./SpecMarkdown";

export interface RatificationData {
  spec: Artifact;
  checkpoint: Checkpoint;
  decisions: RunDecision[];
}

interface RatificationViewProps {
  runSlug: string;
  // The finish response's spec and checkpoint plus the latest decisions; skips the loads.
  preloaded?: RatificationData;
  // The run as the caller just read it: the first load uses it instead of reading it again.
  runDetail?: RunDetail;
  onDecided: (optionKey: string, result: DecideResult) => void;
  onClose?: () => void;
  /**
   * Called when a load finds no open grill checkpoint, with the run as just read, so a parent
   * can follow the run's phase (back to the interview form, for one). The empty state shows
   * unless the parent moves on.
   */
  onNoOpenGrill?: (detail: RunDetail) => void;
}

type LoadState =
  | { status: "loading" }
  | { status: "empty" }
  | { status: "error"; message: string }
  | { status: "ready"; data: RatificationData };

class SpecMissingError extends Error {}

/** The open grill checkpoint with the highest seq_no, or null. */
function openGrill(detail: RunDetail): Checkpoint | null {
  let best: Checkpoint | null = null;
  for (const cp of detail.checkpoints) {
    if (cp.kind === "grill" && cp.status === "open" && (best === null || cp.seq_no > best.seq_no)) {
      best = cp;
    }
  }
  return best;
}

type Loaded = { kind: "ready"; data: RatificationData } | { kind: "none"; detail: RunDetail };

async function loadRatification(
  slug: string,
  signal: AbortSignal,
  known: RunDetail | undefined,
): Promise<Loaded> {
  const detail = known ?? (await getRun(slug, signal));
  const checkpoint = openGrill(detail);
  if (checkpoint === null) {
    return { kind: "none", detail };
  }
  // The exact version the checkpoint points at; never the latest spec as a stand-in.
  const listed = detail.artifacts.find((a) => a.id === checkpoint.artifact_version_id);
  if (listed === undefined) {
    throw new SpecMissingError();
  }
  const { artifact } = await getArtifact(slug, "spec", "spec.md", listed.version_no, signal);
  return { kind: "ready", data: { spec: artifact, checkpoint, decisions: detail.decisions } };
}

/** Written spec ratification: decisions, the rendered spec and the checkpoint's own options. */
export function RatificationView({
  runSlug,
  preloaded,
  runDetail,
  onDecided,
  onClose,
  onNoOpenGrill,
}: RatificationViewProps) {
  const [load, setLoad] = useState<LoadState>(
    preloaded ? { status: "ready", data: preloaded } : { status: "loading" },
  );
  const [buildQueued, setBuildQueued] = useState(false);
  const headingId = useId();
  // Used by the first load only; Retry and Refresh read the run again.
  const knownDetail = useRef(runDetail);
  // The latest callback, read when a load lands, so a new parent closure never restarts a load.
  const onNoOpenGrillRef = useRef(onNoOpenGrill);
  useEffect(() => {
    onNoOpenGrillRef.current = onNoOpenGrill;
  }, [onNoOpenGrill]);

  const needsLoad = load.status === "loading";
  useEffect(() => {
    if (!needsLoad) {
      return;
    }
    const controller = new AbortController();
    const known = knownDetail.current;
    knownDetail.current = undefined;
    loadRatification(runSlug, controller.signal, known).then(
      (loaded) => {
        if (loaded.kind === "ready") {
          setLoad({ status: "ready", data: loaded.data });
          return;
        }
        setLoad({ status: "empty" });
        onNoOpenGrillRef.current?.(loaded.detail);
      },
      (err: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        const message =
          err instanceof SpecMissingError
            ? "The spec version this checkpoint points at was not found."
            : describeError(err).message;
        setLoad({ status: "error", message });
      },
    );
    return () => controller.abort();
  }, [needsLoad, runSlug]);

  const reload = () => {
    setBuildQueued(false);
    setLoad({ status: "loading" });
  };

  const handleDecided = (optionKey: string, result: DecideResult) => {
    if (result.applied && optionKey === "approve") {
      setBuildQueued(true);
    }
    onDecided(optionKey, result);
  };

  const closeButton = onClose && (
    <button
      type="button"
      onClick={onClose}
      className="rounded-md border border-line px-3 py-1 text-sm text-ink"
    >
      Close
    </button>
  );

  if (load.status === "loading") {
    return <Skeleton label="Loading the written spec" lines={6} />;
  }
  if (load.status === "error") {
    return (
      <div className="flex flex-col items-start gap-2">
        <p role="alert" className="text-danger">
          Could not load the written spec. {load.message}
        </p>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={reload}
            className="rounded-md border border-line px-3 py-1 text-sm text-ink"
          >
            Retry
          </button>
          {closeButton}
        </div>
      </div>
    );
  }
  if (load.status === "empty") {
    return (
      <div className="flex flex-col items-start gap-2">
        <p className="text-ink-muted">This run has no written spec waiting for ratification.</p>
        {closeButton}
      </div>
    );
  }

  const { spec, checkpoint, decisions } = load.data;
  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-4">
      <h3 id={headingId} className="text-base font-semibold text-ink">
        Written spec v{spec.version_no}
      </h3>
      <div>
        <h4 className="text-sm font-semibold text-ink-muted">Decisions</h4>
        {decisions.length === 0 ? (
          <p className="text-ink-muted">No decisions recorded.</p>
        ) : (
          <ul aria-label="Decisions" className="mt-1 flex flex-col gap-1 font-mono text-xs">
            {decisions.map((d) => (
              <li key={d.key} className="whitespace-pre-wrap break-words text-ink">
                {d.key} -&gt; {d.value}
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="rounded-md border border-line p-3">
        <SpecMarkdown source={spec.content_text ?? ""} />
      </div>
      <p className="text-ink">{checkpoint.question}</p>
      <OptionButtons
        key={checkpoint.id}
        checkpoint={checkpoint}
        onDecided={handleDecided}
        onRefresh={reload}
      />
      {buildQueued && (
        <p role="status" className="text-ok">
          Build queued
        </p>
      )}
      {closeButton && <div>{closeButton}</div>}
    </section>
  );
}
