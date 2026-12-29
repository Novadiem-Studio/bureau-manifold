# 03 — web: text interview drawer and written ratification (chunk C2a, second half)

Coder: The Mage (model tier strong, `opus`; agent type `bureau-web-specialist`; skills `novadiem-engineering` + `react-nextjs`)
Execution-profile: role-default
Plan: `../04-web-console-and-voice-intake.md` chunk C2 (text half). Run plan Phase 2. Consumes prompt 01's `endpoints.ts`, `types.ts`, `errors.ts`, loading UI and `tests/fakeApi.ts`, and prompt 02's `Console.tsx` Zone 1.
ACs proven: AC-5, AC-8, AC-16; the pending-decide half of AC-25(ii).
Reviewability: `web/src/lib/checkpoints.ts`, `web/src/components/{intake,checkpoints}/`, `Console.tsx`, one test file and fixtures; no new dependency. Stop before voice (prompt 04), inbox or board (prompt 05).

Three things built here are contracts that prompts 04, 05 and 06 consume: `RatificationView`, `OptionButtons`, and `InterviewDrawer` with its `Console` callback.

Read first: `00-index.md` in this folder, sections "Precedence" and "Non-negotiable gotchas". They apply to this prompt.

## Do

1. `web/src/lib/checkpoints.ts` (pure): option label. For `kind === "grill"`, `approve` shows "Ratify Spec & Start Build" and `revise` shows "Request Edits"; every other key, and every other kind, shows the API's `label`. Options are sorted by `ordinal`.
2. `web/src/components/checkpoints/OptionButtons.tsx`: props `{ checkpoint, onDecided(optionKey, result) }`. One button per `checkpoint.options` entry, nothing hardcoded. A click sends one `decideCheckpoint(checkpoint.id, option_key)`; while pending all buttons are `disabled` with `aria-busy="true"` and a second click sends nothing. `applied: false` shows "Already decided"; a 409 `wrong_phase` shows the mapped message and lets the caller refresh.
3. `web/src/components/intake/SpecMarkdown.tsx`: `markdown-it` with `html: false`, `linkify: false`, rendered through `dangerouslySetInnerHTML`, with a `shortcut:` comment naming that trust boundary. It is the only place in `web/` that does this.
4. `web/src/components/intake/RatificationView.tsx`: props `{ runSlug, preloaded?, onDecided(optionKey, result), onClose? }`, where `preloaded = { spec, checkpoint, decisions }` (the finish response's `spec` and `checkpoint` plus the latest decisions). Without `preloaded`: `getRun(runSlug)`, take the open `grill` checkpoint with the highest `seq_no`, find the artifact in `artifacts[]` whose `id` equals its `artifact_version_id`, and `getArtifact(runSlug, "spec", "spec.md", version_no)`. Shows heading "Written spec v{version_no}" (the number from the API), the decisions as plain-text `key` -> `value`, `content_text` through `SpecMarkdown`, the checkpoint `question`, and `OptionButtons`. After `approve` it shows "Build queued". Loading, empty (no open grill) and error states.
5. `web/src/components/intake/InterviewDrawer.tsx`, "New Build Interview". `Console` owns its props: `{ open: boolean, onClose(), resumeSlug: string | null }`. No other prefill input: with a `resumeSlug` the drawer loads the run itself.
   - Step 1 fields (only when `resumeSlug` is null): slug, project (from `listProjects`), title, workflow (as above), optional brief. "Start text interview" -> `startInterview`. Render `external_context.text`, when present, as plain text (untrusted, never Markdown or HTML).
   - Step 2: five labelled textareas in this order: `outcome`, `scope`, `non_goals`, `risk_surfaces`, `acceptance_criteria`, each with a fixed prompt line in the UI. A turn's body is `{"answers":[{"slot","value"}, ...], "question": ""}`, holding only the **changed** slots whose value is non-blank after trimming (a blank value is a 400). If no slot changed, do not call the answers route at all (an empty list is a 422, `answers` has `min_length=1`). The API also answers 400 to a value with an H1/H2 heading line or a setext underline line: show the mapped error. "Still needed" is the latest response's `missing_slots`; never computed client-side.
   - "Finish and draft spec" is enabled when the latest `missing_slots` is empty, or unknown (resume). A 400 `spec_incomplete` shows "Answer every section first".
   - Resume (`resumeSlug`, or after a revise): `getRun(slug)`, prefill from `decisions`. Each `decisions[].key` is the bare `SpecSlot` name (`answer_interview` in `src/bureau/services/interviews.py` stores the slot as the decision key), so `{key: "non_goals", value}` fills the `non_goals` textarea. Ignore any key that is not one of the five. Fixtures use the same shape.
   - Finish -> `finishInterview` -> `RatificationView` with `preloaded`.
   - `revise` returns to step 2, prefilled from `getRun(slug).decisions`; answering and finishing again shows the new version label.
   - No code path in the drawer calls `createRun`.
6. `web/src/components/Console.tsx`: hold the drawer state (`open`, `resumeSlug`) with one `openInterview(resumeSlug: string | null)` callback, a "New Build Interview" button in Zone 1 calling `openInterview(null)`, and the drawer mounted with those props (give it a `key` from `resumeSlug` so a new target resets it). Prompts 05 and 06 call `openInterview(slug)`.
7. Tests (with `installFakeApi` and fixtures in `web/tests/fixtures/`; fixtures shaped like `src/bureau/api/serializers.py`):
    - `web/src/components/intake/__tests__/textInterview.test.tsx` (AC-5, AC-8, AC-16, AC-25(ii)): start, answers for all five slots, finish lands on ratification with decisions, spec text, the API's version label and the checkpoint's options. **Until "Ratify Spec & Start Build" is clicked the request log holds no `POST /v1/checkpoints/*/decide` and no `POST /v1/runs`**; after it, exactly one decide with body `{"decision":"approve"}`. "Request Edits": exactly one `{"decision":"revise"}`, no `POST /v1/runs`; the fake then returns the run as `status: "awaiting_human"`, `phase: "interview"`; the form is prefilled; one more answers turn and finish are sent and the screen shows `v2`. A slot holding `<img src=x onerror=alert(1)>` renders as text (no `img` element); external context renders as plain text. While a decide is pending the buttons are disabled and busy, and a second click sends no second request.
    - In the same file: a turn with no changed slot sends no answers request, and a blank value is never sent.
    - Test files live under `web/src`, so they may not contain `fetch(` or the banned storage strings.

## Checkpoint (green before 04)

Seams under test: the drawer-to-ratification request sequence (rendered behavior plus request log), including the answers body. Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these before handoff (for example: decide automatically on finish, send an unchanged or blank slot, render external context as Markdown).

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
