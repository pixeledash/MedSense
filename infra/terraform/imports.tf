# Adopt what infra/setup.sh (and the spike) already created. Never recreated.
# IAM members and API enablement need no import: creating them is idempotent.

import {
  to = google_storage_bucket.medsense
  id = "${var.project_id}-medsense"
}

import {
  to = google_pubsub_topic.call_ended
  id = "projects/${var.project_id}/topics/call-ended"
}

import {
  to = google_cloud_tasks_queue.calls
  id = "projects/${var.project_id}/locations/${var.region}/queues/calls"
}

import {
  to = google_artifact_registry_repository.medsense
  id = "projects/${var.project_id}/locations/${var.region}/repositories/medsense"
}

import {
  to = google_firestore_database.default
  id = "projects/${var.project_id}/databases/(default)"
}

import {
  to = google_bigquery_dataset.medsense
  id = "projects/${var.project_id}/datasets/medsense"
}

import {
  to = google_bigquery_table.events
  id = "projects/${var.project_id}/datasets/medsense/tables/events"
}

import {
  to = google_firebase_hosting_site.portal
  id = "projects/${var.project_id}/sites/medsense-hack"
}

import {
  for_each = setsubtract(local.sa_names, ["deploy"]) # sa-deploy is new; the rest already exist
  to       = google_service_account.sa[each.key]
  id       = "projects/${var.project_id}/serviceAccounts/sa-${each.key}@${var.project_id}.iam.gserviceaccount.com"
}

import {
  to = google_cloud_run_v2_service.svc["call-agent"]
  id = "projects/${var.project_id}/locations/${var.region}/services/call-agent"
}

# Ids from: gcloud firestore indexes composite list --database='(default)'. The escalations index with
# "reason" did not exist yet, so Terraform creates it.
import {
  for_each = {
    actions_labId_status_createdAt     = "actions/indexes/CICAgJim14AK"
    calls_labId_scheduledAt            = "calls/indexes/CICAgOjXh4EK"
    calls_labId_status_scheduledAt     = "calls/indexes/CICAgJiUpoMK"
    escalations_labId_status_createdAt = "escalations/indexes/CICAgJjF9oIK"
    reports_labId_createdAt            = "reports/indexes/CICAgJj7z4EK"
    slots_labId_type_start             = "slots/indexes/CICAgNi47oMK"
  }
  to = google_firestore_index.idx[each.key]
  id = "projects/${var.project_id}/databases/(default)/collectionGroups/${each.value}"
}

# The live release points at this ruleset, whose content equals firestore.rules (checked 2026-12-03).
import {
  to = google_firebaserules_ruleset.firestore
  id = "projects/${var.project_id}/rulesets/2cb601a9-60a7-4a1e-9ca1-d5864b3b6b1d"
}

import {
  to = google_firebaserules_release.firestore
  id = "projects/${var.project_id}/releases/cloud.firestore"
}
