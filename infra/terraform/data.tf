# APIs, storage and data. Names mirror infra/config.sh.

data "google_project" "this" {}

resource "google_project_service" "api" {
  for_each = toset([
    "aiplatform", "discoveryengine", "run", "cloudbuild", "artifactregistry", "firestore", "firebase",
    "firebasehosting", "firebaserules", "identitytoolkit", "storage", "eventarc", "cloudtasks", "cloudscheduler",
    "pubsub", "bigquery", "secretmanager", "iam", "texttospeech",
    "iamcredentials", "sts", # GitHub Actions sign-in (github.tf)
  ])
  service                    = "${each.key}.googleapis.com"
  disable_on_destroy         = false
  disable_dependent_services = false
}

resource "google_storage_bucket" "medsense" {
  name                        = "${var.project_id}-medsense"
  location                    = upper(var.region)
  uniform_bucket_level_access = true
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_pubsub_topic" "call_ended" {
  name = "call-ended"
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_cloud_tasks_queue" "calls" {
  name     = "calls"
  location = var.region
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_artifact_registry_repository" "medsense" {
  repository_id = "medsense"
  location      = var.region
  format        = "DOCKER"
}

# Ours is (default) only. The "hack" database belongs to someone else and is never named here.
resource "google_firestore_database" "default" {
  name            = "(default)"
  location_id     = var.region
  type            = "FIRESTORE_NATIVE"
  deletion_policy = "ABANDON"
  lifecycle {
    prevent_destroy = true
  }
}

# firestore.indexes.json stays the single source: the tests and the Firebase CLI read it too.
resource "google_firestore_index" "idx" {
  for_each = {
    for i in jsondecode(file("${path.module}/../../firestore.indexes.json")).indexes :
    join("_", concat([i.collectionGroup], i.fields[*].fieldPath)) => i
  }
  database    = google_firestore_database.default.name
  collection  = each.value.collectionGroup
  query_scope = each.value.queryScope
  dynamic "fields" {
    for_each = each.value.fields
    content {
      field_path = fields.value.fieldPath
      order      = fields.value.order
    }
  }
}

resource "google_firebaserules_ruleset" "firestore" {
  provider = google-beta
  source {
    files {
      name    = "firestore.rules"
      content = file("${path.module}/../../firestore.rules")
    }
  }
  lifecycle {
    create_before_destroy = true
  }
}

resource "google_firebaserules_release" "firestore" {
  provider     = google-beta
  name         = "cloud.firestore" # the (default) database's rules
  ruleset_name = google_firebaserules_ruleset.firestore.id
}

resource "google_bigquery_dataset" "medsense" {
  dataset_id = "medsense"
  location   = var.region
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_bigquery_table" "events" {
  dataset_id          = google_bigquery_dataset.medsense.dataset_id
  table_id            = "events"
  deletion_protection = true
  schema = jsonencode([
    { name = "ts", type = "TIMESTAMP", mode = "NULLABLE" },
    { name = "type", type = "STRING", mode = "NULLABLE" },
    { name = "labId", type = "STRING", mode = "NULLABLE" },
    { name = "callId", type = "STRING", mode = "NULLABLE" },
    { name = "reportId", type = "STRING", mode = "NULLABLE" },
    { name = "data", type = "JSON", mode = "NULLABLE" },
  ])
  lifecycle {
    prevent_destroy = true
  }
}

# infra/views.sql stays the source; only the query after "AS" goes to BigQuery.
resource "google_bigquery_table" "call_facts" {
  dataset_id = google_bigquery_dataset.medsense.dataset_id
  table_id   = "call_facts"
  view {
    query          = regex("(?s)CREATE OR REPLACE VIEW \\S+ AS\\s+(.*?);?\\s*$", file("${path.module}/../views.sql"))[0]
    use_legacy_sql = false
  }
  depends_on = [google_bigquery_table.events]
}

resource "google_firebase_hosting_site" "portal" {
  provider = google-beta
  site_id  = "medsense-hack"
}

# The staff portal's Firebase config. The deploy workflow reads apiKey and appId from it at build time.
resource "google_firebase_web_app" "portal" {
  provider     = google-beta
  display_name = "MedSense portal"
}

# Staff sign in with email and password. Accounts are made by admins (seed/load.py, Admin SDK), never by visitors:
# without disabled_user_signup anyone holding the public apiKey could create an account.
resource "google_identity_platform_config" "auth" {
  provider = google-beta
  sign_in {
    email {
      enabled           = true
      password_required = true
    }
  }
  client {
    permissions {
      disabled_user_signup   = true
      disabled_user_deletion = true
    }
  }
}
