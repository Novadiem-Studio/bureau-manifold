"use client";

import { getTelemetry } from "../../lib/api/endpoints";
import type { Telemetry } from "../../lib/api/types";
import { TELEMETRY_POLL_MS } from "../../lib/config";
import { describeError } from "../../lib/errors";
import { usePoll } from "../../lib/usePoll";
import { Skeleton } from "../ui/Skeleton";
import { ProbeCards } from "./ProbeCards";
import { RoutingPanel } from "./RoutingPanel";

interface HostStat {
  label: string;
  value: number | null;
}

// The API's own fields, as sent: no unit conversion, no derived ratios. Null means the host
// could not read the value, so it shows "n/a", never 0.
function hostStats(t: Telemetry): HostStat[] {
  return [
    { label: "Pending jobs", value: t.queue.pending_jobs },
    { label: "Load avg 1m", value: t.host.load_avg_1m },
    { label: "Load avg 5m", value: t.host.load_avg_5m },
    { label: "Load avg 15m", value: t.host.load_avg_15m },
    { label: "CPU count", value: t.host.cpu_count },
    { label: "Cgroup memory current (bytes)", value: t.host.cgroup_memory_current_bytes },
    { label: "Cgroup memory max (bytes)", value: t.host.cgroup_memory_max_bytes },
    { label: "Cgroup CPU quota (cores)", value: t.host.cgroup_cpu_quota_cores },
  ];
}

function HostTelemetry() {
  const { data, error } = usePoll(getTelemetry, { intervalMs: TELEMETRY_POLL_MS });

  if (data === null && error === null) {
    return <Skeleton label="Loading host telemetry" lines={2} />;
  }
  const failure = error === null ? null : describeError(error);
  return (
    <div className="flex flex-col gap-2">
      {failure !== null && (
        <p role="alert" className="text-danger">
          Could not load host telemetry. {failure.message}
          {data !== null && " Showing the last values received."}
        </p>
      )}
      {data !== null && (
        <dl className="flex flex-wrap gap-x-6 gap-y-2">
          {hostStats(data).map((stat) => (
            <div key={stat.label} className="flex flex-col">
              <dt className="text-xs text-ink-muted">{stat.label}</dt>
              <dd className="font-mono text-base text-ink">
                {stat.value === null ? "n/a" : String(stat.value)}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

/** Zone 4: host and queue telemetry, health probes and the routing policy. */
export function OpsPanel() {
  return (
    <div className="flex flex-col gap-6">
      <section aria-label="Host telemetry" className="flex flex-col gap-2">
        <h3 className="text-sm font-semibold text-ink">Host and queue</h3>
        <HostTelemetry />
      </section>
      <ProbeCards />
      <RoutingPanel />
    </div>
  );
}
