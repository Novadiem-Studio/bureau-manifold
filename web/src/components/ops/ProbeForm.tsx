"use client";

import { useId, useState, type FormEvent } from "react";
import { upsertProbe } from "../../lib/api/endpoints";
import type { ProbeUpsertBody } from "../../lib/api/types";
import { describeError } from "../../lib/errors";
import { DelayedLoader } from "../ui/DelayedLoader";
import { isProbesDisabled } from "./probesDisabled";

interface ProbeFormProps {
  // True once the API answered probes_disabled: the form stays off for the session.
  disabled: boolean;
  // Another probe write is in flight, or its reload has not landed yet.
  locked: boolean;
  // Takes the panel's one write lock; false means another write holds it and nothing is sent.
  claim: () => boolean;
  onProbesDisabled: () => void;
  // Called after every answered save: releases the lock and reloads the list.
  onSettled: () => void;
}

type SaveState =
  | { status: "idle" }
  | { status: "sending" }
  | { status: "saved"; slug: string }
  | { status: "error"; message: string; details: string[] };

const inputClass = "rounded-md border border-line-strong bg-panel-raised px-3 py-2 text-sm text-ink";
const DEFAULT_EXPECTED_STATUS = "200";

/** Adds a probe (or replaces one with the same slug) through POST /v1/ops/probes. */
export function ProbeForm({ disabled, locked, claim, onProbesDisabled, onSettled }: ProbeFormProps) {
  const [slug, setSlug] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [targetUrl, setTargetUrl] = useState("");
  const [expectedStatus, setExpectedStatus] = useState(DEFAULT_EXPECTED_STATUS);
  const [enabled, setEnabled] = useState(true);
  const [save, setSave] = useState<SaveState>({ status: "idle" });
  const ids = {
    heading: useId(),
    slug: useId(),
    displayName: useId(),
    targetUrl: useId(),
    expectedStatus: useId(),
    enabled: useId(),
  };

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (disabled || !claim()) {
      return;
    }
    const body: ProbeUpsertBody = {
      slug: slug.trim(),
      display_name: displayName.trim(),
      target_url: targetUrl.trim(),
      expected_status: Number(expectedStatus),
      enabled,
    };
    setSave({ status: "sending" });
    upsertProbe(body).then(
      (reply) => {
        setSave({ status: "saved", slug: reply.probe.slug });
        setSlug("");
        setDisplayName("");
        setTargetUrl("");
        setExpectedStatus(DEFAULT_EXPECTED_STATUS);
        setEnabled(true);
        onSettled();
      },
      (err: unknown) => {
        if (isProbesDisabled(err)) {
          setSave({ status: "idle" });
          onProbesDisabled();
        } else {
          setSave({ status: "error", ...describeError(err) });
        }
        onSettled();
      },
    );
  };

  const sending = save.status === "sending";

  return (
    <form onSubmit={onSubmit} aria-labelledby={ids.heading} className="flex flex-col gap-3">
      <h4 id={ids.heading} className="text-sm font-semibold text-ink">
        Add probe
      </h4>
      <fieldset disabled={disabled || locked || sending} className="flex flex-col gap-3">
        <div className="grid gap-3 md:grid-cols-2">
          <div className="flex flex-col gap-1">
            <label htmlFor={ids.slug}>Slug</label>
            <input
              id={ids.slug}
              value={slug}
              onChange={(e) => setSlug(e.target.value)}
              required
              className={`${inputClass} font-mono`}
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor={ids.displayName}>Display name</label>
            <input
              id={ids.displayName}
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              required
              className={inputClass}
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor={ids.targetUrl}>Target URL</label>
            <input
              id={ids.targetUrl}
              type="url"
              value={targetUrl}
              onChange={(e) => setTargetUrl(e.target.value)}
              required
              className={`${inputClass} font-mono`}
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor={ids.expectedStatus}>Expected status</label>
            <input
              id={ids.expectedStatus}
              type="number"
              min={100}
              max={599}
              value={expectedStatus}
              onChange={(e) => setExpectedStatus(e.target.value)}
              required
              className={`${inputClass} font-mono`}
            />
          </div>
        </div>
        <div className="flex items-center gap-2">
          <input
            id={ids.enabled}
            type="checkbox"
            checked={enabled}
            onChange={(e) => setEnabled(e.target.checked)}
          />
          <label htmlFor={ids.enabled}>Enabled</label>
        </div>
        <div className="flex items-center gap-3">
          <button
            type="submit"
            aria-busy={sending}
            className="rounded-md bg-accent px-3 py-2 text-sm font-medium text-canvas disabled:opacity-50"
          >
            Add probe
          </button>
          {sending && <DelayedLoader label="Saving probe..." />}
        </div>
      </fieldset>
      {save.status === "saved" && (
        <p role="status" className="text-ok">
          Probe saved: <span className="font-mono">{save.slug}</span>
        </p>
      )}
      {save.status === "error" && (
        <div role="alert" className="text-danger">
          <p>{save.message}</p>
          {save.details.length > 0 && (
            <ul className="list-disc pl-5">
              {save.details.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </form>
  );
}
