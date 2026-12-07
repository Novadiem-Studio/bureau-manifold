# Run 2c — 4-Zone Next.js 16.4.6 Web Console, text + opt-in ElevenLabs Voice intake, and written `spec v1` ratification UI

Phase: Milestone 2 — Intake, External Bridge, Web Console & Ops
Status: pending
Size: M (4 chunks)
Depends on: 2b
Workflow & Plan: `execute-plan` on `docs/plans/todo/04-web-console-and-voice-intake.md`

## Why this run exists
Delivers the 4-zone operator console (`web/`) on the exact studio frontend pins (`next@16.4.6`, `react@19.3.0`, `tailwindcss@4.3.3`, `pnpm@9.15.9`), wiring both text spec interviews and the opt-in ElevenLabs Voice Agent widget/link into the mandatory written `spec v1` ratification drawer, checkpoint inbox, live run workspace, artifact diffs, and `health_probes` Ops tab.

## Scope — chunks C1–C4
- **C1** `web/` scaffold with exact pinned dependencies, typed `/v1/*` API client, and `web` CI job in `.github/workflows/ci.yml`.
- **C2** Zone 1 (Telemetry + Dispatch Bar), Spec Intake Interview drawer (text chat + explicit opt-in ElevenLabs Voice Agent widget/link trigger), and written `spec v1` ratification gate screen.
- **C3** Zone 2 (Priority Checkpoint Inbox + 3-Column Run Board) and Zone 3 (Docked Run Workspace: phase timeline, spawn token ledger, gate logs, Challenger findings, `v1 -> v2` unified artifact diff viewer, and live steering chat).
- **C4** Zone 4 (Ops telemetry, generic `health_probes` cards/controls, and routing/escalation policy view).

## Acceptance criteria owned
`AC-5` and UI half of `AC-7`.

## Out of scope
Backend schema/workflow changes (`3a`, `3b`).

## Exit criteria
- `pnpm lint`, `pnpm typecheck`, `pnpm test`, and `pnpm build` pass locally and in GitHub Actions CI.
- UI tests prove text and voice intake flows land on the written `spec v1` ratification gate and never auto-start builds without explicit ratification.

## Run log
_(Populated by The Envoy and the run's Delegate at adoption and close-out.)_
