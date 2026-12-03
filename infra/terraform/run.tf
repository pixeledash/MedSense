# Cloud Run services (config only; images come from infra/deploy.sh) and the wiring between them.

locals {
  # Deterministic Cloud Run URLs: a service can know its own URL (its OIDC audience) without a cycle.
  run_url  = { for s in ["portal-api", "report-parser", "call-agent", "action-agent"] : s => "https://${s}-${data.google_project.this.number}.${var.region}.run.app" }
  bq_table = "${google_bigquery_dataset.medsense.dataset_id}.${google_bigquery_table.events.table_id}"
  # Only the Call Agent talks to models in us-central1 (Live); the others use global.
  genai = { GOOGLE_CLOUD_PROJECT = var.project_id, GOOGLE_GENAI_USE_ENTERPRISE = "true" }

  # Env vars: exactly what each service's code reads.
  services = {
    "portal-api" = {
      sa = "portal-api"
      env = {
        PROJECT_ID           = var.project_id
        GOOGLE_CLOUD_PROJECT = var.project_id
        REGION               = var.region
        QUEUE                = google_cloud_tasks_queue.calls.name
        SERVICE_URL          = local.run_url["portal-api"] # OIDC audience of /tasks/*
        INVOKER_SA           = local.sa["invoker"]
        BUCKET               = google_storage_bucket.medsense.name
        TOPIC                = google_pubsub_topic.call_ended.name
        BQ_TABLE             = local.bq_table
        CALL_PAGE_URL        = "${google_firebase_hosting_site.portal.default_url}/call.html"
      }
    }
    "report-parser" = {
      sa  = "parser"
      env = merge(local.genai, { GOOGLE_CLOUD_LOCATION = "global", BUCKET = google_storage_bucket.medsense.name, BQ_TABLE = local.bq_table })
    }
    "call-agent" = {
      sa = "call"
      env = merge(local.genai, {
        GOOGLE_CLOUD_LOCATION = var.region
        PROJECT_ID            = var.project_id
        BUCKET                = google_storage_bucket.medsense.name
        TOPIC                 = google_pubsub_topic.call_ended.name
        BQ_TABLE              = local.bq_table
        # localhost:5173: tests/calls/smoke.py calls the deployed agent with that origin (the Vite dev port).
        ALLOWED_ORIGINS = "http://localhost:5173,${google_firebase_hosting_site.portal.default_url}"
        LIVE_MODEL      = "gemini-3.8-live"
        VAD_SILENCE_MS  = "500" # docs/latency.md, user decision of 26 Nov
      })
    }
    "action-agent" = {
      sa = "action"
      env = merge(local.genai, {
        GOOGLE_CLOUD_LOCATION = "global"
        BUCKET                = google_storage_bucket.medsense.name
        BQ_TABLE              = local.bq_table
        PUSH_SA_EMAIL         = local.sa["invoker"]
        PUSH_AUDIENCE         = local.run_url["action-agent"]
      })
    }
  }
}

resource "google_cloud_run_v2_service" "svc" {
  for_each = local.services
  name     = each.key
  location = var.region
  template {
    service_account = local.sa[each.value.sa]
    # call-agent holds WebSocket calls: long requests, CPU between frames, one instance per call.
    timeout          = each.key == "call-agent" ? "3600s" : null
    session_affinity = each.key == "call-agent"
    scaling {
      min_instance_count = 0
      max_instance_count = each.key == "call-agent" ? 3 : null
    }
    containers {
      image = var.placeholder_image
      resources {
        cpu_idle          = each.key != "call-agent"
        startup_cpu_boost = true # gcloud's default for new services; call-agent has it live
      }
      dynamic "env" {
        for_each = each.value.env
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }
  lifecycle {
    ignore_changes = [template[0].containers[0].image, client, client_version]
  }
}

# A new object in the bucket goes to report-parser (it ignores anything but reports/*.pdf).
resource "google_eventarc_trigger" "report_uploaded" {
  name            = "report-parser-upload"
  location        = var.region
  service_account = local.sa["invoker"]
  matching_criteria {
    attribute = "type"
    value     = "google.cloud.storage.object.v1.finalized"
  }
  matching_criteria {
    attribute = "bucket"
    value     = google_storage_bucket.medsense.name
  }
  destination {
    cloud_run_service {
      service = google_cloud_run_v2_service.svc["report-parser"].name
      region  = var.region
      path    = "/"
    }
  }
  depends_on = [google_project_iam_member.gcs_publishes_for_eventarc, google_project_iam_member.sa, google_cloud_run_v2_service_iam_member.invoker]
}

# call-ended goes to action-agent, which checks the token's audience and sender.
resource "google_pubsub_subscription" "action_agent" {
  name                 = "call-ended-action-agent"
  topic                = google_pubsub_topic.call_ended.id
  ack_deadline_seconds = 300 # one model run; action-agent counts failed deliveries itself
  expiration_policy {
    ttl = "" # never expires while idle
  }
  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "600s"
  }
  push_config {
    push_endpoint = "${local.run_url["action-agent"]}/"
    oidc_token {
      service_account_email = local.sa["invoker"]
      audience              = local.run_url["action-agent"]
    }
  }
  depends_on = [google_service_account_iam_member.pubsub_mints_invoker_tokens, google_cloud_run_v2_service_iam_member.invoker]
}

# Fails calls stuck in progress (a crashed instance never publishes call.ended).
resource "google_cloud_scheduler_job" "sweep" {
  name     = "portal-api-sweep"
  region   = var.region
  schedule = "*/5 * * * *"
  http_target {
    http_method = "POST"
    uri         = "${local.run_url["portal-api"]}/tasks/sweep"
    oidc_token {
      service_account_email = local.sa["invoker"]
      audience              = local.run_url["portal-api"] # portal-api checks it equals SERVICE_URL
    }
  }
}

output "urls" {
  value = local.run_url
}
