"use client";

import "./globals.css";

interface GlobalErrorProps {
  error: Error & { digest?: string };
  reset: () => void;
}

// Replaces the root layout when it fails, so it brings its own html and body.
export default function GlobalError({ reset }: GlobalErrorProps) {
  return (
    <html lang="en">
      <body className="min-h-screen font-sans antialiased">
        <main className="flex min-h-screen items-center justify-center p-6">
          <div role="alert" className="max-w-md rounded-lg border border-line bg-panel p-6 text-center">
            <h1 className="text-lg font-semibold">The console failed to load</h1>
            <p className="mt-2 text-sm text-ink-muted">Reload the page, or try again.</p>
            <button
              type="button"
              onClick={reset}
              className="mt-4 rounded-md bg-accent px-4 py-2 text-sm font-medium text-canvas"
            >
              Try again
            </button>
          </div>
        </main>
      </body>
    </html>
  );
}
