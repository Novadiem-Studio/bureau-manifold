"use client";

import { getTelemetry } from "../../lib/api/endpoints";
import type { Telemetry } from "../../lib/api/types";
import { TELEMETRY_POLL_MS } from "../../lib/config";
import { describeError } from "../../lib/errors";
import { usePoll } from "../../lib/usePoll";
import { Skeleton } from "../ui/Skeleton";

interface Stat {
  label: string;
  value: number;
}

// Every number is the API's own counter, shown as sent: nothing is summed or derived here.
function queueStats(t: Telemetry): Stat[] {
  return [
    { label: "Active workers", value: t.queue.active_leases },
    { label: "Open spawns", value: t.queue.open_spawns },
    { label: "Open gates", value: t.queue.open_checkpoints },
  ];
}

function tokenStats(t: Telemetry): Stat[] {
  const tokens = t.tokens_24h;
  return [
    { label: "Turns", value: tokens.turns },
    { label: "Input tokens", value: tokens.input_tokens },
    { label: "Cache create tokens", value: tokens.cache_create_tokens },
    { label: "Cache read tokens", value: tokens.cache_read_tokens },
    { label: "Output tokens", value: tokens.output_tokens },
    { label: "Advisor tokens", value: tokens.advisor_tokens },
  ];
}

function StatList({ stats }: { stats: Stat[] }) {
  return (
    <dl className="flex flex-wrap gap-x-6 gap-y-2">
      {stats.map((stat) => (
        <div key={stat.label} className="flex flex-col">
          <dt className="text-xs text-ink-muted">{stat.label}</dt>
          <dd className="font-mono text-base text-ink">{String(stat.value)}</dd>
        </div>
      ))}
    </dl>
  );
}

export function TelemetryBar() {
  const { data, error } = usePoll(getTelemetry, { intervalMs: TELEMETRY_POLL_MS });

  if (data === null && error === null) {
    return <Skeleton label="Loading telemetry" lines={2} />;
  }

  const failure = error === null ? null : describeError(error);
  return (
    <div className="flex flex-col gap-3" aria-label="Telemetry" role="region">
      {failure !== null && (
        <p role="alert" className="text-danger">
          {failure.message}
          {data !== null && " Showing the last values received."}
        </p>
      )}
      {data !== null && (
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:gap-10">
          <StatList stats={queueStats(data)} />
          <div className="flex flex-col gap-1">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
              last 24 h
            </h3>
            <StatList stats={tokenStats(data)} />
          </div>
        </div>
      )}
    </div>
  );
}
