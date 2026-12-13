"""Staff Ops agent: read-only questions about one lab's calls, escalations and metrics."""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_shared = Path(__file__).parent / "shared"  # staged next to this file on Agent Engine; locally pythonpath has it
if _shared.is_dir():
    sys.path.insert(0, str(_shared))

from google.adk.agents import Agent  # noqa: E402
from google.cloud.firestore_v1.base_query import FieldFilter  # noqa: E402

from global_gemini import GlobalGemini  # noqa: E402
from medsense import events  # noqa: E402
from medsense.enums import CallStatus, EscalationReason, EscalationStatus  # noqa: E402

MAX_ROWS = 50
MAX_DAYS = 90
_FS_READ = {"collection", "document", "where", "order_by", "limit", "stream", "get"}
# query() is allowed, so read-only for BigQuery rests on the fixed SELECT in events.get_metrics and on the
# service account's roles (dataViewer plus jobUser, no write roles), not on this wrapper.
_BQ_READ = {"query"}
_WRAP = {"Client", "CollectionReference", "DocumentReference", "Query"}


class ReadOnly:
    """Lets only the named read methods through. Any other attribute (set, update, delete, insert...) raises."""

    def __init__(self, obj, allowed):
        self._obj, self._allowed = obj, allowed

    def __getattr__(self, name):
        if name not in self._allowed:
            raise PermissionError(f"read-only client: {name} is not allowed")
        attr = getattr(self._obj, name)
        if not callable(attr):
            return attr

        def call(*a, **k):
            out = attr(*a, **k)
            return ReadOnly(out, self._allowed) if type(out).__name__ in _WRAP else out
        return call


_db = _bq = None


def _firestore():
    global _db
    if _db is None:
        from google.cloud import firestore
        _db = ReadOnly(firestore.Client(), _FS_READ)
    return _db


def _bigquery():
    global _bq
    if _bq is None:
        from google.cloud import bigquery
        _bq = ReadOnly(bigquery.Client(), _BQ_READ)
    return _bq


def _lab() -> str:
    lab = os.environ.get("LAB_ID")
    if not lab:
        raise RuntimeError("LAB_ID is not set")
    return lab


def _days(v, name):
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= MAX_DAYS:
        raise ValueError(f"{name} must be a whole number from 1 to {MAX_DAYS}")
    return v


def _enum(cls, v, name):
    try:
        return cls(v).value
    except ValueError:
        raise ValueError(f"{name} must be one of: {', '.join(m.value for m in cls)}") from None


def _iso(v):
    return v.isoformat() if isinstance(v, datetime) else None


def _page(rows, note=""):
    return {"count": len(rows[:MAX_ROWS]), "total": len(rows), "truncated": len(rows) > MAX_ROWS,
            "note": (f"Only the first {MAX_ROWS} of {len(rows)} rows are shown. " if len(rows) > MAX_ROWS else "") + note,
            "rows": rows[:MAX_ROWS]}


def _get(db, col, id, lab):
    """Document as a dict, only if it belongs to this lab."""
    if not id:
        return None
    s = db.collection(col).document(id).get()
    d = s.to_dict() if s.exists else None
    return d if d and d.get("labId") == lab else None


def _initial(db, lab, patient_id):
    p = _get(db, "patients", patient_id, lab)  # only the first letter ever leaves this function
    return (p.get("name") or "?")[:1].upper() if p else None


def query_calls(status: str | None = None, has_critical: bool | None = None, since_days: int = 7) -> dict:
    """List this lab's calls scheduled in the last since_days days (1 to 90, default 7), newest first.

    Args:
        status: Optional call status: scheduled, ringing, in_progress, completed, no_answer, failed or escalated.
        has_critical: Optional. True keeps calls whose report has a critical result; False the others. Calls
            whose critical status is unknown (report missing, from another lab, or without the field) are always
            kept, with hasCritical null: unknown is never treated as "not critical".
        since_days: How many days back to look.

    Returns:
        A dict with count (rows shown), total (all matching rows; use total for "how many"), truncated, note
        and rows (a sample when truncated: callId, reportId, patientInitial, status, scheduledAt,
        endedAt, language, hasCritical true, false or null=unknown), or {"error": ...} if an argument is invalid.
    """
    try:
        days = _days(since_days, "since_days")
        st = None if status is None else _enum(CallStatus, status, "status")
        if has_critical is not None and not isinstance(has_critical, bool):
            raise ValueError("has_critical must be true or false")
    except ValueError as e:
        return {"error": str(e)}
    db, lab = _firestore(), _lab()
    q = db.collection("calls").where(filter=FieldFilter("labId", "==", lab))
    q = q.where(filter=FieldFilter("scheduledAt", ">=", datetime.now(timezone.utc) - timedelta(days=days)))
    if st:
        q = q.where(filter=FieldFilter("status", "==", st))
    rows = []
    for s in q.order_by("scheduledAt", direction="DESCENDING").stream():
        c = s.to_dict()
        if c.get("purpose") == "booking":
            continue  # booking update calls are not report calls
        crit = (_get(db, "reports", c.get("reportId"), lab) or {}).get("hasCritical")
        crit = crit if isinstance(crit, bool) else None  # None = unknown
        if has_critical is None or crit is None or crit == has_critical:
            rows.append({"callId": s.id, "reportId": c.get("reportId"), "patientInitial": _initial(db, lab, c.get("patientId")),
                         "status": c.get("status"), "scheduledAt": _iso(c.get("scheduledAt")),
                         "endedAt": _iso(c.get("endedAt")), "language": c.get("language"), "hasCritical": crit})
    return _page(rows, f"Calls scheduled in the last {days} days.")


def query_escalations(status: str = "open", reason: str | None = None, unreached_only: bool = False) -> dict:
    """List this lab's escalations (newest first) with the status of the call each came from.

    Args:
        status: open (default) or resolved.
        reason: Optional: critical_value, asked_for_human, distress, identity_failed, emergency or consent_refused.
            Use asked_for_human for patients who asked for a doctor or a person.
        unreached_only: True keeps only escalations whose call is missing or not completed. With
            reason=critical_value this answers "which critical-result patients have not been reached".

    Returns:
        A dict with count (rows shown), total (all matching rows; use total for "how many"), truncated, note
        and rows (a sample when truncated: escalationId, reason, status, createdAt, callId, reportId,
        patientInitial, callStatus), or {"error": ...} if an argument is invalid.
    """
    try:
        st = _enum(EscalationStatus, status, "status")
        rs = None if reason is None else _enum(EscalationReason, reason, "reason")
        if not isinstance(unreached_only, bool):
            raise ValueError("unreached_only must be true or false")
    except ValueError as e:
        return {"error": str(e)}
    db, lab = _firestore(), _lab()
    q = db.collection("escalations").where(filter=FieldFilter("labId", "==", lab))
    q = q.where(filter=FieldFilter("status", "==", st))
    if rs:
        q = q.where(filter=FieldFilter("reason", "==", rs))
    rows = []
    for s in q.order_by("createdAt", direction="DESCENDING").stream():
        e = s.to_dict()
        call = _get(db, "calls", e.get("callId"), lab) or {}
        if unreached_only and call.get("status") == CallStatus.completed.value:
            continue
        rows.append({"escalationId": s.id, "reason": e.get("reason"), "status": e.get("status"),
                     "createdAt": _iso(e.get("createdAt")), "callId": e.get("callId"), "reportId": e.get("reportId"),
                     "patientInitial": _initial(db, lab, call.get("patientId")), "callStatus": call.get("status")})
    return _page(rows, "A callStatus of null means no call record was found.")


def get_metrics(days: int = 7) -> dict:
    """Call metrics for this lab over the last days days (1 to 90, default 7): calls scheduled and completed,
    reach rate (over finished calls; calls_pending are still waiting), unreached, call length, latency,
    languages, escalations by reason, cost per call. A null value means there is no data for it.
    Cost per call is an ESTIMATE from list prices, not a bill: when quoting it also give cost_basis (source and
    date) and calls_with_usage. samples and no_staff_work_of give the counts behind averages.
    """
    try:
        days = _days(days, "days")
    except ValueError as e:
        return {"error": str(e)}
    return {"days": days, "metrics": events.get_metrics(days, lab_id=_lab(), client=_bigquery())}


INSTRUCTION = """You help lab managers check on MedSense patient calls for their own lab. You are read-only.
Answer only from tool results. Never guess and never fill gaps from general knowledge.
Always give counts together with their date range (for example "in the last 7 days").
If a tool returns no rows, null values or an error, say the data is missing or what was refused; do not estimate.
For "how many" use total, never count: count is only the rows shown. If a result says it was truncated, say that
rows are only a sample (the first rows) and give total.
hasCritical null means unknown; never describe it as "not critical".
Cost per call is an estimate from list prices, not an actual bill. When you quote it, give cost_basis (source and
date) and calls_with_usage, and say it is an estimate.
Patients appear only as an initial and a report id. Never ask for or reveal phone numbers, birth years or test values.
Never give clinical advice or interpret results. You cannot take any action (no calls, no bookings, no approvals):
never say or imply that you did something. For details or anything else, point the manager to the staff portal.
Tools: query_escalations(reason="critical_value", unreached_only=True) lists critical-result patients not yet reached;
query_escalations(reason="asked_for_human") lists patients who asked for a doctor; query_calls with status and
since_days counts calls; get_metrics gives languages and rates."""

root_agent = Agent(
    name="medsense_staff_ops",
    model=GlobalGemini(model="gemini-4-hydrogen"),
    instruction=INSTRUCTION,
    tools=[query_calls, query_escalations, get_metrics],
)
