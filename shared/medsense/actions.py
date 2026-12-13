from datetime import datetime, timezone

from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore

from .enums import ActionType, EscalationReason

_AUTO = {ActionType.mark_acknowledged, ActionType.update_language}
_BOOKING = {ActionType.book_retest, ActionType.home_collection}  # these take a seat, only via hold_slot


def requires_approval(type: ActionType) -> bool:
    return ActionType(type) not in _AUTO


def _now():
    return firestore.SERVER_TIMESTAMP


def _action(call, type, created_by, slot_id, reason):
    if not created_by:
        raise ValueError("created_by is required")
    type = ActionType(type)
    for k in ("id", "labId", "reportId", "patientId"):
        if not call.get(k):
            raise ValueError(f"call.{k} is required")
    id = f"{call['id']}_{type.value}" + (f"_{slot_id}" if slot_id else "")
    return id, {
        "labId": call["labId"], "callId": call["id"], "reportId": call["reportId"],
        "patientId": call["patientId"], "type": type.value, "status": "proposed",
        "requiresApproval": requires_approval(type), "slotId": slot_id, "reason": reason,
        "seatHeld": False, "createdBy": created_by, "createdAt": _now(), "updatedAt": _now(),
    }


def create_action(db, call, type, *, created_by, slot_id=None, reason=None) -> str:
    if slot_id and ActionType(type) in _BOOKING:
        raise ValueError("a booking with a slot must go through hold_slot, which takes the seat")
    id, data = _action(call, type, created_by, slot_id, reason)
    try:
        db.collection("actions").document(id).create(data)
    except AlreadyExists:  # same id means same action: change nothing
        pass
    return id


def create_escalation(db, *, lab_id, report_id, call_id, reason, created_by) -> str:
    reason = EscalationReason(reason)
    if not created_by:
        raise ValueError("created_by is required")
    if not lab_id:
        raise ValueError("lab_id is required")
    # A critical value is about the report, so retries and later calls share one escalation.
    key = report_id if reason == "critical_value" else call_id
    if not key:  # else every patient would share one "None_<reason>" id and later ones would be swallowed
        raise ValueError("report_id is required" if reason == "critical_value" else "call_id is required")
    id = f"{key}_{reason.value}"
    try:
        db.collection("escalations").document(id).create({
            "labId": lab_id, "reportId": report_id, "callId": call_id, "reason": reason.value,
            "status": "open", "assignee": None, "createdBy": created_by,
            "createdAt": _now(), "updatedAt": _now(),
        })
    except AlreadyExists:
        pass
    return id


@firestore.transactional
def _hold(txn, slot_ref, act_ref, lab_id, data):
    act = act_ref.get(transaction=txn)
    if act.exists and act.to_dict().get("seatHeld") is True:
        return True  # this call already holds a seat (a flag we wrote, not just an existing action)
    slot = slot_ref.get(transaction=txn)
    if not slot.exists or slot.get("labId") != lab_id:
        raise ValueError(f"unknown slot {slot_ref.id}")
    if slot.to_dict().get("type") != data["type"]:
        raise ValueError(f"slot {slot_ref.id} is not a {data['type']} slot")
    if slot.get("booked") >= slot.get("capacity"):
        return False
    txn.update(slot_ref, {"booked": firestore.Increment(1)})
    txn.set(act_ref, {**data, "seatHeld": True})
    return True


def hold_slot(db, call, slot_id, type, *, created_by) -> bool:
    if ActionType(type) not in _BOOKING:
        raise ValueError(f"{type} does not take a seat")
    id, data = _action(call, type, created_by, slot_id, None)
    return _hold(db.transaction(), db.collection("slots").document(slot_id),
                 db.collection("actions").document(id), call["labId"], data)


@firestore.transactional
def _release(txn, slot_ref, act_ref):
    act = act_ref.get(transaction=txn)
    if not act.exists:
        return
    d = act.to_dict()
    if d.get("slotId") != slot_ref.id:
        raise ValueError(f"action {act_ref.id} does not hold slot {slot_ref.id}")
    if d.get("seatHeld") is not True:
        return
    slot = slot_ref.get(transaction=txn)
    if slot.get("booked") > 0:
        txn.update(slot_ref, {"booked": firestore.Increment(-1)})
    txn.update(act_ref, {"seatHeld": False, "updatedAt": _now()})


def release_slot(db, slot_id, *, action_id) -> None:
    # The action records the release, so a second call cannot free someone else's seat.
    _release(db.transaction(), db.collection("slots").document(slot_id),
             db.collection("actions").document(action_id))


class MoveRefused(ValueError):
    """A move the booking rules refuse. code is the HTTP status for the portal; the text is shown to staff."""

    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


_STUCK = "Only waiting or upcoming bookings can move."


@firestore.transactional
def _move(txn, act_ref, new_ref, lab_id, by, now):
    act = act_ref.get(transaction=txn)
    if not act.exists:
        raise MoveRefused(404, "not found")
    if act.get("labId") != lab_id:
        raise MoveRefused(403, "forbidden")
    d = act.to_dict()
    if (d.get("type") not in _BOOKING or d.get("status") not in ("proposed", "approved", "executed")
            or d.get("seatHeld") is not True or not d.get("slotId")):
        raise MoveRefused(409, _STUCK)
    old_ref = new_ref.parent.document(d["slotId"])
    old = old_ref.get(transaction=txn)
    if not old.exists or old.get("start") <= now:
        raise MoveRefused(409, _STUCK)
    if new_ref.id == old_ref.id:  # before "full": the booking itself may be what fills it
        raise MoveRefused(409, "The booking is already in that slot.")
    new = new_ref.get(transaction=txn)
    if not new.exists:
        raise MoveRefused(404, "not found")
    s = new.to_dict()
    if s.get("labId") != lab_id:
        raise MoveRefused(403, "forbidden")
    if s.get("type") != d["type"]:
        raise MoveRefused(409, "That slot is for a different service.")
    if s["start"] <= now:
        raise MoveRefused(409, "That slot has passed.")
    if s["booked"] >= s["capacity"]:
        raise MoveRefused(409, "That slot is full.")
    if old.get("booked") > 0:
        txn.update(old_ref, {"booked": firestore.Increment(-1)})
    txn.update(new_ref, {"booked": firestore.Increment(1)})
    txn.update(act_ref, {"slotId": new_ref.id, "movedFrom": old_ref.id, "movedBy": by, "movedAt": _now(),
                         "updatedAt": _now()})


def move_slot(db, action_id, slot_id, *, lab_id, by, now=None) -> None:
    """Move a held seat to another slot in one transaction. Status is unchanged; nothing tells the patient."""
    _move(db.transaction(), db.collection("actions").document(action_id), db.collection("slots").document(slot_id),
          lab_id, by, now or datetime.now(timezone.utc))


@firestore.transactional
def _execute(txn, ref, by):
    snap = ref.get(transaction=txn)
    if not snap.exists:
        raise ValueError(f"unknown action {ref.id}")
    d = snap.to_dict()
    type = ActionType(d["type"])  # unknown type raises
    if d["status"] == "executed":
        return
    if d["status"] == "approved" or (d["status"] == "proposed" and not requires_approval(type)):
        txn.update(ref, {"status": "executed", "executedBy": by, "executedAt": _now(), "updatedAt": _now()})
        return
    raise ValueError(f"action {ref.id} is {d['status']}; it cannot run")


def execute_action(db, action_id, *, by="system") -> None:
    _execute(db.transaction(), db.collection("actions").document(action_id), by)


UPDATE_STATUSES = ("scheduled", "told", "not_reached", "not_told", "cant_make_it", "not_called")


def end_update(txn, act_ref, call_id: str, status: str, slot_id: str | None = None, allowed=("scheduled",)) -> bool:
    """Record how a booking-update call ended, inside the caller's transaction. Only the call the action still waits on may write,
    and only from a status in `allowed`."""
    if status not in UPDATE_STATUSES:
        raise ValueError(f"unknown update status {status}")
    act = act_ref.get(transaction=txn)
    u = (act.to_dict() or {}).get("update") or {} if act.exists else {}
    if u.get("callId") != call_id or u.get("status") not in allowed:
        return False
    fields = {"update.status": status, "update.at": _now(), "update.by": "call"}
    if slot_id:
        fields["update.slotId"] = slot_id
    txn.update(act_ref, fields)
    return True


@firestore.transactional
def _end_update(txn, *args):
    return end_update(txn, *args)


def end_update_now(db, action_id, call_id, status, slot_id=None, allowed=("scheduled",)) -> bool:
    return _end_update(db.transaction(), db.collection("actions").document(action_id), call_id, status, slot_id, allowed)
