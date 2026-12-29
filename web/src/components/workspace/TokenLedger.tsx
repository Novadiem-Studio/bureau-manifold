import type { Spawn } from "../../lib/api/types";

interface TokenLedgerProps {
  spawns: readonly Spawn[];
}

// Counters as the API returns them: a null stays "n/a", never 0. No totals row, by design: the API
// has no run total, and the console does not add one up.
const show = (value: number | string | null) => (value === null ? "n/a" : String(value));

const COLUMNS: readonly { label: string; cell: (s: Spawn) => string }[] = [
  { label: "Role", cell: (s) => s.role },
  { label: "Configured model", cell: (s) => s.configured_model },
  { label: "Actual model", cell: (s) => s.actual_model },
  { label: "Override reason", cell: (s) => show(s.override_reason) },
  { label: "Attempt", cell: (s) => String(s.attempt_no) },
  { label: "Rework", cell: (s) => (s.is_rework ? "yes" : "no") },
  { label: "Status", cell: (s) => s.status },
  { label: "Turns", cell: (s) => show(s.turns) },
  { label: "Input", cell: (s) => show(s.input_tokens) },
  { label: "Cache create", cell: (s) => show(s.cache_create_tokens) },
  { label: "Cache read", cell: (s) => show(s.cache_read_tokens) },
  { label: "Output", cell: (s) => show(s.output_tokens) },
  { label: "Advisor", cell: (s) => show(s.advisor_tokens) },
];

/** One row per spawn, every counter exactly as returned. */
export function TokenLedger({ spawns }: TokenLedgerProps) {
  return (
    <section aria-label="Token ledger" className="flex flex-col gap-2">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
        Token ledger
      </h4>
      {spawns.length === 0 ? (
        <p className="text-ink-muted">No spawns yet</p>
      ) : (
        <div className="overflow-x-auto">
          <table aria-label="Spawn tokens" className="w-full text-left text-xs">
            <thead>
              <tr>
                {COLUMNS.map((col) => (
                  <th key={col.label} scope="col" className="whitespace-nowrap px-2 py-1 font-semibold">
                    {col.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {spawns.map((spawn) => (
                <tr key={spawn.id} className="border-t border-line">
                  {COLUMNS.map((col) => (
                    <td key={col.label} className="whitespace-nowrap px-2 py-1 font-mono text-ink">
                      {col.cell(spawn)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
