# 05 — web: priority checkpoint inbox and run board (chunk C3a)

Coder: The Mage (model tier strong, `opus`; agent type `bureau-web-specialist`; skills `novadiem-engineering` + `react-nextjs`)
Execution-profile: role-default
Plan: `../04-web-console-and-voice-intake.md` chunk C3 (Zone 2). Run plan Phase 3. Consumes prompt 01's endpoints, prompt 02's `usePoll`, and prompt 03's `OptionButtons`, `RatificationView` and `Console`'s `openInterview(resumeSlug)`.
ACs proven: AC-9, AC-10, AC-11, AC-25(iii), AC-31.
Reviewability: `web/src/lib/{inbox,board}.ts`, `web/src/components/{inbox,board}/`, `Console.tsx`, three test files; no new dependency. `InterviewDrawer.tsx` is not edited: use its props through `openInterview`. Stop before the run workspace (prompt 06).

Read first: `00-index.md` in this folder, sections "Precedence" and "Non-negotiable gotchas". They apply to this prompt.

## Do

1. `web/src/lib/inbox.ts`: the bounded fan-out. One `listRuns({status: "awaiting_human", limit: INBOX_RUN_LIMIT})`, then at most 25 `listCheckpoints(slug)` calls with `INBOX_CONCURRENCY` (5) in flight. Rows sort by kind `external_action`, `grill`, `genuine_fork`, then every other kind, then `raised_at` ascending. This is a display order of fetched rows, kept pure and tested. Never fetch more runs than the limit.
2. `web/src/components/inbox/CheckpointInbox.tsx`: refreshes every `INBOX_POLL_MS` and after each decision. Each row shows run slug and title, kind and question. A `grill` row shows a "Review spec" button that opens `RatificationView` for that run, with **no** inline decision buttons. Every other row renders `OptionButtons` from the checkpoint's own options. `applied: false` shows "Already decided" and refreshes. Header: "N shown of M open", where M is `queue.open_checkpoints` from `getTelemetry` (never a count of loaded rows standing in for M). Skeleton rows while loading, "No open checkpoints" when empty, an error state.
3. `web/src/lib/board.ts`: `boardColumn(run)`, one exhaustive switch over `RunStatus` with a `never` check:

   | Status (and phase) | Column |
   |---|---|
   | `queued` | Queued / Interviewing |
   | `awaiting_human` with phase `interview` | Queued / Interviewing |
   | `running` | Running |
   | `awaiting_human`, any other phase | Awaiting Human / Complete |
   | `paused` | Awaiting Human / Complete (badge "paused") |
   | `complete`, `failed`, `cancelled` | Awaiting Human / Complete (status badge) |

4. `web/src/components/board/RunBoard.tsx`: seven `listRuns` calls per refresh every `BOARD_POLL_MS`, one per status, limit `BOARD_ACTIVE_LIMIT` for `queued`, `running`, `awaiting_human`, `paused` and `BOARD_TERMINAL_LIMIT` for `complete`, `failed`, `cancelled`. Three columns; a column shows "showing N" when one of its lists hit its limit. Cards show slug, title, status, phase, workflow, `updated_at`, `pr_number` if any. Selecting a card calls `onSelect(slug)`. A card with status `awaiting_human` and phase `interview` also offers "Resume interview", which calls `openInterview(slug)`; the drawer then loads `GET /v1/runs/{slug}` and prefills from `decisions`. No other card has that button. Loading, empty and error states.
5. `web/src/components/Console.tsx`: mount both in Zone 2 and hold `selectedSlug` (prompt 06 renders the workspace from it). Pass the inbox one callback, `onGrillRevise(slug)`, which calls `openInterview(slug)`. It fires **only** when "Request Edits" is chosen in `RatificationView` on a `grill` checkpoint and the decide answers `applied: true`. Other kinds (`design_model`, `genuine_fork`, ...) can also carry an option `revise`: those are decided inline by `OptionButtons` and never open the drawer.
6. Tests:
   - `web/src/components/inbox/__tests__/inbox.test.tsx` (AC-9, AC-10, AC-25(iii)): exactly one `GET /v1/runs?status=awaiting_human&limit=25` and at most 25 checkpoint GETs; a `grill` row has "Review spec" and no inline approve; "approve" on an `external_action` row sends one decide `{"decision":"approve"}`; `applied: false` shows "Already decided" and refreshes; empty fan-out shows "No open checkpoints". AC-9: the ratification screen and the inbox render exactly the fixture's options, in `ordinal` order; a fixture with an extra option `hold` renders a third button with the API's label.
   - In the same inbox test file (AC-31(ii)): on a `grill` row, "Review spec" opens `RatificationView`; "Request Edits" sends exactly one `{"decision":"revise"}` decide and reopens the drawer for that run. On a `design_model` or `genuine_fork` row with a `revise` option, clicking it sends one `{"decision":"revise"}` decide and the drawer never opens. Render these two cases at the level that holds the drawer (`Console`), so "reopens" and "never opens" are both observable.
   - `web/src/components/board/__tests__/board.test.tsx` (AC-31(i)): a card with `status: "awaiting_human"`, `phase: "interview"` shows "Resume interview"; clicking it sends `GET /v1/runs/{slug}` and opens the drawer with each slot prefilled from that response's `decisions`; cards in any other status or phase have no such button. Render at the level that holds the drawer (`Console`).
   - In both AC-31 tests the request log holds no `POST /v1/runs` and no approve decide.
   - `web/src/lib/__tests__/board.test.ts` (AC-11): all seven statuses plus `awaiting_human` + `interview`.

## Checkpoint (green before 06)

Seams under test: inbox rendered behavior and request log; board "Resume interview" through to the prefilled drawer; inbox grill "Request Edits" through to the reopened drawer (and non-grill `revise` staying inline); `boardColumn`. Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these before handoff (for example: render inline buttons on a `grill` row, drop `status` from the runs query, send `paused` to Running, hardcode two options, reopen the drawer for any `revise`).

1. GW:

```sh
export NEXT_TELEMETRY_DISABLED=1; cd web && pnpm install --frozen-lockfile && pnpm lint && pnpm typecheck && pnpm test && pnpm build
```

2. Stage named paths under `web/`, commit, then run the guards from the worktree root. All exit 0.

G1 `backend-frozen`:
```sh
git diff --quiet b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211 HEAD -- src migrations tests ops pyproject.toml uv.lock
```
G2 `web-pins-exact`:
```sh
node -e 'const p=JSON.parse(require("child_process").execFileSync("git",["show","HEAD:web/package.json"]));const w={dependencies:{next:"16.4.6",react:"19.3.0","react-dom":"19.3.0","markdown-it":"15.2.2"},devDependencies:{"eslint-config-next":"16.4.6",tailwindcss:"4.3.3","@tailwindcss/postcss":"4.3.3",typescript:"5.9.3",eslint:"9.39.5",vitest:"5.1.2",vite:"8.4.6","@vitejs/plugin-react":"6.4.0",jsdom:"31.3.0","@testing-library/react":"16.3.3","@testing-library/dom":"10.4.2","@types/react":"19.3.4","@types/react-dom":"19.3.0","@types/node":"24.19.5"}};const bad=[];for(const s of Object.keys(w)){const a=p[s]||{};for(const k of new Set([...Object.keys(a),...Object.keys(w[s])]))if(a[k]!==w[s][k])bad.push(s+" "+k+": "+a[k]+" (want "+w[s][k]+")")}for(const s of ["peerDependencies","optionalDependencies","bundleDependencies","bundledDependencies","overrides","resolutions"])if(p[s])bad.push("unexpected "+s);if(p.pnpm&&p.pnpm.overrides)bad.push("unexpected pnpm.overrides");if(p.packageManager!=="pnpm@9.15.9")bad.push("packageManager: "+p.packageManager);if(bad.length){console.error(bad.join("\n"));process.exit(1)}'
```
G3 `verify-job-unchanged`:
```sh
python3 -c 'import re,subprocess,sys;g=lambda r:subprocess.run(["git","show",r+":.github/workflows/ci.yml"],capture_output=True,check=True).stdout;b=g("b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211");n=g("HEAD");t=n[len(b):].decode();ok=n.startswith(b) and re.match(r"\n?  web:\n",t) is not None and re.findall(r"(?m)^ {0,2}\S",t)==["  w"] and re.search(r"(?m)^    runs-on: ubuntu-latest$",t) is not None and "self-hosted" not in t;sys.exit(0 if ok else 1)'
```
G4 `cleanroom`:
```sh
python3 -c 'import subprocess,sys;r=subprocess.run(["git","grep","-nIE","-e","claude[.]ai","-e","/U[s]ers/","-e","/home/[a-z]","-e","[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+([.][A-Za-z0-9-]+)*[.][A-Za-z]{2,}([^A-Za-z0-9-]|$)","-e","(^|[^0-9.])(10([.][0-9]{1,3}){3}|192[.]168([.][0-9]{1,3}){2}|172[.](1[6-9]|2[0-9]|3[01])([.][0-9]{1,3}){2})([^0-9]|$)","HEAD","--","web",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake","tests/api/test_ops_routing.py","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py",":(exclude)web/pnpm-lock.yaml"],capture_output=True,text=True);r.returncode>1 and sys.exit(2);h=[l for l in r.stdout.splitlines() if "noreply@anthropic.com" not in l];print("\n".join(h));sys.exit(1 if h else 0)'
```
G5 `cleanroom-urls`:
```sh
python3 -c 'import re,subprocess,sys;r=subprocess.run(["git","grep","-ohIE","https?://[A-Za-z0-9.-]+","HEAD","--","web",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake","tests/api/test_ops_routing.py","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py",":(exclude)web/pnpm-lock.yaml"],capture_output=True,text=True);r.returncode>1 and sys.exit(2);h=sorted({re.sub(r"^.*://","",l) for l in r.stdout.splitlines()});bad=[x for x in h if not re.fullmatch(r"127[.]0[.]0[.]1|localhost|unpkg[.]com|www[.]w3[.]org|([a-z0-9-]+[.])+invalid",x)];print("\n".join(bad));sys.exit(1 if bad else 0)'
```
G7 `allowed-paths`:
```sh
python3 -c 'import fnmatch,subprocess,sys;a=["web/*",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake/*"];c=subprocess.run(["git","diff","--no-renames","--name-only","b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211","HEAD"],capture_output=True,text=True,check=True).stdout.split("\n");bad=[p for p in c if p and not any(fnmatch.fnmatchcase(p,g) for g in a)];print("\n".join(bad));sys.exit(1 if bad else 0)'
```
G6 `tree-clean` (run last):
```sh
test -z "$(git status --porcelain --untracked-files=all)"
```
