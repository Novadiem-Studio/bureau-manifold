import type { Verdict } from "../../lib/api/types";

interface FindingsProps {
  verdicts: readonly Verdict[];
}

/** Each review verdict and its findings, all as plain text: findings quote reviewed content. */
export function Findings({ verdicts }: FindingsProps) {
  return (
    <section aria-label="Verdicts and findings" className="flex flex-col gap-2">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
        Verdicts and findings
      </h4>
      {verdicts.length === 0 ? (
        <p className="text-ink-muted">No verdicts yet</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {verdicts.map((verdict) => (
            <li
              key={verdict.id}
              aria-label={`Verdict ${verdict.id}`}
              className="flex flex-col gap-2 rounded-md border border-line bg-panel-raised p-3"
            >
              <div className="flex flex-wrap items-baseline gap-x-3 text-xs">
                <span className="font-mono font-semibold text-ink">{verdict.decision}</span>
                <span className="font-mono">{verdict.review_mode}</span>
                <time dateTime={verdict.created_at}>
                  {new Date(verdict.created_at).toLocaleString()}
                </time>
              </div>
              {verdict.findings.length === 0 ? (
                <p className="text-xs">No findings</p>
              ) : (
                <ul aria-label="Findings" className="flex flex-col gap-2">
                  {verdict.findings.map((finding) => (
                    <li key={finding.id} className="flex flex-col gap-1 border-l-2 border-line pl-2">
                      <div className="flex flex-wrap gap-x-2 font-mono text-xs">
                        <span className={finding.severity === "blocker" ? "text-danger" : "text-warn"}>
                          {finding.severity}
                        </span>
                        <span className="text-ink">{finding.code}</span>
                        <span>{finding.root_domain}</span>
                        <span>{finding.status}</span>
                      </div>
                      <p className="break-all font-mono text-xs text-ink">{finding.anchor_path}</p>
                      <blockquote className="whitespace-pre-wrap break-words border-l-2 border-line pl-2 font-mono text-xs">
                        {finding.anchor_quote}
                      </blockquote>
                      <p className="whitespace-pre-wrap break-words text-ink">{finding.summary}</p>
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
