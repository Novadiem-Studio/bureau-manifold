# 02 — web: telemetry bar, direct dispatch and the poll hook (chunk C2a, first half)

Coder: The Mage (model tier strong, `opus`; agent type `bureau-web-specialist`; skills `novadiem-engineering` + `react-nextjs`)
Execution-profile: role-default
Plan: `../04-web-console-and-voice-intake.md` chunk C2 (Zone 1 bar). Run plan Phase 2. Consumes prompt 01's `endpoints.ts`, `types.ts`, `tokenStore`, `config.ts`, `errors.ts`, loading UI and `tests/fakeApi.ts`.
ACs proven: AC-12, AC-22, AC-28; the telemetry half of AC-25(ii).
Reviewability: `web/src/lib/usePoll.ts`, `web/src/components/{telemetry,dispatch}/`, `Console.tsx`, three test files and fixtures; no new dependency. Stop before the interview drawer and ratification (prompt 03).

`usePoll` is a contract that prompts 04, 05, 06 and 08 consume.

Read first: `00-index.md` in this folder, sections "Precedence" and "Non-negotiable gotchas". They apply to this prompt.

## Do

1. `web/src/lib/usePoll.ts`: `usePoll(load, opts)` where `load(signal: AbortSignal) => Promise<T>` and `opts = { intervalMs, enabled?, stopWhen?(data), deadlineMs? }`; returns `{ data, error, loading, expired, refresh }`. Aborts on unmount and on a superseded run, pauses when `document.hidden`, backs off exponentially on error up to 60 s. It subscribes to `tokenStore`: when a token is **set** (not cleared), every active poll runs at once and its backoff resets to `intervalMs`.
2. `web/src/components/telemetry/TelemetryBar.tsx`: polls `getTelemetry` every `TELEMETRY_POLL_MS`. "Active workers" = `queue.active_leases`, "Open spawns" = `queue.open_spawns`, "Open gates" = `queue.open_checkpoints`, and under "last 24 h" each of the six `tokens_24h` counters verbatim. No sum or derived number. Loading state with `aria-busy="true"`, error state with the mapped message.
3. `web/src/components/dispatch/DispatchForm.tsx`, the "New Build" form: project `<select>` filled from one `listProjects()` (values = `projects[].slug` in response order), slug, title, workflow (the six `WorkflowId` values, default `build-review-cold`), optional brief. Submit sends one `createRun` with exactly `slug`, `project_slug`, `title`, `workflow`, plus `initial_prompt` only when the brief is non-empty (the API rejects unknown keys). Show the returned `run.slug` as "Build queued". Loading, empty (no projects) and error states. This component never calls an interview or decide endpoint.
4. `web/src/components/Console.tsx`: mount the telemetry bar and the dispatch form in Zone 1.
5. Tests (with `installFakeApi` and fixtures in `web/tests/fixtures/`, shaped like `src/bureau/api/serializers.py`):
   - `web/src/components/telemetry/__tests__/telemetry.test.tsx` (AC-12, AC-25(ii)): values verbatim, loading `aria-busy`, mapped error.
   - `web/src/components/dispatch/__tests__/dispatch.test.tsx` (AC-22): one `GET /v1/projects`, one `POST /v1/runs` with exactly the expected keys, no `POST /v1/interviews`, no decide, "Build queued" with the slug.
   - `web/src/lib/__tests__/usePoll.test.ts` (AC-28, fake timers): a poll in error backoff after a 401 refetches at once on `tokenStore.set`, carries the new header, and the next interval is the base one. With fake timers advance time with `await act(() => vi.advanceTimersByTimeAsync(ms))`; Testing Library's `waitFor` does not see Vitest's fake timers.
   - Test files live under `web/src`, so they may not contain `fetch(` or the banned storage strings.

## Checkpoint (green before 03)

Seams under test: `TelemetryBar` rendered values and states, `DispatchForm` request body, `usePoll` refetch on token set. Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these before handoff (for example: sum two counters, send an empty `initial_prompt`, ignore the token subscription).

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
