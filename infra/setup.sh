#!/usr/bin/env bash
# Idempotent: safe to run twice.
set -euo pipefail
cd "$(dirname "$0")/.."
. infra/config.sh
P="--project $PROJECT_ID"

gcloud services enable $P \
  aiplatform.googleapis.com discoveryengine.googleapis.com run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com firestore.googleapis.com firebase.googleapis.com firebasehosting.googleapis.com \
  firebaserules.googleapis.com identitytoolkit.googleapis.com storage.googleapis.com eventarc.googleapis.com \
  cloudtasks.googleapis.com cloudscheduler.googleapis.com pubsub.googleapis.com bigquery.googleapis.com \
  secretmanager.googleapis.com iam.googleapis.com texttospeech.googleapis.com

exists() { "$@" >/dev/null 2>&1; }

exists gcloud storage buckets describe "gs://$BUCKET" $P ||
  gcloud storage buckets create "gs://$BUCKET" $P --location=$REGION --uniform-bucket-level-access
exists gcloud pubsub topics describe $TOPIC $P || gcloud pubsub topics create $TOPIC $P
exists gcloud tasks queues describe $QUEUE --location=$REGION $P ||
  gcloud tasks queues create $QUEUE --location=$REGION $P
exists gcloud artifacts repositories describe $AR_REPO --location=$REGION $P ||
  gcloud artifacts repositories create $AR_REPO --repository-format=docker --location=$REGION $P
# Our own (default) database; the existing "hack" database is never touched.
exists gcloud firestore databases describe --database='(default)' $P ||
  gcloud firestore databases create --database='(default)' --location=$REGION --type=firestore-native $P

exists "$BQ" --project_id "$PROJECT_ID" show "$PROJECT_ID:$BQ_DATASET" ||
  "$BQ" --project_id "$PROJECT_ID" mk --dataset --location=$REGION "$PROJECT_ID:$BQ_DATASET"
exists "$BQ" --project_id "$PROJECT_ID" show "$PROJECT_ID:$BQ_TABLE" ||
  "$BQ" --project_id "$PROJECT_ID" mk --table "$PROJECT_ID:$BQ_TABLE" \
    ts:TIMESTAMP,type:STRING,labId:STRING,callId:STRING,reportId:STRING,data:JSON

# Indexes (already-exists is fine) and rules for the (default) database. The firebase CLI is not logged in, so rules go through the REST API.
python3 - "$PROJECT_ID" <<'PY'
import json, subprocess, sys
for i in json.load(open("firestore.indexes.json"))["indexes"]:
    cmd = ["gcloud", "firestore", "indexes", "composite", "create", "--database=(default)", f"--project={sys.argv[1]}",
           f"--collection-group={i['collectionGroup']}", "--query-scope=collection", "--async"]
    cmd += [f"--field-config=field-path={f['fieldPath']},order={f['order'].lower()}" for f in i["fields"]]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode and "already exists" not in r.stderr.lower():
        sys.exit(r.stderr)
PY
python3 infra/deploy_rules.py "$PROJECT_ID"

# Dedicated Hosting site (no content deployed here). 409 means it already exists.
python3 - "$PROJECT_ID" "$HOSTING_SITE" <<'PY'
import json, subprocess, sys, urllib.error, urllib.request
project, site = sys.argv[1:3]
token = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()
req = urllib.request.Request(f"https://firebasehosting.googleapis.com/v1beta1/projects/{project}/sites?siteId={site}", b"{}",
    {"Authorization": f"Bearer {token}", "x-goog-user-project": project, "Content-Type": "application/json"}, method="POST")
try:
    urllib.request.urlopen(req, timeout=60)
except urllib.error.HTTPError as e:
    if e.code != 409:
        sys.exit(e.read().decode())
PY

# service account + roles. Roles bound at the narrowest level the brief names.
sa() { echo "sa-$1@$PROJECT_ID.iam.gserviceaccount.com"; }
for n in portal-api parser call action staff-ops invoker build; do
  exists gcloud iam service-accounts describe "$(sa $n)" $P ||
    gcloud iam service-accounts create "sa-$n" --display-name="MedSense $n" $P
done
proj() { gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$(sa $1)" --role="roles/$2" --condition=None --quiet >/dev/null; }
bkt() { gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" --member="serviceAccount:$(sa $1)" --role="roles/$2" $P >/dev/null; }
top() { gcloud pubsub topics add-iam-policy-binding $TOPIC --member="serviceAccount:$(sa $1)" --role="roles/$2" $P >/dev/null; }

proj portal-api datastore.user; proj portal-api cloudtasks.enqueuer; top portal-api pubsub.publisher
gcloud iam service-accounts add-iam-policy-binding "$(sa invoker)" --member="serviceAccount:$(sa portal-api)" \
  --role=roles/iam.serviceAccountUser $P >/dev/null
bkt portal-api storage.objectCreator; bkt portal-api storage.objectViewer
proj parser datastore.user; proj parser aiplatform.user; bkt parser storage.objectViewer
proj parser eventarc.eventReceiver
proj call datastore.user; proj call aiplatform.user; bkt call storage.objectCreator
top call pubsub.publisher
proj action datastore.user; proj action aiplatform.user; bkt action storage.objectViewer
proj staff-ops datastore.viewer; proj staff-ops aiplatform.user; proj staff-ops bigquery.jobUser
proj build cloudbuild.builds.builder  # runs image builds for deploy.sh
# Dataset-level grants (dataEditor/dataViewer); fails loudly, which stops the script.
python3 infra/grant_dataset.py "$PROJECT_ID" "$BQ_DATASET"
# sa-invoker's run.invoker bindings are added per service by deploy.sh once the service exists.
echo "setup done"
