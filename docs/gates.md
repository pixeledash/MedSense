# Gates (Task 1)

## Tooling
- Firebase CLI 15.37.0 (`npm i -g firebase-tools`). Not logged in; rules go through the REST API.
- JDK: `brew install openjdk@21`. For the emulator: `export JAVA_HOME=/opt/homebrew/opt/openjdk@21` and `PATH=$JAVA_HOME/bin:$PATH` (no shell profile edited).
- Python 3.12 pinned with uv (`.python-version`, `uv.lock`).

## Model check (`infra/check_models.py`, prompt "Say ok", 2026-11-25)
The plan says six models; it names five (the spec lists five distinct ids).

| Model | Location | Result |
| --- | --- | --- |
| gemini-3.5-flash-lite | global, generateContent | OK, text "Ok" |
| gemini-3.8-flash | global, generateContent | OK, text "ok" |
| gemini-4-hydrogen | global, generateContent | OK, text "ok" |
| gemini-4-hydrogen, thinkingLevel MINIMAL | global | HTTP 400 "Thinking level is unsupported: THINKING_LEVEL_MINIMAL" (expected) |
| gemini-3.8-live | us-central1, Live | OK, 36480 bytes of audio |
| gemini-live-2.5-flash-native-audio | us-central1, Live | OK, 45674 bytes of audio |

## Setup and deploy status
- `setup.sh` runs clean (exit 0). Firestore indexes are all READY. Dataset grants (`grant_dataset.py`) and `sa-build` were applied with the user's approval.
- Cloud Run deploy of call-agent works through `sa-build` (the earlier failure was the default compute service account lacking access to the Cloud Build source bucket).
- Budget alert ($50): skipped by decision; `setup.sh` has no budget step.
- Dataset ACL history: `bq add-iam-policy-binding` and `datasets:getIamPolicy` return "This feature requires allowlisting.", which is why dataset grants merge into the dataset access list instead.
- **Health path:** `GET /healthz` returns Google's own 404 page on Cloud Run because the frontend reserves that path. The app serves `GET /health` instead (the plan said `/healthz`).
- API docs are off (`/docs`, `/redoc`, `/openapi.json` return 404) because call-agent is public.
- `sa-invoker` run.invoker bindings are added by `deploy.sh` per service.

## Gemini Enterprise gate (Task 2, 2026-11-25)
- **Step 1** (create the Gemini Enterprise app): waiting on user.
- **Step 2** (deploy a one-tool agent, query it directly): **PASS.** Engine `medsense-staff-ops` in us-central1, running as `sa-staff-ops`, min instances 0 and max 1 accepted (read back from the API). Asked "Call ping and tell me what it returned": the engine called `ping` and replied "`ping` returned `pong`." with `gemini-4-hydrogen` on `global` through `GlobalGemini`. Deploy took 3:13 for the first create and 2:25 for the update.
- Two real causes, found in the container logs (`gcloud logging read` with `logName:"reasoning_engine_stderr"`):
  1. Four creates failed with `ModuleNotFoundError: No module named 'global_gemini'`: `deploy.py` passed an absolute path, and the SDK tars it as given, so the archive held a full local path. Fix: `chdir` to `agents/staff-ops` and pass `agent.py`, `global_gemini.py` (both are pickled by reference). `tests/test_staff_ops_package.py` guards this.
  2. First query got 403 `Agent Platform API has not been used in project <other project>`: `AdkApp` pickles the global project, which came from the ADC file (another project). Fix: `vertexai.init(project, location, credentials)` before building the app.
- Requirements kept: `google-cloud-aiplatform[agent_engines,adk]`, `google-adk`, `cloudpickle`, `pydantic`, all pinned to the local versions. The aiplatform pin and pydantic are checked by the SDK; adk is pinned so the remote matches the pickling version. None was proven unnecessary, so none was dropped.
- **Step 3** (register in the app): waiting on user.
- **Step 4**: pending Step 3.

## Report Parser accuracy (Task 7, 2026-11-26)
`uv run python seed/accuracy.py`: all 15 seed PDFs through the real models (project grestok-hack, location global, gcloud's active account passed explicitly, no ADC, no Firestore or bucket writes). Every name, value, unit, refLow and refHigh is compared with `seed/data.py`, then `compute_flag` with the lab thresholds is compared with the expected flag. Primary `gemini-3.5-flash-lite` (thinking MEDIUM); fallback `gemini-3.8-flash` was never needed. The scan (r14, no text layer) is sent as its page image, not as a PDF, and flash-lite read it correctly, so image-only PDFs stay on flash-lite.

| Report | Layout | Model | Tests | Fields | Flags | Result |
| --- | --- | --- | --- | --- | --- | --- |
| r01 | table | gemini-3.5-flash-lite | 4/4 | 20/20 | 4/4 | PASS |
| r02 | two-column | gemini-3.5-flash-lite | 4/4 | 20/20 | 4/4 | PASS |
| r03 | table, 2 pages | gemini-3.5-flash-lite | 12/12 | 60/60 | 12/12 | PASS |
| r04 | list | gemini-3.5-flash-lite | 4/4 | 20/20 | 4/4 | PASS |
| r05 | two-column | gemini-3.5-flash-lite | 3/3 | 15/15 | 3/3 | PASS |
| r06 | list | gemini-3.5-flash-lite | 4/4 | 20/20 | 4/4 | PASS |
| r07 | table | gemini-3.5-flash-lite | 4/4 | 20/20 | 4/4 | PASS |
| r08 | two-column | gemini-3.5-flash-lite | 4/4 | 20/20 | 4/4 | PASS |
| r09 | list | gemini-3.5-flash-lite | 3/3 | 15/15 | 3/3 | PASS |
| r10 | table | gemini-3.5-flash-lite | 4/4 | 20/20 | 4/4 | PASS |
| r11 | table | gemini-3.5-flash-lite | 4/4 | 20/20 | 4/4 | PASS |
| r12 | list | gemini-3.5-flash-lite | 4/4 | 20/20 | 4/4 | PASS |
| r13 | two-column | gemini-3.5-flash-lite | 4/4 | 20/20 | 4/4 | PASS |
| r14 | scan (image) | gemini-3.5-flash-lite | 3/3 | 15/15 | 3/3 | PASS |
| r15 | list | gemini-3.5-flash-lite | 3/3 | 15/15 | 3/3 | PASS |

Totals: reports 15/15, fields 320/320, flags 64/64. One run; model output is not deterministic, so a rerun can differ.

Rerun after the Task 7 review fixes (same script, 2026-11-26): 14/15 reports, 318/320 fields, 63/64 flags. r03 Vitamin D, printed "> 30", was returned as refHigh 30 instead of refLow 30, so its flag was normal instead of low (the first run above read it correctly). Model variance on one-sided ranges; see the Task 7 report.

Report Parser after the range fix (2026-11-26): the prompt gained the two one-sided-range lines and text PDFs get a deterministic range cross-check (mismatch gives needs_review "range check failed"). Three accuracy runs: 15/15 reports, 320/320 fields, 64/64 flags each time; the cross-check fired 0 times; no parsed report had a wrong value or flag.
