"use client";

import { useId, useRef, useState, type FormEvent } from "react";
import { sendRunMessage } from "../../lib/api/endpoints";
import type { Command } from "../../lib/api/types";
import { describeError } from "../../lib/errors";

// The API's bounds for one message (1 to 10000 characters).
export const STEERING_MAX_CHARS = 10000;

interface SteeringChatProps {
  slug: string;
  // What this tab sent to this run, as the API echoed it back. Held by the parent, so it survives
  // switching runs; never stored anywhere else.
  sent: readonly string[];
  // Called with the slug the message went to, which may no longer be the selected run.
  onSent: (slug: string, command: Command) => void;
}

/** Sends steering messages to the run. There is no history route, only this tab's own sends. */
export function SteeringChat({ slug, sent, onSent }: SteeringChatProps) {
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<{ message: string; details: string[] } | null>(null);
  const inFlight = useRef(false);
  const inputId = useId();

  const canSend = !pending && message.trim() !== "" && message.length <= STEERING_MAX_CHARS;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!canSend || inFlight.current) {
      return;
    }
    inFlight.current = true;
    setPending(true);
    setFailure(null);
    const submitted = message;
    sendRunMessage(slug, submitted).then(
      ({ command }) => {
        inFlight.current = false;
        setPending(false);
        // Typing goes on while a send is in flight: clear only the text that was sent.
        setMessage((current) => (current === submitted ? "" : current));
        onSent(slug, command);
      },
      (err: unknown) => {
        inFlight.current = false;
        setPending(false);
        setFailure(describeError(err));
      },
    );
  };

  return (
    <section aria-label="Steering chat" className="flex flex-col gap-2">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-ink-muted">Steering</h4>
      <form onSubmit={submit} className="flex flex-col gap-2">
        <label htmlFor={inputId} className="text-xs">
          Message to the run
        </label>
        <textarea
          id={inputId}
          value={message}
          maxLength={STEERING_MAX_CHARS}
          rows={3}
          onChange={(e) => setMessage(e.target.value)}
          className="rounded-md border border-line-strong bg-panel-raised p-2 text-sm text-ink"
        />
        <div>
          <button
            type="submit"
            disabled={!canSend}
            aria-busy={pending}
            className="rounded-md border border-accent px-3 py-1 text-sm font-medium text-accent disabled:opacity-50"
          >
            Send
          </button>
        </div>
      </form>
      {failure !== null && (
        <div role="alert" className="text-danger">
          <p>Could not send the message. {failure.message}</p>
          {failure.details.length > 0 && (
            <ul className="list-disc pl-5">
              {failure.details.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      <h5 className="text-xs font-semibold text-ink-muted">Sent this session</h5>
      {sent.length === 0 ? (
        <p className="text-xs">Nothing sent from this tab yet.</p>
      ) : (
        <ul aria-label="Sent this session" className="flex flex-col gap-1">
          {sent.map((text, i) => (
            <li key={i} className="whitespace-pre-wrap break-words rounded bg-panel-raised p-2 text-ink">
              {text}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
