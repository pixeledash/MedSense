"""Scheduling and call-lifecycle logic for the Portal API. HTTP lives in portal_api.py."""
import logging
import secrets
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from google.cloud import firestore

from medsense.actions import _BOOKING, end_update_now
from medsense.enums import CallStatus
from medsense.events import log_event
from medsense.store import _NEXT

log = logging.getLogger(__name__)
TERMINAL = {"completed", "failed", "escalated", "no_answer", "cancelled"}
STUCK_AFTER = timedelta(minutes=15)
LINK_TTL = timedelta(hours=24)
TOO_SOON = timedelta(hours=2)  # a booking update call closer than this to the slot is unlikely to help


class Refused(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code, self.msg = code, msg


def next_call_time(now: datetime, window: dict, tz: str) -> datetime:
    """now if inside [start, end) in the lab's timezone, else the next start."""
    z = ZoneInfo(tz)
    local = now.astimezone(z)
    s, e = (time.fromisoformat(window[k]) for k in ("start", "end"))
    if s <= local.time() < e:
        return local
    day = local.date() + timedelta(days=0 if local.time() < s else 1)
    return datetime.combine(day, s, tzinfo=z)


def _language(db, patient_id):
    p = db.collection("patients").document(patient_id).get()
    return p.to_dict().get("preferredLanguage") if p.exists else None


def call_id_for(report_id: str) -> str:
    return f"call_{report_id}"  # one call series per report


def _lab(db, lab_id):
    return db.collection("labs").document(lab_id).get().to_dict() or {}


@firestore.transactional
def _schedule(txn, rref, cref, lref, lab_id, uid, confirm, when, token, join_url):
    rep = rref.get(transaction=txn)
    if not rep.exists:
        raise Refused(404, "unknown report")
    r = rep.to_dict()
    if r.get("labId") != lab_id:
        raise Refused(403, "forbidden")
    status = r.get("status")
    if status == "call_scheduled":  # scheduling twice is a no-op that returns the same call
        call = cref.get(transaction=txn)
        if call.exists:
            return call.get("scheduledAt"), False
        raise Refused(409, "report is in an inconsistent state")
    upd = {}
    if status == "needs_review":
        if not confirm:
            raise Refused(409, "report needs review: staff must confirm unknown results")
        upd = {"confirmedUnknownBy": uid, "confirmedUnknownAt": firestore.SERVER_TIMESTAMP}
    elif status != "parsed":
        raise Refused(409, f"a report that is {status} cannot be scheduled")
    ts = firestore.SERVER_TIMESTAMP
    txn.create(cref, {"labId": lab_id, "reportId": rref.id, "patientId": r["patientId"], "status": "scheduled",
                      "attempt": 1, "channel": "web", "scheduledAt": when, "createdBy": uid,
                      "createdAt": ts, "updatedAt": ts})
    txn.set(lref, {"token": token, "joinUrl": join_url, "expiresAt": when + LINK_TTL})
    txn.update(rref, {"status": "call_scheduled", "scheduledBy": uid, "updatedAt": ts, **upd})
    return when, True


def schedule_report(db, enqueue, base_url, report_id, lab_id, uid, confirm_unknown, now) -> str:
    rep = db.collection("reports").document(report_id).get()
    if not rep.exists:
        raise Refused(404, "unknown report")
    if rep.get("labId") != lab_id:
        raise Refused(403, "forbidden")
    lab = _lab(db, lab_id)
    if not lab.get("callingWindow") or not lab.get("timezone"):
        raise Refused(409, "lab has no calling window")
    when = next_call_time(now, lab["callingWindow"], lab["timezone"])
    cid = call_id_for(report_id)
    token = secrets.token_urlsafe(32)
    join_url = f"{base_url}#c={cid}&t={token}"  # fragment: never sent to a server or written to access logs
    cref = db.collection("calls").document(cid)
    when, created = _schedule(db.transaction(), db.collection("reports").document(report_id), cref,
                     cref.collection("private").document("link"), lab_id, uid, confirm_unknown, when, token, join_url)
    # Deterministic task name: a repeat (or a retry after a failed enqueue) cannot double-queue.
    enqueue(f"start-{cid}-1", "/tasks/start-call", when, {"callId": cid, "attempt": 1})
    if created:
        r = rep.to_dict()
        log_event("call_scheduled", lab_id=lab_id, call_id=cid, report_id=report_id,
                  has_critical=r.get("hasCritical") is True, language=_language(db, r["patientId"]))
    return cid


@firestore.transactional
def _update_call(txn, db, aref, lab_id, lab, uid, want_call, now, token, base_url):
    snap = aref.get(transaction=txn)
    if not snap.exists:
        raise Refused(404, "not found")
    a = snap.to_dict()
    if a.get("labId") != lab_id:
        raise Refused(403, "forbidden")
    if (a.get("type") not in _BOOKING or a.get("status") not in ("approved", "executed")
            or a.get("seatHeld") is not True or not a.get("slotId")):
        raise Refused(409, "only an approved, upcoming booking gets an update call")
    slot = db.collection("slots").document(a["slotId"]).get(transaction=txn)
    if not slot.exists or slot.get("start") <= now:
        raise Refused(409, "only an approved, upcoming booking gets an update call")
    cid = (a.get("update") or {}).get("callId")
    cref = db.collection("calls").document(cid) if cid else None
    call = (cref.get(transaction=txn).to_dict() or {}) if cref else {}
    status = call.get("status")
    if status == "in_progress":  # the patient is on it: change nothing
        return {"update": "in_call", "callAt": None}, None
    waiting = CallStatus.cancelled in _NEXT.get(status, ())  # scheduled or ringing
    ts = firestore.SERVER_TIMESTAMP
    if want_call:
        if waiting:
            # a lost or late start task fires at once, so a past scheduledAt understates how close the slot is
            at = max(call["scheduledAt"], now) if status == "scheduled" else now
        elif not lab.get("callingWindow") or not lab.get("timezone"):
            raise Refused(409, "lab has no calling window")
        else:
            at = next_call_time(now, lab["callingWindow"], lab["timezone"])
    if not want_call or slot.get("start") - at < TOO_SOON:
        if waiting:  # so the patient never gets a call staff turned down
            txn.update(cref, {"status": CallStatus.cancelled.value, "endedAt": ts, "updatedAt": ts})
        txn.update(aref, {"update": {"status": "not_called", "callId": None, "callAt": None, "slotId": a["slotId"],
                                     "by": uid, "at": ts}, "updatedAt": ts})
        return {"update": "too_soon" if want_call else "not_called", "callAt": None}, None
    more = {}
    if waiting:  # it reads the booking live when answered, so it tells the current time
        task = (cid, call["attempt"], False, a)
        at = call["scheduledAt"]
    else:
        seq = a.get("updateSeq", 0) + 1
        cid = f"call_{aref.id}_u{seq}"
        if len(cid) > 128:  # the call agent refuses longer call ids
            raise Refused(409, "booking id too long for a call")
        cref = db.collection("calls").document(cid)
        txn.create(cref, {"purpose": "booking", "actionId": aref.id, "reportId": a["reportId"],
                          "patientId": a["patientId"], "labId": lab_id, "status": "scheduled", "attempt": 1,
                          "channel": "web", "scheduledAt": at, "createdBy": uid, "createdAt": ts, "updatedAt": ts})
        txn.set(cref.collection("private").document("link"),
                {"token": token, "joinUrl": f"{base_url}#c={cid}&t={token}&k=b", "expiresAt": at + LINK_TTL})
        task, more = (cid, 1, True, a), {"updateSeq": seq}
    txn.update(aref, {"update": {"status": "scheduled", "callId": cid, "callAt": at, "slotId": a["slotId"],
                                 "by": uid, "at": ts}, "updatedAt": ts, **more})
    return {"update": "scheduled", "callAt": at}, task


def schedule_update(db, enqueue, base_url, action_id, lab_id, uid, want_call, now) -> dict:
    """Call or Don't call after staff approve or move a booking. Returns {"update", "callAt"}."""
    aref = db.collection("actions").document(action_id)
    out, task = _update_call(db.transaction(), db, aref, lab_id, _lab(db, lab_id), uid, want_call, now,
                             secrets.token_urlsafe(32), base_url)
    if task:
        cid, attempt, created, a = task
        # Deterministic name, as in schedule_report: a repeat or a reused call cannot double-queue.
        enqueue(f"start-{cid}-{attempt}", "/tasks/start-call", out["callAt"], {"callId": cid, "attempt": attempt})
        if created:
            log_event("booking_call_scheduled", lab_id=lab_id, call_id=cid, report_id=a["reportId"],
                      action_id=action_id, language=_language(db, a["patientId"]))
    return out


def _ended(db, call_id, c, status):
    log_event("booking_call_ended" if c.get("purpose") == "booking" else "call_ended", lab_id=c["labId"], call_id=call_id, report_id=c.get("reportId"), status=status,
              duration_s=None, language=_language(db, c["patientId"]) if c.get("patientId") else None)


def _call(db, call_id):
    snap = db.collection("calls").document(call_id).get()
    return snap.to_dict() if snap.exists else None


@firestore.transactional
def _move(txn, ref, expect_status, expect_attempt, new, fields):
    """One atomic write of status plus its companion fields, enforcing the store's allowed transitions.
    Returns False when the call is no longer in the expected state."""
    snap = ref.get(transaction=txn)
    if not snap.exists or snap.get("status") != expect_status.value or (
            expect_attempt is not None and snap.get("attempt") != expect_attempt):
        return False
    if new.value not in _NEXT[expect_status.value]:
        raise ValueError(f"{expect_status.value} -> {new.value} is not allowed")
    txn.update(ref, {"status": new.value, "updatedAt": firestore.SERVER_TIMESTAMP, **fields})
    return True


def start_call(db, enqueue, call_id, attempt, now) -> str:
    c = _call(db, call_id)
    if not c or c["attempt"] != attempt or c["status"] not in ("scheduled", "ringing"):
        return "ignored"
    ref = db.collection("calls").document(call_id)
    # Already ringing means an earlier delivery crashed before queueing the timeout: queue it again (same name).
    if c["status"] == "scheduled" and not _move(db.transaction(), ref, CallStatus.scheduled, attempt,
                                                CallStatus.ringing, {}):
        return "ignored"
    ring = _lab(db, c["labId"]).get("ringSeconds", 60)
    enqueue(f"timeout-{call_id}-{attempt}", "/tasks/call-timeout", now + timedelta(seconds=ring),
            {"callId": call_id, "attempt": attempt})
    return "ok"


def call_timeout(db, enqueue, call_id, attempt, now) -> str:
    c = _call(db, call_id)
    if not c:
        return "ignored"
    ref = db.collection("calls").document(call_id)
    if c["status"] == "scheduled" and c["attempt"] == attempt + 1:
        # The retry was recorded but its start task may never have been queued: queue it again (same name).
        enqueue(f"start-{call_id}-{attempt + 1}", "/tasks/start-call", c["scheduledAt"],
                {"callId": call_id, "attempt": attempt + 1})
        return "retry"
    if c["status"] != "ringing" or c["attempt"] != attempt:
        return "ignored"  # answered, or a stale task
    lab = _lab(db, c["labId"])
    if attempt >= lab.get("maxCallAttempts", 3):
        done = _move(db.transaction(), ref, CallStatus.ringing, attempt, CallStatus.no_answer,
                     {"endedAt": firestore.SERVER_TIMESTAMP})
        if done:
            _ended(db, call_id, c, "no_answer")
            if c.get("purpose") == "booking":
                end_update_now(db, c["actionId"], call_id, "not_reached")
        return "no_answer" if done else "ignored"
    when = next_call_time(now + timedelta(minutes=lab.get("retryGapMinutes", 2)), lab["callingWindow"], lab["timezone"])
    if not _move(db.transaction(), ref, CallStatus.ringing, attempt, CallStatus.scheduled,
                 {"attempt": attempt + 1, "scheduledAt": when}):
        return "ignored"
    enqueue(f"start-{call_id}-{attempt + 1}", "/tasks/start-call", when, {"callId": call_id, "attempt": attempt + 1})
    return "retry"


def sweep(db, publish_ended, now) -> int:
    """Fail calls stuck in_progress, then publish call.ended for every ended call not yet published."""
    n = 0
    for snap in db.collection("calls").where("status", "==", "in_progress").stream():
        c = snap.to_dict()
        since = c.get("startedAt") or c.get("updatedAt")
        if since is None or now - since < STUCK_AFTER:
            continue
        try:  # status and the unpublished marker commit together, so a crash cannot lose the message
            if _move(db.transaction(), snap.reference, CallStatus.in_progress, None, CallStatus.failed,
                     {"endedAt": firestore.SERVER_TIMESTAMP, "endedBy": "portal-api-sweep", "endedPublished": False}):
                n += 1
                _ended(db, snap.id, c, "failed")
                if c.get("purpose") == "booking":  # never touches the report
                    end_update_now(db, c["actionId"], snap.id, "not_told")
                else:
                    # The patient had joined. Display only, so a separate write is fine.
                    db.collection("reports").document(c["reportId"]).update(
                        {"status": "called", "updatedAt": firestore.SERVER_TIMESTAMP})
        except Exception:
            log.warning("sweep: could not fail a call")
    for snap in db.collection("calls").where("endedPublished", "==", False).stream():
        status = snap.get("status")
        if status not in TERMINAL:
            continue
        try:
            publish_ended(snap.id, snap.get("labId"), status)
            snap.reference.update({"endedPublished": True})  # at-least-once: a lost flag only means a repeat
        except Exception:
            log.warning("sweep: could not publish call.ended")  # the next sweep tries again
    return n
