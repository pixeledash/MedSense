import datetime as dt
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from google.cloud import firestore

import portal_api
from medsense.actions import create_action, hold_slot

SA = "sa-invoker@demo.iam.gserviceaccount.com"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=ZoneInfo("Asia/Kolkata"))  # inside the calling window
USERS = {  # token -> claims
    "staff": {"uid": "u-staff", "labId": "lab1", "role": "staff"},
    "sup": {"uid": "u-sup", "labId": "lab1", "role": "supervisor"},
    "mgr": {"uid": "u-mgr", "labId": "lab1", "role": "manager"},
    "other": {"uid": "u-x", "labId": "lab2", "role": "staff"},
}
PDF = b"%PDF-1.4 synthetic"


@pytest.fixture
def env(db, monkeypatch):
    monkeypatch.setenv("INVOKER_SA", SA)
    monkeypatch.setenv("SERVICE_URL", "https://portal.example")
    monkeypatch.setenv("CALL_PAGE_URL", "https://call.example/call.html")
    e = type("E", (), {})()
    e.db, e.tasks, e.pdfs, e.published, e.now = db, [], [], [], [NOW]
    e.fail, e.bad = False, set()

    def verify_fb(t):
        if t not in USERS:
            raise ValueError("bad")
        return USERS[t]

    def verify_oidc(t):
        if t != "oidc":
            raise ValueError("bad")
        return SA

    def enq(name, path, when, body):
        if e.fail:
            raise RuntimeError("queue down")
        e.tasks.append((name, path, when, body))

    def pub(cid, lab, status):
        if cid in e.bad:
            raise RuntimeError("pubsub down")
        e.published.append(cid)

    for k, v in dict(db=lambda: db, verify_firebase=verify_fb, verify_oidc=verify_oidc,
                     enqueue=enq,
                     put_pdf=lambda rid, data: e.pdfs.append((rid, data)),
                     publish_ended=pub, now=lambda: e.now[0]).items():
        monkeypatch.setattr(portal_api.deps, k, v)
    e.c = TestClient(portal_api.app, raise_server_exceptions=False)
    db.collection("labs").document("lab1").set({
        "timezone": "Asia/Kolkata", "callingWindow": {"start": "09:00", "end": "19:00"},
        "maxCallAttempts": 3, "retryGapMinutes": 2, "ringSeconds": 60})
    db.collection("patients").document("p1").set({"labId": "lab1"})
    db.collection("patients").document("p2").set({"labId": "lab2"})
    return e


def H(t):
    return {"Authorization": f"Bearer {t}"}


def report(env, status="parsed", lab="lab1", id="r1"):
    env.db.collection("reports").document(id).set({"labId": lab, "patientId": "p1", "status": status})
    return id


def sched(env, id="r1", tok="staff", **body):
    return env.c.post(f"/api/reports/{id}/schedule", headers=H(tok), json=body)


def call(env, id="c1", status="scheduled", attempt=1, **kw):
    env.db.collection("calls").document(id).set({"labId": "lab1", "reportId": "r1", "patientId": "p1",
                                                 "status": status, "attempt": attempt, **kw})
    return id


def status_of(env, col, id):
    return env.db.collection(col).document(id).get().get("status")


# ---- auth and lab scoping ----
def test_other_lab_gets_403(env):
    report(env)
    assert sched(env, tok="other").status_code == 403
    assert status_of(env, "reports", "r1") == "parsed"
    r = env.c.post("/api/reports", headers=H("other"), files={"file": ("a.pdf", PDF)}, data={"patientId": "p1"})
    assert r.status_code == 403


def test_missing_token_gets_401(env):
    assert env.c.post("/api/reports/r1/schedule").status_code == 401
    assert env.c.post("/api/reports/r1/schedule", headers=H("garbage")).status_code == 401


def test_task_endpoint_rejects_staff_token(env):
    call(env)
    body = {"callId": "c1", "attempt": 1}
    assert env.c.post("/tasks/start-call", json=body, headers=H("staff")).status_code == 403
    assert env.c.post("/tasks/start-call", json=body).status_code == 401
    assert status_of(env, "calls", "c1") == "scheduled"


def test_task_endpoint_rejects_other_service_account(env, monkeypatch):
    monkeypatch.setattr(portal_api.deps, "verify_oidc", lambda t: "someone@else.com")
    assert env.c.post("/tasks/sweep", headers=H("oidc")).status_code == 403


# ---- upload ----
def test_non_pdf_rejected(env):
    r = env.c.post("/api/reports", headers=H("staff"), files={"file": ("a.pdf", b"hello", "application/pdf")},
                   data={"patientId": "p1"})
    assert r.status_code == 415 and not env.pdfs


def test_pdf_uploaded(env):
    r = env.c.post("/api/reports", headers=H("staff"), files={"file": ("x.bin", PDF)}, data={"patientId": "p1"})
    rid = r.json()["reportId"]
    d = env.db.collection("reports").document(rid).get().to_dict()
    assert env.pdfs == [(rid, PDF)]
    assert (d["status"], d["labId"], d["patientId"], d["createdBy"]) == ("uploaded", "lab1", "p1", "u-staff")


def test_too_large_rejected(env, monkeypatch):
    monkeypatch.setattr(portal_api, "MAX_PDF", 10)
    r = env.c.post("/api/reports", headers=H("staff"), files={"file": ("a.pdf", PDF + b"x" * 20)}, data={"patientId": "p1"})
    assert r.status_code == 413


def test_patient_of_another_lab_rejected(env):
    r = env.c.post("/api/reports", headers=H("staff"), files={"file": ("a.pdf", PDF)}, data={"patientId": "p2"})
    assert r.status_code == 403


# ---- scheduling ----
def test_schedule_twice_makes_one_call(env):
    report(env)
    a, b = sched(env), sched(env)
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    assert len(list(env.db.collection("calls").stream())) == 1
    assert {t[0] for t in env.tasks} == {"start-call_r1-1"}  # same deterministic task both times
    c = env.db.collection("calls").document("call_r1").get().to_dict()
    assert (c["status"], c["attempt"], c["channel"], c["labId"], c["createdBy"]) == ("scheduled", 1, "web", "lab1", "u-staff")
    assert status_of(env, "reports", "r1") == "call_scheduled"


def test_join_token_only_in_private_subcollection(env):
    report(env)
    sched(env)
    ref = env.db.collection("calls").document("call_r1")
    assert "token" not in ref.get().to_dict()
    link = ref.collection("private").document("link")
    assert link.path == "calls/call_r1/private/link"
    d = link.get().to_dict()
    assert set(d) == {"token", "joinUrl", "expiresAt"}
    assert len(d["token"]) >= 43 and d["token"] in d["joinUrl"] and "call_r1" in d["joinUrl"]
    assert d["expiresAt"] > NOW


def test_parse_failed_cannot_be_scheduled(env):
    report(env, "parse_failed")
    assert sched(env, confirmUnknown=True).status_code == 409
    assert not list(env.db.collection("calls").stream()) and not env.tasks


@pytest.mark.parametrize("st", ["called", "closed", "uploaded"])
def test_other_statuses_refused(env, st):
    report(env, st)
    assert sched(env).status_code == 409


def test_needs_review_can_be_scheduled_by_staff(env):
    report(env, "needs_review")
    assert sched(env).status_code == 409  # no sign-off
    assert not list(env.db.collection("calls").stream())
    assert sched(env, confirmUnknown=True).status_code == 200
    r = env.db.collection("reports").document("r1").get().to_dict()
    assert r["status"] == "call_scheduled" and r["confirmedUnknownBy"] == "u-staff"


def test_schedule_outside_window_waits_for_nine(env):
    env.now[0] = datetime(2026, 12, 3, 22, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    report(env)
    sched(env)
    assert env.tasks[0][2] == datetime(2026, 12, 4, 9, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


# ---- call lifecycle ----
def post(env, path, **body):
    return env.c.post(path, headers=H("oidc"), json=body).json()


def test_timeout_retries_then_no_answer(env):
    call(env)
    for attempt in (1, 2, 3):
        assert post(env, "/tasks/start-call", callId="c1", attempt=attempt)["status"] == "ok"
        assert status_of(env, "calls", "c1") == "ringing"
        assert env.tasks[-1][:2] == (f"timeout-c1-{attempt}", "/tasks/call-timeout")
        assert env.tasks[-1][2] == NOW + timedelta(seconds=60)
        out = post(env, "/tasks/call-timeout", callId="c1", attempt=attempt)["status"]
        assert out == ("retry" if attempt < 3 else "no_answer")
    c = env.db.collection("calls").document("c1").get().to_dict()
    assert c["status"] == "no_answer" and c["attempt"] == 3
    assert env.tasks[-2][:2] == ("start-c1-3", "/tasks/start-call")
    assert env.tasks[-2][2] == NOW + timedelta(minutes=2)
    assert post(env, "/tasks/call-timeout", callId="c1", attempt=3)["status"] == "ignored"  # redelivery


def test_timeout_ignored_once_in_progress(env):
    call(env, status="in_progress")
    assert post(env, "/tasks/call-timeout", callId="c1", attempt=1)["status"] == "ignored"
    assert status_of(env, "calls", "c1") == "in_progress" and not env.tasks


def test_sweep_fails_calls_stuck_over_15_min(env):
    old, fresh = NOW - timedelta(minutes=16), NOW - timedelta(minutes=5)
    call(env, "old", "in_progress", startedAt=old)
    call(env, "fresh", "in_progress", startedAt=fresh)
    call(env, "done", "completed", startedAt=old)
    report(env, "call_scheduled")
    assert env.c.post("/tasks/sweep", headers=H("oidc")).json() == {"swept": 1}
    assert [status_of(env, "calls", i) for i in ("old", "fresh", "done")] == ["failed", "in_progress", "completed"]
    assert status_of(env, "reports", "r1") == "called"  # the patient had joined
    assert env.published == ["old"]
    env.c.post("/tasks/sweep", headers=H("oidc"))
    assert env.published == ["old"]  # once


# ---- actions ----
def slot(env, booked=0):
    env.db.collection("slots").document("s1").set({"labId": "lab1", "type": "book_retest", "capacity": 2, "booked": booked})


CALL = {"id": "c1", "labId": "lab1", "reportId": "r1", "patientId": "p1"}


def decide(env, aid, decision="rejected", tok="staff"):
    return env.c.post(f"/api/actions/{aid}/decision", headers=H(tok), json={"decision": decision})


def test_rejecting_booking_releases_seat(env):
    slot(env)
    assert hold_slot(env.db, CALL, "s1", "book_retest", created_by="call-agent")
    aid = "c1_book_retest_s1"
    assert env.db.collection("slots").document("s1").get().get("booked") == 1
    assert decide(env, aid).status_code == 200
    assert env.db.collection("slots").document("s1").get().get("booked") == 0
    a = env.db.collection("actions").document(aid).get().to_dict()
    assert (a["status"], a["decidedBy"], a["seatHeld"]) == ("rejected", "u-staff", False)
    decide(env, aid)
    assert env.db.collection("slots").document("s1").get().get("booked") == 0  # exactly one seat freed


def test_deciding_twice_changes_nothing(env):
    create_action(env.db, CALL, "doctor_callback", created_by="action-agent")
    aid = "c1_doctor_callback"
    assert decide(env, aid, "approved").status_code == 200
    first = env.db.collection("actions").document(aid).get().to_dict()
    assert first["status"] == "executed" and first["decidedBy"] == "u-staff"
    assert decide(env, aid, "approved").status_code == 200
    assert decide(env, aid, "rejected", "sup").status_code == 409
    assert env.db.collection("actions").document(aid).get().to_dict()["decidedBy"] == "u-staff"
    assert env.db.collection("actions").document(aid).get().get("status") == "executed"


def test_action_of_other_lab_403(env):
    create_action(env.db, CALL, "doctor_callback", created_by="action-agent")
    assert decide(env, "c1_doctor_callback", "approved", "other").status_code == 403
    assert status_of(env, "actions", "c1_doctor_callback") == "proposed"


def test_bad_decision_rejected(env):
    create_action(env.db, CALL, "doctor_callback", created_by="action-agent")
    assert decide(env, "c1_doctor_callback", "executed").status_code == 422
    assert decide(env, "c1_doctor_callback", "proposed").status_code == 422


# ---- escalations ----
def esc(env, reason, id="e1", lab="lab1"):
    env.db.collection("escalations").document(id).set({"labId": lab, "reason": reason, "status": "open", "assignee": None})


@pytest.mark.parametrize("tok", ["staff", "mgr"])
def test_only_supervisor_resolves_critical(env, tok):
    esc(env, "critical_value")
    assert env.c.post("/api/escalations/e1/resolve", headers=H(tok)).status_code == 403
    assert status_of(env, "escalations", "e1") == "open"


def test_supervisor_resolves_critical(env):
    esc(env, "critical_value")
    assert env.c.post("/api/escalations/e1/resolve", headers=H("sup")).status_code == 200
    e = env.db.collection("escalations").document("e1").get().to_dict()
    assert (e["status"], e["assignee"]) == ("resolved", "u-sup") and e["resolvedAt"]


def test_staff_resolves_other_reason_and_lab_scoped(env):
    esc(env, "distress")
    assert env.c.post("/api/escalations/e1/resolve", headers=H("other")).status_code == 403
    assert env.c.post("/api/escalations/e1/resolve", headers=H("staff")).status_code == 200
    assert env.db.collection("escalations").document("e1").get().get("assignee") == "u-staff"


# ---- fix round: nothing silently stops ----
def test_start_redelivery_requeues_timeout_when_enqueue_failed(env):
    call(env)
    env.fail = True
    env.c.post("/tasks/start-call", headers=H("oidc"), json={"callId": "c1", "attempt": 1})
    assert status_of(env, "calls", "c1") == "ringing" and not env.tasks  # crashed before the timeout was queued
    env.fail = False
    assert post(env, "/tasks/start-call", callId="c1", attempt=1)["status"] == "ok"
    assert [t[0] for t in env.tasks] == ["timeout-c1-1"]
    assert post(env, "/tasks/start-call", callId="c1", attempt=2)["status"] == "ignored"  # stale


def test_timeout_redelivery_requeues_start_when_enqueue_failed(env):
    call(env, status="ringing")
    env.fail = True
    env.c.post("/tasks/call-timeout", headers=H("oidc"), json={"callId": "c1", "attempt": 1})
    c = env.db.collection("calls").document("c1").get().to_dict()
    assert (c["status"], c["attempt"]) == ("scheduled", 2) and c["scheduledAt"] and not env.tasks  # one atomic write
    env.fail = False
    assert post(env, "/tasks/call-timeout", callId="c1", attempt=1)["status"] == "retry"
    assert [t[0] for t in env.tasks] == ["start-c1-2"]


def test_no_answer_sets_status_and_endedAt_together(env):
    call(env, status="ringing", attempt=3)
    assert post(env, "/tasks/call-timeout", callId="c1", attempt=3)["status"] == "no_answer"
    c = env.db.collection("calls").document("c1").get().to_dict()
    assert c["status"] == "no_answer" and c["endedAt"]


def test_retry_respects_calling_window(env):
    env.now[0] = datetime(2026, 12, 3, 18, 59, tzinfo=ZoneInfo("Asia/Kolkata"))
    call(env, status="ringing")
    post(env, "/tasks/call-timeout", callId="c1", attempt=1)
    assert env.tasks[-1][2] == datetime(2026, 12, 4, 9, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


def test_sweep_republishes_after_failed_publish_and_continues(env):
    old = NOW - timedelta(minutes=20)
    call(env, "a", "in_progress", startedAt=old)
    call(env, "b", "in_progress", startedAt=old)
    env.bad = {"a"}
    assert env.c.post("/tasks/sweep", headers=H("oidc")).status_code == 200  # a's failure does not stop b
    assert env.published == ["b"]
    assert env.db.collection("calls").document("a").get().get("endedPublished") is False
    assert env.db.collection("calls").document("b").get().get("endedPublished") is True
    env.bad = set()
    env.c.post("/tasks/sweep", headers=H("oidc"))
    assert env.published == ["b", "a"]
    assert env.db.collection("calls").document("a").get().get("endedPublished") is True
    env.c.post("/tasks/sweep", headers=H("oidc"))
    assert env.published == ["b", "a"]


def test_upload_needs_content_length_and_caps_it(env):
    h = {**H("staff"), "content-type": "multipart/form-data; boundary=x"}
    assert env.c.post("/api/reports", headers=h, content=iter([b"--x--"])).status_code == 411  # chunked
    r = env.c.post("/api/reports", headers={**h, "content-length": str(11 * 1024 * 1024)}, content=b"--x--")
    assert r.status_code == 413


def test_failed_pdf_write_leaves_no_report(env, monkeypatch):
    def boom(rid, data):
        raise RuntimeError("storage down")
    monkeypatch.setattr(portal_api.deps, "put_pdf", boom)
    r = env.c.post("/api/reports", headers=H("staff"), files={"file": ("a.pdf", PDF)}, data={"patientId": "p1"})
    assert r.status_code == 502
    assert not list(env.db.collection("reports").stream())


def test_escalation_without_reason_is_not_a_500(env):
    env.db.collection("escalations").document("e1").set({"labId": "lab1", "status": "open"})
    assert env.c.post("/api/escalations/e1/resolve", headers=H("staff")).status_code == 200


# ---- file reads for the staff portal ----
@pytest.fixture
def blobs(env, monkeypatch):
    store = {}
    monkeypatch.setattr(portal_api.deps, "get_blob", lambda path: store.get(path))
    return store


def test_pdf_streams_for_same_lab(env, blobs):
    report(env)
    blobs["reports/r1.pdf"] = PDF
    r = env.c.get("/api/reports/r1/pdf", headers=H("staff"))
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == "inline"
    assert r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff"


def test_pdf_other_lab_and_missing_are_404(env, blobs):
    report(env)
    blobs["reports/r1.pdf"] = PDF
    assert env.c.get("/api/reports/r1/pdf", headers=H("other")).status_code == 404
    assert env.c.get("/api/reports/nope/pdf", headers=H("staff")).status_code == 404
    report(env, id="r2")  # no object
    assert env.c.get("/api/reports/r2/pdf", headers=H("staff")).status_code == 404
    assert env.c.get("/api/reports/r1/pdf").status_code == 401


def test_transcript_needs_consent_and_lab(env, blobs):
    blobs["calls/c1/transcript.json"] = b'[{"role":"agent","text":"hi","ts":1}]'
    call(env, consentGiven=True)
    r = env.c.get("/api/calls/c1/transcript", headers=H("staff"))
    assert r.status_code == 200 and r.json()[0]["text"] == "hi" and r.headers["cache-control"] == "no-store"
    assert env.c.get("/api/calls/c1/transcript", headers=H("other")).status_code == 404
    call(env, "c2", consentGiven=False)
    call(env, "c3")
    blobs["calls/c2/transcript.json"] = blobs["calls/c3/transcript.json"] = b"[]"
    assert env.c.get("/api/calls/c2/transcript", headers=H("staff")).status_code == 404
    assert env.c.get("/api/calls/c3/transcript", headers=H("staff")).status_code == 404
    call(env, "c4", consentGiven=True)  # no object
    assert env.c.get("/api/calls/c4/transcript", headers=H("staff")).status_code == 404


# ---- metrics events ----
@pytest.fixture
def events(env, monkeypatch):
    out = []
    monkeypatch.setattr("scheduling.log_event", lambda type, **kw: out.append((type, kw)))
    env.db.collection("patients").document("p1").set({"labId": "lab1", "preferredLanguage": "ta"})
    return out


def test_call_scheduled_event_once(env, events):
    env.db.collection("reports").document("r1").set({"labId": "lab1", "patientId": "p1", "status": "parsed", "hasCritical": True})
    sched(env)
    sched(env)  # repeat: no second event
    assert events == [("call_scheduled", {"lab_id": "lab1", "call_id": "call_r1", "report_id": "r1",
                                          "has_critical": True, "language": "ta"})]


def test_call_ended_events_for_no_answer_and_sweep(env, events):
    call(env, status="ringing", attempt=3)
    post(env, "/tasks/call-timeout", callId="c1", attempt=3)
    call(env, "c2", "in_progress", startedAt=NOW - timedelta(minutes=20))
    env.c.post("/tasks/sweep", headers=H("oidc"))
    want = lambda cid, st: ("call_ended", {"lab_id": "lab1", "call_id": cid, "report_id": "r1", "status": st,
                                           "duration_s": None, "language": "ta"})
    assert events == [want("c1", "no_answer"), want("c2", "failed")]
    env.c.post("/tasks/sweep", headers=H("oidc"))
    assert len(events) == 2  # the republish pass does not log again


def test_sweep_republishes_any_terminal_call_with_unpublished_flag(env):
    for cid, st in [("done", "completed"), ("esc", "escalated"), ("na", "no_answer")]:
        call(env, cid, st, endedPublished=False)
    call(env, "live", "in_progress", endedPublished=False, startedAt=NOW)  # not terminal
    call(env, "ok", "completed", endedPublished=True)
    env.c.post("/tasks/sweep", headers=H("oidc"))
    assert sorted(env.published) == ["done", "esc", "na"]
    assert all(env.db.collection("calls").document(i).get().get("endedPublished") is True for i in ("done", "esc", "na"))
    env.c.post("/tasks/sweep", headers=H("oidc"))
    assert len(env.published) == 3


# ---- moving bookings and managing slots ----
DAY, PAST = NOW + timedelta(days=1), NOW - timedelta(hours=1)
STUCK = "Only waiting or upcoming bookings can move."
ADMIN_ONLY = "Only a supervisor or manager can change slots."


def tslot(env, id, type="book_retest", start=DAY, booked=0, capacity=2, lab="lab1"):
    env.db.collection("slots").document(id).set(
        {"labId": lab, "type": type, "start": start, "capacity": capacity, "booked": booked})


def seats(env, id):
    return env.db.collection("slots").document(id).get().get("booked")


def action(env, aid):
    return env.db.collection("actions").document(aid).get().to_dict()


def held(env, slot_id="a"):
    hold_slot(env.db, CALL, slot_id, "book_retest", created_by="call-agent")
    return f"c1_book_retest_{slot_id}"


def mv(env, aid, sid="b", tok="staff"):
    return env.c.post(f"/api/actions/{aid}/move", headers=H(tok), json={"slotId": sid})


@pytest.mark.parametrize("status", ["proposed", "approved", "executed"])
def test_move_waiting_or_upcoming_booking(env, status):
    tslot(env, "a")
    tslot(env, "b", booked=1)
    aid = held(env)
    env.db.collection("actions").document(aid).update({"status": status})
    r = mv(env, aid)
    assert r.status_code == 200 and r.json() == {"actionId": aid, "slotId": "b"}
    assert (seats(env, "a"), seats(env, "b")) == (0, 2)
    a = action(env, aid)
    assert (a["slotId"], a["movedFrom"], a["movedBy"], a["status"], a["seatHeld"]) == ("b", "a", "u-staff", status, True)
    assert a["movedAt"] and a["updatedAt"]


def test_moved_booking_rejected_frees_the_new_seat(env):
    tslot(env, "a")
    tslot(env, "b")
    aid = held(env)
    assert mv(env, aid).status_code == 200
    assert decide(env, aid).status_code == 200
    assert (seats(env, "a"), seats(env, "b")) == (0, 0)


@pytest.mark.parametrize("change", [{"status": "rejected"}, {"seatHeld": False}, {"type": "doctor_callback"}, None])
def test_only_held_upcoming_bookings_move(env, change):
    tslot(env, "a", start=PAST if change is None else DAY)  # None: the booked slot has passed
    tslot(env, "b")
    aid = held(env)
    if change:
        env.db.collection("actions").document(aid).update(change)
    r = mv(env, aid)
    assert (r.status_code, r.json()["detail"]) == (409, STUCK)
    assert (seats(env, "a"), seats(env, "b"), action(env, aid)["slotId"]) == (1, 0, "a")


@pytest.mark.parametrize("target,msg", [
    ({"type": "home_collection"}, "That slot is for a different service."),
    ({"start": PAST}, "That slot has passed."),
    ({"booked": 2}, "That slot is full."),
])
def test_move_refused_by_target_slot(env, target, msg):
    tslot(env, "a")
    tslot(env, "b", **target)
    aid = held(env)
    r = mv(env, aid)
    assert (r.status_code, r.json()["detail"]) == (409, msg)
    assert (seats(env, "a"), seats(env, "b"), action(env, aid)["slotId"]) == (1, target.get("booked", 0), "a")


def test_move_to_same_slot_refused_even_when_full(env):
    tslot(env, "a", capacity=1)
    aid = held(env)
    r = mv(env, aid, "a")
    assert (r.status_code, r.json()["detail"]) == (409, "The booking is already in that slot.")
    assert seats(env, "a") == 1


def test_move_is_lab_scoped(env):
    tslot(env, "a")
    tslot(env, "b")
    tslot(env, "x", lab="lab2")
    aid = held(env)
    assert mv(env, aid, tok="other").status_code == 403
    assert mv(env, "nope").status_code == 404
    assert mv(env, aid, "x").status_code == 403
    assert mv(env, aid, "missing").status_code == 404
    assert env.c.post(f"/api/actions/{aid}/move", json={"slotId": "b"}).status_code == 401
    for body in ({}, {"slotId": ""}, {"slotId": "a/b"}):
        assert env.c.post(f"/api/actions/{aid}/move", headers=H("staff"), json=body).status_code == 422
    assert (seats(env, "a"), seats(env, "b"), seats(env, "x"), action(env, aid)["slotId"]) == (1, 0, 0, "a")


def add(env, tok="sup", **kw):
    return env.c.post("/api/slots", headers=H(tok), json={
        "start": (NOW + timedelta(days=2)).isoformat(), "type": "book_retest", "capacity": 3, **kw})


@pytest.mark.parametrize("tok,uid", [("sup", "u-sup"), ("mgr", "u-mgr")])
def test_supervisor_or_manager_adds_slot(env, tok, uid):
    r = add(env, tok)
    assert r.status_code == 201
    d = env.db.collection("slots").document(r.json()["slotId"]).get().to_dict()
    assert d["start"] == NOW + timedelta(days=2)  # stored as a timestamp
    assert (d["labId"], d["type"], d["capacity"], d["booked"], d["createdBy"]) == ("lab1", "book_retest", 3, 0, uid)
    assert d["createdAt"] and d["updatedAt"]


def test_staff_cannot_change_slots(env):
    tslot(env, "a")
    for r in (add(env, "staff"), env.c.patch("/api/slots/a", headers=H("staff"), json={"capacity": 5}),
              env.c.delete("/api/slots/a", headers=H("staff"))):
        assert (r.status_code, r.json()["detail"]) == (403, ADMIN_ONLY)
    assert [s.to_dict()["capacity"] for s in env.db.collection("slots").stream()] == [2]


@pytest.mark.parametrize("start", [PAST, NOW])
def test_new_slot_must_be_in_the_future(env, start):
    r = add(env, start=start.isoformat())
    assert (r.status_code, r.json()["detail"]) == (409, "Pick a time in the future.")
    assert not list(env.db.collection("slots").stream())


def test_one_slot_per_type_and_start(env):
    tslot(env, "a")
    tslot(env, "x", lab="lab2", type="home_collection")
    r = add(env, start=DAY.astimezone(timezone.utc).isoformat())  # same instant, other offset
    assert (r.status_code, r.json()["detail"]) == (409, "A slot of that type already starts then.")
    assert add(env, start=DAY.isoformat(), type="home_collection").status_code == 201  # other lab's slot doesn't count
    assert len(list(env.db.collection("slots").stream())) == 3


@pytest.mark.parametrize("body", [{"start": "2026-12-05T10:00:00"}, {"capacity": 0}, {"capacity": 21},
                                  {"type": "doctor_callback"}, {"start": "tomorrow"}])
def test_bad_slot_body_422(env, body):
    assert add(env, **body).status_code == 422
    assert env.c.patch("/api/slots/a", headers=H("sup"), json={"capacity": 21}).status_code == 422


def patch(env, id, capacity, tok="sup"):
    return env.c.patch(f"/api/slots/{id}", headers=H(tok), json={"capacity": capacity})


def test_change_seats_never_below_booked(env):
    tslot(env, "a", booked=2, capacity=3)
    r = patch(env, "a", 5)
    assert r.status_code == 200 and r.json() == {"slotId": "a", "capacity": 5}
    d = env.db.collection("slots").document("a").get().to_dict()
    assert (d["capacity"], d["updatedBy"]) == (5, "u-sup") and d["updatedAt"]
    assert patch(env, "a", 2, "mgr").status_code == 200
    r = patch(env, "a", 1)
    assert (r.status_code, r.json()["detail"]) == (409, "2 seats are booked; seats can't go below that.")
    assert env.db.collection("slots").document("a").get().get("capacity") == 2


def test_slot_changes_are_lab_scoped(env):
    tslot(env, "x", lab="lab2")
    assert patch(env, "x", 5).status_code == 403
    assert env.c.delete("/api/slots/x", headers=H("sup")).status_code == 403
    assert patch(env, "nope", 5).status_code == 404
    assert env.c.delete("/api/slots/nope", headers=H("sup")).status_code == 404
    assert env.db.collection("slots").document("x").get().get("capacity") == 2


def test_remove_only_empty_slot(env):
    tslot(env, "a")
    tslot(env, "b")
    aid = held(env)
    r = env.c.delete("/api/slots/a", headers=H("sup"))
    assert (r.status_code, r.json()["detail"]) == (409, "Move the bookings out first.")
    assert mv(env, aid).status_code == 200
    r = env.c.delete("/api/slots/a", headers=H("mgr"))
    assert r.status_code == 200 and r.json() == {"slotId": "a"}
    assert not env.db.collection("slots").document("a").get().exists
    assert seats(env, "b") == 1


# ---- booking update calls ----
def uc(env, aid, call=True, tok="staff"):
    return env.c.post(f"/api/actions/{aid}/update-call", headers=H(tok), json={"call": call})


def approved(env, slot_id="a"):
    aid = held(env, slot_id)
    env.db.collection("actions").document(aid).update({"status": "approved"})
    return aid


def calls(env):
    return [c.id for c in env.db.collection("calls").stream()]


def test_call_schedules_a_booking_call(env):
    tslot(env, "a"); aid = approved(env)
    r = uc(env, aid)
    assert r.status_code == 200 and r.json()["update"] == "scheduled"
    cid = f"call_{aid}_u1"
    c = env.db.collection("calls").document(cid).get().to_dict()
    assert (c["purpose"], c["actionId"], c["reportId"], c["status"], c["attempt"]) == ("booking", aid, "r1", "scheduled", 1)
    link = env.db.collection("calls").document(cid).collection("private").document("link").get().to_dict()
    assert link["joinUrl"].endswith("&k=b") and f"#c={cid}&t=" in link["joinUrl"]
    assert env.tasks == [(f"start-{cid}-1", "/tasks/start-call", NOW, {"callId": cid, "attempt": 1})]
    u = action(env, aid)["update"]
    assert (u["status"], u["callId"], u["slotId"]) == ("scheduled", cid, "a")
    assert (c["patientId"], c["labId"], c["channel"], c["createdBy"], c["scheduledAt"]) == ("p1", "lab1", "web", "u-staff", NOW)
    assert (u["callAt"], u["by"], action(env, aid)["updateSeq"]) == (NOW, "u-staff", 1) and u["at"]
    assert datetime.fromisoformat(r.json()["callAt"]) == NOW


@pytest.mark.parametrize("st", ["scheduled", "ringing"])
def test_update_call_twice_makes_one_call(env, st):
    tslot(env, "a"); aid = approved(env)
    a = uc(env, aid)
    env.db.collection("calls").document(f"call_{aid}_u1").update({"status": st})
    b = uc(env, aid)
    assert a.json()["update"] == b.json()["update"] == "scheduled"
    assert datetime.fromisoformat(a.json()["callAt"]) == datetime.fromisoformat(b.json()["callAt"]) == NOW
    cid = f"call_{aid}_u1"
    assert calls(env) == [cid]
    assert {t[0] for t in env.tasks} == {f"start-{cid}-1"}  # the reuse re-queues under the same name
    a = action(env, aid)
    assert (a["update"]["callId"], a["updateSeq"]) == (cid, 1)


def test_dont_call_marks_not_called(env):
    tslot(env, "a"); aid = approved(env)
    env.db.collection("actions").document(aid).update({"status": "executed"})  # what an approval leaves
    r = uc(env, aid, call=False)
    assert r.status_code == 200 and r.json() == {"update": "not_called", "callAt": None}
    u = action(env, aid)["update"]
    assert (u["status"], u["slotId"], u["callAt"], u["by"]) == ("not_called", "a", None, "u-staff")
    assert not calls(env) and not env.tasks


@pytest.mark.parametrize("st", ["scheduled", "ringing"])
def test_dont_call_cancels_a_waiting_call(env, st):
    tslot(env, "a"); aid = approved(env)
    uc(env, aid)
    cid = f"call_{aid}_u1"
    env.db.collection("calls").document(cid).update({"status": st})
    assert uc(env, aid, call=False).json() == {"update": "not_called", "callAt": None}
    c = env.db.collection("calls").document(cid).get().to_dict()
    assert c["status"] == "cancelled" and c["endedAt"] and c["updatedAt"]
    assert action(env, aid)["update"]["status"] == "not_called"
    assert uc(env, aid).json()["update"] == "scheduled"  # a later Call makes a fresh call
    assert action(env, aid)["update"]["callId"] == f"call_{aid}_u2"


def test_dont_call_during_the_call_changes_nothing(env):
    tslot(env, "a"); aid = approved(env)
    uc(env, aid)
    cid = f"call_{aid}_u1"
    env.db.collection("calls").document(cid).update({"status": "in_progress"})
    before = action(env, aid)["update"]
    for want in (False, True):
        r = uc(env, aid, call=want)
        assert r.status_code == 200 and r.json() == {"update": "in_call", "callAt": None}
    assert status_of(env, "calls", cid) == "in_progress" and action(env, aid)["update"] == before
    assert len(env.tasks) == 1 and calls(env) == [cid]


def test_too_soon_measured_from_next_window(env):
    # NOW moved to 20:00 IST; the slot is tomorrow 10:30 IST; the window opens at 09:00, 1.5 h before
    ist = ZoneInfo("Asia/Kolkata")
    env.now[0] = datetime(2026, 12, 3, 20, 0, tzinfo=ist)
    tslot(env, "a", start=datetime(2026, 12, 4, 10, 30, tzinfo=ist)); aid = approved(env)
    r = uc(env, aid)
    assert r.status_code == 200 and r.json() == {"update": "too_soon", "callAt": None}
    u = action(env, aid)["update"]
    assert (u["status"], u["slotId"]) == ("not_called", "a")
    assert not calls(env) and not env.tasks


def test_too_soon_cancels_a_waiting_call(env):
    tslot(env, "a"); aid = approved(env)
    uc(env, aid)  # waits for NOW
    env.db.collection("slots").document("a").update({"start": NOW + timedelta(hours=1, minutes=59)})
    assert uc(env, aid).json() == {"update": "too_soon", "callAt": None}
    assert status_of(env, "calls", f"call_{aid}_u1") == "cancelled"
    assert action(env, aid)["update"]["status"] == "not_called"


@pytest.mark.parametrize("change", [{"status": "proposed"}, {"status": "rejected"}, {"seatHeld": False},
                                    {"type": "doctor_callback"}, {"slotId": "gone"}, None])
def test_update_call_only_for_upcoming_approved_bookings(env, change):
    tslot(env, "a", start=PAST if change is None else DAY)  # None: the booked slot has passed
    aid = approved(env)
    if change:
        env.db.collection("actions").document(aid).update(change)
    for want in (True, False):
        assert uc(env, aid, call=want).status_code == 409
    assert "update" not in action(env, aid) and not calls(env) and not env.tasks


def test_update_call_is_lab_scoped(env):
    tslot(env, "a"); aid = approved(env)
    assert uc(env, aid, tok="other").status_code == 403
    assert uc(env, "nope").status_code == 404
    assert env.c.post(f"/api/actions/{aid}/update-call", json={"call": True}).status_code == 401
    assert env.c.post(f"/api/actions/{aid}/update-call", headers=H("staff"), json={}).status_code == 422
    assert "update" not in action(env, aid) and not calls(env) and not env.tasks


def test_booking_call_scheduled_event(env, events):
    tslot(env, "a"); aid = approved(env)
    uc(env, aid)
    uc(env, aid)  # reuse: no second event
    assert events == [("booking_call_scheduled", {"lab_id": "lab1", "call_id": f"call_{aid}_u1", "report_id": "r1",
                                                  "action_id": aid, "language": "ta"})]


# ---- booking update calls at no-answer and in the sweep ----
def booking_call(env, status="ringing", attempt=3):
    tslot(env, "a"); aid = approved(env)
    uc(env, aid)
    cid = f"call_{aid}_u1"
    env.db.collection("calls").document(cid).update({"status": status, "attempt": attempt})
    report(env, "call_scheduled")
    return aid, cid


def test_booking_call_no_answer_marks_not_reached(env):
    aid, cid = booking_call(env)
    assert post(env, "/tasks/call-timeout", callId=cid, attempt=3)["status"] == "no_answer"
    assert status_of(env, "calls", cid) == "no_answer"
    assert action(env, aid)["update"]["status"] == "not_reached"
    assert status_of(env, "reports", "r1") == "call_scheduled"


def test_sweep_fails_stuck_booking_call_as_not_told(env):
    aid, cid = booking_call(env, "in_progress", 1)
    env.db.collection("calls").document(cid).update({"startedAt": NOW - timedelta(minutes=20)})
    assert env.c.post("/tasks/sweep", headers=H("oidc")).json() == {"swept": 1}
    assert status_of(env, "calls", cid) == "failed"
    assert action(env, aid)["update"]["status"] == "not_told"
    assert status_of(env, "reports", "r1") == "call_scheduled"  # a booking call never changes its report


def test_no_answer_of_an_old_call_leaves_the_booking_alone(env):
    aid, cid = booking_call(env)
    env.db.collection("actions").document(aid).update({"update.callId": f"call_{aid}_u2"})
    assert post(env, "/tasks/call-timeout", callId=cid, attempt=3)["status"] == "no_answer"
    assert action(env, aid)["update"]["status"] == "scheduled"


def test_booking_call_ended_event_name(env, events):
    aid, cid = booking_call(env)
    post(env, "/tasks/call-timeout", callId=cid, attempt=3)
    assert [(t, kw["call_id"], kw["status"]) for t, kw in events if t.endswith("_ended")] == [
        ("booking_call_ended", cid, "no_answer")]


def test_too_soon_uses_now_for_a_stale_waiting_call(env):
    tslot(env, "a"); aid = approved(env)
    uc(env, aid)  # scheduledAt = NOW
    env.now[0] = NOW + timedelta(hours=1)  # the start task never fired
    env.db.collection("slots").document("a").update({"start": NOW + timedelta(hours=2, minutes=30)})  # 1.5 h from now
    assert uc(env, aid).json() == {"update": "too_soon", "callAt": None}
    assert status_of(env, "calls", f"call_{aid}_u1") == "cancelled"
    assert action(env, aid)["update"]["status"] == "not_called"


def test_too_soon_uses_now_for_a_ringing_call(env):
    tslot(env, "a"); aid = approved(env)
    uc(env, aid)
    env.db.collection("calls").document(f"call_{aid}_u1").update({"status": "ringing"})
    env.now[0] = NOW + timedelta(hours=1)
    env.db.collection("slots").document("a").update({"start": NOW + timedelta(hours=2, minutes=30)})
    assert uc(env, aid).json() == {"update": "too_soon", "callAt": None}
    assert status_of(env, "calls", f"call_{aid}_u1") == "cancelled"
    assert action(env, aid)["update"]["status"] == "not_called"
