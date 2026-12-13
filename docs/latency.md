# Voice latency (Task 3, Gate 1)

Gate 1 pass (proposed): natural Hinglish, barge-in stops audio within 500 ms, reply p50 ≤ 1.5 s and p95 ≤ 2.5 s.
**Status: FAIL on the human calls of 26 Nov (below); closed by user decision the same day.** The user accepted the best setup from the machine retest (`gemini-3.8-live`, `VAD_SILENCE_MS=500`, about 1.5 s median). A human barge-in check moves to Task 15, scenario 4.

## How the browser measures (human calls)
- **greeting:** join sent to the first agent audio.
- **reply:** the patient's last loud microphone frame to the first audio of the agent's next turn.
  - Not counted when that audio starts while the patient is still speaking (last loud frame under 500 ms ago), or when the patient's speech ended while the agent was still audibly talking. Neither has an honest reply time.
- **barge_in:** start of the patient's speech (start of the first loud frame), or start of playback if that came later, to the player falling silent after a `clear`.
  - If the player had already run dry when `clear` arrived, it is timed to the `clear`, the later and less flattering moment.
- **Same playback:** a restart within 300 ms of a natural silence, or more audio from the same turn (old audio after a `clear` included), counts as the same playback. It starts no new sample.
- **Speech:** microphone energy above 4 times the tracked noise floor for at least 3 frames of 32 ms.
- The sound card's own output delay is not included. Use headphones: an agent voice leaking into the microphone counts as speech.
- The server logs at most 200 text messages (latency samples) per call; the browser does not cap them.

Every sample is one log line. Reply samples since your first call (command not run yet). Set the time, because test samples from 25 and 26 Nov are in the same log:

```
gcloud logging read 'resource.labels.service_name="call-agent" AND jsonPayload.message="latency" AND jsonPayload.kind="reply" AND timestamp>="2026-11-26T04:30:00Z"' \
  --project "$PROJECT_ID" --limit=1000 --format='value(jsonPayload.ms)' | sort -n |
  awk '{a[NR]=$1} END {if (NR) print "n="NR, "p50="a[int(NR*.5+.999)], "p95="a[int(NR*.95+.999)]}'
```

Use `kind="barge_in"` for barge-in. Add `AND jsonPayload.callId="..."` for one call; `call_started` lines list the ids.

## Human calls from India, 26 Nov 2026 (revision call-agent-00006, gemini-3.8-live)

Chrome on this Mac; headphones and network were not reported. Numbers are from the call-agent log (browser-measured samples). Turns are measured replies, fewer than the 10 asked for.

| Call | Date and time | Browser, headphones, network | Turns | Reply p50 | Reply p95 | Barge-in stop (each) | Greets first? | Tool holds the reply? | Natural Hinglish? |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 07:11 UTC, 64 s | Chrome, not reported | 5 | 1450 | 3258 | none recorded | Yes, 4616 ms after join | Not known which turns used it | Not judged |
| 2 | 07:12 UTC, 112 s | Chrome, not reported | 8 | 1781 | 2930 | 491 | Yes, 3325 ms after join | Not known which turns used it | Not judged |
| 3 | 07:14 UTC, 84 s | Chrome, not reported | 4 | 1386 | 3658 | none recorded | Yes, 3700 ms after join | Not known which turns used it | Not judged |
| All three | 17 replies | | 17 | 1576 | 3658 | 1 sample: 491 | 3.3 to 4.6 s | Caller asked about lab timings fewer than 3 times | Not judged: the caller does not speak much Hindi |

Reply samples (ms), sorted: 901 1031 1290 1386 1450 1488 1498 1506 1576 1669 1781 1909 2170 2400 2930 3258 3658. Percentiles are nearest-rank. Even if the two slowest replies were tool turns (each includes the 1.5 s `lab_hours` delay), p50 is 1506 and p95 is 2930.

**Gate 1 verdict (gemini-3.8-live): FAIL on speed.** Reply p50 1576 ms (limit 1500) and p95 3658 ms (limit 2500). Barge-in is untested (1 sample, 491 ms; the caller barely interrupted). Hinglish was not judged. Greeting took 3.3 to 4.6 s here against about 0.9 s in machine runs; explained and fixed, see Greeting under Machine timings.

User decisions, 26 Nov: the agent starts in English (or the saved preference) and follows the language the patient speaks or asks for. The about 1.5 s median of the best setup (`gemini-3.8-live`, `VAD_SILENCE_MS=500`) is accepted; Gate 1 is closed by that decision. Barge-in still needs a human check (Task 15).

Next: the machine retest is done (below). No further human retest for Gate 1; the human barge-in check is in Task 15, scenario 4.

## Machine timings, 26 Nov 2026: NOT human calls
`tests/calls/smoke.py`, all parts in one call, from this Mac in India (lid open, on mains power, awake) to the deployed service. The caller is a macOS `say` voice streamed in real time; there is no browser, microphone or echo. Each config: one warm-up call (not counted), then 3 valid runs, run one after another. Code: revision call-agent-00007; configs changed with env-only updates.

The English question has a 460 ms hesitation between its two sentences (`say` alone pauses only 200 to 280 ms). A config that splits it into two caller turns is marked as a cut-off. No-tool replies are the question (when it ran no tool), the Hindi lab-hours, doctor and long-answer turns, and the reply after the interruption. Tool replies include the spike tool's fixed 1500 ms delay. Percentiles are nearest-rank.

| Config | No-tool reply p50 / p95 (n) | Tool replies (ms) | Greeting (ms) | Caller starts interrupting to `clear` (ms) | Audio after `clear` | Caller turn cut at a 460 ms pause |
| --- | --- | --- | --- | --- | --- | --- |
| A: 3.8-live, end-of-speech default | 1638 / 1796 (12) | 3299 3354 3538 | 846 862 877 | 517 529 590 | 0 bytes, 3 of 3 | none |
| B1: 3.8-live, `VAD_SILENCE_MS=500` | 1552 / 2165 (12) | 2914 3005 3060 | 833 839 920 | 487 500 526 | 0 bytes, 3 of 3 | none |
| B2: 3.8-live, `VAD_SILENCE_MS=300` | 1382 / 5108 (12) | 3066 3481 3522 | 892 942 951 | 514 518 583 | 0 bytes, 3 of 3 | **3 of 3** |
| C1: 2.5-flash-native-audio, `VAD_SILENCE_MS=500` | 2157 / 2462 (12) | 4422 4614 5752 | 1190 1298 2042 | 568 615 638 | 0 bytes, 3 of 3 | none |
| C2: 2.5-flash-native-audio, default | 1515 / 1820 (12) | 3585 3599 3657 | 1009 1143 1841 | 566 566 588 | 0 bytes, 3 of 3 | **3 of 3** |
| Final (= B1, rerun): 3.8-live, `VAD_SILENCE_MS=500` | 1480 / 1961 (12) | 3097 3265 3311 | 853 873 928 | 499 518 520 | 0 bytes, 3 of 3 | none |

- **B1 and the final rerun together** (same config, 24 no-tool replies): p50 1510 ms, p95 1961 ms.
- **Service left on:** 3.8-live with `VAD_SILENCE_MS=500` (revision call-agent-00012-snn). It is the fastest config that never cut the caller off. B2 and C2 are faster at p50 but split a normal sentence pause in every run. C1 is slower everywhere.
- **Pause choice:** neither google-genai nor the Live API docs give a default or a safe range for `silence_duration_ms`; the docs' only example is 100 ms. 500 ms was chosen to sit above most in-sentence pauses, 300 ms to test the aggressive edge. Agent Platform's default end-of-speech sensitivity is LOW (google-genai `EndSensitivity`), which ends turns less readily; it was not changed.
- **B2's 5108 ms reply:** one slow model turn (the doctor question), not a cut-off.
- **Greeting:** fixed in code. A caller's "hello?" before the greeting made the model wait for them: 6.5 s in 3 of 3 runs on revision 00006, against 850 to 936 ms after the fix (with a "hello?" at join: 851, 871, 929 ms; with silence: 850, 865, 872, 936 ms). The fix holds caller audio until the agent's first audio, or the first turn's end or interruption, and for 3 s at most. This likely explains the 3.3 to 4.6 s seen in the human calls.
- **Will a human caller pass?** Not reliably. p50 sits on the 1.5 s limit (1510 ms in machine runs; human calls on config A came in about 60 ms under the machine figure), so a human retest may pass or miss narrowly. p95 passes for turns without a tool, but every turn that runs the spike's 1.5 s tool takes about 3.1 s, over the 2.5 s limit by design of that tool.

## Noise, 12 Dec 2026: NOT human calls
`tests/calls/ring.py`, which rings a real call through the scheduler (a clone of patient p04's report, ids `noisetest_*`) and runs `tests/calls/smoke.py` on it as a cooperative patient: it says yes to consent and gives the right year of birth. `NOISE_SNR_DB` mixes a waiting room under the caller for the whole call: four other `say` voices talking over each other plus pink noise, that many dB below the caller's average speech level. `bump` is a 0.3 s bang as loud as the caller; `sidetalk` is a bystander ("Bhaiya, do chai dena…") 6 dB quieter than the caller, both played 1 s into the agent's reply. No browser, so no browser noise suppression, much like a phone line. Service: 3.8-live, `VAD_SILENCE_MS=500`, other voice-detection settings at the model's defaults. One call per row.

| Room | Consent taken from noise | Year of birth taken from noise | Caller cuts in: agent stops after | Bystander | Bang | Replies (ms) |
| --- | --- | --- | --- | --- | --- | --- |
| Quiet | no | no | 493 ms | (not run) | (not run) | 1310 to 1598 |
| 20 dB | **yes** | asked again | 2004 ms | **stopped the agent** after 556 ms | ignored | 1185 to 2037 |
| 10 dB | **yes** | **yes, an attempt used** | 664 ms, then talked over the caller | **stopped the agent** after 573 ms | ignored | 1018 to 1471 |
| 10 dB | **yes** | asked for a 4-digit year | 1644 ms | **stopped the agent** after 655 ms | ignored | 1375 to 2026 |
| 5 dB | **yes** | **yes, an attempt used** | **never stopped** | ignored | ignored | 1321 to 1895 |

- **Any audible background speech is taken as the patient.** In every noisy call, the agent recorded consent from the room's voices before the caller said yes; in quiet it waited for the yes. Twice it also checked a year it heard in the noise, which uses one of the patient's three identity attempts (three such misses end the call with an escalation).
- **Noise also masks barge-in.** Likely cause, not proven: continuous background speech keeps the voice detector in "someone is talking", so the caller's interruption is not a new start of speech. That would also explain the bystander being ignored at 5 dB.
- **Reply time does not suffer:** every noisy reply was 1.0 to 2.0 s.

Fixes, in code since 12 Dec (deploy pending): consent counts only if the caller's own transcribed words since the agent's last turn hold a yes or a no (`call_tools.YES`, `NO`), and a wrong year uses an attempt only if the caller said that year (at most 2 free misses, so the limit still holds). Otherwise the tool returns `unclear` and the agent asks again. `smoke.py` now fails a call where consent or an identity attempt was accepted before the caller gave it. The caller's transcript can reach the check after the model calls the tool (12 Dec calls re-asked consent and repeated questions), so the check waits up to 1.5 s for it (`call_tools.HEAR_WAIT_S`). Still open: confirm with a quiet `ring.py` call that no `unclear` comes back, then `VAD_START=low` and `VAD_PREFIX_MS` at 10 and 5 dB, then proactive audio on a native-audio model.
