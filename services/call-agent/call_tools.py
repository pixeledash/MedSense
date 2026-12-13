"""Call Agent tools. Every gate lives here, in code: the prompt only asks nicely.
Tools are closures over a CallContext, so the model never supplies an id for a call, report, patient or lab."""
import datetime
import functools
import threading
import time
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from google.adk.tools.function_tool import FunctionTool
from google.cloud.firestore_v1.base_query import FieldFilter
from google.genai import types

from medsense.actions import create_action, create_escalation, end_update_now, hold_slot
from medsense.enums import LANGUAGES, ActionType
from medsense.flags import test_code

# Plain names the agent may say. Never the printed name, which a report (or an attacker) controls.
DISPLAY = {
    "HGB": "Haemoglobin", "PLT": "Platelets", "GLU_F": "Fasting blood sugar", "K": "Potassium", "NA": "Sodium",
    "VIT_D": "Vitamin D", "CHOL": "Cholesterol", "TSH": "Thyroid test", "HBA1C": "Three month blood sugar",
    "CREAT": "Creatinine", "WBC": "White blood cells",
}
_READY = "call_scheduled"  # the portal sets it when it schedules the call; a needs_review report gets there only after staff confirm it
_SLOT_TYPES = {"book_retest", "home_collection"}
_SERVICE = {"book_retest": "re-test", "home_collection": "home collection"}
_BOOKED = {"approved", "executed"}
_GONE = "Say the lab will contact them about their booking, then end the call."
_REASONS = {"asked_for_human", "distress", "emergency"}
MAX_SLOTS = 5
MAX_REASON = 200
# A consent answer counts only if the caller's own words hold it: in a noisy room the model took other people's
# speech as a yes (docs/latency.md, noise). shortcut: a word list for en, hi, ta and ml (native script and
# romanized); extend it with each new call language.
YES = {"yes", "yeah", "yep", "yup", "ok", "okay", "sure", "fine", "alright", "agree", "haan", "han", "ji", "jee",
       "theek", "thik", "chalega", "bilkul", "हाँ", "हां", "हा", "जी", "ठीक", "चलेगा", "बिल्कुल",
       "aamam", "amam", "sari", "ஆமாம்", "ஆமா", "சரி",
       "athe", "aathe", "athey", "sheri", "shari", "seri", "uvvu", "sammatham", "kuzhappamilla", "theerchayayum", "അതെ", "അതേ",
       "ശരി", "ഉവ്വ്", "സമ്മതം", "ഓക്കെ", "ഓക്കേ", "കുഴപ്പമില്ല", "തീർച്ചയായും",
       # "no problem" said as two words ends in the "no" word illa: the first word must count as a yes too
       "kuzhappam", "prashnam", "prashnamilla", "കുഴപ്പം", "പ്രശ്നം", "പ്രശ്നമില്ല"}
NO = {"no", "nope", "nah", "don't", "dont", "refuse", "nahi", "nahin", "mat", "na", "नहीं", "नही", "मत", "ना",
      "illai", "venda", "vendam", "இல்லை", "வேண்டாம்", "வேண்டா",
      "illa", "pattilla", "ഇല്ല", "വേണ്ട", "പറ്റില്ല"}
MAX_UNHEARD = 2  # wrong years not in the caller's words that use no attempt; capped, so never a way round the limit
# Gemini 3.x Live can call a tool before the caller's transcript reaches us: without a wait, a real yes came back
# "unclear" and the agent asked again. Tools run on pool threads, so the wait never holds up the event loop.
HEAR_WAIT_S = 1.5


def _words(text: str) -> set[str]:
    return {w.strip(".,!?;:।\"'()-") for w in text.lower().split()}


def _hears(ctx, said) -> bool:
    """Whether said(ctx.heard) holds, waiting up to HEAR_WAIT_S for a late transcript."""
    end = time.monotonic() + HEAR_WAIT_S
    while not said(ctx.heard) and time.monotonic() < end:
        time.sleep(0.05)
    return bool(said(ctx.heard))


@dataclass
class CallContext:
    call_id: str
    lab: dict
    patient: dict
    report: dict
    consent: bool | None = None
    verified: bool = False
    attempts: int = 0
    must_end: bool = False
    language: str = "en-hi"
    escalated: bool = False
    ended: bool = False
    end_status: str | None = None  # what end_call decided; the call is stored with it
    offered: set = field(default_factory=set)  # slot ids list_slots returned in this call
    held: dict = field(default_factory=dict)  # slot type -> slot id held in this call
    model: str = "gemini-3.8-live"
    heard: str = ""  # the caller's transcribed words since the agent's last full turn: what they are answering with
    unheard: int = 0  # wrong years that were not in those words
    purpose: str = "report"  # or "booking": an update call about the booking action_id
    action_id: str | None = None
    told_slot: str | None = None  # the slot get_booking last told the patient: their answer is about it
    answered: bool = False  # booking_answer recorded a heard yes or no
    works: bool | None = None  # what it recorded: a yes may still change to a no, once
    changed: bool = False
    created_by: dict = field(init=False)

    def __post_init__(self):
        self.created_by = {"agent": "call-agent", "model": self.model}

    def hear(self, event) -> None:
        """Called with every event of the call, in order, before the tools of a later event run."""
        if (t := event.input_transcription) and t.text:
            self.heard += " " + t.text  # partial and final pieces both: only which words are present matters
        if event.turn_complete:
            self.heard = ""


def _refuse(why, final=False):
    return {"status": "refused", "guidance": why + (" Do not call this tool again." if final else "")}


_ENDED = "The call is over."


def _shared_tools(ctx: CallContext, db, **expect):
    """The checks and tools every call has. expect: more fields the call document must hold.
    Returns (call, need_identity, tools); tools(own, blocking) puts this call type's own tools after the
    consent and identity tools, and before the escalation, language and end tools."""
    call = {"id": ctx.call_id, "labId": ctx.lab["id"], "reportId": ctx.report["id"], "patientId": ctx.patient["id"]}
    if ctx.report.get("patientId") != call["patientId"] or ctx.report.get("labId") != call["labId"]:
        raise ValueError("report does not belong to this patient and lab")
    doc = db.collection("calls").document(ctx.call_id).get()
    d = doc.to_dict() if doc.exists else None
    want = {k: call[k] for k in ("labId", "reportId", "patientId")} | expect
    if not d or any(d.get(k) != v for k, v in want.items()):
        raise ValueError("call document does not match this lab, report and patient")
    n = ctx.lab.get("maxIdentityAttempts")
    max_attempts = n if type(n) is int and n > 0 else 3

    def escalate(reason):
        ctx.escalated = True  # before the write: a failed write must not let end_call say completed
        create_escalation(db, lab_id=call["labId"], report_id=call["reportId"], call_id=ctx.call_id,
                          reason=reason, created_by=ctx.created_by)

    def need_identity():
        if ctx.ended:
            return _refuse(_ENDED, True)
        if ctx.consent is None:
            return _refuse("Ask for consent first and call record_consent.")
        if not ctx.consent or ctx.must_end:
            return _refuse("The patient did not agree to continue. Say goodbye politely and call end_call.", True)
        if not ctx.verified:
            return _refuse("Confirm identity first: ask for the year of birth and call verify_identity.")

    def record_consent(given: bool) -> dict:
        """Record whether the patient agreed to continue with the recorded call. Call this first."""
        if ctx.ended:
            return _refuse(_ENDED, True)
        if ctx.consent is not None:
            return _refuse("Consent is already recorded.", True)
        if not _hears(ctx, lambda heard: _words(heard) & (YES if given is True else NO)):
            return {"status": "unclear", "guidance": "You did not hear a clear yes or no from the patient. Nothing "
                    "was recorded. Ask again, briefly, if it is okay to continue."}
        ctx.consent = given is True  # only a real True counts: "no", 1 or None are not consent
        if ctx.consent:
            return {"status": "ok", "guidance": "Consent recorded. If you have not asked yet, ask for their year of birth."}
        ctx.must_end = True
        escalate("consent_refused")
        return {"status": "ended", "guidance": "Thank them politely, say the lab will follow up, then call end_call."}

    def verify_identity(year_of_birth: int) -> dict:
        """Check the patient's year of birth, as a four-digit year."""
        if ctx.ended:
            return _refuse(_ENDED, True)
        if ctx.consent is None:
            return _refuse("Ask for consent first and call record_consent.")
        if not ctx.consent:
            return _refuse("The patient did not agree to continue. Say goodbye politely and call end_call.", True)
        if ctx.must_end or ctx.attempts >= max_attempts:
            return _refuse("Identity could not be confirmed. Say goodbye politely and call end_call.", True)
        if ctx.verified:
            return {"status": "ok", "name": ctx.patient["name"]}
        if (type(year_of_birth) is not int or not 1900 <= year_of_birth <= datetime.date.today().year):
            return {"status": "retry", "guidance": "Ask for the full four-digit year of birth."}
        if year_of_birth == ctx.patient["yearOfBirth"]:
            ctx.verified = True
            return {"status": "ok", "name": ctx.patient["name"], "guidance": "Identity confirmed. Greet them by name."}
        if ctx.unheard < MAX_UNHEARD and not _hears(ctx, lambda heard: str(year_of_birth) in heard):
            ctx.unheard += 1
            return {"status": "unclear", "guidance": "You did not hear that year from the patient. Ask them to say "
                    "their year of birth again."}
        ctx.attempts += 1
        if ctx.attempts >= max_attempts:
            ctx.must_end = True
            escalate("identity_failed")
            return {"status": "ended", "guidance": "Say you cannot confirm identity, that the lab will contact them, then call end_call."}
        return {"status": "retry", "guidance": "That does not match. Ask once more for the year of birth. Never hint at it."}

    def escalate_to_human(reason: str) -> dict:
        """Hand over to staff. reason is asked_for_human, distress or emergency."""
        if ctx.ended:
            return _refuse(_ENDED, True)
        if reason not in _REASONS:
            return {"status": "retry", "guidance": "reason must be asked_for_human, distress or emergency."}
        escalate(reason)
        if reason == "emergency":
            return {"status": "ok", "guidance": "Tell the patient to call 112 now. Staff will follow up."}
        return {"status": "ok", "guidance": "Escalated. If you have not said so yet, say a staff member will contact them soon."}

    def set_preferred_language(lang: str) -> dict:
        """Switch the call language. lang is en-hi (English and Hindi), ta (Tamil) or ml (Malayalam, including Manglish)."""
        if ctx.ended:
            return _refuse(_ENDED, True)
        if lang not in LANGUAGES:
            return {"status": "retry", "guidance": f"lang must be one of {', '.join(LANGUAGES)}."}
        ctx.language = lang
        return {"status": "ok", "guidance": "Language saved. Keep speaking it; do not repeat what you already said."}

    def end_call(status: str) -> dict:
        """End the call. status is completed or failed."""
        ctx.ended = ctx.must_end = True
        if ctx.escalated:
            s = "escalated"
        elif ctx.consent is not True or not ctx.verified:
            s = "failed"
        else:
            s = status if status in ("completed", "failed") else "completed"
        ctx.end_status = s
        return {"status": "ended", "callStatus": s}

    # ADK runs the function calls of one model message at once, on pool threads. Every tool checks and then changes
    # ctx, so one call's tools take turns; other calls are not held up.
    lock = threading.Lock()

    def one_at_a_time(f):
        @functools.wraps(f)  # FunctionTool reads the name, docstring and signature through this
        def run(*args, **kwargs):
            with lock:
                return f(*args, **kwargs)
        return run

    def tools(own, blocking):
        out = []
        for f in (record_consent, verify_identity, *own, escalate_to_human, set_preferred_language, end_call):
            tool = FunctionTool(one_at_a_time(f))
            if f in {record_consent, verify_identity, end_call, *blocking}:
                tool.behavior = types.Behavior.BLOCKING
            out.append(tool)
        return out
    return call, need_identity, tools


def make_call_tools(ctx: CallContext, db) -> list[FunctionTool]:
    call, need_identity, tools = _shared_tools(ctx, db, purpose=None)  # report calls carry no purpose: never a booking call

    def get_report_summary() -> dict:
        """Which tests are inside or outside the normal range. Never gives numbers."""
        if (r := need_identity()):
            return r
        if ctx.report.get("status") != _READY:
            return _refuse("The report is not ready. Say the lab will call again once it is.", True)
        tests = ctx.report.get("tests") or []
        if ctx.report.get("hasCritical") is True or any(t.get("flag") == "critical" for t in tests):
            return {"status": "ok", "ready": True, "hasCritical": True, "tests": []}
        out, pending = [], 0
        for t in tests:
            name = DISPLAY.get(t.get("code") or test_code(t.get("name")))
            if t.get("flag") in ("normal", "low", "high") and name:
                out.append({"name": name, "range": "inside" if t["flag"] == "normal" else "outside"})
            else:
                pending += 1  # unknown flag, or a test we cannot name safely
        res = {"status": "ok", "ready": True, "hasCritical": False, "tests": out}
        if pending:
            res["pendingReview"] = pending
        return res

    def list_slots(type: str) -> dict:
        """List up to 5 free slots. type is book_retest or home_collection."""
        if (r := need_identity()):
            return r
        if type not in _SLOT_TYPES:
            return {"status": "retry", "guidance": "type must be book_retest or home_collection."}
        tz = ZoneInfo(ctx.lab.get("timezone", "Asia/Kolkata"))
        q = (db.collection("slots").where(filter=FieldFilter("labId", "==", call["labId"]))
             .where(filter=FieldFilter("type", "==", type))
             .where(filter=FieldFilter("start", ">", datetime.datetime.now(datetime.timezone.utc))).order_by("start"))
        slots = []
        for s in q.stream():
            d = s.to_dict()
            if d["booked"] < d["capacity"]:
                st = d["start"].astimezone(tz)
                ctx.offered.add(s.id)
                slots.append({"slot_id": s.id, "day": st.strftime("%A %d %B"), "time": st.strftime("%H:%M")})
            if len(slots) == MAX_SLOTS:
                break
        return {"status": "ok", "slots": slots, "guidance": "" if slots else "No slots are free. Offer a doctor callback."}

    def book_slot(slot_id: str) -> dict:
        """Hold a slot from list_slots for the patient. The lab confirms it later."""
        if (r := need_identity()):
            return r
        if not isinstance(slot_id, str) or not slot_id or "/" in slot_id or slot_id not in ctx.offered:
            return _refuse("Offer a slot from list_slots first.")
        snap = db.collection("slots").document(slot_id).get()
        d = snap.to_dict() if snap.exists else None
        if not d or d.get("labId") != call["labId"] or d["start"] <= datetime.datetime.now(datetime.timezone.utc):
            return _refuse("That slot is not available. Offer one from list_slots.")
        if ctx.held.get(d["type"], slot_id) != slot_id:  # one seat per booking type: the lab can change it later
            return _refuse("A slot of this type is already held. Say the lab can change it when it confirms.", True)
        try:
            held = hold_slot(db, call, snap.id, ActionType(d["type"]), created_by=ctx.created_by)
        except ValueError:
            return _refuse("That slot is not available. Offer one from list_slots.")
        if not held:
            return _refuse("That slot is full. Offer another from list_slots.")
        ctx.held[d["type"]] = slot_id
        return {"status": "ok", "guidance": "The slot is held, not confirmed. Say the lab will confirm it. Never read the slot id aloud."}

    def request_doctor_callback(reason: str) -> dict:
        """Ask for a doctor to call the patient back. reason is a short note."""
        if (r := need_identity()):
            return r
        create_action(db, call, ActionType.doctor_callback, created_by=ctx.created_by, reason=str(reason)[:MAX_REASON])
        return {"status": "ok", "guidance": "Callback requested. If you have not said so yet, say the lab will arrange it."}

    return tools((get_report_summary, list_slots, book_slot, request_doctor_callback), {get_report_summary, book_slot})


def make_booking_tools(ctx: CallContext, db) -> list[FunctionTool]:
    """A booking update call: tell the patient their booking's day and time, and record whether it works."""
    call, need_identity, tools = _shared_tools(ctx, db, purpose="booking", actionId=ctx.action_id)

    def get_booking() -> dict:
        """The patient's booking: the service, and its day and time. Never gives an id."""
        if (r := need_identity()):
            return r
        ctx.told_slot = None  # read live each time: the booking may have moved since
        snap = db.collection("actions").document(ctx.action_id).get()
        a = (snap.to_dict() if snap.exists else None) or {}
        sid = a.get("slotId")
        slot = db.collection("slots").document(sid).get() if isinstance(sid, str) and sid and "/" not in sid else None
        s = (slot.to_dict() if slot and slot.exists else None) or {}
        if (a.get("patientId") != call["patientId"] or a.get("labId") != call["labId"] or a.get("status") not in _BOOKED
                or a.get("seatHeld") is not True or a.get("type") not in _SERVICE
                or (a.get("update") or {}).get("callId") != ctx.call_id or s.get("labId") != call["labId"]
                or not s.get("start") or s["start"] <= datetime.datetime.now(datetime.timezone.utc)):
            return _refuse(_GONE, True)
        ctx.told_slot = sid
        st = s["start"].astimezone(ZoneInfo(ctx.lab.get("timezone", "Asia/Kolkata")))
        return {"status": "ok", "service": _SERVICE[a["type"]], "day": st.strftime("%A %d %B"),
                "time": st.strftime("%H:%M"), "confirmed": True}

    def booking_answer(works: bool) -> dict:
        """Record whether the day and time from get_booking work for the patient."""
        if (r := need_identity()):
            return r
        change = ctx.answered and ctx.works is True and works is False and not ctx.changed  # a yes the patient takes back
        if ctx.answered and not change:
            return _refuse("The answer is already recorded.", True)
        if ctx.told_slot is None:
            return {"status": "retry", "guidance": "Call get_booking first and tell the patient the day and time."}
        if not _hears(ctx, lambda heard: _words(heard) & (YES if works is True else NO)):
            return {"status": "unclear", "guidance": "You did not hear a clear yes or no from the patient. Nothing "
                    "was recorded. Ask again, briefly, if that day and time works for them."}
        if not end_update_now(db, ctx.action_id, ctx.call_id, "told" if works is True else "cant_make_it",
                              ctx.told_slot, ("scheduled", "told") if change else ("scheduled",)):
            return _refuse(_GONE, True)
        ctx.answered, ctx.works, ctx.changed = True, works, change
        if works is True:
            return {"status": "ok", "guidance": "Answer recorded. Thank them and call end_call."}
        return {"status": "ok", "guidance": "Answer recorded. Say the lab will call them to find a new time, then "
                "thank them and call end_call."}

    return tools((get_booking, booking_answer), {get_booking, booking_answer})
