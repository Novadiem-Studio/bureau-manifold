"use client";

import { useCallback, useState, type ReactNode } from "react";
import { TokenDialog } from "./auth/TokenDialog";
import { DispatchForm } from "./dispatch/DispatchForm";
import { InterviewDrawer } from "./intake/InterviewDrawer";
import { TelemetryBar } from "./telemetry/TelemetryBar";

interface ConsoleProps {
  // ElevenLabs agent id read at server start; null means voice intake is off.
  voiceAgentId: string | null;
}

interface ZoneProps {
  id: string;
  title: string;
  className?: string;
  children: ReactNode;
}

function Zone({ id, title, className = "", children }: ZoneProps) {
  const headingId = `${id}-heading`;
  return (
    <section
      aria-labelledby={headingId}
      className={`rounded-lg border border-line bg-panel p-4 ${className}`}
    >
      <h2 id={headingId} className="text-sm font-semibold uppercase tracking-wide text-ink-muted">
        {title}
      </h2>
      <div className="mt-3 text-sm text-ink-muted">{children}</div>
    </section>
  );
}

export function Console({ voiceAgentId }: ConsoleProps) {
  const [interviewOpen, setInterviewOpen] = useState(false);
  const [resumeSlug, setResumeSlug] = useState<string | null>(null);
  // The one way into the drawer: null starts a new interview, a slug resumes that run's.
  const openInterview = useCallback((slug: string | null) => {
    setResumeSlug(slug);
    setInterviewOpen(true);
  }, []);
  const closeInterview = useCallback(() => setInterviewOpen(false), []);

  return (
    <div
      data-voice={voiceAgentId === null ? "off" : "on"}
      className="mx-auto flex min-h-screen max-w-7xl flex-col gap-4 p-4"
    >
      <header className="flex items-baseline justify-between">
        <h1 className="text-lg font-semibold text-ink">The Bureau: Manifold</h1>
      </header>
      <Zone id="zone-1" title="Zone 1: Telemetry and dispatch">
        <div className="flex flex-col gap-6">
          <TelemetryBar />
          <div>
            <button
              type="button"
              onClick={() => openInterview(null)}
              className="rounded-md border border-accent px-3 py-2 text-sm font-medium text-accent"
            >
              New Build Interview
            </button>
          </div>
          <DispatchForm />
        </div>
      </Zone>
      <div className="grid gap-4 lg:grid-cols-2">
        <Zone id="zone-2" title="Zone 2: Inbox and board">
          Nothing here yet.
        </Zone>
        <Zone id="zone-3" title="Zone 3: Run workspace">
          Nothing here yet.
        </Zone>
      </div>
      <Zone id="zone-4" title="Zone 4: Ops">
        Nothing here yet.
      </Zone>
      <InterviewDrawer
        key={resumeSlug ?? "new"}
        open={interviewOpen}
        onClose={closeInterview}
        resumeSlug={resumeSlug}
        voiceAgentId={voiceAgentId}
      />
      <TokenDialog />
    </div>
  );
}
