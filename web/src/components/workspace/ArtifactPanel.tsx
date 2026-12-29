"use client";

import { useState } from "react";
import { ApiError } from "../../lib/api/client";
import { getArtifact, getArtifactDiff } from "../../lib/api/endpoints";
import type { Artifact, ArtifactKind } from "../../lib/api/types";
import { WORKSPACE_POLL_MS } from "../../lib/config";
import { describeError } from "../../lib/errors";
import { usePoll } from "../../lib/usePoll";
import { SpecMarkdown } from "../intake/SpecMarkdown";
import { Skeleton } from "../ui/Skeleton";

export interface ArtifactGroup {
  key: string;
  kind: ArtifactKind;
  name: string;
  // Every listed version_no, lowest first.
  versions: number[];
}

/** The run's artifacts grouped by (kind, name), in the order the API first lists each pair. */
export function groupArtifacts(artifacts: readonly Artifact[]): ArtifactGroup[] {
  const groups = new Map<string, ArtifactGroup>();
  for (const a of artifacts) {
    const key = `${a.kind}/${a.name}`;
    let group = groups.get(key);
    if (group === undefined) {
      group = { key, kind: a.kind, name: a.name, versions: [] };
      groups.set(key, group);
    }
    if (!group.versions.includes(a.version_no)) {
      group.versions.push(a.version_no);
    }
  }
  for (const group of groups.values()) {
    group.versions.sort((x, y) => x - y);
  }
  return [...groups.values()];
}

export type DiffLineKind = "header" | "hunk" | "added" | "removed" | "context";

/**
 * Styles each line of the API's unified_diff by its prefix; no diffing happens here. Lines before
 * the first hunk are the file header. Inside hunks only the first character counts, so a removed
 * "--" Markdown rule or an added "++" line keeps its change style. The API diffs one artifact,
 * so there is one file header.
 */
export function classifyDiffLines(lines: readonly string[]): DiffLineKind[] {
  let inHunk = false;
  return lines.map((line) => {
    if (line.startsWith("@@")) {
      inHunk = true;
      return "hunk";
    }
    if (!inHunk) {
      return "header";
    }
    if (line.startsWith("+")) {
      return "added";
    }
    if (line.startsWith("-")) {
      return "removed";
    }
    return "context";
  });
}

const LINE_CLASS: Readonly<Record<DiffLineKind, string>> = {
  header: "text-ink-muted",
  hunk: "text-accent",
  added: "bg-ok/10 text-ok",
  removed: "bg-danger/10 text-danger",
  context: "text-ink",
};

const smallButton = "rounded-md border border-line px-3 py-1 text-sm text-ink";
// A one-shot load: stop after the first answer. A refusal the API would repeat (see below) is an
// answer too; other failures (5xx, network) retry on the poll's backoff. A 401 is not a refusal:
// it clears the token, and the next saved token loads again.
const REFUSED_STATUSES: ReadonlySet<number> = new Set([400, 403, 404, 409, 422]);

type Settled<T> = { ok: true; value: T } | { ok: false; error: ApiError };

async function settleRefusal<T>(load: Promise<T>): Promise<Settled<T>> {
  try {
    return { ok: true, value: await load };
  } catch (err: unknown) {
    if (err instanceof ApiError && REFUSED_STATUSES.has(err.status)) {
      return { ok: false, error: err };
    }
    throw err;
  }
}
const once = () => true;

interface ArtifactTarget {
  slug: string;
  kind: ArtifactKind;
  name: string;
}

function LoadError({ what, error, onRetry }: { what: string; error: unknown; onRetry: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-1 text-danger">
      <p>
        Could not load the {what}. {describeError(error).message}
      </p>
      <button type="button" onClick={onRetry} className={smallButton}>
        Retry
      </button>
    </div>
  );
}

function DiffView({ slug, kind, name, from, to }: ArtifactTarget & { from: number; to: number }) {
  const { data: settled, error, refresh } = usePoll(
    (signal) => settleRefusal(getArtifactDiff(slug, kind, name, from, to, signal)),
    { intervalMs: WORKSPACE_POLL_MS, stopWhen: once },
  );
  if (settled !== null && !settled.ok) {
    return <LoadError what="diff" error={settled.error} onRetry={refresh} />;
  }
  if (settled === null && error !== null) {
    return <LoadError what="diff" error={error} onRetry={refresh} />;
  }
  if (settled === null) {
    return <Skeleton label="Loading the diff" lines={4} />;
  }
  const data = settled.value;
  const lines = data.unified_diff.split("\n");
  if (lines.length > 0 && lines[lines.length - 1] === "") {
    lines.pop();
  }
  if (lines.length === 0) {
    return <p className="text-ink-muted">No differences</p>;
  }
  const kinds = classifyDiffLines(lines);
  return (
    <pre
      aria-label={`Diff v${data.from_version} to v${data.to_version}`}
      className="overflow-x-auto rounded-md border border-line bg-canvas p-2 font-mono text-xs"
    >
      {lines.map((line, i) => {
        const lineKind = kinds[i]!;
        return (
          <span key={i} data-diff={lineKind} className={`block whitespace-pre ${LINE_CLASS[lineKind]}`}>
            {line === "" ? " " : line}
          </span>
        );
      })}
    </pre>
  );
}

function ContentView({ slug, kind, name, version }: ArtifactTarget & { version: number }) {
  const { data: settled, error, refresh } = usePoll(
    (signal) => settleRefusal(getArtifact(slug, kind, name, version, signal)),
    { intervalMs: WORKSPACE_POLL_MS, stopWhen: once },
  );
  if (settled !== null && !settled.ok) {
    return <LoadError what="artifact" error={settled.error} onRetry={refresh} />;
  }
  if (settled === null && error !== null) {
    return <LoadError what="artifact" error={error} onRetry={refresh} />;
  }
  if (settled === null) {
    return <Skeleton label={`Loading ${name} v${version}`} lines={6} />;
  }
  const text = settled.value.artifact.content_text ?? "";
  return (
    <div aria-label={`${name} v${version}`} role="region" className="rounded-md border border-line p-3">
      {kind === "spec" || kind === "plan" ? (
        <SpecMarkdown source={text} />
      ) : (
        <pre className="overflow-x-auto whitespace-pre-wrap break-words font-mono text-xs text-ink">
          {text}
        </pre>
      )}
    </div>
  );
}

interface ArtifactPanelProps {
  slug: string;
  artifacts: readonly Artifact[];
}

/** Artifact versions, the API's diff between two of them, and one version's content on demand. */
export function ArtifactPanel({ slug, artifacts }: ArtifactPanelProps) {
  const groups = groupArtifacts(artifacts);
  const [groupKey, setGroupKey] = useState<string | null>(null);
  // Choices are tied to the group they were made in, so switching group falls back to defaults.
  const [picked, setPicked] = useState<{ group: string; from: number; to: number } | null>(null);
  const [viewing, setViewing] = useState<{ group: string; version: number } | null>(null);

  const group = groups.find((g) => g.key === groupKey) ?? groups[0];
  if (group === undefined) {
    return (
      <section aria-label="Artifacts" className="flex flex-col gap-2">
        <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">Artifacts</h4>
        <p className="text-ink-muted">No artifacts yet</p>
      </section>
    );
  }

  const { versions } = group;
  const highest = versions[versions.length - 1]!;
  const hasDiff = versions.length >= 2;
  const useOwn =
    picked !== null &&
    picked.group === group.key &&
    versions.includes(picked.from) &&
    versions.includes(picked.to);
  const from = useOwn ? picked.from : (versions[versions.length - 2] ?? highest);
  const to = useOwn ? picked.to : highest;
  const viewVersion =
    viewing !== null && viewing.group === group.key && versions.includes(viewing.version)
      ? viewing.version
      : null;
  const target = { slug, kind: group.kind, name: group.name };

  const versionSelect = (label: string, value: number, onChange: (v: number) => void) => (
    <label className="flex items-center gap-1 text-xs">
      {label}
      <select
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className="rounded border border-line bg-panel-raised px-1 py-0.5 text-ink"
      >
        {versions.map((v) => (
          <option key={v} value={v}>
            v{v}
          </option>
        ))}
      </select>
    </label>
  );

  return (
    <section aria-label="Artifacts" className="flex flex-col gap-3">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">Artifacts</h4>
      {groups.length > 1 && (
        <label className="flex items-center gap-2 text-xs">
          Artifact
          <select
            value={group.key}
            onChange={(e) => setGroupKey(e.target.value)}
            className="rounded border border-line bg-panel-raised px-1 py-0.5 text-ink"
          >
            {groups.map((g) => (
              <option key={g.key} value={g.key}>
                {g.kind}: {g.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-ink">
          {group.kind}: {group.name}
        </span>
        <span role="group" aria-label="Versions" className="flex flex-wrap gap-1">
          {versions.map((v) => (
            <button
              key={v}
              type="button"
              aria-pressed={viewVersion === v}
              onClick={() => setViewing(viewVersion === v ? null : { group: group.key, version: v })}
              className="rounded border border-line px-2 py-0.5 font-mono text-xs text-ink aria-pressed:border-accent aria-pressed:text-accent"
            >
              View v{v}
            </button>
          ))}
        </span>
      </div>
      {hasDiff ? (
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap gap-3">
            {versionSelect("From", from, (v) => setPicked({ group: group.key, from: v, to }))}
            {versionSelect("To", to, (v) => setPicked({ group: group.key, from, to: v }))}
          </div>
          <DiffView key={`${group.key}:${from}:${to}`} {...target} from={from} to={to} />
        </div>
      ) : (
        <p className="text-xs">One version, so there is no diff.</p>
      )}
      {viewVersion !== null && (
        <ContentView key={`${group.key}:${viewVersion}`} {...target} version={viewVersion} />
      )}
    </section>
  );
}
