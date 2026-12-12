"""Rings one synthetic test call through the real scheduler, then runs smoke.py on it as a cooperative patient.
Usage: PROJECT_ID=grestok-hack [NOISE_SNR_DB=10] uv run python tests/calls/ring.py [part ...]
Uses gcloud's active account, never Application Default Credentials. A report is called only once, so each run clones
the seeded report of SOURCE_PATIENT as reports/noisetest_<time>, status parsed. The call is real: it shows in the demo
lab's portal, the call agent logs its call_ended event to the metrics, and the after-call agent reads it."""
import asyncio
import functools
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "shared"), str(ROOT / "services/portal-api")]
os.environ.setdefault("GRPC_VERBOSITY", "ERROR")  # each `say` forks the process, and gRPC logs every fork

from google.cloud import firestore, tasks_v2  # noqa: E402
from google.cloud.firestore_v1.base_query import FieldFilter  # noqa: E402
from google.oauth2.credentials import Credentials  # noqa: E402

import portal_api  # noqa: E402
import scheduling  # noqa: E402
import smoke  # noqa: E402

REGION = "us-central1"
SOURCE_PATIENT = "p04"  # en-hi; two tests high, one low, none critical: the summary is a long reply
REPORT_FIELDS = ("labId", "patientId", "tests", "flags", "hasCritical", "reviewReason")  # what the parser writes
RING_WAIT_S = 45  # the lab rings for 60 s


def gcloud(*args):
    return subprocess.run(["gcloud", *args], capture_output=True, text=True, check=True).stdout.strip()


def ring(project, creds) -> tuple[str, str, str, int]:
    """Clones the source report, schedules its call and waits until it rings. Returns the ids, the link and the year."""
    svc = json.loads(gcloud("run", "services", "describe", "portal-api", "--region", REGION, "--project", project,
                            "--format=json"))
    env = {e["name"]: e.get("value") for e in svc["spec"]["template"]["spec"]["containers"][0]["env"]}
    os.environ.update({k: env[k] for k in ("REGION", "QUEUE", "SERVICE_URL", "INVOKER_SA")})
    # portal_api._enqueue makes its own client from Application Default Credentials: give it gcloud's instead.
    tasks_v2.CloudTasksClient = functools.partial(tasks_v2.CloudTasksClient, credentials=creds)
    db = firestore.Client(project=project, credentials=creds)
    query = db.collection("reports").where(filter=FieldFilter("patientId", "==", SOURCE_PATIENT))
    src = next(r for r in (s.to_dict() for s in query.stream()) if r.get("tests"))
    rid, ts = f"noisetest_{datetime.now(timezone.utc):%Y%m%d_%H%M%S}", firestore.SERVER_TIMESTAMP
    db.collection("reports").document(rid).create({**{k: src.get(k) for k in REPORT_FIELDS}, "status": "parsed",
                                                   "createdBy": "noise-test", "createdAt": ts, "updatedAt": ts})
    cid = scheduling.schedule_report(db, portal_api._enqueue, env["CALL_PAGE_URL"], rid, src["labId"], "noise-test",
                                     False, datetime.now(timezone.utc))
    ref = db.collection("calls").document(cid)
    end = time.monotonic() + RING_WAIT_S
    while ref.get().get("status") != "ringing":
        if time.monotonic() > end:
            sys.exit(f"{cid} did not ring within {RING_WAIT_S} s: check the Cloud Tasks queue")
        time.sleep(0.5)
    link = ref.collection("private").document("link").get().get("joinUrl")
    return rid, cid, link, db.collection("patients").document(SOURCE_PATIENT).get().get("yearOfBirth")


def main(parts):
    project = os.environ["PROJECT_ID"]
    if project == "tikthrough":
        sys.exit("refusing: tikthrough is never a target")
    creds = Credentials(gcloud("auth", "print-access-token"))
    url = gcloud("run", "services", "describe", "call-agent", "--region", REGION, "--project", project,
                 "--format=value(status.url)").replace("https://", "wss://") + "/ws"
    rid, cid, link, yob = ring(project, creds)
    print(f"[ring] {cid} (report {rid}) is ringing", flush=True)
    return asyncio.run(smoke.main(url, link, parts, yob))


if __name__ == "__main__":
    sys.exit(0 if main(sys.argv[1:]) else 1)
