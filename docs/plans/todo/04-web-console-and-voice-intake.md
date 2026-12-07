# Plan 04 — 4-Zone Next.js 16.4.6 Web Console & Opt-In ElevenLabs Voice Intake

- **Campaign Run:** `2c`
- **Milestone / Criteria:** Milestone 2 (`AC-5`, UI half of `AC-7`)
- **Depends on:** `2b`
- **Primary Owner Domain:** Web Frontend (`The Mage`, `bureau-web-specialist` with `react-nextjs`)

## 1. Objective
Build the `web/` operator console on `next@16.4.6`, `react@19.3.0`, `tailwindcss@4.3.3`, and `pnpm@9.15.9`, delivering the 4-zone control surface, the optional Spec Intake Interview drawer (alongside direct job hand-off via `run_create`; supporting both text chat and an opt-in ElevenLabs Conversational AI Voice Agent widget/link wired to `interview_*`), the written `spec v1` ratification gate UI for interview-started runs, artifact version diffs, and the Ops telemetry & `health_probes` view.

## 2. Scope & Chunks
1. **C1 — `web/` Scaffold, Strict TypeScript API Client & CI Job (`Mage`):**
   - Scaffold `web/` with exact studio pins (`next@16.4.6`, `eslint-config-next@16.4.6`, `react@19.3.0`, `react-dom@19.3.0`, `tailwindcss@4.3.3`, `@tailwindcss/postcss@4.3.3`, `pnpm@9.15.9`).
   - Build typed server/client API layer against `/v1/*` and add a `web` verification job (`pnpm install --frozen-lockfile`, `pnpm lint`, `pnpm typecheck`, `pnpm test`, `pnpm build`) to `.github/workflows/ci.yml`.
2. **C2 — Zone 1 (Telemetry + Dispatch Bar) & Spec Intake Drawer (`Mage`):**
   - Top telemetry bar (active workers, open gates, spawn token counters) + `"New Build Interview"` drawer driving `/v1/interviews/*` in text mode AND offering an explicit opt-in `"Voice Interview (ElevenLabs)"` trigger (renders the configured ElevenLabs Agent WebRTC widget / shareable mobile call link only when clicked so zero metered voice minutes run unprompted).
   - Written `spec v1` ratification view showing structured `run_decisions` + rendered `spec.md` with `"Ratify Spec & Start Build"` (`approve`) and `"Request Edits"` (`revise`) actions.
3. **C3 — Zone 2 (Priority Gate Inbox + 3-Column Run Board) & Zone 3 (Docked Run Workspace) (`Mage`):**
   - Priority Checkpoint Inbox (`external_action`, `grill`, `genuine_fork`) with one-click option buttons (`approve`, `hold`, `retry`, `cancel`).
   - 3-column Run Board (`Queued / Interviewing`, `Running`, `Awaiting Human / Complete`) + docked Run Workspace showing phase timeline, per-spawn token ledger, gate logs, Challenger findings, `v1 -> v2` unified artifact diff viewer, and live steering chat (`POST /v1/runs/{slug}/messages`).
4. **C4 — Zone 4 (Ops Telemetry, `health_probes` & Routing Policy Table) (`Mage`):**
   - Generic `health_probes` status cards + add/toggle controls and read-only view of `routing_tiers`, `role_policies`, and `escalation_rungs`.

## 3. Acceptance & Exit Criteria
- `pnpm lint`, `pnpm typecheck`, `pnpm test`, and `pnpm build` succeed cleanly in `web/` and in GitHub Actions CI.
- Component/integration tests verify that completing a text or ElevenLabs voice interview lands on the written `spec v1` ratification screen and never dispatches build execution until the operator clicks ratify.
