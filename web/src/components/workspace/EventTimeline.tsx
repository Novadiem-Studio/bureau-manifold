import type { TimelineEvent } from "../../lib/timeline";

interface EventTimelineProps {
  events: readonly TimelineEvent[];
}

function describe(event: TimelineEvent): string {
  switch (event.source) {
    case "spawn":
      return `${event.role} spawn ${event.edge === "start" ? "started" : "ended"}`;
    case "checkpoint":
      return `${event.checkpointKind} checkpoint ${event.edge === "start" ? "raised" : "resolved"}`;
    case "gate":
      return `Gate ${event.gateName} exited ${event.exitCode}`;
    case "verdict":
      return `Verdict ${event.decision}`;
  }
}

/** The run's events in time order. There is no phase history in the API, so none is shown. */
export function EventTimeline({ events }: EventTimelineProps) {
  return (
    <section aria-label="Event timeline" className="flex flex-col gap-2">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">Timeline</h4>
      {events.length === 0 ? (
        <p className="text-ink-muted">No events yet</p>
      ) : (
        <ol aria-label="Events" className="flex flex-col gap-1">
          {events.map((event) => (
            <li
              key={event.key}
              className="grid grid-cols-[auto_1fr] gap-x-3 border-l-2 border-line pl-2"
            >
              <time dateTime={event.at} className="font-mono text-xs text-ink-muted">
                {new Date(event.at).toLocaleString()}
              </time>
              <span className="break-words text-ink">{describe(event)}</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
