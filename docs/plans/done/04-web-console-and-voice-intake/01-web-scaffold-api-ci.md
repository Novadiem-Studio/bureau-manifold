# 01 — web: scaffold, typed API client, token flow, shell and CI job (chunk C1)

Coder: The Mage (model tier strong, `opus`; agent type `bureau-web-specialist`; skills `novadiem-engineering` + `react-nextjs`)
Execution-profile: role-default
Plan: `../04-web-console-and-voice-intake.md` chunk C1. Run plan Phase 1. No web analog exists in the repo; this prompt sets the patterns.
ACs proven: AC-1 (local), AC-2, AC-3, AC-7(iii), AC-15, AC-17, AC-25(i), AC-27, AC-30; the rewrite-check part of AC-20.
Reviewability: a new `web/` tree and an appended block in `.github/workflows/ci.yml`; generated `web/pnpm-lock.yaml` and Next's own `tsconfig.json` rewrite are expected. This is larger than a normal prompt because the chunk is one unit. Stop instead of touching `src/`, `tests/`, `migrations/`, `ops/`, or adding a dependency.

Read first: `00-index.md` in this folder, sections "Precedence" and "Non-negotiable gotchas". They apply to this prompt.

## Do

1. `web/package.json`: `"packageManager": "pnpm@9.15.9"`, exactly these packages and versions, no ranges, no other sections of dependencies, overrides or resolutions:
   - dependencies: `next` 16.4.6, `react` 19.3.0, `react-dom` 19.3.0, `markdown-it` 15.2.2
   - devDependencies: `eslint-config-next` 16.4.6, `tailwindcss` 4.3.3, `@tailwindcss/postcss` 4.3.3, `typescript` 5.9.3, `eslint` 9.39.5, `vitest` 5.1.2, `vite` 8.4.6, `@vitejs/plugin-react` 6.4.0, `jsdom` 31.3.0, `@testing-library/react` 16.3.3, `@testing-library/dom` 10.4.2, `@types/react` 19.3.4, `@types/react-dom` 19.3.0, `@types/node` 24.19.5
   - scripts: `dev` = `next dev`, `build` = `next build`, `start` = `next start`, `lint` = `eslint .`, `typecheck` = `next typegen && tsc --noEmit`, `test` = `vitest run`
   Commit `web/pnpm-lock.yaml`. pnpm comes from corepack. No `@types/markdown-it` (the package ships types).
2. `web/tsconfig.json`: `strict`, `noUncheckedIndexedAccess`. Use relative imports; add no path alias and no barrel files. Next rewrites `tsconfig.json` defaults on build and on dev, so run `pnpm build` and one `next dev` start, then commit the resulting file, so later gates leave the tree clean.
3. `web/eslint.config.mjs` (flat config): spread `eslint-config-next/core-web-vitals` and `eslint-config-next/typescript`, then add these bans, which apply to every linted file (`tests/` included) apart from the one `src/lib/api/**` exception below:
   - `no-restricted-globals`: `fetch`, `localStorage`, `sessionStorage`.
   - `no-restricted-properties`: `window.localStorage`, `window.sessionStorage`, `document.cookie`, `window.fetch`, `globalThis.fetch`, `self.fetch`.
   - `no-console`: error in `src/**`.
   - For `src/lib/api/**` only, the `fetch` bans lift and the storage and cookie bans stay. In flat config a later entry for the same rule **replaces** its options, so the override must list the remaining bans again.
   - Later gates lint a tree that already holds `.next/`. Run `pnpm lint` again after `pnpm build`; if it is not green, add `.next/**` and `next-env.d.ts` to the config's ignores.
4. `web/postcss.config.mjs` (`@tailwindcss/postcss`). `web/next.config.ts` exports a phase function: only when `phase === PHASE_DEVELOPMENT_SERVER` it returns `rewrites` of `/v1/:path*` to `${BUREAU_API_ORIGIN}/v1/:path*`, with `BUREAU_API_ORIGIN` defaulting to `http://127.0.0.1:8000`; build and start get no rewrites. Also `poweredByHeader: false`, `reactStrictMode: true`. No `output` setting.
5. `web/vitest.config.mts`: `plugins: [react()]`, `test.environment: "jsdom"`, `test.setupFiles: ["./tests/setup.ts"]`. `web/tests/setup.ts` runs Testing Library `cleanup` after each test.
6. `web/tests/fakeApi.ts`: `installFakeApi(routes)` replaces `globalThis.fetch` with `vi.stubGlobal`, matches `method + path` (query string included) against fixture responses or per-test handlers, records every request `{method, path, headers, body}` in `requestLog`, and **throws for any URL that does not start with `/v1/`** (AC-7(iii)). It returns `{ requestLog, fetch }`, where `fetch` is the very function it stubbed, so a test can call the fake as `api.fetch(...)` without naming the banned global. Fixtures go in `web/tests/fixtures/*.json`: invented (`acme-org/atlas-service`, slugs such as `atlas-login-audit`), no tokens, shaped like the serializers.
7. `web/src/lib/api/types.ts`: one type per serializer in `src/bureau/api/serializers.py`, field for field: `Run`, `Project`, `Checkpoint`, `CheckpointOption`, `Spawn`, `GateRun`, `Verdict`, `Finding`, `Artifact` (`content_text` optional), `RunDetail`, `InterviewState`, `InterviewStart`, `InterviewFinish`, `Probe`, `Telemetry` (host fields nullable), `ArtifactDiff`, `Command`, `ApiErrorBody` (`{error}` and the 422 `{error:"invalid_request", fields:[{loc,msg}]}`). String unions come from `src/bureau/models.py` (`RunStatus`, `WorkflowId`, `RuntimeId`, `ArtifactKind`, `CheckpointKind`) and `SpecSlot` from `src/bureau/rules/interview.py`. No `any`. Add one `shortcut:` comment: types are hand-mirrored; move to OpenAPI codegen if the surface outgrows one reviewer.
8. `web/src/lib/api/client.ts`: `apiFetch(method, path, body?, signal?)`. Relative `/v1/` paths only (throw on anything else), `cache: "no-store"`, `Authorization: Bearer <token>` only when the token store holds one, parse JSON, turn errors into `ApiError { status, code, fields? }`. On 401: call the token store's `clear()`, then reject. No automatic retry. This is the only file tree that calls `fetch`.
9. `web/src/lib/auth/token.ts`: an in-memory `tokenStore` with `get()`, `set(token)`, `clear()`, `subscribe(listener)` (returns unsubscribe). `set` and `clear` always notify, with the token or `null`; `clear` notifies even when already empty, so the dialog opens on a first 401. Nothing is persisted. Prompt 02's poll hook subscribes to this.
10. `web/src/lib/api/endpoints.ts`: exactly these 17 typed functions, each passing an optional `AbortSignal`. Later prompts consume these names. Request bodies are the models in `src/bureau/api/app.py` (they forbid unknown keys).

    | Function | Method and path |
    |---|---|
    | `getTelemetry` | GET `/v1/ops/telemetry` |
    | `listProjects` | GET `/v1/projects` |
    | `listRuns({status, limit})` | GET `/v1/runs?status=<s>&limit=<n>` (this query order) |
    | `createRun` | POST `/v1/runs` |
    | `getRun(slug)` | GET `/v1/runs/{slug}` |
    | `sendRunMessage(slug, message)` | POST `/v1/runs/{slug}/messages` |
    | `listCheckpoints(slug)` | GET `/v1/runs/{slug}/checkpoints` |
    | `decideCheckpoint(id, decision)` | POST `/v1/checkpoints/{id}/decide` |
    | `startInterview` | POST `/v1/interviews` |
    | `answerInterview(slug, body)` | POST `/v1/interviews/{slug}/answers` |
    | `finishInterview(slug)` | POST `/v1/interviews/{slug}/finish` |
    | `getArtifact(slug, kind, name, versionNo)` | GET `/v1/runs/{slug}/artifacts/{kind}/{name}?version_no=<n>` |
    | `getArtifactDiff(slug, kind, name, from, to)` | GET `.../artifacts/{kind}/{name}/diff?from_version=<a>&to_version=<b>` (this query order) |
    | `listProbes` | GET `/v1/ops/probes` |
    | `upsertProbe` | POST `/v1/ops/probes` |
    | `runProbes` | POST `/v1/ops/probes/run` |
    | `deleteProbe(slug)` | DELETE `/v1/ops/probes/{slug}` |

    Add no routing-policy function; prompt 08 adds it under variant (a).
11. `web/src/lib/config.ts`: `TELEMETRY_POLL_MS = 10000`, `BOARD_POLL_MS = 15000`, `INBOX_POLL_MS = 30000`, `WORKSPACE_POLL_MS = 5000`, `VOICE_POLL_MS = 3000`, `VOICE_POLL_DEADLINE_MS = 1800000`, `BOARD_ACTIVE_LIMIT = 50`, `BOARD_TERMINAL_LIMIT = 10`, `INBOX_RUN_LIMIT = 25`, `INBOX_CONCURRENCY = 5`, `LOADER_DELAY_MS = 300`, `ELEVENLABS_WIDGET_SRC = "https://unpkg.com/@elevenlabs/convai-widget-embed@0.35.0"`.
12. `web/src/lib/errors.ts`: a pure error-code to message map for the codes in `src/bureau/exceptions.py`, with a fallback; a 422 shows its `loc`/`msg` pairs as given. `src/lib/` never imports from `src/components/`.
13. Loading UI, CSS only, no spinner library: `web/src/components/ui/Skeleton.tsx` (`aria-hidden`; its container carries `aria-busy`), `web/src/components/ui/DelayedLoader.tsx` (nothing before `LOADER_DELAY_MS`, then `role="status"`), loader keyframes in `globals.css` animating only `transform`/`opacity`, coloured from a token, with a `prefers-reduced-motion` rule that shows a static "Loading...".
14. App shell: `web/src/app/layout.tsx` (system font stack, no `next/font/google`, `robots: noindex`, title), `page.tsx` (server component rendering `<Console voiceAgentId={null}/>`; prompt 04 adds the env read), `error.tsx` (`role="alert"` fallback with a "Try again" button calling `reset`), `global-error.tsx`, `globals.css` (design tokens in `@theme`), `icon.svg`. No route handlers, server actions, `proxy.ts`, `middleware.ts`, ISR or `next/image`.
15. `web/src/components/Console.tsx` (`voiceAgentId: string | null` prop): four labelled, empty zones (Zone 1 telemetry and dispatch, Zone 2 inbox and board, Zone 3 run workspace, Zone 4 ops). `web/src/components/auth/TokenDialog.tsx`: opens when the token store notifies `null` (a 401), `type="password"`, `autocomplete="off"`, labelled, saves with `tokenStore.set`. With no 401 it never opens, and requests carry no `Authorization` (open mode).
16. `web/.gitignore`: `node_modules`, `.next`, `next-env.d.ts`, `*.tsbuildinfo`, `.env*.local`.
17. `web/.env.example`: `BUREAU_ELEVENLABS_AGENT_ID=` (empty = voice off) and `BUREAU_API_ORIGIN=http://127.0.0.1:8000`.
18. `web/README.md`: how to run; how to get a dev bearer (`.venv/bin/python -m ops.dev_token` with the same `BUREAU_AUTH_*` / `BUREAU_JWT_SECRET` values the API runs with; it lasts 15 minutes and lives in memory only); that `/v1` under `next start` needs a reverse proxy in front (a later packaging run); and the operator-side voice agent setup, done outside this repo: a public ElevenLabs agent restricted to the console origin, the bare-root MCP server as its tool source with a bearer that outlives a call, a prompt that passes `{{run_slug}}` as `run_slug`, and an MCP tool allowlist that **must be exactly** `guide_get`, `interview_answer`, `interview_finish`, so the agent can never ratify its own spec or start a build. No URLs in this file beyond loopback; name outside docs in plain text.
19. `.github/workflows/ci.yml`: **append only**. The file ends with `run: uv run pytest -v` and a newline; add one blank line and then this block. No other byte changes, and `  web:` stays the only line in the new text indented two spaces or fewer.

    ```yaml
      web:
        runs-on: ubuntu-latest
        permissions:
          contents: read
        defaults:
          run:
            working-directory: web
        env:
          NEXT_TELEMETRY_DISABLED: "1"
        steps:
          - name: Checkout repository
            uses: actions/checkout@v4
          - name: Set up Node 24
            uses: actions/setup-node@v4
            with:
              node-version: 24
          - name: Enable corepack (pnpm from packageManager)
            run: corepack enable
          - run: pnpm install --frozen-lockfile
          - run: pnpm lint
          - run: pnpm typecheck
          - run: pnpm test
          - run: pnpm build
    ```
    (Indentation in the file: `web:` at two spaces, its keys at four.)
20. Tests:
    - `web/src/lib/api/__tests__/client.test.ts` (AC-15): no `Authorization` before a token is set; a 401 clears the token and notifies the token store's subscribers with `null`; after `tokenStore.set("test-bearer-token")` the next request carries `Authorization: Bearer test-bearer-token`; a non-`/v1` path throws. It imports no component: `src/lib/` never imports `src/components/`.
    - `web/src/components/auth/__tests__/tokenDialog.test.tsx` (AC-15): the dialog is closed at first; it opens when the store reports the token cleared after a 401; after a token is entered and saved, the next request carries `Authorization: Bearer test-bearer-token`.
    - `web/tests/fakeApi.test.ts` (AC-7(iii)): with `api = installFakeApi([])`, `api.fetch("https://elevenlabs.invalid/x")` and `api.fetch("//unpkg.com/x")` both throw, and nothing is added to `requestLog`.
    - `web/src/app/__tests__/error.test.tsx` (AC-25(i)).
    - `web/src/components/ui/__tests__/loading.test.tsx` (AC-30, fake timers).
    - `web/tests/static.test.ts`: every file under `web/src` and `web/tests` has no JWT-shaped literal (`/eyJ[A-Za-z0-9_-]{10,}\./`) and not the string `NEXT_PUBLIC_` (build the needle at runtime as `["NEXT", "PUBLIC_"].join("_")`); every file under `web/src` has none of `localStorage`, `sessionStorage`, `document.cookie`, and no `fetch(` outside `web/src/lib/api/` (AC-15, AC-27); `globals.css` holds the loader keyframes and a `prefers-reduced-motion` rule (AC-30).

## Checkpoint (green before 02)

Seams under test: `apiFetch` (path restriction, bearer header, 401 clear and notify), `TokenDialog` behavior on 401, the fake API's refusal of non-`/v1/` URLs (`web/tests/fakeApi.test.ts`), `DelayedLoader`/`Skeleton` rendering, `error.tsx`, and the static scan. Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these before handoff (for example: always send the header, drop the 401 `clear()`, set the delay to 0, add `localStorage` to a source file).

1. GW:

```sh
export NEXT_TELEMETRY_DISABLED=1; cd web && pnpm install --frozen-lockfile && pnpm lint && pnpm typecheck && pnpm test && pnpm build
```

2. The rewrite check (A-3). If it fails, stop and report it; do not add a Next-side proxy.

```sh
set -eu
PATH=/usr/bin:/bin:$PATH
export NEXT_TELEMETRY_DISABLED=1
cd web
tmp=$(mktemp -d)
free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()'; }
wait_up() { i=0; until curl -fsS -o /dev/null "$1" || [ "$i" -ge 120 ]; do i=$((i+1)); sleep 0.5; done; }
echo_port=$(free_port); dev_port=$(free_port)
node -e 'require("http").createServer((q,s)=>{s.setHeader("content-type","application/json");s.end(JSON.stringify({auth:q.headers.authorization||null,path:q.url}))}).listen(Number(process.argv[1]),"127.0.0.1")' "$echo_port" &
echo_pid=$!
BUREAU_API_ORIGIN="http://127.0.0.1:$echo_port" node node_modules/next/dist/bin/next dev -H 127.0.0.1 -p "$dev_port" >"$tmp/dev.log" 2>&1 &
dev_pid=$!
wait_up "http://127.0.0.1:$dev_port/v1/health"
body=$(curl -s -H 'Authorization: Bearer smoke-token' "http://127.0.0.1:$dev_port/v1/health" || true)
kill "$dev_pid" "$echo_pid"; wait "$dev_pid" "$echo_pid" 2>/dev/null || true
case "$body" in *'"auth":"Bearer smoke-token"'*'"path":"/v1/health"'*) echo "dev smoke ok";; *) echo "rewrite check failed: $body"; exit 1;; esac
```

3. Stage named paths (`web`, `.github/workflows/ci.yml`; check `git status` first), commit, then run the guards from the worktree root. All exit 0.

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
