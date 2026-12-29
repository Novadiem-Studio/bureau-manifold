"use client";

import type { ReactNode } from "react";
import { getRoutingPolicy } from "../../lib/api/endpoints";
import { describeError } from "../../lib/errors";
import { useArtifactLoad } from "../../lib/useArtifactLoad";
import { Skeleton } from "../ui/Skeleton";

interface PolicyTableProps {
  caption: string;
  headers: string[];
  // Rows in the order the API sent them; each row is its key and its cells.
  rows: { key: string; cells: ReactNode[] }[];
}

function PolicyTable({ caption, headers, rows }: PolicyTableProps) {
  return (
    <table className="w-full border-collapse text-left text-sm">
      <caption className="mb-1 text-left text-xs font-semibold uppercase tracking-wide text-ink-muted">
        {caption}
      </caption>
      <thead>
        <tr>
          {headers.map((header) => (
            <th key={header} scope="col" className="border-b border-line py-1 pr-4 font-medium">
              {header}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.length === 0 ? (
          <tr>
            <td colSpan={headers.length} className="py-1 text-ink-muted">
              None configured
            </td>
          </tr>
        ) : (
          rows.map((row) => (
            <tr key={row.key}>
              {row.cells.map((cell, i) => (
                <td key={headers[i]} className="py-1 pr-4 font-mono text-ink">
                  {cell}
                </td>
              ))}
            </tr>
          ))
        )}
      </tbody>
    </table>
  );
}

/** The routing policy, read-only, in the order GET /v1/ops/routing sends it. No client sorting. */
export function RoutingPanel() {
  const { value, error, waitingForToken, refresh } = useArtifactLoad(getRoutingPolicy);
  const failure = error === null ? null : describeError(error);

  return (
    <section aria-label="Routing policy" className="flex flex-col gap-3">
      <h3 className="text-sm font-semibold text-ink">Routing policy</h3>
      {waitingForToken && (
        <p role="status" className="text-ink-muted">
          Waiting for a bearer token to load the routing policy.
        </p>
      )}
      {failure !== null && (
        <div role="alert" className="flex flex-col items-start gap-1 text-danger">
          <p>Could not load the routing policy. {failure.message}</p>
          <button
            type="button"
            onClick={refresh}
            className="rounded-md border border-line px-3 py-1 text-sm text-ink"
          >
            Retry routing policy
          </button>
        </div>
      )}
      {value === null && failure === null && !waitingForToken && (
        <Skeleton label="Loading routing policy" lines={3} />
      )}
      {value !== null && (
        <div className="flex flex-col gap-4">
          <PolicyTable
            caption="Model tiers"
            headers={["Runtime", "Tier", "Model"]}
            rows={value.routing_tiers.map((t) => ({
              key: `${t.runtime}:${t.tier}`,
              cells: [t.runtime, t.tier, t.model_slug],
            }))}
          />
          <PolicyTable
            caption="Role policies"
            headers={["Role", "Default tier", "Fresh context", "Floor tier"]}
            rows={value.role_policies.map((r) => ({
              key: r.role_key,
              cells: [r.role_key, r.default_tier, r.fresh_context_required ? "yes" : "no", r.floor_tier],
            }))}
          />
          <PolicyTable
            caption="Escalation rungs"
            headers={["Runtime", "Bounce", "Target tier"]}
            rows={value.escalation_rungs.map((r) => ({
              key: `${r.runtime}:${r.bounce_no}`,
              cells: [r.runtime, String(r.bounce_no), r.target_tier],
            }))}
          />
        </div>
      )}
    </section>
  );
}
