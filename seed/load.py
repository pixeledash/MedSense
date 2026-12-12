"""Load the seed lab, patients, slots and staff logins.

Emulators (default):  FIRESTORE_EMULATOR_HOST and FIREBASE_AUTH_EMULATOR_HOST set,  python -m seed.load
Real project:         python -m seed.load --project grestok-hack --real   (creates login accounts;
                      uses gcloud's active account via `gcloud auth print-access-token`, never ADC)
Existing documents are left as they are; existing logins get their claims set again.
"""
import argparse
import datetime
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from google.api_core.exceptions import AlreadyExists
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.oauth2.credentials import Credentials

from seed.data import LAB, LAB_ID, PATIENTS, STAFF

EMULATOR, REAL = "demo-medsense", "grestok-hack"
ACCOUNTS_FILE = Path(__file__).parent / "test-accounts.local.json"
IST = ZoneInfo("Asia/Kolkata")


def make_slots(today=None):
    """40 slots on the next 10 working days. Ids carry the date and time, so a rerun finds the ones it shares
    and adds new days: rerun before a demo to keep slots in the future."""
    day = today or datetime.datetime.now(IST).date()
    days = []
    while len(days) < 10:
        day += datetime.timedelta(days=1)
        if day.weekday() < 5:
            days.append(day)
    out = []
    for i in range(40):
        d, (h, m) = days[i // 4], [(10, 0), (11, 30), (14, 0), (16, 0)][i % 4]
        cap = [1, 2, 3][i % 3]
        out.append({"id": f"slot-{d:%Y%m%d}-{h:02d}{m:02d}", "labId": LAB_ID, "type": ["book_retest", "home_collection"][i % 2],
                    "start": datetime.datetime(d.year, d.month, d.day, h, m, tzinfo=IST), "capacity": cap,
                    "booked": cap if i % 5 == 4 else 0})  # every fifth slot is full
    return out


def _create(db, col, doc_id, body):
    try:
        db.collection(col).document(doc_id).create(body)
        return 1
    except AlreadyExists:
        return 0


def _token():
    # gcloud's active account; never Application Default Credentials (they can belong to another project)
    return subprocess.run(["gcloud", "auth", "print-access-token"], capture_output=True, text=True, check=True).stdout.strip()


def _save_password(email, pw):
    """Saved before the account is created, so a partial run never loses a password."""
    old = json.loads(ACCOUNTS_FILE.read_text()) if ACCOUNTS_FILE.exists() else {}
    fd = os.open(ACCOUNTS_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(old | {email: pw}, f, indent=2)


def _users(project, emulator, token=None):
    """Create each login if missing and set its claims. Returns how many were created."""
    if emulator:
        base, headers = f"http://{os.environ['FIREBASE_AUTH_EMULATOR_HOST']}/identitytoolkit.googleapis.com/v1", {"Authorization": "Bearer owner"}
    else:
        base, headers = "https://identitytoolkit.googleapis.com/v1", {"Authorization": f"Bearer {token}", "x-goog-user-project": project}
    api = f"{base}/projects/{project}/accounts"
    created = 0
    for role, email in STAFF:
        uid = f"{role}-{LAB_ID}"
        found = httpx.post(f"{api}:lookup", headers=headers, json={"localId": [uid]}).json().get("users")
        if not found:
            pw = secrets.token_urlsafe(16)
            _save_password(email, pw)  # passwords go only to this git-ignored file, never to the console
            httpx.post(api, headers=headers, json={"localId": uid, "email": email, "password": pw,
                                                   "emailVerified": True}).raise_for_status()
            created += 1
        httpx.post(f"{api}:update", headers=headers, json={
            "localId": uid, "customAttributes": json.dumps({"labId": LAB_ID, "role": role})}).raise_for_status()
    return created


def run(project, emulator):
    token = None if emulator else _token()
    db = (firestore.Client(project=project, credentials=AnonymousCredentials()) if emulator
          else firestore.Client(project=project, credentials=Credentials(token)))
    n = {"labs": _create(db, "labs", LAB_ID, LAB)}
    n["patients"] = sum(_create(db, "patients", p["id"], {k: v for k, v in p.items() if k not in ("id", "group")} | {"labId": LAB_ID})
                        for p in PATIENTS)
    n["slots"] = sum(_create(db, "slots", s["id"], {k: v for k, v in s.items() if k != "id"}) for s in make_slots())
    n["users"] = _users(project, emulator, token)
    return n


def _local(host):
    return (host or "").rsplit(":", 1)[0] in ("localhost", "127.0.0.1")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", default=EMULATOR)
    ap.add_argument("--real", action="store_true")
    a = ap.parse_args(argv)
    if a.project == "tikthrough":
        sys.exit("refusing: tikthrough is never a target")
    hosts = [os.environ.get("FIRESTORE_EMULATOR_HOST"), os.environ.get("FIREBASE_AUTH_EMULATOR_HOST")]
    if a.real:
        if a.project != REAL:
            sys.exit(f"refusing: --real only works with --project {REAL}")
        if any(hosts):  # Firestore would go to the emulator while Auth went to the real project
            sys.exit("refusing --real: unset FIRESTORE_EMULATOR_HOST and FIREBASE_AUTH_EMULATOR_HOST first")
    elif a.project != EMULATOR:
        sys.exit(f"refusing: {a.project} is not the emulator project; real projects need --real")
    elif not all(_local(h) for h in hosts):
        sys.exit("refusing: FIRESTORE_EMULATOR_HOST and FIREBASE_AUTH_EMULATOR_HOST must both be set to localhost or 127.0.0.1")
    print(f"Target: {a.project} ({'REAL PROJECT' if a.real else 'emulators'})\nWill create (existing documents are left as they are):\n"
          f"  1 lab {LAB_ID}, {len(PATIENTS)} patients, {len(make_slots())} slots (new days only)\n  {len(STAFF)} login accounts with labId and role claims: "
          + ", ".join(e for _, e in STAFF) + "\n  claims are set again on logins that already exist\n  passwords -> seed/test-accounts.local.json (git-ignored)")
    if a.real and input(f"Type {REAL} to continue: ") != REAL:
        sys.exit("aborted")
    n = run(a.project, emulator=not a.real)
    print("Created:", n)
    return n


if __name__ == "__main__":
    main()
