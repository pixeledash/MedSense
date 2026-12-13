# Service accounts and every grant. Additive only: *_iam_member, never *_iam_policy or *_iam_binding,
# which would strip access Terraform does not know about (the owner's own included).

resource "google_service_account" "sa" {
  for_each     = toset(local.sa_names)
  account_id   = "sa-${each.key}"
  display_name = "MedSense ${each.key}"
}

locals {
  sa_names = ["portal-api", "parser", "call", "action", "staff-ops", "invoker", "build", "deploy"]
  sa       = { for k, v in google_service_account.sa : k => v.email }
  # "account role" pairs, one grant each
  project_roles = [
    "portal-api datastore.user", "portal-api cloudtasks.enqueuer",
    "parser datastore.user", "parser aiplatform.user", "parser eventarc.eventReceiver",
    "call datastore.user", "call aiplatform.user",
    "action datastore.user", "action aiplatform.user",
    "staff-ops datastore.viewer", "staff-ops aiplatform.user", "staff-ops aiplatform.sessionUser", "staff-ops bigquery.jobUser",
    "build cloudbuild.builds.builder", # runs image builds for deploy.sh
    "invoker eventarc.eventReceiver",  # the Eventarc trigger's identity
  ]
  bucket_roles  = ["portal-api objectCreator", "portal-api objectViewer", "parser objectViewer", "call objectCreator", "action objectViewer"]
  dataset_roles = ["portal-api dataEditor", "parser dataEditor", "call dataEditor", "action dataEditor", "staff-ops dataViewer"]
}

resource "google_project_iam_member" "sa" {
  for_each = toset(local.project_roles)
  project  = var.project_id
  role     = "roles/${split(" ", each.key)[1]}"
  member   = "serviceAccount:${local.sa[split(" ", each.key)[0]]}"
}

resource "google_storage_bucket_iam_member" "sa" {
  for_each = toset(local.bucket_roles)
  bucket   = google_storage_bucket.medsense.name
  role     = "roles/storage.${split(" ", each.key)[1]}"
  member   = "serviceAccount:${local.sa[split(" ", each.key)[0]]}"
}

# The provider edits the dataset access list one entry at a time, keeping every other entry.
resource "google_bigquery_dataset_iam_member" "sa" {
  for_each   = toset(local.dataset_roles)
  dataset_id = google_bigquery_dataset.medsense.dataset_id
  role       = "roles/bigquery.${split(" ", each.key)[1]}"
  member     = "serviceAccount:${local.sa[split(" ", each.key)[0]]}"
}

resource "google_pubsub_topic_iam_member" "publisher" {
  for_each = toset(["portal-api", "call"]) # the sweep and the call agent publish call.ended
  topic    = google_pubsub_topic.call_ended.name
  role     = "roles/pubsub.publisher"
  member   = "serviceAccount:${local.sa[each.key]}"
}

# portal-api creates Cloud Tasks that call back as sa-invoker.
resource "google_service_account_iam_member" "portal_acts_as_invoker" {
  service_account_id = google_service_account.sa["invoker"].name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${local.sa["portal-api"]}"
}

# Google service agents for the new wiring.
data "google_storage_project_service_account" "gcs" {}

resource "google_project_iam_member" "gcs_publishes_for_eventarc" {
  project = var.project_id
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:${data.google_storage_project_service_account.gcs.email_address}"
}

resource "google_service_account_iam_member" "pubsub_mints_invoker_tokens" {
  service_account_id = google_service_account.sa["invoker"].name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}

# Who may call each Cloud Run service. call-agent and portal-api check their callers in code.
resource "google_cloud_run_v2_service_iam_member" "public" {
  for_each = toset(["call-agent", "portal-api"])
  name     = google_cloud_run_v2_service.svc[each.key].name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_cloud_run_v2_service_iam_member" "invoker" {
  for_each = toset(["portal-api", "report-parser", "action-agent"])
  name     = google_cloud_run_v2_service.svc[each.key].name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${local.sa["invoker"]}"
}
