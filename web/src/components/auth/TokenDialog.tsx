"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { tokenStore } from "../../lib/auth/token";

/**
 * Asks for a bearer only after the API answers 401 (the token store notifies `null`). In open
 * mode no 401 ever arrives, so it never opens and requests go out without a bearer.
 */
export function TokenDialog() {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const titleId = useId();
  const inputId = useId();

  useEffect(
    () =>
      tokenStore.subscribe((token) => {
        setOpen(token === null);
      }),
    [],
  );

  useEffect(() => {
    if (open) {
      inputRef.current?.focus();
    }
  }, [open]);

  if (!open) {
    return null;
  }

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const token = value.trim();
    if (token === "") {
      return;
    }
    setValue("");
    tokenStore.set(token);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-canvas/80 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="w-full max-w-sm rounded-lg border border-line bg-panel p-6"
      >
        <h2 id={titleId} className="text-base font-semibold">
          Bearer token needed
        </h2>
        <p className="mt-1 text-sm text-ink-muted">
          The API refused the request. Paste a bearer; it is kept in memory only and is gone on
          reload.
        </p>
        <form onSubmit={onSubmit} className="mt-4 flex flex-col gap-3">
          <label htmlFor={inputId} className="text-sm font-medium">
            Bearer token
          </label>
          <input
            id={inputId}
            ref={inputRef}
            type="password"
            autoComplete="off"
            spellCheck={false}
            value={value}
            onChange={(event) => setValue(event.target.value)}
            className="rounded-md border border-line bg-panel-raised px-3 py-2 font-mono text-sm"
          />
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="rounded-md px-3 py-2 text-sm text-ink-muted"
            >
              Close
            </button>
            <button
              type="submit"
              disabled={value.trim() === ""}
              className="rounded-md bg-accent px-3 py-2 text-sm font-medium text-canvas disabled:opacity-50"
            >
              Save token
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
