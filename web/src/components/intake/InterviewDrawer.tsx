"use client";

import {
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { ApiError } from "../../lib/api/client";
import {
  answerInterview,
  finishInterview,
  getRun,
  listProjects,
  startInterview,
} from "../../lib/api/endpoints";
import type {
  ExternalContext,
  InterviewStart,
  InterviewStartBody,
  Project,
  RunDecision,
  SlotAnswer,
  SpecSlot,
  WorkflowId,
} from "../../lib/api/types";
import { tokenStore } from "../../lib/auth/token";
import { describeError } from "../../lib/errors";
import type { DecideResult } from "../checkpoints/OptionButtons";
import { DEFAULT_WORKFLOW, WORKFLOW_IDS } from "../dispatch/DispatchForm";
import { Skeleton } from "../ui/Skeleton";
import { RatificationView, type RatificationData } from "./RatificationView";

// The run phase interview_finish moves a run into (src/bureau/rules/interview.py).
const RATIFICATION_PHASE = "spec_ratification";
const INTERVIEW_PHASE = "interview";

// The five spec sections in the API's canonical order, each with its fixed prompt line.
const SLOTS: readonly { slot: SpecSlot; label: string; prompt: string }[] = [
  { slot: "outcome", label: "Outcome", prompt: "What is true once this ships?" },
  { slot: "scope", label: "Scope", prompt: "What changes: the surfaces, files or behaviour in play." },
  { slot: "non_goals", label: "Non-goals", prompt: "What is deliberately left out." },
  {
    slot: "risk_surfaces",
    label: "Risk surfaces",
    prompt: "Where a mistake would hurt: data, money, access, migrations, outbound actions.",
  },
  {
    slot: "acceptance_criteria",
    label: "Acceptance criteria",
    prompt: "How a reviewer checks that it is done.",
  },
];

type SlotValues = Record<SpecSlot, string>;

const EMPTY_SLOTS: SlotValues = {
  outcome: "",
  scope: "",
  non_goals: "",
  risk_surfaces: "",
  acceptance_criteria: "",
};

const SLOT_LABELS = Object.fromEntries(SLOTS.map((s) => [s.slot, s.label])) as SlotValues;

function isSpecSlot(key: string): key is SpecSlot {
  return Object.hasOwn(EMPTY_SLOTS, key);
}

/** Decision keys are bare slot names; anything else is not a section and is ignored. */
function slotsFromDecisions(decisions: readonly RunDecision[]): SlotValues {
  const values = { ...EMPTY_SLOTS };
  for (const d of decisions) {
    if (isSpecSlot(d.key)) {
      values[d.key] = d.value;
    }
  }
  return values;
}

const tidy = (value: string) => value.replace(/\r\n?/g, "\n").trim();

/** Only sections that differ from what the API last acknowledged and are not blank. */
function changedAnswers(values: SlotValues, saved: SlotValues): SlotAnswer[] {
  return SLOTS.flatMap(({ slot }) => {
    const value = tidy(values[slot]);
    return value !== "" && value !== tidy(saved[slot]) ? [{ slot, value }] : [];
  });
}

type ErrorState = { message: string; details: string[] } | null;

function errorFor(err: unknown): { message: string; details: string[] } {
  if (err instanceof ApiError && err.code === "spec_incomplete") {
    return { message: "Answer every section first", details: [] };
  }
  return describeError(err);
}

function ErrorBlock({ error }: { error: ErrorState }) {
  if (error === null) {
    return null;
  }
  return (
    <div role="alert" className="text-danger">
      <p>{error.message}</p>
      {error.details.length > 0 && (
        <ul className="list-disc pl-5">
          {error.details.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

const inputClass = "rounded-md border border-line bg-panel-raised px-3 py-2 text-sm text-ink";
const primaryButton =
  "rounded-md bg-accent px-3 py-2 text-sm font-medium text-canvas disabled:opacity-50";
const secondaryButton =
  "rounded-md border border-line px-3 py-2 text-sm text-ink disabled:opacity-50";

type ProjectsState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; projects: Project[] };

interface StartStepProps {
  open: boolean;
  onStarted: (reply: InterviewStart) => void;
}

/** Step 1: the run's identity. It starts an interview and never creates a run directly. */
function StartStep({ open, onStarted }: StartStepProps) {
  const [projectsState, setProjectsState] = useState<ProjectsState>({ status: "loading" });
  const [projectSlug, setProjectSlug] = useState("");
  const [slug, setSlug] = useState("");
  const [title, setTitle] = useState("");
  const [workflow, setWorkflow] = useState<WorkflowId>(DEFAULT_WORKFLOW);
  const [brief, setBrief] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<ErrorState>(null);
  const ids = {
    project: useId(),
    slug: useId(),
    title: useId(),
    workflow: useId(),
    brief: useId(),
  };

  // Loads only while the drawer is open; a failed load loads again once a bearer is saved.
  const needsLoad = open && projectsState.status === "loading";
  useEffect(() => {
    if (!needsLoad) {
      return;
    }
    const controller = new AbortController();
    listProjects(controller.signal).then(
      (body) => setProjectsState({ status: "ready", projects: body.projects }),
      (err: unknown) => {
        if (!controller.signal.aborted) {
          setProjectsState({ status: "error", message: describeError(err).message });
        }
      },
    );
    return () => controller.abort();
  }, [needsLoad]);

  useEffect(
    () =>
      tokenStore.subscribe((token) => {
        if (token !== null) {
          setProjectsState((prev) => (prev.status === "error" ? { status: "loading" } : prev));
        }
      }),
    [],
  );

  if (projectsState.status === "loading") {
    return <Skeleton label="Loading projects" lines={3} />;
  }
  if (projectsState.status === "error") {
    return (
      <div className="flex flex-col items-start gap-2">
        <p role="alert" className="text-danger">
          Could not load projects. {projectsState.message}
        </p>
        <button
          type="button"
          onClick={() => setProjectsState({ status: "loading" })}
          className={secondaryButton}
        >
          Retry
        </button>
      </div>
    );
  }
  const { projects } = projectsState;
  if (projects.length === 0) {
    return (
      <p className="text-ink-muted">
        No projects are registered yet. Register one through the API or MCP, then reload.
      </p>
    );
  }
  const selectedProject = projectSlug || (projects[0]?.slug ?? "");

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (sending) {
      return;
    }
    const body: InterviewStartBody = {
      slug: slug.trim(),
      project_slug: selectedProject,
      title: title.trim(),
      workflow,
    };
    if (brief.trim() !== "") {
      body.initial_prompt = brief;
    }
    setSending(true);
    setError(null);
    startInterview(body).then(onStarted, (err: unknown) => {
      setSending(false);
      setError(errorFor(err));
    });
  };

  return (
    <form onSubmit={onSubmit} aria-label="Start text interview" className="flex flex-col gap-3">
      <div className="grid gap-3 md:grid-cols-2">
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.project}>Project</label>
          <select
            id={ids.project}
            value={selectedProject}
            onChange={(event) => setProjectSlug(event.target.value)}
            className={inputClass}
          >
            {projects.map((project) => (
              <option key={project.slug} value={project.slug}>
                {project.slug}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.workflow}>Workflow</label>
          <select
            id={ids.workflow}
            value={workflow}
            onChange={(event) => setWorkflow(event.target.value as WorkflowId)}
            className={inputClass}
          >
            {WORKFLOW_IDS.map((id) => (
              <option key={id} value={id}>
                {id}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.slug}>Slug</label>
          <input
            id={ids.slug}
            required
            autoComplete="off"
            spellCheck={false}
            value={slug}
            onChange={(event) => setSlug(event.target.value)}
            className={`${inputClass} font-mono`}
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.title}>Title</label>
          <input
            id={ids.title}
            required
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            className={inputClass}
          />
        </div>
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor={ids.brief}>Brief (optional)</label>
        <textarea
          id={ids.brief}
          rows={3}
          value={brief}
          onChange={(event) => setBrief(event.target.value)}
          className={inputClass}
        />
      </div>
      <div>
        <button type="submit" disabled={sending} aria-busy={sending} className={primaryButton}>
          {sending ? "Starting..." : "Start text interview"}
        </button>
      </div>
      <ErrorBlock error={error} />
    </form>
  );
}

interface AnswersStepProps {
  slug: string;
  decisions: RunDecision[];
  // null when unknown (a resume or a revise): Finish is then enabled and the API decides.
  missing: SpecSlot[] | null;
  externalContext: ExternalContext | null;
  onFinished: (data: RatificationData) => void;
}

type Busy = "saving" | "finishing" | null;

/** Step 2: the five sections. Each save sends only the sections that changed. */
function AnswersStep(props: AnswersStepProps) {
  const { slug, externalContext, onFinished } = props;
  const [values, setValues] = useState<SlotValues>(() => slotsFromDecisions(props.decisions));
  // What the API last acknowledged for each section: the baseline for "changed".
  const [saved, setSaved] = useState<SlotValues>(() => slotsFromDecisions(props.decisions));
  const [decisions, setDecisions] = useState<RunDecision[]>(props.decisions);
  const [missing, setMissing] = useState<SpecSlot[] | null>(props.missing);
  const [busy, setBusy] = useState<Busy>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<ErrorState>(null);
  const baseId = useId();

  // One answers turn for the changed sections. Resolves to the turn's reply, or to null when
  // nothing changed (no request is sent: the API refuses an empty list).
  const sendTurn = async (): Promise<{ missing: SpecSlot[]; decisions: RunDecision[] } | null> => {
    const answers = changedAnswers(values, saved);
    if (answers.length === 0) {
      return null;
    }
    const reply = await answerInterview(slug, { answers, question: "" });
    setSaved((prev) => {
      const next = { ...prev };
      for (const answer of answers) {
        next[answer.slot] = answer.value;
      }
      return next;
    });
    setDecisions(reply.decisions);
    setMissing(reply.missing_slots);
    return { missing: reply.missing_slots, decisions: reply.decisions };
  };

  const onSave = () => {
    if (busy !== null) {
      return;
    }
    setError(null);
    setNotice(null);
    if (changedAnswers(values, saved).length === 0) {
      setNotice("No section changed since the last save.");
      return;
    }
    setBusy("saving");
    sendTurn().then(
      () => {
        setBusy(null);
        setNotice("Saved.");
      },
      (err: unknown) => {
        setBusy(null);
        setError(errorFor(err));
      },
    );
  };

  // Unsaved edits go out in one turn first, so finishing never drops them.
  const onFinish = () => {
    if (busy !== null) {
      return;
    }
    setError(null);
    setNotice(null);
    setBusy("finishing");
    const run = async () => {
      const turn = await sendTurn();
      if (turn !== null && turn.missing.length > 0) {
        setBusy(null);
        setError({ message: "Answer every section first", details: [] });
        return;
      }
      const finished = await finishInterview(slug);
      onFinished({
        spec: finished.spec,
        checkpoint: finished.checkpoint,
        decisions: turn?.decisions ?? decisions,
      });
    };
    run().catch((err: unknown) => {
      setBusy(null);
      setError(errorFor(err));
    });
  };

  const canFinish = missing === null || missing.length === 0;
  const pending = busy !== null;
  // A blank answer is never sent, so a saved section emptied here keeps its saved text.
  const cleared = SLOTS.filter(
    ({ slot }) => tidy(values[slot]) === "" && tidy(saved[slot]) !== "",
  ).map(({ label }) => label);

  return (
    <div className="flex flex-col gap-4">
      <p className="text-ink-muted">
        Run <span className="font-mono text-ink">{slug}</span>. Section answers cannot contain
        a level 1 or 2 heading, or a line of only = or - under text.
      </p>
      {externalContext?.text != null && (
        <section aria-label="External context" className="rounded-md border border-line p-3">
          <h4 className="text-sm font-semibold text-ink-muted">External context</h4>
          <pre className="mt-1 whitespace-pre-wrap break-words font-sans text-sm text-ink">
            {externalContext.text}
          </pre>
          {externalContext.truncated && (
            <p className="mt-1 text-xs text-ink-muted">Truncated by the API.</p>
          )}
        </section>
      )}
      {SLOTS.map(({ slot, label, prompt }) => {
        const id = `${baseId}-${slot}`;
        return (
          <div key={slot} className="flex flex-col gap-1">
            <label htmlFor={id} className="font-medium text-ink">
              {label}
            </label>
            <p id={`${id}-prompt`} className="text-xs text-ink-muted">
              {prompt}
            </p>
            <textarea
              id={id}
              rows={3}
              value={values[slot]}
              // Finish snapshots the sections it sends; an edit typed after that would be lost.
              // A save keeps edits: anything typed during it stays changed for the next turn.
              disabled={busy === "finishing"}
              aria-describedby={`${id}-prompt`}
              onChange={(event) => {
                const next = event.target.value;
                setValues((prev) => ({ ...prev, [slot]: next }));
              }}
              className={inputClass}
            />
          </div>
        );
      })}
      {cleared.length > 0 && (
        <p className="text-warn">
          A saved section cannot be cleared; the API keeps its last answer for:{" "}
          {cleared.join(", ")}.
        </p>
      )}
      <div role="status" aria-label="Still needed" className="text-ink-muted">
        {missing === null
          ? "Still needed: known after the next save."
          : missing.length === 0
            ? "Still needed: nothing. Every section has an answer."
            : `Still needed: ${missing.map((slot) => SLOT_LABELS[slot]).join(", ")}`}
      </div>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={onSave}
          disabled={pending}
          aria-busy={busy === "saving"}
          className={secondaryButton}
        >
          {busy === "saving" ? "Saving..." : "Save answers"}
        </button>
        <button
          type="button"
          onClick={onFinish}
          disabled={pending || !canFinish}
          aria-busy={busy === "finishing"}
          className={primaryButton}
        >
          {busy === "finishing" ? "Drafting..." : "Finish and draft spec"}
        </button>
      </div>
      {notice !== null && <p className="text-ink-muted">{notice}</p>}
      <ErrorBlock error={error} />
    </div>
  );
}

type Step =
  | { kind: "start" }
  | { kind: "loading"; slug: string }
  | { kind: "load-error"; slug: string; message: string }
  | {
      kind: "answers";
      slug: string;
      round: number;
      decisions: RunDecision[];
      missing: SpecSlot[] | null;
    }
  | { kind: "ratify"; slug: string; preloaded?: RatificationData };

interface DrawerBodyProps {
  open: boolean;
  resumeSlug: string | null;
  onClose: () => void;
  onBuildQueued: () => void;
}

function DrawerBody({ open, resumeSlug, onClose, onBuildQueued }: DrawerBodyProps) {
  const [step, setStep] = useState<Step>(
    resumeSlug === null ? { kind: "start" } : { kind: "loading", slug: resumeSlug },
  );
  const [externalContext, setExternalContext] = useState<ExternalContext | null>(null);
  // Bumped on every return to step 2, so a revise starts the form from the API's decisions.
  const round = useRef(0);

  // A run back in the interview phase (revised elsewhere, found on a Refresh) goes to the form.
  const toAnswers = (slug: string, decisions: RunDecision[]) => {
    round.current += 1;
    setStep({ kind: "answers", slug, round: round.current, decisions, missing: null });
  };

  // Resume and revise both reload the run; nothing loads while the drawer is closed.
  const loadSlug = open && step.kind === "loading" ? step.slug : null;
  useEffect(() => {
    if (loadSlug === null) {
      return;
    }
    const controller = new AbortController();
    getRun(loadSlug, controller.signal).then(
      (detail) => {
        if (detail.run.phase === RATIFICATION_PHASE) {
          setStep({ kind: "ratify", slug: loadSlug });
          return;
        }
        toAnswers(loadSlug, detail.decisions);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) {
          setStep({ kind: "load-error", slug: loadSlug, message: describeError(err).message });
        }
      },
    );
    return () => controller.abort();
  }, [loadSlug]);

  const onStarted = (reply: InterviewStart) => {
    setExternalContext(reply.external_context);
    round.current += 1;
    setStep({
      kind: "answers",
      slug: reply.run.slug,
      round: round.current,
      decisions: reply.decisions,
      missing: reply.missing_slots,
    });
  };

  const onDecided = (slug: string) => (optionKey: string, result: DecideResult) => {
    if (!result.applied) {
      return;
    }
    if (optionKey === "revise") {
      setStep({ kind: "loading", slug });
    } else if (optionKey === "approve") {
      onBuildQueued();
    }
  };

  switch (step.kind) {
    case "start":
      return <StartStep open={open} onStarted={onStarted} />;
    case "loading":
      return <Skeleton label="Loading the interview" lines={5} />;
    case "load-error":
      return (
        <div className="flex flex-col items-start gap-2">
          <p role="alert" className="text-danger">
            Could not load the interview. {step.message}
          </p>
          <button
            type="button"
            onClick={() => setStep({ kind: "loading", slug: step.slug })}
            className={secondaryButton}
          >
            Retry
          </button>
        </div>
      );
    case "answers":
      return (
        <AnswersStep
          key={step.round}
          slug={step.slug}
          decisions={step.decisions}
          missing={step.missing}
          externalContext={externalContext}
          onFinished={(data) => setStep({ kind: "ratify", slug: step.slug, preloaded: data })}
        />
      );
    case "ratify":
      return (
        <RatificationView
          key={step.preloaded?.checkpoint.id ?? "load"}
          runSlug={step.slug}
          preloaded={step.preloaded}
          onDecided={onDecided(step.slug)}
          onClose={onClose}
          onNoOpenGrill={(detail) => {
            if (detail.run.phase === INTERVIEW_PHASE) {
              toAnswers(step.slug, detail.decisions);
            }
          }}
        />
      );
  }
}

export interface InterviewDrawerProps {
  open: boolean;
  onClose: () => void;
  resumeSlug: string | null;
}

const FOCUSABLE = "a[href], button, input, select, textarea";

/**
 * "New Build Interview": the text interview and its written ratification. It stays mounted
 * while closed, so typed answers survive a close; once a build is queued, the next close resets
 * it for a new interview.
 */
export function InterviewDrawer({ open, onClose, resumeSlug }: InterviewDrawerProps) {
  const [session, setSession] = useState(0);
  const [buildQueued, setBuildQueued] = useState(false);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const titleId = useId();

  // Move focus into the drawer on open and hand it back to where it was on close.
  useEffect(() => {
    if (!open) {
      return;
    }
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    titleRef.current?.focus();
    return () => {
      if (previous !== null && previous.isConnected) {
        previous.focus();
      }
    };
  }, [open]);

  const close = () => {
    if (buildQueued) {
      setBuildQueued(false);
      setSession((s) => s + 1);
    }
    onClose();
  };

  // Keep Tab and Shift+Tab inside the drawer; Escape closes it.
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      close();
      return;
    }
    if (event.key !== "Tab") {
      return;
    }
    const focusable = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>(FOCUSABLE),
    ).filter((el) => !el.hasAttribute("disabled"));
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (first === undefined || last === undefined) {
      return;
    }
    if (event.shiftKey && (document.activeElement === first || document.activeElement === titleRef.current)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  // Below the token dialog's z-50: a 401 mid-interview opens that dialog on top.
  return (
    <div hidden={!open} className="fixed inset-0 z-40 flex justify-end bg-canvas/80">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onKeyDown={onKeyDown}
        className="flex h-full w-full max-w-2xl flex-col gap-4 overflow-y-auto border-l border-line bg-panel p-6"
      >
        <div className="flex items-baseline justify-between gap-4">
          <h2 id={titleId} ref={titleRef} tabIndex={-1} className="text-base font-semibold text-ink">
            New Build Interview
          </h2>
          <button type="button" onClick={close} className={secondaryButton}>
            Close
          </button>
        </div>
        <DrawerBody
          key={session}
          open={open}
          resumeSlug={resumeSlug}
          onClose={close}
          onBuildQueued={() => setBuildQueued(true)}
        />
      </div>
    </div>
  );
}
