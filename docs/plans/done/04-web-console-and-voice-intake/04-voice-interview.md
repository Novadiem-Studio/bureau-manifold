# 04 — web: opt-in voice interview (chunk C2b)

Coder: The Mage (model tier strong, `opus`; agent type `bureau-web-specialist`; skills `novadiem-engineering` + `react-nextjs`)
Execution-profile: role-default
Plan: `../04-web-console-and-voice-intake.md` chunk C2 (voice half). Run plan Phase 2. Consumes prompt 03's `InterviewDrawer` and `RatificationView` and prompt 02's `usePoll`.
ACs proven: AC-6, AC-7(i) and (ii); the start-smoke part of AC-20.
Reviewability: `web/src/app/page.tsx`, `web/src/components/voice/`, the voice branch of `InterviewDrawer.tsx`, `Console.tsx` (passing `voiceAgentId` to the drawer), one test file; no new dependency. Stop rather than add the widget package, a backend route or a signed-URL flow.

Read first: `00-index.md` in this folder, sections "Precedence" and "Non-negotiable gotchas". They apply to this prompt.

## Do

1. `web/src/app/page.tsx` stays a server component: `await connection()` (from `next/server`), read `process.env.BUREAU_ELEVENLABS_AGENT_ID`, trim it, empty means unset, render `<Console voiceAgentId={value or null}/>`. This is the only server code in `web/`. Never a `NEXT_PUBLIC_*` variable.
2. `web/src/components/voice/loadWidget.ts`, the only file that uses `ELEVENLABS_WIDGET_SRC`: `loadWidget()` appends one `<script async src>` to `document.head` if not already present, resolves on `load`, rejects on `error` (and lets a later attempt retry).
3. `web/src/components/voice/VoiceTrigger.tsx`: the "Voice Interview (ElevenLabs)" button, rendered only when `voiceAgentId` is non-null. Declare the `elevenlabs-convai` element for JSX types in this folder.
4. Voice branch of `InterviewDrawer`, using the same step 1 fields as text. The drawer gains one more prop, `voiceAgentId: string | null`, passed by `Console`; keep `open`, `onClose` and `resumeSlug` as they are. The voice trigger appears only on step 1, so never on a resumed run.
   1. Click -> `startInterview` with the same body. If it fails, load nothing.
   2. On success -> `loadWidget()`. A load failure shows an error and leaves the text path usable.
   3. Render `<elevenlabs-convai agent-id={voiceAgentId} dynamic-variables={JSON.stringify({ run_slug, project_slug, run_title })}>`. No bearer or any other credential goes on the element.
   4. Poll `getRun(slug)` every `VOICE_POLL_MS` with `usePoll`, showing captured `decisions` as they arrive (display only). Stop when `run.phase === "spec_ratification"`, when `run.status` is `cancelled` or `failed`, on drawer close, or at `VOICE_POLL_DEADLINE_MS`, then show a "Check again" button.
   5. On `spec_ratification`, unmount the widget and show the shared `RatificationView` for that slug (no `preloaded`). Approval and revise work as in the text path.
   6. The operator can also finish by text in the same drawer: both surfaces write the same run.
5. `web/src/components/voice/__tests__/voiceInterview.test.tsx`, with `vi.mock("../loadWidget")` and a stub custom element. No test loads the real script or reaches any host. Use fake timers with `vi.advanceTimersByTimeAsync` inside `act`.
   - AC-6: with the agent id set, clicking issues `POST /v1/interviews`, then calls the loader once, then renders `<elevenlabs-convai>` with `agent-id` equal to the configured id and a `dynamic-variables` JSON carrying the run slug and no secret-like value; the fake returns phase `interview` then `spec_ratification`; the same ratification screen appears. No `POST /v1/checkpoints/*/decide` and no `POST /v1/runs` until "Ratify Spec & Start Build" is clicked, then exactly one `{"decision":"approve"}`.
   - AC-7(i): agent id unset, no voice trigger. (ii): set and not clicked, the loader spy has 0 calls and no `script` element has the widget URL as `src`. (iii) is already proven by `web/tests/fakeApi.test.ts` from prompt 01.
   - Also pin: a failed start never calls the loader.

## Checkpoint (green before 05; phase 2 integration gate)

Seams under test: the voice path of the drawer (element attributes, request log, loader calls) and the opt-in rule. Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these before handoff (for example: call the loader on drawer open, decide on reaching `spec_ratification`, render the trigger with a null id).

1. GW:

```sh
export NEXT_TELEMETRY_DISABLED=1; cd web && pnpm install --frozen-lockfile && pnpm lint && pnpm typecheck && pnpm test && pnpm build
```

2. The start smoke (phase 2 gate; run from the worktree root after GW, which built `web/.next`):

```sh
set -eu
PATH=/usr/bin:/bin:$PATH
export NEXT_TELEMETRY_DISABLED=1
cd web
tmp=$(mktemp -d)
free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()'; }
wait_up() { i=0; until curl -fsS -o /dev/null "$1" || [ "$i" -ge 120 ]; do i=$((i+1)); sleep 0.5; done; }
smoke() {
  port=$(free_port)
  BUREAU_ELEVENLABS_AGENT_ID="$1" node node_modules/next/dist/bin/next start -H 127.0.0.1 -p "$port" >"$tmp/start-$2.log" 2>&1 &
  srv=$!
  wait_up "http://127.0.0.1:$port/"
  code=$(curl -s -o "$tmp/page-$2.html" -w '%{http_code}' "http://127.0.0.1:$port/" || true)
  kill "$srv"; wait "$srv" 2>/dev/null || true
  [ "$code" = 200 ] || { echo "GET / returned $code"; exit 1; }
  if grep -qF 'convai-widget-embed' "$tmp/page-$2.html"; then echo "widget referenced in HTML"; exit 1; fi
  if grep -qF 'smoke-agent-id' "$tmp/page-$2.html"; then found=yes; else found=no; fi
  [ "$found" = "$2" ] || { echo "agent id in payload=$found, expected $2"; exit 1; }
}
smoke smoke-agent-id yes
smoke '' no
echo "start smoke ok"
```

3. Stage named paths under `web/`, commit, then run the guards from the worktree root. All exit 0.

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
