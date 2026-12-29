import type { GateRun } from "../../lib/api/types";

interface GateResultsProps {
  gateRuns: readonly GateRun[];
}

/** One row per recorded gate run. The API keeps gate logs but does not send them, so none show. */
export function GateResults({ gateRuns }: GateResultsProps) {
  return (
    <section aria-label="Gate results" className="flex flex-col gap-2">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
        Gate results
      </h4>
      {gateRuns.length === 0 ? (
        <p className="text-ink-muted">No gate runs yet</p>
      ) : (
        <div className="overflow-x-auto">
          <table aria-label="Gate runs" className="w-full text-left text-xs">
            <thead>
              <tr>
                {["Gate", "Mode", "Exit code", "Duration (ms)", "Head", "Surfaces"].map((label) => (
                  <th key={label} scope="col" className="whitespace-nowrap px-2 py-1 font-semibold">
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {gateRuns.map((gate) => (
                <tr key={gate.id} className="border-t border-line font-mono text-ink">
                  <td className="px-2 py-1">{gate.gate_name}</td>
                  <td className="px-2 py-1">{gate.mode}</td>
                  <td className={`px-2 py-1 ${gate.exit_code === 0 ? "text-ok" : "text-danger"}`}>
                    {gate.exit_code}
                  </td>
                  <td className="px-2 py-1">{gate.duration_ms}</td>
                  <td className="break-all px-2 py-1">{gate.head_sha}</td>
                  <td className="px-2 py-1">{gate.surfaces.join(", ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
