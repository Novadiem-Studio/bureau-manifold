"use client";

import { useRef, useState } from "react";
import { deleteProbe, listProbes, runProbes, upsertProbe } from "../../lib/api/endpoints";
import type { Probe } from "../../lib/api/types";
import { describeError, messageForCode } from "../../lib/errors";
import { useArtifactLoad } from "../../lib/useArtifactLoad";
import { ConfirmInline } from "../ui/ConfirmInline";
import { DelayedLoader } from "../ui/DelayedLoader";
import { Skeleton } from "../ui/Skeleton";
import { ProbeForm } from "./ProbeForm";
import { isProbesDisabled } from "./probesDisabled";

type ActionState =
  | { status: "idle" }
  // `key` names the one control whose action runs: "run", "toggle:<slug>" or "delete:<slug>".
  | { status: "pending"; key: string; label: string }
  | { status: "error"; message: string; details: string[] };

const smallButton = "rounded-md border border-line px-3 py-1 text-sm text-ink disabled:opacity-50";
const dangerButton =
  "rounded-md border border-danger px-3 py-1 text-sm text-danger disabled:opacity-50";

const show = (value: string | number | null) => (value === null ? "n/a" : String(value));

function ProbeFields({ probe }: { probe: Probe }) {
  const fields: { label: string; value: string }[] = [
    { label: "Target URL", value: probe.target_url },
    { label: "Expected status", value: String(probe.expected_status) },
    { label: "Enabled", value: probe.enabled ? "yes" : "no" },
    { label: "Last checked", value: show(probe.last_checked_at) },
    { label: "Outcome", value: show(probe.last_outcome) },
    { label: "Status", value: show(probe.last_status) },
    { label: "Latency (ms)", value: show(probe.last_latency_ms) },
    { label: "Error class", value: show(probe.last_error_class) },
  ];
  return (
    <dl className="grid gap-x-4 gap-y-1 sm:grid-cols-2">
      {fields.map((field) => (
        <div key={field.label} className="flex flex-col">
          <dt className="text-xs text-ink-muted">{field.label}</dt>
          <dd className="break-all font-mono text-ink">{field.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** Health probes: one card per probe as listed, with enable/disable, delete, Run now and add. */
export function ProbeCards() {
  const { value, error, reloadError, waitingForToken, refresh } = useArtifactLoad(listProbes);
  // Held for the session: once the API says probes_disabled, add, toggle and run stay off.
  const [probesDisabled, setProbesDisabled] = useState(false);
  const [action, setAction] = useState<ActionState>({ status: "idle" });
  const [formSaving, setFormSaving] = useState(false);
  // The probe whose Delete waits on Confirm / Keep. Arming takes no lock; only Confirm writes.
  const [armedDelete, setArmedDelete] = useState<string | null>(null);
  // Each probe's Delete button, so Keep can focus it again.
  const deleteButtons = useRef(new Map<string, HTMLButtonElement>());
  // After Confirm the card locks and then goes away: focus lands on the section heading.
  const headingRef = useRef<HTMLHeadingElement>(null);
  // One lock for every probe write, the form's included: state alone can let a second click
  // through before React re-renders the disabled controls.
  const inFlight = useRef(false);
  // After a write, the cards hold the old probe fields until the reload lands. A toggle sends
  // those fields back, so it could undo a save made a moment ago: every write waits for it.
  const [awaitingReload, setAwaitingReload] = useState(false);
  const [seenLoad, setSeenLoad] = useState({ value, error, reloadError, waitingForToken });
  if (
    seenLoad.value !== value ||
    seenLoad.error !== error ||
    seenLoad.reloadError !== reloadError ||
    seenLoad.waitingForToken !== waitingForToken
  ) {
    // refresh() supersedes any older load, so a change after a write is the reload's answer,
    // a failed one included: the lock never outlives a reload that settled.
    setSeenLoad({ value, error, reloadError, waitingForToken });
    if (awaitingReload) {
      setAwaitingReload(false);
    }
  }

  const claim = (): boolean => {
    if (inFlight.current || awaitingReload) {
      return false;
    }
    inFlight.current = true;
    return true;
  };

  const release = () => {
    inFlight.current = false;
    setAwaitingReload(true);
    refresh();
  };

  const act = (key: string, label: string, send: () => Promise<unknown>) => {
    if (!claim()) {
      return;
    }
    setAction({ status: "pending", key, label });
    send().then(
      () => {
        setAction({ status: "idle" });
        release();
      },
      (err: unknown) => {
        if (isProbesDisabled(err)) {
          setProbesDisabled(true);
          setAction({ status: "idle" });
        } else {
          setAction({ status: "error", ...describeError(err) });
        }
        release();
      },
    );
  };

  // Exactly the probe's own upsert fields, with `enabled` flipped. Never spread the probe: the
  // API refuses unknown keys such as `id` and the `last_*` results.
  // A toggle sends the card's fields back, so it needs them fresh: after a failed reload the cards
  // may predate a save, and toggling would silently revert it. Retry clears this.
  const toggle = (probe: Probe) => {
    if (reloadError !== null) {
      return;
    }
    act(`toggle:${probe.slug}`, `${probe.enabled ? "Disabling" : "Enabling"} ${probe.slug}...`, () =>
      upsertProbe({
        slug: probe.slug,
        display_name: probe.display_name,
        target_url: probe.target_url,
        expected_status: probe.expected_status,
        enabled: !probe.enabled,
      }),
    );
  };

  const pending = action.status === "pending";
  // Any write in flight, from a card or the form, or a reload still to land after one.
  const locked = pending || formSaving || awaitingReload;
  const busy = (key: string) => pending && action.key === key;
  const failure = error === null ? null : describeError(error);
  const reloadFailure = reloadError === null ? null : describeError(reloadError);
  const probes = value?.probes ?? null;

  return (
    <section aria-label="Health probes" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 ref={headingRef} tabIndex={-1} className="text-sm font-semibold text-ink">
          Health probes
        </h3>
        <button
          type="button"
          disabled={probesDisabled || locked}
          aria-busy={busy("run")}
          onClick={() => act("run", "Running probes...", () => runProbes())}
          className={smallButton}
        >
          Run now
        </button>
      </div>
      {probesDisabled && (
        <p role="status" className="text-warn">
          {messageForCode("probes_disabled")} Adding, enabling, disabling and running probes are
          off for this session. Delete still works.
        </p>
      )}
      {pending && <DelayedLoader label={action.label} />}
      {action.status === "error" && (
        <div role="alert" className="text-danger">
          <p>{action.message}</p>
          {action.details.length > 0 && (
            <ul className="list-disc pl-5">
              {action.details.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {waitingForToken && (
        <p role="status" className="text-ink-muted">
          Waiting for a bearer token to load probes.
        </p>
      )}
      {failure !== null && (
        <div role="alert" className="flex flex-col items-start gap-1 text-danger">
          <p>Could not load probes. {failure.message}</p>
          <button type="button" onClick={refresh} className={smallButton}>
            Retry probes
          </button>
        </div>
      )}
      {reloadFailure !== null && (
        <div role="alert" className="flex flex-col items-start gap-1 text-danger">
          <p>
            Could not reload probes. {reloadFailure.message} Showing the last list received.
            Enable and Disable are off until a reload succeeds.
          </p>
          <button type="button" onClick={refresh} className={smallButton}>
            Retry probes
          </button>
        </div>
      )}
      {probes === null && failure === null && !waitingForToken && (
        <Skeleton label="Loading probes" lines={3} />
      )}
      {probes !== null && probes.length === 0 && (
        <p className="text-ink-muted">No probes yet. Add one below.</p>
      )}
      {probes !== null && probes.length > 0 && (
        <ul aria-label="Probes" className="grid gap-2 md:grid-cols-2">
          {probes.map((probe) => (
            <li
              key={probe.slug}
              aria-label={`Probe ${probe.slug}`}
              className="flex flex-col gap-2 rounded-md border border-line bg-panel-raised p-3"
            >
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="font-mono text-ink">{probe.slug}</span>
                <span className="text-ink">{probe.display_name}</span>
              </div>
              <ProbeFields probe={probe} />
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={probesDisabled || locked || reloadError !== null}
                  aria-busy={busy(`toggle:${probe.slug}`)}
                  aria-label={`${probe.enabled ? "Disable" : "Enable"} ${probe.slug}`}
                  onClick={() => toggle(probe)}
                  className={smallButton}
                >
                  {probe.enabled ? "Disable" : "Enable"}
                </button>
                <button
                  ref={(el) => {
                    if (el === null) {
                      deleteButtons.current.delete(probe.slug);
                    } else {
                      deleteButtons.current.set(probe.slug, el);
                    }
                  }}
                  type="button"
                  disabled={locked}
                  aria-busy={busy(`delete:${probe.slug}`)}
                  aria-label={`Delete ${probe.slug}`}
                  onClick={() => setArmedDelete(probe.slug)}
                  className={dangerButton}
                >
                  Delete
                </button>
              </div>
              {armedDelete === probe.slug && (
                <ConfirmInline
                  prompt={`Delete probe ${probe.slug}?`}
                  confirmDisabled={locked}
                  onConfirm={() => {
                    setArmedDelete(null);
                    act(`delete:${probe.slug}`, `Deleting ${probe.slug}...`, () =>
                      deleteProbe(probe.slug),
                    );
                    headingRef.current?.focus();
                  }}
                  onKeep={() => setArmedDelete(null)}
                  returnFocusTo={() => deleteButtons.current.get(probe.slug) ?? null}
                />
              )}
            </li>
          ))}
        </ul>
      )}
      <ProbeForm
        disabled={probesDisabled}
        locked={pending || awaitingReload}
        claim={() => {
          if (!claim()) {
            return false;
          }
          setFormSaving(true);
          return true;
        }}
        onProbesDisabled={() => setProbesDisabled(true)}
        onSettled={() => {
          setFormSaving(false);
          release();
        }}
      />
    </section>
  );
}
