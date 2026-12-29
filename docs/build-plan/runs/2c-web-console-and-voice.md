# Run 2c — 4-Zone Next.js 16.4.6 Web Console, text + opt-in ElevenLabs Voice intake, and written `spec v1` ratification UI

Phase: Milestone 2 — Intake, External Bridge, Web Console & Ops
Status: done 2026-12-29
Size: M (4 chunks)
Depends on: 2b
Workflow & Plan: `execute-plan` on `docs/plans/done/04-web-console-and-voice-intake.md`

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
- 2026-12-26 21:42 MST: launched by the Envoy as a Delegate subagent, RUN_DIR `.bureau/runs/20261226-2c-web-console-and-voice/`, base `main@b1f7f61`. Usage at launch: weekly 50%, no 5-hour window open.
- 2026-12-26 22:02 MST: an app restart stopped the Delegate, Conductor and Architect mid-spec. Found and resumed 2026-12-27 23:36 MST from `state.json`; the Conductor was re-spawned and ran cleanly from then on.
- 2026-12-28 00:20 MST: checkpoint 01 (design model) PROCEED on cold review 01-2, after 01-1 REVISE for untested deliverables.
- 2026-12-28 22:19 MST: checkpoint 02 (build gate) approved by the operator with every recommendation: route variant (a) (read-only `GET /v1/ops/routing` in four backend files), the `web` CI job on `ubuntu-latest`, self-hosted Compose hosting (plan 08), no Claude Design handoff with an `/impeccable` audit before ready, and the stated defaults.
- 2026-12-28 23:25 MST: checkpoint 03 (Phase 1, prompt 01) PROCEED on `2ca45f0`. Issue #62, draft PR #63. Weekly Fable usage 81% tripped the 80% rule; the operator chose to run on ("Go now", then "fine to run it out" before the Tuesday reset).
- 2026-12-29 02:00 MST: checkpoint 04 (Phase 2, prompts 02-04) PROCEED on `6fd49fa`. The dev rewrite check (AC-20) and the start smoke run as CI `web` steps.
- 2026-12-29 03:11 MST: checkpoint 05 (Phase 3, prompts 05-06) PROCEED on `677dfae`.
- 2026-12-29 04:26 MST: checkpoint 06 (Phase 4, prompts 07-08) PROCEED on `87390e6`. Backend diff is exactly the four approved route files. AC-18 proven on Postgres in CI; AC-29 (real-API 401 then 200) run locally against a throwaway Postgres 17.
- 2026-12-29 05:13 MST: checkpoint 07 (final): `/impeccable` audit SHIP-WITH-FIXES (14/20), fixes built and reviewed, PR #63 ready on `fe125b4`.
- 2026-12-29 05:21 MST: terminal gate on `fe125b4`: final gate green in CI mode, whole-PR cold review 07-2 PROCEED (07-1 discarded: it could not read the 14k-line diff), paired.
- 2026-12-29 05:24 MST: merged as `0ba15db` after the Envoy's second-pass Challenger PROCEED (0 blockers, 4 warnings), paired with the green final gate. CI on the head: `verify` 1297 passed on Postgres 17, `web` 217 tests passed. Exit criteria met. Follow-ups #64 to #73.
