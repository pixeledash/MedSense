#!/usr/bin/env bash
# Usage: infra/deploy.sh <service>   e.g. call-agent, report-parser, action-agent, portal-api
# Builds the image and swaps it into the service. Everything else about the service (settings,
# env vars, service account, who may call it) belongs to infra/terraform, which must have run first.
set -euo pipefail
cd "$(dirname "$0")/.."
. infra/config.sh
SVC="${1:?usage: deploy.sh <service>}"
case "$SVC" in
  call-agent|report-parser|action-agent|portal-api) ;;
  *) echo "unknown service $SVC" >&2; exit 1;;
esac
[ -d "services/$SVC" ] || { echo "no services/$SVC" >&2; exit 1; }
P="--project $PROJECT_ID"
IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$AR_REPO/$SVC:$(date +%Y%m%d%H%M%S)"

# Dockerfile takes ARG SERVICE, which --tag builds can't pass, so use a one-step build config.
CFG="$(mktemp)"; trap 'rm -f "$CFG"' EXIT
cat > "$CFG" <<YAML
steps:
- name: gcr.io/cloud-builders/docker
  args: [build, --build-arg, SERVICE=$SVC, -t, $IMAGE, .]
images: [$IMAGE]
options:
  logging: CLOUD_LOGGING_ONLY
YAML
gcloud builds submit . --config "$CFG" $P --region=$REGION \
  --service-account "projects/$PROJECT_ID/serviceAccounts/sa-build@$PROJECT_ID.iam.gserviceaccount.com"

gcloud run services update "$SVC" --image "$IMAGE" --region $REGION $P
gcloud run services describe "$SVC" --region $REGION $P --format='value(status.url)'
