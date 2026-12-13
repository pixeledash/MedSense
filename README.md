# MedSense

**A Gemini voice agent that calls lab patients when their report is ready, and a portal and Gemini Enterprise agent for the lab staff behind it.**

Built for **Build with Gemini** (Hack2skill), problem statement 3: *Customer and Frontline Voice Agents*.

- **Live staff portal:** https://medsense-hack.web.app (the demo login is in the submission form)
- **All patients, reports and results here are synthetic.** No real patient data is used anywhere.

## The problem

Diagnostic labs phone every patient whose report is ready. Front-desk staff spend hours on routine "your report is ready" calls, patients miss calls or wait, and the few critical results that need a person fast sit in the same queue as everything else.

## What MedSense does

### For the patient: one short call

The patient gets a call link (or QR code) and talks to an AI assistant in the browser:

1. **Consent first.** The assistant says it is an AI assistant from the lab and that the call is recorded, and asks if it may continue. A yes only counts if it is in the caller's own transcribed words, so background voices in a noisy waiting room cannot consent for them.
2. **Identity.** The patient says their year of birth. The year must be heard from the caller, and wrong answers are limited.
3. **The summary.** It says which tests are in range and which are high or low, **with no numbers and no diagnosis**, and never gives medical advice.
4. **Languages.** English and Hindi (Hinglish), Tamil, and Malayalam (including Manglish), switchable mid-call.
5. **Follow-ups.** It can hold a re-test or home-collection slot from the lab's real free slots, or request a doctor callback. Staff approve each one.
6. **Safety floor.** A critical result opens an escalation for a supervisor the moment the report is parsed. On the call, the assistant only says that a doctor or lab staff member will call soon. Emergency phrases ("chest pain", "can't breathe", and their Hindi and Malayalam forms) or asking for a person hand the call to staff, and the patient is told to call 112 in an emergency.
7. **It never asks for** bank or card details, OTPs or passwords; no tool in the call can take them.

**Booking update calls:** when staff move or approve a booking, the portal asks whether to call the patient. The assistant then makes a short call that reads the booking's *current* day and time and records whether the patient can make it. It never mentions results.

### For lab staff: the portal

| Page | What it's for |
|---|---|
| **Today** | Work waiting, live calls with running clocks, reach rate, calls by hour, a 7-day reach trend, reply times and the language mix |
| **Reports** | Drag-and-drop PDF upload, the parsed tests with range strips beside the original PDF, and Schedule call |
| **Calls** | Every call from scheduled to finished: status track, join link and QR while it rings, the after-call summary, sentiment, requests and safety flags, and the transcript |
| **Approvals** | Follow-ups requested during calls. Nothing happens until a person approves |
| **Calendar** | Day, week and month time grid of bookings and slots: free seats, what patients will be offered next, drag or Move a booking, and (supervisors and managers) add, resize or remove slots |
| **Escalations** | Critical results and hand-offs, oldest unreached critical first. Only a supervisor can resolve a critical value |

A red banner on every page shows any critical result whose patient hasn't been reached yet. Roles (staff, supervisor, manager) come from the sign-in account, and each user sees only their own lab.

### For lab managers: Gemini Enterprise

**MedSense Staff Ops** is an ADK agent on Agent Engine, registered in a Gemini Enterprise app. Managers ask it things like:

- "Which critical-result patients haven't been reached?"
- "How many calls finished today and in which languages?"
- "Which patients asked for a doctor?"

It answers from live Firestore data and BigQuery call metrics, read-only and scoped to the lab.

## How Gemini is used

| Model | Service | Job |
|---|---|---|
| **Gemini 3.8 Live** (ADK, Cloud Run, websockets) | `call-agent` | The real-time voice call: consent, identity, summary, bookings, hand-offs |
| **Gemini 3.5 Flash-Lite** (fallback Gemini 3.8 Flash) | `report-parser` | Reads any report PDF layout into structured tests. Flags are then computed in code against the reference ranges and the lab's critical thresholds, never by the model |
| **Gemini 4 Hydrogen** (fallback Gemini 3.8 Flash) | `action-agent` | After each call: summary, sentiment, safety flags, and proposed follow-ups for staff to approve |
| **Gemini 4 Hydrogen** (ADK on Agent Engine, in **Gemini Enterprise**) | `agents/staff-ops` | Answers staff questions over Firestore and BigQuery |

## Architecture

```text
Staff portal (React + Vite, Firebase Hosting, Firebase Auth)
  │  live reads: Firestore (read-only rules, lab-scoped)
  │  every change: /api ──► portal-api (FastAPI, Cloud Run)
  │                           ├─ report PDF ──► Cloud Storage ──► Eventarc ──► report-parser ──► Firestore
  │                           └─ schedule call ──► Cloud Tasks ──► ring / retry / time out
  │
Patient's browser (call page) ◄──websocket──► call-agent ◄──► Gemini 3.8 Live
                                                 │ call ended
                                                 ▼
                                    Pub/Sub ──► action-agent ──► outcome, actions, escalations (Firestore)

Every step logs an event to BigQuery (medsense.events). Cloud Scheduler runs a sweep for stuck calls.
Gemini Enterprise ──► MedSense Staff Ops (Agent Engine) ──► Firestore + BigQuery
```

## Safety and privacy

- **Human in the loop:** every booking, callback and complaint is proposed by the AI and decided by staff. Critical results always go to a person.
- **No numbers, no diagnosis, no advice** on calls, enforced in the assistant's instructions and checked by the after-call agent's safety flags.
- **The browser never writes to the database.** Firestore rules allow reads of your own lab only; every change goes through `portal-api`, which checks the sign-in token, role and lab on each call.
- **Model text is shown as plain text,** never rendered as HTML. The hosting CSP allows scripts from the site only.
- **Join links** carry a single-use token and work only while the call rings.
- **Synthetic data only.** Seed patients, reports and PDFs are generated by `seed/`.

## Repository layout

| Path | What's there |
|---|---|
| `services/call-agent` | The voice agent: prompt, tools, websocket server, consent and identity checks |
| `services/portal-api` | Staff API, call scheduling, retries and the sweep |
| `services/report-parser` | PDF to structured report |
| `services/action-agent` | After-call outcome and proposed actions |
| `agents/staff-ops` | The Gemini Enterprise agent and its `deploy.py` |
| `shared/medsense` | Shared models, flag rules, state transitions, events and metrics |
| `portal/` | Staff portal (`src/staff`) and patient call page (`src/call`) |
| `infra/` | Terraform (`infra/terraform`) and helper scripts |
| `seed/` | Synthetic lab, patients, slots, staff logins and report PDFs |
| `tests/` | Python tests (emulator-backed) and scripted voice calls (`tests/calls`) |

## Running it

**Requirements:** Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 24 (as in CI), the Firebase CLI, and Java 21 for the emulators.

```bash
uv sync
```

**Python tests** (Firestore and Auth emulators, no cloud access needed):

```bash
firebase emulators:exec --only firestore,auth --project demo-medsense "uv run pytest -q"
```

**Portal tests and build:**

```bash
cd portal && npm ci && npm test && npm run build
```

**Seed data** into the emulator (default), or into a real project with `--project <id> --real`:

```bash
uv run python -m seed.load
```

The portal can run against the emulators with `VITE_AUTH_EMULATOR` and `VITE_FIRESTORE_EMULATOR` set in `portal/.env.local`. Actions that go through `/api` also need `portal-api` running.

## Deploying

- **Terraform** (`infra/terraform`) owns every Google Cloud resource and IAM grant. See its [README](infra/terraform/README.md).
- **GitHub Actions** (`.github/workflows/ci.yml`) runs all tests on every push. A push to `main` also builds and deploys the four Cloud Run services and the portal, signing in through Workload Identity Federation.
- **The Staff Ops agent** is deployed by hand: `agents/staff-ops/deploy.py` (needs `PROJECT_ID`, `LAB_ID` and `BQ_TABLE`).
- **Scripted test calls:** `tests/calls/ring.py` rings a real synthetic call and talks to the agent with a synthesized voice, optionally in a noisy waiting room.

## Design notes

- [Dashboard design decisions](docs/dashboard-decisions.md)
- [Voice latency measurements](docs/latency.md)
- [Build gates and checks](docs/gates.md)
