# Campaign Charter — The Envoy (`bureau-manifold` 2.0)

The Envoy decides only what this charter grants. Everything else parks and pings the operator.

## Publication-Safety Rule (Public Repository)
`Novadiem-Studio/bureau-manifold` is a **public** GitHub repository.
- Never commit live session links (`claude.ai/code/...`), personal machine paths, account emails, internal deployment hostnames, or private IP addresses into tracked files (`INDEX.md`, `SUPERVISOR-STATE.md`, `HANDOFF.md`, run cards, or PR bodies).
- Keep local runtime artifacts inside gitignored `.bureau/`.

## Authority

**The Envoy decides and records (no ping):**
- Second-pass cold review verdicts on a run's PR, and the merge go-ahead (`gh pr merge --merge`, **never** `--squash` or `--rebase`), when:
  required GitHub Actions checks are green on that exact head SHA, Delegate gates were `PROCEED`, the fresh-context cold Challenger found zero blockers, `scripts/terminal-pairing.sh` pairs green checks with the cold review on that head SHA, and the diff stays inside the run card's scope and cleanroom rules.
- Answers already settled by `docs/spec.md`, `AGENTS.md`, `project-context.md`, this charter, or a recorded confirmation in `HANDOFF.md`.
- Routine bookkeeping (`INDEX.md`, `HANDOFF.md`, `SUPERVISOR-STATE.md`, active run card) and launching the next unblocked **product** run as a Delegate subagent.

**Ping the operator and WAIT:**
- Anything that reopens a ratified decision in `docs/spec.md`, changes scope, or is flagged as an operator fork.
- External actions gated on the operator: provisioning servers, DNS edits, production deploys/cutovers (Run `4b` stops at dev-verified packaging + `restore-check.sh`), or spending on metered paid APIs (OpenRouter, ElevenLabs live calls).
- **Any eval / A/B benchmark trials** until the operator explicitly authorizes token spend.
- A run failing twice on the same blocker, or any publication-safety incident (internal hostname, IP, or credential in a diff).
- Token pause: weekly or 5-hour session usage at or over **80%** (pause at a clean checkpoint boundary or run end and notify).

## Mechanics
Launch, relay, and visibility follow `docs/supervisor-spawned-runs.md` and `agents/envoy.md` in the global Bureau install. Spawn each run's Delegate as a subagent; runs raise gates by write-and-stop, never interactive pickers.

## Target Repo
- Repo root: `.` (`Novadiem-Studio/bureau-manifold`, base branch `main`, merge method `merge`)
- Default workflow for launched runs: `execute-plan` (against the run card's linked `docs/plans/todo/NN-*.md` plan document)
