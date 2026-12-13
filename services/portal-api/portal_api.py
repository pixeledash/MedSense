"""Portal API: the only writer for the browser portal. Every route is scoped to the caller's lab."""
import json
import os
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Literal

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from google.api_core.exceptions import AlreadyExists
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter
from pydantic import AwareDatetime, BaseModel, Field

import scheduling
from medsense.actions import MoveRefused, execute_action, move_slot, release_slot
from medsense.enums import ActionStatus, ActionType, EscalationReason
from scheduling import Refused

# No /docs or /openapi.json, same as the call agent.
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
MAX_PDF = 10 * 1024 * 1024
MAX_BODY = MAX_PDF + 512 * 1024  # the PDF plus multipart framing
ROLES = {"staff", "supervisor", "manager"}
BOOKING = {ActionType.book_retest.value, ActionType.home_collection.value}


# ---- real integrations; tests replace the attributes of `deps` ----
def _db():
    return firestore.Client(project=os.environ["PROJECT_ID"])


def _verify_firebase(token):
    from google.auth.transport import requests
    from google.oauth2 import id_token
    return id_token.verify_firebase_token(token, requests.Request(), audience=os.environ["PROJECT_ID"])


def _verify_oidc(token):
    from google.auth.transport import requests
    from google.oauth2 import id_token
    c = id_token.verify_oauth2_token(token, requests.Request(), audience=os.environ["SERVICE_URL"])
    return c.get("email") if c.get("email_verified") else None


def _enqueue(name, path, when, body):
    from google.cloud import tasks_v2
    from google.protobuf import timestamp_pb2
    client = tasks_v2.CloudTasksClient()
    ts = timestamp_pb2.Timestamp()
    ts.FromDatetime(when.astimezone(timezone.utc))
    url = os.environ["SERVICE_URL"]
    task = {"name": client.task_path(os.environ["PROJECT_ID"], os.environ["REGION"], os.environ["QUEUE"], name),
            "schedule_time": ts,
            "http_request": {"http_method": tasks_v2.HttpMethod.POST, "url": url + path,
                             "headers": {"Content-Type": "application/json"}, "body": json.dumps(body).encode(),
                             "oidc_token": {"service_account_email": os.environ["INVOKER_SA"], "audience": url}}}
    try:
        client.create_task(parent=client.queue_path(os.environ["PROJECT_ID"], os.environ["REGION"],
                                                    os.environ["QUEUE"]), task=task)
    except AlreadyExists:
        pass


def _put_pdf(report_id, data):
    from google.cloud import storage
    storage.Client(project=os.environ["PROJECT_ID"]).bucket(os.environ["BUCKET"]).blob(
        f"reports/{report_id}.pdf").upload_from_string(data, content_type="application/pdf")


def _get_blob(path):
    from google.cloud import storage
    b = storage.Client(project=os.environ["PROJECT_ID"]).bucket(os.environ["BUCKET"]).blob(path)
    try:
        return b.download_as_bytes()
    except Exception as e:  # NotFound only; anything else is a real error
        if getattr(e, "code", None) == 404:
            return None
        raise


def _publish_ended(call_id, lab_id, status):
    from google.cloud import pubsub_v1
    p = pubsub_v1.PublisherClient()
    p.publish(p.topic_path(os.environ["PROJECT_ID"], os.environ["TOPIC"]),
              json.dumps({"type": "call.ended", "callId": call_id, "labId": lab_id, "status": status}).encode(),
              type="call.ended").result(timeout=10)


deps = SimpleNamespace(db=_db, verify_firebase=_verify_firebase, verify_oidc=_verify_oidc, enqueue=_enqueue,
                       put_pdf=_put_pdf, get_blob=_get_blob, publish_ended=_publish_ended, now=lambda: datetime.now(timezone.utc))


# ---- errors and auth ----
@app.exception_handler(RequestValidationError)
async def _invalid(request, exc):
    return JSONResponse({"detail": "invalid request"}, status_code=422)  # the default echoes input values


@app.exception_handler(Refused)
@app.exception_handler(MoveRefused)
async def _refused(request, exc):
    return JSONResponse({"detail": exc.msg}, status_code=exc.code)


def _bearer(request: Request):
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("bearer ") or not h[7:].strip():
        raise HTTPException(401, "missing token")
    return h[7:].strip()


def staff(request: Request) -> dict:
    try:
        c = deps.verify_firebase(_bearer(request))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(401, "invalid token") from None
    if not c.get("labId") or c.get("role") not in ROLES:
        raise HTTPException(403, "forbidden")
    return {"uid": c.get("uid") or c.get("sub"), "labId": c["labId"], "role": c["role"]}


def service(request: Request) -> None:
    try:
        email = deps.verify_oidc(_bearer(request))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(403, "forbidden") from None
    if not email or email != os.environ.get("INVOKER_SA"):
        raise HTTPException(403, "forbidden")


def _own(snap, who):
    if not snap.exists:
        raise HTTPException(404, "not found")
    if snap.get("labId") != who["labId"]:
        raise HTTPException(403, "forbidden")
    return snap.to_dict()


# ---- /api ----
@app.middleware("http")
async def _cap_upload(request: Request, call_next):
    # Runs before the body is read or parsed. Chunked uploads (no length) are refused.
    if request.method == "POST" and request.url.path == "/api/reports":
        n = request.headers.get("content-length", "")
        if not n.isdigit():
            return JSONResponse({"detail": "content-length required"}, status_code=411)
        if int(n) > MAX_BODY:
            return JSONResponse({"detail": "file too large"}, status_code=413)
    return await call_next(request)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/reports")
def upload_report(request: Request, file: UploadFile, patientId: str = Form(...)):
    who = staff(request)
    db = deps.db()
    _own(db.collection("patients").document(patientId).get(), who)
    data = file.file.read(MAX_PDF + 1)
    if len(data) > MAX_PDF:
        raise HTTPException(413, "file too large")
    if not data.startswith(b"%PDF-"):  # the bytes, not the filename or content type
        raise HTTPException(415, "not a PDF")
    rid = uuid.uuid4().hex
    ref = db.collection("reports").document(rid)
    ref.create({  # doc first: the parser reads it when the file lands
        "labId": who["labId"], "patientId": patientId, "status": "uploaded", "createdBy": who["uid"],
        "createdAt": firestore.SERVER_TIMESTAMP, "updatedAt": firestore.SERVER_TIMESTAMP})
    try:
        deps.put_pdf(rid, data)
    except Exception:
        ref.delete()  # no orphan "uploaded" report without a file
        raise HTTPException(502, "could not store the file") from None
    return {"reportId": rid}


def _hidden(db, col, id, who):
    """The doc, or 404 whether it is missing or another lab's (never reveals existence)."""
    snap = db.collection(col).document(id).get()
    if not snap.exists or snap.get("labId") != who["labId"]:
        raise HTTPException(404, "not found")
    return snap.to_dict()


@app.get("/api/reports/{report_id}/pdf")
def report_pdf(report_id: str, request: Request):
    who = staff(request)
    _hidden(deps.db(), "reports", report_id, who)
    data = deps.get_blob(f"reports/{report_id}.pdf")  # streamed by us: no signed URL leaves the server
    if data is None:
        raise HTTPException(404, "not found")
    return Response(data, media_type="application/pdf", headers={
        "Content-Disposition": "inline", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@app.get("/api/calls/{call_id}/transcript")
def call_transcript(call_id: str, request: Request):
    who = staff(request)
    c = _hidden(deps.db(), "calls", call_id, who)
    data = deps.get_blob(f"calls/{call_id}/transcript.json") if c.get("consentGiven") is True else None
    if data is None:  # no consent means no transcript is kept; same answer as missing
        raise HTTPException(404, "not found")
    return Response(data, media_type="application/json", headers={
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


class ScheduleBody(BaseModel):
    confirmUnknown: bool = False


@app.post("/api/reports/{report_id}/schedule")
def schedule(report_id: str, request: Request, body: ScheduleBody | None = None):
    who = staff(request)
    cid = scheduling.schedule_report(deps.db(), deps.enqueue, os.environ["CALL_PAGE_URL"], report_id, who["labId"],
                                     who["uid"], bool(body and body.confirmUnknown), deps.now())
    return {"callId": cid}


class DecisionBody(BaseModel):
    decision: ActionStatus

    def ok(self):
        return self.decision in (ActionStatus.approved, ActionStatus.rejected)


@firestore.transactional
def _decide(txn, ref, who, decision):
    d = _own(ref.get(transaction=txn), who)
    if d["status"] == "proposed":
        txn.update(ref, {"status": decision, "decidedBy": who["uid"], "decidedAt": firestore.SERVER_TIMESTAMP,
                         "updatedAt": firestore.SERVER_TIMESTAMP})
        return {**d, "status": decision}
    return d


@app.post("/api/actions/{action_id}/decision")
def decide(action_id: str, body: DecisionBody, request: Request):
    who = staff(request)
    if not body.ok():
        raise HTTPException(422, "invalid request")
    db = deps.db()
    d = _decide(db.transaction(), db.collection("actions").document(action_id), who, body.decision.value)
    if d["status"] == "executed":  # an approved action that has already run
        d["status"] = "approved"
    if d["status"] != body.decision.value:
        raise Refused(409, f"action is already {d['status']}")
    # Both follow-ups are idempotent, so a repeat also finishes a half-done first decision.
    if body.decision == ActionStatus.approved:
        execute_action(db, action_id, by=who["uid"])
    elif d["type"] in BOOKING and d.get("slotId"):
        release_slot(db, d["slotId"], action_id=action_id)
    return {"actionId": action_id, "status": d["status"]}


class MoveBody(BaseModel):
    slotId: str = Field(min_length=1, pattern=r"^[^/]+$")


@app.post("/api/actions/{action_id}/move")
def move(action_id: str, body: MoveBody, request: Request):
    who = staff(request)
    move_slot(deps.db(), action_id, body.slotId, lab_id=who["labId"], by=who["uid"], now=deps.now())
    return {"actionId": action_id, "slotId": body.slotId}


class UpdateCallBody(BaseModel):
    call: bool


@app.post("/api/actions/{action_id}/update-call")
def update_call(action_id: str, body: UpdateCallBody, request: Request):
    who = staff(request)
    return scheduling.schedule_update(deps.db(), deps.enqueue, os.environ["CALL_PAGE_URL"], action_id, who["labId"],
                                      who["uid"], body.call, deps.now())


# ---- slots: writes only here; firestore.rules keeps them read-only for the browser ----
def _slot_admin(request):
    who = staff(request)
    if who["role"] not in ("supervisor", "manager"):
        raise HTTPException(403, "Only a supervisor or manager can change slots.")
    return who


class NewSlot(BaseModel):
    start: AwareDatetime
    type: Literal["book_retest", "home_collection"]
    capacity: int = Field(ge=1, le=20)


@firestore.transactional
def _add_slot(txn, ref, data):
    q = (ref.parent.where(filter=FieldFilter("labId", "==", data["labId"]))
         .where(filter=FieldFilter("type", "==", data["type"]))
         .where(filter=FieldFilter("start", "==", data["start"])).limit(1))
    if list(txn.get(q)):
        raise Refused(409, "A slot of that type already starts then.")
    txn.create(ref, data)


@app.post("/api/slots", status_code=201)
def add_slot(body: NewSlot, request: Request):
    who = _slot_admin(request)
    if body.start <= deps.now():
        raise Refused(409, "Pick a time in the future.")
    db = deps.db()
    ref = db.collection("slots").document(uuid.uuid4().hex)
    _add_slot(db.transaction(), ref, {
        "labId": who["labId"], "type": body.type, "start": body.start, "capacity": body.capacity, "booked": 0,
        "createdBy": who["uid"], "createdAt": firestore.SERVER_TIMESTAMP, "updatedAt": firestore.SERVER_TIMESTAMP})
    return {"slotId": ref.id}


class Seats(BaseModel):
    capacity: int = Field(ge=1, le=20)


@firestore.transactional
def _set_seats(txn, ref, who, capacity):
    d = _own(ref.get(transaction=txn), who)
    if capacity < d["booked"]:
        raise Refused(409, f"{d['booked']} seats are booked; seats can't go below that.")
    txn.update(ref, {"capacity": capacity, "updatedBy": who["uid"], "updatedAt": firestore.SERVER_TIMESTAMP})


@app.patch("/api/slots/{slot_id}")
def set_seats(slot_id: str, body: Seats, request: Request):
    who = _slot_admin(request)
    db = deps.db()
    _set_seats(db.transaction(), db.collection("slots").document(slot_id), who, body.capacity)
    return {"slotId": slot_id, "capacity": body.capacity}


@firestore.transactional
def _remove_slot(txn, ref, who):
    if _own(ref.get(transaction=txn), who)["booked"] > 0:
        raise Refused(409, "Move the bookings out first.")
    txn.delete(ref)  # a hard delete, so the call agent's list_slots never offers it


@app.delete("/api/slots/{slot_id}")
def remove_slot(slot_id: str, request: Request):
    who = _slot_admin(request)
    db = deps.db()
    _remove_slot(db.transaction(), db.collection("slots").document(slot_id), who)
    return {"slotId": slot_id}


@firestore.transactional
def _resolve(txn, ref, who):
    d = _own(ref.get(transaction=txn), who)
    if d.get("reason") == EscalationReason.critical_value.value and who["role"] != "supervisor":
        raise HTTPException(403, "only a supervisor can resolve a critical value")
    if d["status"] == "open":
        txn.update(ref, {"status": "resolved", "assignee": who["uid"], "resolvedBy": who["uid"],
                         "resolvedAt": firestore.SERVER_TIMESTAMP, "updatedAt": firestore.SERVER_TIMESTAMP})


@app.post("/api/escalations/{esc_id}/resolve")
def resolve(esc_id: str, request: Request):
    who = staff(request)
    db = deps.db()
    _resolve(db.transaction(), db.collection("escalations").document(esc_id), who)
    return {"escalationId": esc_id, "status": "resolved"}


# ---- /tasks (Cloud Tasks and Cloud Scheduler, OIDC from sa-invoker only) ----
class TaskBody(BaseModel):
    callId: str
    attempt: int


@app.post("/tasks/start-call")
def start_call(body: TaskBody, request: Request):
    service(request)
    return {"status": scheduling.start_call(deps.db(), deps.enqueue, body.callId, body.attempt, deps.now())}


@app.post("/tasks/call-timeout")
def call_timeout(body: TaskBody, request: Request):
    service(request)
    return {"status": scheduling.call_timeout(deps.db(), deps.enqueue, body.callId, body.attempt, deps.now())}


@app.post("/tasks/sweep")
def sweep(request: Request):
    service(request)
    return {"swept": scheduling.sweep(deps.db(), deps.publish_ended, deps.now())}
