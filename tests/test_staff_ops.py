import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).parent.parent / "agents" / "staff-ops"
sys.path.insert(0, str(HERE))
import agent  # noqa: E402

NOW = datetime.now(timezone.utc)


class FakeBQ:
    def __init__(self):
        self.sql = None

    def query(self, sql, job_config=None):
        self.sql = (sql, job_config)
        return SimpleNamespace(result=lambda: [])

    def insert_rows_json(self, *a, **k):
        raise AssertionError("write")


@pytest.fixture
def ops(db, monkeypatch):
    monkeypatch.setenv("LAB_ID", "lab1")
    monkeypatch.setenv("BQ_TABLE", "p.medsense.events")
    monkeypatch.setattr(agent, "_db", agent.ReadOnly(db, agent._FS_READ))
    monkeypatch.setattr(agent, "_bq", agent.ReadOnly(FakeBQ(), agent._BQ_READ))
    for lab in ("lab1", "lab2"):
        db.collection("patients").document(f"p-{lab}").set({"labId": lab, "name": "Asha Rao", "phone": "+911234567890", "yearOfBirth": 1980})
    seed = [  # id, lab, status, critical, age days
        ("c1", "lab1", "no_answer", True, 1), ("c2", "lab1", "completed", True, 1), ("c3", "lab1", "completed", False, 2),
        ("c4", "lab1", "escalated", True, 30), ("c5", "lab2", "no_answer", True, 1)]
    for cid, lab, st, crit, age in seed:
        db.collection("reports").document(f"r-{cid}").set({"labId": lab, "hasCritical": crit, "tests": [{"value": "6.1"}]})
        db.collection("calls").document(cid).set({"labId": lab, "reportId": f"r-{cid}", "patientId": f"p-{lab}", "status": st,
                                                  "scheduledAt": NOW - timedelta(days=age), "language": "ta" if cid == "c3" else "en-hi"})
    esc = [("e1", "lab1", "critical_value", "open", "c1"), ("e2", "lab1", "critical_value", "open", "c2"),
           ("e3", "lab1", "asked_for_human", "open", "c3"), ("e4", "lab1", "critical_value", "resolved", "c4"),
           ("e5", "lab2", "critical_value", "open", "c5")]
    for i, (eid, lab, reason, st, cid) in enumerate(esc):
        db.collection("escalations").document(eid).set({"labId": lab, "reason": reason, "status": st, "callId": cid,
                                                        "reportId": f"r-{cid}", "createdAt": NOW - timedelta(hours=i)})
    return db


def ids(res):
    return {r.get("escalationId") or r.get("callId") for r in res["rows"]}


def test_critical_not_reached_lists_only_unreached(ops):
    res = agent.query_escalations(reason="critical_value", unreached_only=True)
    assert ids(res) == {"e1"}


def test_query_escalations_returns_call_status(ops):
    rows = {r["escalationId"]: r for r in agent.query_escalations()["rows"]}
    assert rows["e1"]["callStatus"] == "no_answer" and rows["e2"]["callStatus"] == "completed"
    assert set(rows) == {"e1", "e2", "e3"}  # open only
    assert ids(agent.query_escalations(reason="asked_for_human")) == {"e3"}


def test_filters_are_lab_scoped(ops, monkeypatch):
    assert "e5" not in ids(agent.query_escalations()) and "c5" not in ids(agent.query_calls())
    monkeypatch.setenv("LAB_ID", "lab2")
    assert ids(agent.query_escalations()) == {"e5"} and ids(agent.query_calls()) == {"c5"}


def test_query_calls_filters(ops):
    assert ids(agent.query_calls()) == {"c1", "c2", "c3"}  # c4 is 30 days old
    assert ids(agent.query_calls(since_days=90)) == {"c1", "c2", "c3", "c4"}
    assert ids(agent.query_calls(status="no_answer")) == {"c1"}
    assert ids(agent.query_calls(has_critical=False)) == {"c3"}
    row = next(r for r in agent.query_calls()["rows"] if r["callId"] == "c3")
    assert row["language"] == "ta" and row["hasCritical"] is False and row["status"] == "completed"


@pytest.mark.parametrize("call", [
    lambda: agent.query_calls(status="bogus"), lambda: agent.query_calls(since_days=0),
    lambda: agent.query_calls(since_days=91), lambda: agent.query_calls(since_days="7"),
    lambda: agent.query_calls(since_days=True), lambda: agent.query_calls(has_critical="yes"),
    lambda: agent.query_escalations(status="all"), lambda: agent.query_escalations(reason="x"),
    lambda: agent.get_metrics(0), lambda: agent.get_metrics(91), lambda: agent.get_metrics("7")])
def test_bad_arguments_are_refused_with_a_message(ops, call):
    res = call()
    assert set(res) == {"error"} and len(res["error"]) > 10


def test_results_capped_at_50_with_note(ops, db):
    for i in range(60):
        db.collection("escalations").document(f"x{i}").set({"labId": "lab1", "reason": "distress", "status": "open",
                                                            "callId": "c1", "reportId": "r-c1", "createdAt": NOW})
    res = agent.query_escalations(reason="distress")
    assert len(res["rows"]) == 50 and res["truncated"] and "50 of 60" in res["note"]
    assert not agent.query_escalations(reason="emergency")["truncated"]


def test_no_phone_birth_year_or_values_in_output(ops):
    out = str([agent.query_calls(since_days=90), agent.query_escalations(), agent.query_escalations(status="resolved")])
    for secret in ("+911234567890", "1980", "6.1", "Asha", "Rao", "phone", "yearOfBirth", "tests"):
        assert secret not in out
    assert "'patientInitial': 'A'" in out


def test_metrics_scoped_to_lab_and_days(ops):
    res = agent.get_metrics(3)
    assert res["days"] == 3 and res["metrics"]["calls_completed"] == 0
    sql, cfg = agent._bq._obj.sql
    assert {p.name: p.value for p in cfg.query_parameters} == {"lab_id": "lab1", "days": 3}


def test_lab_id_is_required(ops, monkeypatch):
    monkeypatch.delenv("LAB_ID")
    with pytest.raises(RuntimeError):
        agent.query_calls()


def test_tools_never_write(ops, db):
    before = {c: {d.id: d.to_dict() for d in db.collection(c).stream()} for c in ("calls", "escalations", "reports", "patients")}
    agent.query_calls(since_days=90), agent.query_escalations(), agent.query_escalations(unreached_only=True), agent.get_metrics()
    after = {c: {d.id: d.to_dict() for d in db.collection(c).stream()} for c in before}
    assert before == after


def test_read_only_client_refuses_every_write(ops):
    fs = agent._firestore()
    for write in (lambda: fs.collection("calls").document("c1").set({}), lambda: fs.collection("calls").document("c1").update({"a": 1}),
                  lambda: fs.collection("calls").document("c1").delete(), lambda: fs.collection("calls").add({}),
                  lambda: fs.collection("calls").document("c1").create({}), lambda: fs.batch(), lambda: fs.transaction(),
                  lambda: agent._bigquery().insert_rows_json("t", []), lambda: agent._bigquery().query_and_wait("x")):
        with pytest.raises(PermissionError):
            write()
    assert fs.collection("calls").document("c1").get().exists


def test_escalation_reason_query_has_its_index():
    # the emulator does not enforce indexes, so check the file the real query needs
    idx = json.loads((Path(__file__).parent.parent / "firestore.indexes.json").read_text())["indexes"]
    fields = [[(f["fieldPath"], f["order"]) for f in i["fields"]] for i in idx if i["collectionGroup"] == "escalations"]
    assert [("labId", "ASCENDING"), ("status", "ASCENDING"), ("reason", "ASCENDING"), ("createdAt", "DESCENDING")] in fields
    assert [("labId", "ASCENDING"), ("status", "ASCENDING"), ("createdAt", "DESCENDING")] in fields


def test_total_counts_all_matching_rows_past_the_cap(ops, db):
    for i in range(60):
        db.collection("escalations").document(f"x{i}").set({"labId": "lab1", "reason": "distress", "status": "open",
                                                            "callId": "c1", "reportId": "r-c1", "createdAt": NOW})
    res = agent.query_escalations(reason="distress")
    assert res["total"] == 60 and res["count"] == 50
    assert agent.query_escalations(reason="emergency")["total"] == 0


def test_unknown_critical_status_is_null_and_never_hidden(ops, db):
    db.collection("calls").document("c6").set({"labId": "lab1", "reportId": "missing", "patientId": "p-lab1",
                                               "status": "completed", "scheduledAt": NOW})
    db.collection("reports").document("r-other").set({"labId": "lab2", "hasCritical": True})
    db.collection("calls").document("c7").set({"labId": "lab1", "reportId": "r-other", "patientId": "p-lab1",
                                               "status": "completed", "scheduledAt": NOW})
    db.collection("reports").document("r-nofield").set({"labId": "lab1"})
    db.collection("calls").document("c8").set({"labId": "lab1", "reportId": "r-nofield", "patientId": "p-lab1",
                                               "status": "completed", "scheduledAt": NOW})
    rows = {r["callId"]: r["hasCritical"] for r in agent.query_calls()["rows"]}
    assert rows["c6"] is None and rows["c7"] is None and rows["c8"] is None and rows["c2"] is True
    assert {"c3", "c6", "c7", "c8"} <= ids(agent.query_calls(has_critical=False)) and "c2" not in ids(agent.query_calls(has_critical=False))
    assert {"c2", "c6", "c7", "c8"} <= ids(agent.query_calls(has_critical=True)) and "c3" not in ids(agent.query_calls(has_critical=True))


def test_query_calls_leaves_out_booking_calls(ops, db):
    db.collection("calls").document("b1").set({"labId": "lab1", "reportId": "r-c2", "patientId": "p-lab1", "status": "completed",
                                               "scheduledAt": NOW, "purpose": "booking", "actionId": "a1"})
    assert ids(agent.query_calls()) == {"c1", "c2", "c3"}
