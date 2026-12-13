import threading
from datetime import datetime, timedelta, timezone

import pytest
from google.cloud import firestore

from medsense.actions import (MoveRefused, create_action, create_escalation, end_update_now, execute_action,
                              hold_slot, move_slot, release_slot, requires_approval)
from medsense.enums import ActionType
from medsense.store import _NEXT, set_call_status

BY = {"agent": "action-agent", "model": "gemini-4-hydrogen"}


def make_call(db, id="c1", status="scheduled"):
    call = {"id": id, "labId": "lab1", "reportId": "r1", "patientId": "p1"}
    db.collection("calls").document(id).set({**call, "status": status})
    return call


def make_slot(db, id="s1", capacity=1, booked=0):
    db.collection("slots").document(id).set(
        {"labId": "lab1", "type": "book_retest", "capacity": capacity, "booked": booked})


def booked(db, id="s1"):
    return db.collection("slots").document(id).get().get("booked")


def count(db, col):
    return len(list(db.collection(col).stream()))


def test_only_two_actions_skip_approval():
    assert {t for t in ActionType if not requires_approval(t)} == {"mark_acknowledged", "update_language"}


# --- call status ---

def test_bad_transition_raises(db):
    make_call(db, status="completed")
    with pytest.raises(ValueError):
        set_call_status(db, "c1", "ringing")


def test_allowed_transitions_and_retry(db):
    make_call(db)
    for s in ["ringing", "scheduled", "ringing", "in_progress", "completed"]:
        set_call_status(db, "c1", s)
    assert db.collection("calls").document("c1").get().get("status") == "completed"


@pytest.mark.parametrize("old,new", [("scheduled", "in_progress"), ("ringing", "completed"),
                                     ("no_answer", "scheduled"), ("in_progress", "ringing")])
def test_other_transitions_raise(db, old, new):
    make_call(db, status=old)
    with pytest.raises(ValueError):
        set_call_status(db, "c1", new)


def test_unknown_call_or_status_raises(db):
    with pytest.raises(ValueError):
        set_call_status(db, "nope", "ringing")
    make_call(db)
    with pytest.raises(ValueError):
        set_call_status(db, "c1", "bogus")


def test_two_writers_cannot_both_move_a_call(db, monkeypatch):
    make_call(db, status="in_progress")
    # Make both writers read before either writes; only a transaction then stops the second.
    gate = threading.Barrier(2, timeout=1)
    real_get = firestore.DocumentReference.get

    def slow_get(self, *a, **k):
        snap = real_get(self, *a, **k)
        try:
            gate.wait()
        except threading.BrokenBarrierError:
            pass
        return snap
    monkeypatch.setattr(firestore.DocumentReference, "get", slow_get)

    results = []

    def move(new):
        try:
            set_call_status(db, "c1", new)
            results.append("ok")
        except ValueError:
            results.append("refused")
    ts = [threading.Thread(target=move, args=(s,)) for s in ("completed", "failed")]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(results) == ["ok", "refused"]


# --- actions ---

def test_create_action_is_idempotent_and_derived(db):
    call = make_call(db)
    a = create_action(db, call, "doctor_callback", created_by=BY, reason="asked")
    b = create_action(db, call, "doctor_callback", created_by={"staff": "x"}, reason="other")
    assert a == b == "c1_doctor_callback"
    assert count(db, "actions") == 1
    d = db.collection("actions").document(a).get().to_dict()
    assert (d["status"], d["requiresApproval"], d["createdBy"], d["reason"]) == ("proposed", True, BY, "asked")
    assert (d["labId"], d["callId"], d["reportId"], d["patientId"]) == ("lab1", "c1", "r1", "p1")
    assert d["createdAt"] is not None
    assert create_action(db, call, "mark_acknowledged", created_by=BY) == "c1_mark_acknowledged"
    assert db.collection("actions").document("c1_mark_acknowledged").get().get("requiresApproval") is False


def test_create_action_rejects_bad_type_and_missing_author(db):
    call = make_call(db)
    with pytest.raises(ValueError):
        create_action(db, call, "delete_everything", created_by=BY)
    with pytest.raises(ValueError):
        create_action(db, call, "doctor_callback", created_by=None)
    assert count(db, "actions") == 0


def test_creating_same_escalation_twice_gives_one(db):
    kw = dict(lab_id="lab1", report_id="r1", call_id="c1", reason="distress", created_by=BY)
    a, b = create_escalation(db, **kw), create_escalation(db, **kw)
    assert a == b == "c1_distress"
    assert count(db, "escalations") == 1
    d = db.collection("escalations").document(a).get().to_dict()
    assert (d["status"], d["labId"], d["createdBy"]) == ("open", "lab1", BY)
    db.collection("escalations").document(a).update({"status": "resolved"})
    create_escalation(db, **kw)  # a repeat must not reopen or replace it
    assert db.collection("escalations").document(a).get().get("status") == "resolved"


@pytest.mark.parametrize("reason,missing", [("distress", "call_id"), ("critical_value", "report_id")])
@pytest.mark.parametrize("blank", [None, ""])
def test_escalation_needs_the_id_its_key_is_built_from(db, reason, missing, blank):
    kw = dict(lab_id="lab1", report_id="r1", call_id="c1", reason=reason, created_by=BY)
    kw[missing] = blank
    with pytest.raises(ValueError):
        create_escalation(db, **kw)
    assert count(db, "escalations") == 0


@pytest.mark.parametrize("blank", [None, ""])
def test_escalation_needs_lab_id(db, blank):
    with pytest.raises(ValueError, match="lab_id"):
        create_escalation(db, lab_id=blank, report_id="r1", call_id="c1", reason="distress", created_by=BY)
    assert count(db, "escalations") == 0


def test_create_action_needs_ids(db):
    with pytest.raises(ValueError):
        create_action(db, {"id": "", "labId": "lab1", "reportId": "r1", "patientId": "p1"},
                      "doctor_callback", created_by=BY)


def test_critical_escalation_is_per_report_not_per_call(db):
    kw = dict(lab_id="lab1", report_id="r1", reason="critical_value", created_by=BY)
    a = create_escalation(db, call_id=None, **kw)
    b = create_escalation(db, call_id="c9", **kw)
    assert a == b == "r1_critical_value"
    assert count(db, "escalations") == 1
    with pytest.raises(ValueError):
        create_escalation(db, call_id="c1", **{**kw, "reason": "bored"})


# --- seats ---

def test_hold_slot_holds_one_seat_per_call(db):
    call = make_call(db)
    make_slot(db, capacity=2)
    assert hold_slot(db, call, "s1", "book_retest", created_by=BY) is True
    assert hold_slot(db, call, "s1", "book_retest", created_by=BY) is True
    assert booked(db) == 1
    d = db.collection("actions").document("c1_book_retest_s1").get().to_dict()
    assert (d["status"], d["slotId"], d["requiresApproval"]) == ("proposed", "s1", True)


def test_full_slot_returns_false_and_writes_nothing(db):
    first, second = make_call(db, "c1"), make_call(db, "c2")
    make_slot(db, capacity=1)
    assert hold_slot(db, first, "s1", "book_retest", created_by=BY) is True
    assert hold_slot(db, second, "s1", "book_retest", created_by=BY) is False
    assert booked(db) == 1
    assert not db.collection("actions").document("c2_book_retest_s1").get().exists


def test_hold_slot_rejects_other_labs_slot(db):
    call = make_call(db)
    db.collection("slots").document("s1").set({"labId": "lab2", "capacity": 5, "booked": 0})
    with pytest.raises(ValueError):
        hold_slot(db, call, "s1", "book_retest", created_by=BY)
    assert booked(db) == 0


def test_release_slot_decrements_once(db):
    call, other = make_call(db, "c1"), make_call(db, "c2")
    make_slot(db, capacity=2)
    hold_slot(db, call, "s1", "book_retest", created_by=BY)
    hold_slot(db, other, "s1", "book_retest", created_by=BY)
    release_slot(db, "s1", action_id="c1_book_retest_s1")
    release_slot(db, "s1", action_id="c1_book_retest_s1")
    assert booked(db) == 1
    # the seat can be held again after a release
    assert hold_slot(db, call, "s1", "book_retest", created_by=BY) is True
    assert booked(db) == 2


# --- execute ---

def test_execute_auto_action_records_who_and_when(db):
    call = make_call(db)
    aid = create_action(db, call, "mark_acknowledged", created_by=BY)
    execute_action(db, aid, by="action-agent")
    d = db.collection("actions").document(aid).get().to_dict()
    assert (d["status"], d["executedBy"]) == ("executed", "action-agent")
    assert d["executedAt"] is not None


def test_execute_needs_approval_first_and_refuses_rejected(db):
    call = make_call(db)
    aid = create_action(db, call, "doctor_callback", created_by=BY)
    with pytest.raises(ValueError):
        execute_action(db, aid)  # proposed and needs approval
    db.collection("actions").document(aid).update({"status": "approved"})
    execute_action(db, aid, by="staff1")
    assert db.collection("actions").document(aid).get().get("status") == "executed"
    db.collection("actions").document(aid).update({"status": "rejected"})
    with pytest.raises(ValueError):
        execute_action(db, aid)
    with pytest.raises(ValueError):
        execute_action(db, "missing")


def test_execute_unknown_type_refused(db):
    db.collection("actions").document("x").set({"type": "wire_money", "status": "approved"})
    with pytest.raises(ValueError):
        execute_action(db, "x")


# --- review fixes ---

@pytest.mark.parametrize("type", ["book_retest", "home_collection"])
def test_bookings_with_a_slot_only_through_hold_slot(db, type):
    call = make_call(db)
    with pytest.raises(ValueError):
        create_action(db, call, type, created_by=BY, slot_id="s1")
    assert count(db, "actions") == 0
    create_action(db, call, type, created_by=BY)  # a request with no slot is fine


def test_hold_takes_a_seat_even_if_an_action_with_that_id_exists(db):
    call = make_call(db)
    make_slot(db)
    db.collection("actions").document("c1_book_retest_s1").set({"status": "proposed", "slotId": "s1"})
    assert hold_slot(db, call, "s1", "book_retest", created_by=BY) is True
    assert booked(db) == 1


def test_hold_only_booking_types_and_matching_slot_type(db):
    call = make_call(db)
    make_slot(db)
    with pytest.raises(ValueError):
        hold_slot(db, call, "s1", "doctor_callback", created_by=BY)
    with pytest.raises(ValueError):
        hold_slot(db, call, "s1", "home_collection", created_by=BY)  # slot is a book_retest slot
    assert booked(db) == 0 and count(db, "actions") == 0


def test_release_with_wrong_slot_raises(db):
    call = make_call(db)
    make_slot(db, "s1", capacity=2)
    make_slot(db, "s2", capacity=2)
    hold_slot(db, call, "s1", "book_retest", created_by=BY)
    with pytest.raises(ValueError):
        release_slot(db, "s2", action_id="c1_book_retest_s1")
    assert booked(db, "s1") == 1 and booked(db, "s2") == 0


def test_hold_refuses_non_booking_type_even_on_a_slot_of_that_type(db):
    call = make_call(db)
    db.collection("slots").document("s9").set(
        {"labId": "lab1", "type": "doctor_callback", "capacity": 5, "booked": 0})
    with pytest.raises(ValueError):
        hold_slot(db, call, "s9", "doctor_callback", created_by=BY)
    assert booked(db, "s9") == 0


# --- move ---

SOON = datetime.now(timezone.utc) + timedelta(days=1)


def timed_slot(db, id, booked=0, capacity=2, start=SOON):
    db.collection("slots").document(id).set(
        {"labId": "lab1", "type": "book_retest", "capacity": capacity, "booked": booked, "start": start})


def test_move_slot_moves_the_seat_in_one_go(db):
    call = make_call(db)
    timed_slot(db, "s1")
    timed_slot(db, "s2", booked=1)
    hold_slot(db, call, "s1", "book_retest", created_by=BY)
    move_slot(db, "c1_book_retest_s1", "s2", lab_id="lab1", by="u1")
    assert (booked(db, "s1"), booked(db, "s2")) == (0, 2)
    d = db.collection("actions").document("c1_book_retest_s1").get().to_dict()
    assert (d["slotId"], d["movedFrom"], d["movedBy"], d["status"], d["seatHeld"]) == ("s2", "s1", "u1", "proposed", True)
    assert d["movedAt"] and d["updatedAt"]
    release_slot(db, "s2", action_id="c1_book_retest_s1")  # a later reject frees the new seat
    assert booked(db, "s2") == 1


def test_move_never_takes_old_slot_below_zero(db):
    call = make_call(db)
    timed_slot(db, "s1")
    timed_slot(db, "s2")
    hold_slot(db, call, "s1", "book_retest", created_by=BY)
    db.collection("slots").document("s1").update({"booked": 0})  # drifted count
    move_slot(db, "c1_book_retest_s1", "s2", lab_id="lab1", by="u1")
    assert (booked(db, "s1"), booked(db, "s2")) == (0, 1)


def test_refused_move_writes_nothing(db):
    call = make_call(db)
    timed_slot(db, "s1")
    timed_slot(db, "s2", booked=2)
    hold_slot(db, call, "s1", "book_retest", created_by=BY)
    with pytest.raises(MoveRefused) as e:
        move_slot(db, "c1_book_retest_s1", "s2", lab_id="lab1", by="u1")
    assert (e.value.code, e.value.msg) == (409, "That slot is full.")
    assert (booked(db, "s1"), booked(db, "s2")) == (1, 2)
    assert db.collection("actions").document("c1_book_retest_s1").get().get("slotId") == "s1"


def test_end_update_writes_only_for_its_own_waiting_call(db):
    ref = db.collection("actions").document("a1")
    ref.set({"update": {"status": "scheduled", "callId": "call_a1_u1", "slotId": "s1"}})
    assert end_update_now(db, "a1", "call_a1_u2", "told") is False          # another call
    assert end_update_now(db, "a1", "call_a1_u1", "told", slot_id="s1") is True
    assert ref.get().get("update")["status"] == "told"
    assert end_update_now(db, "a1", "call_a1_u1", "not_told") is False      # already answered


def test_cancelled_is_reachable_from_scheduled_and_ringing():
    assert "cancelled" in _NEXT["scheduled"] and "cancelled" in _NEXT["ringing"]
    assert "cancelled" not in _NEXT["in_progress"]
