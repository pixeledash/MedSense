"""Add the wanted service accounts to the BigQuery dataset ACL, keeping every existing entry.
bq/IAM-policy on datasets needs allowlisting here, so the dataset access list is used
(WRITER = bigquery.dataEditor, READER = bigquery.dataViewer). Idempotent; exits non-zero on any failure.
Usage: grant_dataset.py PROJECT DATASET"""
import json, subprocess, sys, urllib.request

WANTED = [("WRITER", "portal-api"), ("WRITER", "parser"), ("WRITER", "call"), ("WRITER", "action"), ("READER", "staff-ops")]


def merge_access(existing, wanted):
    """Existing entries first and untouched; wanted entries appended only if missing."""
    out = list(existing)
    for w in wanted:
        if w not in out:
            out.append(w)
    return out


def main(project, dataset):
    token = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()
    url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{project}/datasets/{dataset}"
    hdr = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def call(method, body=None, extra=None):
        req = urllib.request.Request(url, json.dumps(body).encode() if body else None, {**hdr, **(extra or {})}, method=method)
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)

    ds = call("GET")
    wanted = [{"role": r, "userByEmail": f"sa-{n}@{project}.iam.gserviceaccount.com"} for r, n in WANTED]
    merged = merge_access(ds.get("access", []), wanted)
    if merged != ds.get("access", []):
        call("PATCH", {"access": merged}, {"If-Match": ds["etag"]})
        print("dataset access updated")


if __name__ == "__main__":
    main(*sys.argv[1:3])
