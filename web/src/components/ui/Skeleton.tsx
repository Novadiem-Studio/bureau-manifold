interface SkeletonProps {
  // What is loading, for screen readers: the bars themselves are hidden from them.
  label: string;
  lines?: number;
}

/** Placeholder bars for content whose shape is known. The container carries `aria-busy`. */
export function Skeleton({ label, lines = 3 }: SkeletonProps) {
  return (
    <div role="group" aria-busy="true" aria-label={label} className="flex flex-col gap-2">
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} aria-hidden="true" data-testid="skeleton-bar" className="skeleton-bar" />
      ))}
    </div>
  );
}
