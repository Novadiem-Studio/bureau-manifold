"use client";

interface ErrorPageProps {
  error: Error & { digest?: string };
  reset: () => void;
}

export default function ErrorPage({ reset }: ErrorPageProps) {
  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <div
        role="alert"
        className="max-w-md rounded-lg border border-line bg-panel p-6 text-center"
      >
        <h1 className="text-lg font-semibold">The console hit an error</h1>
        <p className="mt-2 text-sm text-ink-muted">
          This part of the page failed to render. Your bearer token is still held in memory.
        </p>
        <button
          type="button"
          onClick={reset}
          className="mt-4 rounded-md bg-accent px-4 py-2 text-sm font-medium text-canvas"
        >
          Try again
        </button>
      </div>
    </main>
  );
}
