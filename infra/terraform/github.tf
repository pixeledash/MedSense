# GitHub Actions deploys (.github/workflows/ci.yml). GitHub signs in with its own short-lived OIDC token, so no
# service account key exists anywhere. Google accepts the token only from pushes to main of this one repository.

variable "github_repository_id" {
  type    = string
  default = "1469818566" # pixeledash/MedSense. The numeric id survives a rename and is never reused by another repo.
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "medsense"
  display_name                       = "MedSense main branch"
  attribute_mapping = {
    "google.subject"          = "assertion.sub"
    "attribute.repository_id" = "assertion.repository_id"
    "attribute.ref"           = "assertion.ref"
  }
  attribute_condition = "assertion.repository_id == \"${var.github_repository_id}\" && assertion.ref == \"refs/heads/main\""
  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "github_deploys_as_sa_deploy" {
  service_account_id = google_service_account.sa["deploy"].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository_id/${var.github_repository_id}"
}

# sa-deploy pushes images, swaps them into the four services and publishes Hosting. It gets no data access
# and no project-wide Cloud Run role.
resource "google_artifact_registry_repository_iam_member" "deploy_pushes_images" {
  repository = google_artifact_registry_repository.medsense.name
  location   = var.region
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${local.sa["deploy"]}"
}

resource "google_cloud_run_v2_service_iam_member" "deploy_updates_services" {
  for_each = local.services
  name     = google_cloud_run_v2_service.svc[each.key].name
  location = var.region
  role     = "roles/run.developer"
  member   = "serviceAccount:${local.sa["deploy"]}"
}

# A new revision runs as its service's own account, so the deployer must be allowed to act as that account.
resource "google_service_account_iam_member" "deploy_acts_as_runtime" {
  for_each           = toset([for s in local.services : s.sa])
  service_account_id = google_service_account.sa[each.key].name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${local.sa["deploy"]}"
}

# Hosting admin also lets the workflow read the portal's public Firebase config.
resource "google_project_iam_member" "deploy" {
  for_each = toset(["firebasehosting.admin", "serviceusage.serviceUsageConsumer"])
  project  = var.project_id
  role     = "roles/${each.key}"
  member   = "serviceAccount:${local.sa["deploy"]}"
}

output "github_actions" {
  value = {
    workload_identity_provider = google_iam_workload_identity_pool_provider.github.name
    service_account            = local.sa["deploy"]
  }
}
