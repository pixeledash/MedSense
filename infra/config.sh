# Sourced by the other scripts. Every gcloud/bq/firebase call must pass --project "$PROJECT_ID".
[ -n "${PROJECT_ID:-}" ] || { echo "Set PROJECT_ID" >&2; exit 1; }
[ "$PROJECT_ID" != tikthrough ] || { echo "tikthrough is not ours: never run MedSense scripts against it" >&2; exit 1; }
# MEDSENSE_ACCOUNT is optional. Unset, gcloud uses its active account. --project keeps every command on that project,
# but the command runs as whichever account is active; an account without access to the project fails.
# Set, it is a per-process override that never touches the user's gcloud defaults.
if [ -n "${MEDSENSE_ACCOUNT:-}" ]; then export CLOUDSDK_CORE_ACCOUNT="$MEDSENSE_ACCOUNT"; fi
export REGION=us-central1
export BUCKET="${BUCKET:-$PROJECT_ID-medsense}"
export TOPIC=call-ended
export QUEUE=calls
export BQ_DATASET=medsense
export BQ_TABLE=medsense.events
export AR_REPO=medsense
export HOSTING_SITE="${HOSTING_SITE:-medsense-hack}"
BQ="$(gcloud info --format='value(installation.sdk_root)')/bin/bq"
export BQ
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
export PROJECT_NUMBER
