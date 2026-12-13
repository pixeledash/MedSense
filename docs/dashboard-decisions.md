# MedSense staff portal: dashboard design decisions

Each decision was put to the user as concrete options and approved before any mockup or code. Newest decisions go at the bottom.

## Constraints found in the code (12 Dec 2026)

- The portal reads six Firestore collections live, filtered by lab: patients, reports, calls, actions, escalations, slots.
- There is no metrics endpoint in `portal-api`. The BigQuery metrics (`get_metrics`) only reach the staff-ops agent, and `services/` is outside this task. So every figure on the dashboard is computed in the browser from the live Firestore data. Call documents carry `latencyMs`, `usage`, `startedAt` and `endedAt`.
- Hosting sends a strict CSP. It has no `font-src`, so fonts fall back to `default-src 'self'`: self-hosted fonts work without changing the CSP.
- The existing vitest suite finds elements by accessible name. Those names stay, or the tests change with them.

## 1. Primary user

**Decision:** front-desk lab staff working a queue. Supervisors and managers use the same screens, and a supervisor also gets the power to resolve critical results.

**Why:** the daily work is the queue (check a parsed report, start a call, approve an action), and the screen should answer "what needs me now?". Most of the demo video is this flow too: upload, call, approve.

## 2. Navigation and information architecture

**Decision:** a narrow left rail with Today (a new overview page), Reports, Calls, Approvals and Escalations. Each item shows a live count. The Escalations count turns red while a critical result is open.

**Why:** this is the familiar shape for an ops tool. Tables get the full width, and the live counts stay on screen all the time, which also helps the demo video. Top tabs would get cramped on narrow screens. A single mixed worklist was more novel but meant rewriting most of the existing tests.

## 3. The Today page

**Decision:** four blocks, all computed live from Firestore:

1. **Work waiting:** critical results not yet reached (red), open escalations, approvals waiting, reports needing review. Each count links into its list.
2. **Live calls:** calls ringing or in progress, with patient, status and time since start. Each opens the call view.
3. **Today's calls:** today's calls by status (scheduled, reached, no answer, escalated) and the reach rate, which is reached ÷ finished, so pending calls are not misses (the same rule as `compute_metrics`).
4. **Agent quality:** median and p95 reply latency from each call's `latencyMs`, and the patients' preferred-language mix.

**Left out:** cost per call. It would mean copying the model price table into the portal, which then has two sources of truth.

**Why:** the top row answers the primary user's question, "what needs me now?". The other three blocks cover the live call and metrics beats of the demo video.

## 4. Visual direction (shortlist)

**Decision:** mock up three directions, with the user picking one after seeing them:

- **Lab instrument:** cool grey-white, ink-navy text, one deep teal accent, hairline rules and dense tables instead of cards, monospaced numbers.
- **Control room:** dark slate by default, high contrast, large numbers, live calls with a soft pulse, and a light theme second.
- **Swiss signal:** pure white, heavy black grotesk headings, oversized figures, one electric-blue signal colour, strict grid, no shadows.

**Dropped:** "Soft clinical" (pale blue and mint, rounded cards). It was the closest to a generic health-app template.

**Why:** all three steer clear of the default Claude look (cream background, coral accent, soft serif, rows of identical rounded cards, Inter everywhere). Each suits a lab tool in a different way: precision, live operations, or a printed report.

## 5. Colour and type

**Type:** Atkinson Hyperlegible Next for text and Atkinson Hyperlegible Mono for values and IDs, both self-hosted (OFL).
**Why:** the Braille Institute designed these faces so look-alike characters (0/O, 1/l/I, 5/S, 8/B) can't be confused, which matters when staff read lab values. They also look distinctive, unlike default Inter.

**Colour:** brand-forward. The accent colour is used freely on the nav, headers, active states and highlights. The flag colours stay strict:
- red only for critical results (and errors, always written as "Error"),
- amber only for "needs a check",
- the accent is never red, amber or green,
- normal values stay neutral ink, not green.

**Why:** the user wanted the portal to look branded on camera. The trade-off is that the accent competes with the flags for attention. So the flag hues are kept out of the accent, and a critical result always gets its strongest treatment (a filled band plus the word CRITICAL), which no accent use may match.

## 6. Density

**Decision:** medium. 15px body text, 40px table rows, values in 16px mono.

**Why:** a 12-test report fits on a laptop screen without scrolling, and the text stays readable in a 1080p demo video. Compact was unreadable on camera. Roomy made a full report scroll.

## 7. How flags look

**Decision:** a badge in every row plus a range strip next to each numeric value.

| Flag | Treatment |
|---|---|
| Critical | solid red badge reading CRITICAL, a red tint across the row and a red bar on its left edge |
| High | ▲ High badge in ink, no red |
| Low | ▼ Low badge in ink, no red |
| Unknown | ? Needs a check, an amber badge with a dashed edge, and an amber row tint |
| Normal | "Normal" in muted text, no badge, so the eye skips it |

The range strip draws the reference range as a band, with a dot where the value sits. A value far outside the range is pinned at the edge with an arrow. A range with one bound (Cholesterol < 200, Vitamin D > 30) leaves the open end open. Results with no number (Non-reactive) get the badge only.

**Why:** each flag is told apart by its word and its shape as well as its colour, and all contrast meets WCAG AA. The strip shows at a glance how far off a value is, which also reads well on camera when the flags appear after an upload. Badges alone made staff read the range column, and plain text was weakest on camera.

## 8. Live call view

**Decision:** a list on the left and a detail pane on the right.

- **List:** calls grouped as Live now, Scheduled and Ended.
- **Status track:** Scheduled → Ringing → In progress → Completed / Escalated / No answer.
- **While ringing:** a large QR code and the join link with a Copy button. These appear only while the call is ringing, as today.
- **After the call:** the outcome (summary, sentiment, score, requests, safety flags), then the transcript as Agent and Patient turns. The transcript loads only when asked for, and only when the patient gave consent.
- Every model-written field stays plain text.

**Why:** it shows at a glance what is live, and gives outcomes and transcripts room to be read. A live board looked good in a video but was cramped on a laptop and poor for reading.

## 9. Approvals flow

**Decision:** a queue with context. Each proposed action is one row, oldest first, showing:

- its type, as an icon and words,
- the patient,
- the booked slot, for a re-test or home collection,
- the agent's reason, quoted as plain text,
- a link to the call.

Approve and Reject show "Approve book retest for <patient>? Confirm / Cancel" inside the row, and focus moves to Confirm. "Mark acknowledged" skips the confirm step, as today. A decided row leaves the list, and the decision is announced in the live region.

**Why:** staff can scan several waiting actions at once and decide each with its context in view. One-at-a-time was slower to scan. Bulk approval made careless clinical decisions too easy.

## 10. Escalation handling

**Decision:** a global banner plus a triage page.

- **Banner:** while a critical result is open, a red bar sits at the top of every page. It names the test and value, the patient and the time since it was raised, and has an Open button.
- **Escalations page:** open items first (criticals, then the rest by age). Each shows its reason, the patient, the critical test and value from the report, the time since it was raised, and links to the report and the call. Resolved items fold away underneath.
- **Resolving:** only a supervisor can resolve a critical result (the existing rule, enforced by the API too). Staff see "Only a supervisor can resolve a critical value" in place of the button. Resolve asks for confirmation first.

**Why:** a critical result must be impossible to miss from any page, without interrupting what the user is doing. A page-only view could be missed for minutes. A pop-up interrupts work and traps focus.

## 11. Empty, loading and error states

**Decision:**
- **Loading:** grey placeholder rows shaped like the real content, no spinners, with screen-reader text such as "Loading reports".
- **Empty:** one line saying what will appear and how ("No reports yet. Upload a PDF to start.").
- **Error:** an "Error:" line where the data would be. The server's own text never appears. There is a Try again button where retrying makes sense.

**Why:** the page doesn't jump when data arrives, and an empty list tells staff what to do next. Illustrations would have leaned towards the template look.

## 12. Responsive behaviour, theme and motion

**Responsive: designed for phones too.**
- **Phones:** a bottom tab bar (Today, Reports, Calls, Approvals, Escalations, each with its count), and list → detail as separate screens. A supervisor can work a critical from a phone.
- **Tablets:** the rail shrinks to icons.
- **Desktop (1280–1920px):** the full layout.
- It still reflows to one column at 400% zoom (WCAG reflow).

**Theme: one theme only**, the one that belongs to the chosen direction. There is no theme toggle, so the colour work goes into a single theme and the user chooses the look for the video.

**Motion: expressive.** Numbers count up on the Today page, pages slide in, decided rows ease out, a ringing call pulses, the critical banner slides in, and status changes flash briefly.
*My call:* all of it switches off when the operating system asks for reduced motion (`prefers-reduced-motion`). That is an accessibility floor, not a style choice. Motion also never delays input: buttons work while things animate.

**Why:** the user wants phone use to be real, not just survivable. One theme keeps the look decided. Expressive motion makes the live parts feel alive on camera.

## 13. Reports and report detail

**Decision:**
- **Reports page:** a drop zone at the top (pick the patient, then drop or choose a PDF), then the list. Each report shows its status (Reading, Needs review, Ready to call, Call scheduled, Called) and flag chips ("1 critical", "2 high"). A new upload appears at the top as Reading, and its flags pop in when Gemini finishes.
- **Detail:** the values table with flags on the left, the PDF on the right, and Schedule call pinned at the bottom.
- *My call:* on phones, the PDF moves below the table as an "Open the PDF" panel.

**Why:** Needs review asks staff to check values against the PDF, so the two sit side by side. The upload stays in view for the opening shot of the video.

## 14. Chosen direction

**Mockups:** the three directions are the Directions page of the canvas [MedSense portal redesign](https://claude.ai/artifact/R6kfKEJG622w8K9Fw3s8or).

**Decision:** Swiss signal, with muted colours. The user liked how it shows the data: oversized figures, heavy rules, a strict grid and ruled tables. The colours were too distracting, so the electric blue and the saturated rail give way to a muted palette. Critical red keeps its strength, because a critical must be impossible to miss.

**Also asked for:** graphs on the Today page or the Reports page (see 15).

## 15. Graphs

**Decision:** three graphs, all computed live from the Firestore data the portal already loads:

- **Calls by hour (Today):** a bar per hour of today, stacked as reached, no answer and escalated. Scheduled calls show hollow, ahead of the current hour.
- **Reach rate over 7 days (Today):** one point per day, with today's highlighted and labelled.
- **Flags this week (Reports):** stacked bars per day of tests flagged critical, high, low and needs a check. Critical is the only red.

**Left out:** the reply-latency histogram. It was more technical than front-desk staff need. The median and p95 figures stay on Today.

## 16. Muted Swiss palette (proposed with the full mockups)

| Role | Colour | Notes |
|---|---|---|
| Ground | `#FFFFFF` | |
| Ink, heavy rules | `#1B1F24` | |
| Muted text | `#59626D` | 6.2:1 on white |
| Hairlines | `#D9DDE2` | |
| Rail (brand field) | `#27323F` slate, white text, `#B8C2CC` secondary | 7:1 |
| Accent, links, data | `#2B639C` dusty blue | 6.1:1 on white |
| Second data shade | `#63AADA` | charts only, always with labels |
| Critical only | `#B42318`, tint `#FBEAE8`, text `#8E1B12` | white on red 6:1 |
| Needs a check only | text `#7A5200` on `#FBF1DF`, dashed `#B07A12`, chart `#C08E43` | 6.3:1 |

**Chart colours:** checked with the dataviz validator. Calls by hour is reached vs not reached in two shades of the one blue. Flags uses red, blue, light blue and ochre, in that stack order. All pass the colour-blind and normal-vision separation checks. The light blue and ochre are under 3:1 against white, so every chart shows its values as labels and has a "Show as table" view.

**Why:** the user found the electric blue too distracting. Greyscale structure with one dusty blue keeps the Swiss look while letting critical red be the only loud colour on the page.

## 17. Full mockups

All screens are on the canvas page [Mockups: muted Swiss](https://claude.ai/artifact/R6kfKEJG622w8K9Fw3s8or): Today, Reports, Report detail (needs review), Calls ringing, Calls ended (outcome and transcript), Approvals (one row in its confirm step), Escalations (staff view), Sign in, Phone Today and Phone critical report. All data in them is synthetic.

## Calls made without a question (open to correction)

- **Login:** a slate brand panel with the MedSense wordmark beside the sign-in form, as in the approved mockup, with a line saying all data is synthetic.
- **Wordmark:** "MedSense" set in the chosen typeface. No new logo artwork.
- **Header:** the signed-in email, role and lab stay visible in the rail, as today (a test checks this).

## 18. Lab name

**Decision:** the lab's name appears once, in the rail under the MedSense wordmark, read live from the lab's Firestore record (`labs/{labId}`, which staff may already read). It is not on the sign-in page or in other copy. The call transcript says "the lab".

**Why:** staff always know which lab they're signed in to, and each lab sees its own name. Elsewhere the repeated seed name ("Demo Diagnostics (synthetic)") was noise.

## 19. Mockups approved (12 Dec 2026)

The user approved the muted Swiss mockups for implementation.

## 20. Built (12 Dec 2026)

The redesign is in `portal/src/staff/`. Notes on how the build follows the decisions above:

- **Fonts:** Atkinson Hyperlegible Next (400, 600, 800) and Atkinson Hyperlegible Mono (400, 600) come from the `@fontsource` npm packages and are bundled with the app. Nothing loads from a CDN, so the hosting CSP is unchanged. Without a `font-src`, it falls back to `default-src 'self'`.
- **Figures:** every figure on Today is computed in the browser from the live Firestore lists the portal already reads. There is no new API. The reach rate is reached ÷ finished, so pending calls are not misses. That is the same rule as `compute_metrics`.
- **Banner order:** the critical banner and the Escalations page both put a critical result *not yet reached* first, then the oldest. On the Escalations page that is the one someone has to act on now.
- **Rail badges:** when critical escalations are open, the rail shows only the red "N CRITICAL" chip, as in the mockup. The open count stays in the button's accessible name.
- **Calls:** a call opened from an escalation or Today is selected in the list rather than filtered to one call. On tablets and phones the list and the detail take turns, with a "Back to the list" button.
- **Approvals:** a decided row stays in place, faded with "Approved ✓" or "Rejected ✓", until the live list drops it.
- **Toast:** the live status region is also the on-screen toast. It clears itself after 8 seconds, and it is never `display: none`.
- **PDF:** the PDF blob is always typed `application/pdf`, so an unexpected response can never render as a page inside the frame.
- **Wording:** screen copy names no internals (no model, agent or vendor names). The upload note says only "PDF only, up to 10 MB". Approvals says "Requested during the patient's call". The Today block is titled "Call quality today". This was the user's request on 12 Dec 2026.
- **Phone approvals:** on phones each approval row stacks into one block: action and age, patient, details, then Approve and Reject. The column headers stay for screen readers, and the rows carry explicit table roles so the restyle keeps their table meaning.
- **Fixes from the end-to-end run (12 Dec 2026):** the call toast reads "is now ringing" in lower case, and the escalation label is "Critical value" (it was "CRITICAL value"). The escalation age keeps each number with its unit, so "1 h 7 min" can only break between "1 h" and "7 min".
- **Motion:** page slide-in, figures counting up, bars growing and the ringing pulse are all off under `prefers-reduced-motion`.
- **Kept as before:** the data layer, roles and lab scoping, the confirm step (focus moves to Confirm), the supervisor-only rule for critical values, the live status region, focus on headings in Reports, and plain-text rendering of every model-written field. `staff.test.tsx` was updated for the new default page and labels. It also has new tests for Today, the banner, the chart table view, range-strip positions, the reach rate and percentiles.

## 21. Patient call page (12 Dec 2026)

**Decision:** the page patients open from the join link (`portal/call.html`) uses the staff portal's type and palette. It is short, calm and plain, and laid out for a phone.

**Why:** on a first pass the user found the page too wordy and a little scam-like. A patient who gets a link out of the blue needs to see quickly what it is, who is calling, and what will and will not be asked.

- **Copy:** the heading is "Your lab report is ready", followed by one line: "An AI assistant from your lab will go through it with you on this call." Then the status, the Answer button, and a hint that the browser will ask for the microphone.
- **On this call:** four short facts, each matching the assistant's instructions (`services/call-agent/prompt.py`) and its tools:
  - it asks your year of birth to check it is you;
  - it asks before recording the call;
  - it never needs bank or card details, OTPs or passwords (no tool takes them);
  - you can ask for a person at any time (the agent escalates this request, and the action agent checks for it again after the call).
- **No pressure:** nothing pulses or rings, the heading is a modest size, and the brand bar is a slim line. The status dot is grey before and after the call and a steady green during it. Answer stays green and Hang up red, because those are the colours people know from phone calls.
- **Captions:** hidden until the call starts, then shown like the staff transcript, with a blue bar on the patient's own lines. Every line is plain text.
- **Code:** the styles live in `src/call/call.css`, which also loads the self-hosted fonts, so no new CSP rule is needed. `main.ts` changed by one line: each caption line gets the class `agent` or `patient`. The element ids, status messages and behaviour that `call.test.mjs` checks are unchanged.
- **Not covered:** the page cannot name the lab before the call, because the join link carries only the call id and token. Adding the lab's name to the link would be the strongest trust signal, but that needs a change in `services/portal-api/scheduling.py`. The page text is English only. Hindi and Tamil captions use the system font, because Atkinson has no Devanagari or Tamil.


## 22. Calendar (12 Dec 2026)

**Decision:** a sixth rail tab, **Calendar**, after Approvals. It has a day view and a month view, showing which approvals are done and which are still to do.

**Why:** the Approvals page shows only what is waiting. Staff also need to see what they have already agreed to and when it happens, such as the re-tests and home visits booked for Monday, without having to rebuild that list from memory.

**The user's choices:**
- **Where an item sits: by its date.** Re-test and home-collection bookings sit on their slot's day and time. Doctor callbacks and complaints sit on the day they came in.
- **States:**
  - **Waiting approval:** proposed.
  - **Approved, to do:** approved, and its time has not come.
  - **Done:** approved, and its time has passed.
  - **Rejected.**
  - Nothing records whether the re-test or visit actually took place, so "done" means approved and past its time, nothing more.
- **Place in the portal:** its own rail tab, so the Approvals queue stays a plain to-do list.
- **Day view:** a slot timeline, one row per lab slot. Each row shows the time, the slot type, seats ("1 of 2 booked", plus a "Full" chip) and the patients booked into it. Callbacks and complaints follow under **Any time**.
- **Month view:** marks only, no names. Each day shows a mark for each state it has, and clicking a day opens its day view.
- **Deciding from the calendar:** waiting items carry the same Approve and Reject buttons as the Approvals page, with the same confirm step and the same announcements.

**My own calls:**
- **Shared buttons:** Approvals and Calendar use one `Decide` component (`Approvals.tsx`), so the confirm step, button names and live messages cannot drift apart.
- **Marks:**
  - waiting: a blue dot;
  - to do: an ink square;
  - done: a grey ring.
  - They differ in shape as well as colour, so they don't rely on colour alone, and a key sits under the month.
  - Each day is a button whose accessible name gives the date and the counts, e.g. "Monday, December 14, 2026, 2 waiting approval, 3 to do".
- **Rejected:** shown in its day view, muted, but not as a mark in the month, because it is not work.
- **Not on the calendar:** automatic housekeeping such as "mark acknowledged" or "update language" (`requiresApproval: false`). It needs no decision and has no date that matters.
- **Seats:** read from the slot's own `booked` and `capacity`. A seat is held from the moment the call proposes the booking (`hold_slot`), and a rejection gives it back. So the count includes waiting bookings, which is what the lab has to plan for.
- **Untimed items** (callbacks, complaints) count as done once their day is over.
- **Executed** counts as approved, because the portal runs an action right after approval.
- **A booking whose slot is missing** sits on the day it came in, under Any time.
- **Time and layout:**
  - Days follow the browser's local time, like the rest of the portal.
  - Weeks start on Monday.
  - The page opens on today's day view.
- **Navigation:**
  - The Day / Month switch uses `aria-pressed`.
  - Previous, "Go to today" and Next move by a day or by a month.
  - The date heading is a polite live region. Opening a day from the month moves focus to it.
- **Data:** no new API or index. The page joins the live `actions` and `slots` lists the portal already reads, so it updates the moment a call proposes something or someone decides.
- **View call:** each item that came from a call has a "View call" link that opens that call on the Calls page, as on Approvals. Its accessible name adds the patient ("View call with Rohan Deshmukh"), because one day can list several such links. It is an `aria-label` rather than hidden text, since the name rules would run hidden text into the visible words ("View callwith …"). Added on the user's request, 12 Dec 2026.
- **Phones:** the time column narrows, each entry stacks with its buttons under it, and the month grid keeps seven columns with smaller cells. The bottom bar holds six tabs.

**Not done:**
- No arrow-key movement between days inside the month grid; each day is an ordinary button in tab order.
- No filters (by type or by state).
- No week view.
- No report link on calendar items.

## 23. Slot times on the calendar (13 Dec 2026)

**Decision:** the user picked four of the five ideas:
- free seats in the day view;
- what patients are offered next;
- moving a booking to another free slot;
- managing slots.

Free seats in the month view was not picked.

**Why:** staff could see bookings but not capacity. They had no way to know what the call assistant would offer next, to change a booking's time, or to add or change slots. Until now, slots came only from the seed.

**The user's choices:**
- **Who can move a booking:** any staff role.
- **Which bookings can move:** those waiting approval, and approved ones whose time is still ahead. Done and rejected bookings can't move.
- **Telling the patient:** nothing messages the patient, so the picker and the toast both say "Tell the patient the new time." The assistant already tells patients that the lab confirms a held slot.
- **Who can manage slots:** supervisors and managers. Staff see slots but no controls.
- **What managing means:** add a slot; change its seats, never below those booked; remove a slot only when nobody is booked into it, so bookings are moved out first.
- **Where the backend was built:** in a separate session, in its own worktree, because another session has uncommitted work in `services/` and the Python tests.

**What was built in the portal (`Calendar.tsx`):**
- **Free seats (idea 1):**
  - Each future slot reads "1 of 2 seats free", or "Full" with its seat count.
  - Past slots are greyed and read "Past, 2 of 2 booked".
  - Seats come from the slot's own `booked`, which includes waiting bookings (see section 22).
- **Offered to patients next (idea 3):**
  - A short panel above the calendar shows, for each service, the slots the assistant offers next.
  - These are found with the same rule as `list_slots` in the call agent: in the future, a seat free, that service, earliest first, at most five.
  - Each slot is a button that opens its day.
  - When a service has none free, the panel says "None free. Patients will be offered a doctor callback instead.", which is what the assistant does.
  - On phones each service is one row you can swipe sideways.
- **Move (idea 4):**
  - Each booking that can move has a "Move" button.
  - It opens a picker in place, listing only future slots of the same service with a seat free, then "Move booking".
  - There is no second confirm step: choosing a slot and pressing the button is already deliberate, and a move can be undone by moving the booking back.
  - Focus returns to "Move" when the picker closes.
- **Manage slots (idea 5):**
  - For supervisors and managers, each future slot has "Change seats", which opens a number field whose minimum is the number booked.
  - Empty slots also have "Remove", behind the usual confirm step.
  - Days from today on end with an "Add a slot on this day" form: time, service, seats.
  - Times are in the browser's local time, like everything else in the portal.

**My own calls:**
- **Stop impossible choices before they're sent:**
  - The portal shows a fixed message for each status code and never the API's text; that rule is kept and a test pins it.
  - So the screens prevent the impossible choices: only valid slots are offered for a move, seats can't go below those booked, Remove only appears on empty slots, and a past time or an existing slot time is refused before anything is sent.
  - If the server still says no (409), the data changed in the meantime, and the existing "Refresh and check" message is right.
- **Accessible names:** button and field names include the slot or the patient ("Move book retest for Rohan Deshmukh", "Seats for the Re-test slot at 02:00 PM"), because a day lists several of each.
- **Removing is a hard delete:** the backend deletes the slot rather than marking it closed, so the call agent can never offer it, with no change to the call agent.

**Backend (built in the separate session, on branch `claude/slot-api-2281de`):**
- `POST /api/actions/{id}/move`, any staff role. One transaction moves the seat (old slot −1, new +1) and records `movedFrom`, `movedBy` and `movedAt`. The status is unchanged.
- `POST /api/slots`, `PATCH /api/slots/{id}` and `DELETE /api/slots/{id}`, supervisor or manager only.
- The move logic is `move_slot` in `shared/medsense/actions.py`.
- `firestore.rules` is unchanged: the browser still only reads slots.

**Checked:**
- The portal was run against that branch's portal-api code on the local emulators, without merging it.
- A past time was refused on the page.
- A slot was added, its seats changed to 4, and it was removed.
- A waiting booking was moved from Monday 10:00 to Wednesday 10:00. The stored booking kept its status, the old slot dropped to 1 of 2 booked, and the new one rose to 1 of 3.

**Not done:**
- Free seats in the month view.
- A record of past moves shown in the portal (the data has `movedFrom`).
- Repeating slots, such as every weekday at 10:00.
- Any message to the patient.
- Two supervisors adding the same slot at the same moment was not tested; it relies on the duplicate check running inside the create transaction.

## 24. Calendar as a time grid (13 Dec 2026)

The user asked for a calendar laid out like the familiar week-grid calendars, with slots you can work with directly, instead of the day list.

**The user's choices:**
- Clicking a slot opens a **side panel**, not a popover on the block.
- **Drag to move**, with the Move picker kept for keyboard and touch.
- The month view **keeps its dots** (waiting, to do, done).

**What was built:**
- **Day, Week and Month.** Week is the default on desktop; phones open on Day.
- **Time grid:** hours down the side, one column per day (Monday to Sunday), and each slot as a block at its time.
  - A block shows the service, the time, a square per seat (filled when booked), and "N free", "Full" or, for past slots, "N booked".
  - Re-test blocks are blue, home collection green, full slots grey, and past slots faded. The service is also written on every block, so colour is never the only signal.
  - A small blue badge counts bookings waiting for approval.
  - A line marks the current time on today's column.
  - Slots that start within the same hour share the column's width.
- **"Any time" row** at the top of each day for callbacks and complaints. It replaces the old list section of that name and opens in the panel.
- **Side panel:**
  - With nothing selected, it shows "Offered to patients next". Its buttons now open that slot, not just its day.
  - With a slot selected: the patients booked in it, with Approve and Reject, Move and View call; for supervisors and managers, Change seats and (on empty slots) Remove.
  - Escape or Close returns focus to the block that opened it.
- **Drag to move:** a waiting or to-do booking that can move shows a grip in the panel.
  - While it is dragged, the slots it can go to get a dashed outline and the rest fade.
  - Dropping it calls the same move endpoint as the picker, with the same "Tell the patient the new time" reminder.
- **Add a slot:** supervisors and managers can click an empty time on the grid. The panel's form then opens with that day and time (to the half hour) filled in. An "Add a slot" button in the bar does the same for keyboard users.

**My own calls:**
- **Blocks are drawn an hour long:** a slot stores only its start time, so the length is a display choice, not data.
- **Colours stay within the portal's muted set.** Red is kept for critical results, and the "now" line is ink, not red.
- **The month view is unchanged,** as chosen.
- **Weekends always show,** even though the demo data has no weekend slots, so a lab that opens on Saturday needs nothing changed.
- **The panel sits beside the grid from 1100 px wide; below that it sits underneath.**
- **Dragging is only a shortcut:** every drag has a button way (Move), because drag and drop doesn't work with a keyboard or on most phones.

**Checked:**
- 43 portal tests pass. New tests cover:
  - opening a block's panel and approving in it, including Escape and the return of focus;
  - the side-by-side layout of slots that overlap;
  - drag to move, where a full slot refuses the drop and a free slot sends the move;
  - an empty-time click that fills in the add form.
- In the browser, against the local emulators and the unmerged slot backend:
  - dragging Rohan's waiting re-test from Monday 10:00 to Wednesday 10:00 moved it (Monday went to 1 of 2 free, Wednesday to 2 of 3 free);
  - clicking Saturday 10 AM opened the add form for 19 Dec at 10:00;
  - the slot was added, then removed.
- The phone Day view has no sideways scroll, and the console showed no errors.
- The browser tool's own mouse drag doesn't start drag and drop, so the browser check sent the same drag events from a script instead.

**Not done:**
- Dragging a slot to a new time, or resizing it.
- A "next 7 days" view starting today (on a Sunday the week shown is mostly past).
- Hiding weekends.
- Keyboard arrows to move between blocks.

## 25. Booking update calls (13 Dec 2026)

The user asked that when a patient's slot changes, the assistant can call them to say so.

**The user's choices:**
- **Ask right after:** after a move (drag or the Move picker) or an approval, the portal asks "Call {patient} …?" with **Call** and **Don't call**. Nothing is called without an answer.
- **Moves and approvals** both ask. Approving a callback, complaint or language change asks nothing, and so does moving a booking that is still waiting for approval.
- **Can't make it:** if the patient says the new time doesn't work, staff follow up. The assistant doesn't rebook.
- The backend was built in this session, alongside the portal.

**What was built:**
- **The question.** On Approvals, the approved row stays until the question is answered. In the calendar, the panel follows the booking to its new slot and asks there. Focus moves to Call.
- **The answer.** Call says "The assistant will call {patient} at {time}." If the slot starts less than 2 hours after the next calling time, it says "Too soon for the assistant. Phone {patient} yourself." Don't call says "Not called. Tell {patient} yourself." and cancels a call that is waiting or ringing. If the assistant is already on the call, it says so and changes nothing.
- **What the patient knows**, under each to-do booking: Patient not told, Update call at {time}, Told about this time, Not reached, Call ended before they were told, Can't make this time, or Not called. "Told" counts only for the slot the patient actually heard. When there is something to do, a **Call patient** button asks again.
- **Needs staff.** A slot block gets a small amber corner, and its label says "needs staff", when a booking in it is Not reached, Call ended before they were told, or Can't make this time. The legend explains it.
- **Calls page:** these calls are labelled "Booking update" and show the join link and QR code while ringing, like report calls.
- **The patient's page** says "About your booking" and "An AI assistant from your lab will confirm the day and time of your booking." The link carries `k=b` to say which kind of call it is. It holds no patient data.
- **The call itself:** consent, year of birth, then "Your {service} is confirmed for {day} at {time}", reading the booking live. Then it asks whether that works and records the answer. It never talks about results.
- **Kept apart from report calls:** booking calls don't count as "patient reached" for a critical result (banner, Escalations, Today's reach), don't change the report's status, don't appear in the staff-ops agent's call list, and log their own metric events. The action agent still checks their transcript for emergencies, requests for a person and safety flags, but creates no actions from them.
- The Move picker's old note "Nothing tells the patient. Tell them the new time." is gone. A move now announces "Moved {patient} to {slot}."

**My own calls:**
- **2 hours** is the "too soon" line, measured from when the call would actually ring, so in the evening it counts from the next morning.
- **Don't call cancels a waiting call,** so the patient is never called about a time staff chose to tell them themselves.
- **One call series per booking** (`call_{action}_u1`, `_u2`, …). Pressing Call twice makes one call.
- **A call that ends early,** for example because consent was refused or the patient hung up, shows "Call ended before they were told".
- **A patient may change a yes to a no** on the same call, which records "Can't make this time" for staff. A no stays a no: staff follow it up either way.
- A cancelled call never rang, so it isn't listed on the Calls page.
- **On the Calls page** a booking call shows its result (for example "Told about this time") instead of requests, since it creates none. An older call shows what the booking says now.
- **A waiting call that can no longer help** reads "Patient not told", with Call patient: if it ended without updating the booking, if it is more than 15 minutes late, or if it would ring less than 2 hours before the slot. The stored data doesn't change.

**Checked:**
- 749 Python tests pass against the Firestore emulator, as do 22 call-page tests and 62 portal tests. The build passes.
- In the browser, against the local emulators, the local portal API and the supervisor test account:
  - approving Rohan Deshmukh's waiting re-test asked the question, with focus on Call;
  - Call scheduled a booking call that rang at once, with a link ending `&k=b`, listed as "Booking update" with its QR code;
  - the patient's page read "About your booking";
  - dragging the booking to Wednesday 10:00 asked "Call Rohan Deshmukh about the new time?";
  - Don't call cancelled the ringing call and the booking showed "Not called";
  - Call patient started a second call, which rang three times with no answer. The booking then showed "Not reached", and the Wednesday block was marked "needs staff".
- A real voice conversation was not run (no live model locally). The call script and tools are covered by tests.

**Before deploying:**
- CI deploys portal-api, the call agent, the action agent and the portal together. The **staff-ops agent is not in CI**: redeploy it by hand (`agents/staff-ops/deploy.py`), or it will list booking calls with report calls.
- An older call agent would run booking calls as report calls. Before rolling it back, let waiting booking calls finish or answer Don't call on them.

**Not done:**
- Calls when a booking is rejected or cancelled in other ways.
- Reminder calls before the visit.
- SMS or other channels.
