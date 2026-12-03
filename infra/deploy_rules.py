"""Publish firestore.rules to the (default) database via the Firebase Rules REST API."""
import json, subprocess, sys, urllib.request

project = sys.argv[1]
token = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()
base = f"https://firebaserules.googleapis.com/v1/projects/{project}"


def call(method, path, body):
    req = urllib.request.Request(base + path, json.dumps(body).encode(), {"Authorization": f"Bearer {token}", "Content-Type": "application/json", "x-goog-user-project": project}, method=method)
    return json.load(urllib.request.urlopen(req))


rs = call("POST", "/rulesets", {"source": {"files": [{"name": "firestore.rules", "content": open("firestore.rules").read()}]}})
rel = {"name": f"projects/{project}/releases/cloud.firestore", "rulesetName": rs["name"]}
try:
    call("POST", "/releases", rel)
except urllib.error.HTTPError as e:
    if e.code != 409:
        raise
    call("PATCH", "/releases/cloud.firestore", {"release": rel})
print("rules released:", rs["name"])
