terraform {
  required_version = ">= 1.7" # import blocks with for_each
  backend "local" {}          # state stays in infra/terraform/, never committed
  required_providers {
    google      = { source = "hashicorp/google", version = "~> 8.12" }
    google-beta = { source = "hashicorp/google-beta", version = "~> 8.12" } # Firebase Hosting site
  }
}

variable "project_id" {
  type    = string
  default = "grestok-hack"
  validation {
    condition     = var.project_id != "tikthrough"
    error_message = "tikthrough is not ours: never run MedSense Terraform against it."
  }
}

variable "region" {
  type    = string
  default = "us-central1"
}

# First creation only; infra/deploy.sh swaps in the real image and Terraform ignores it from then on.
variable "placeholder_image" {
  type    = string
  default = "us-docker.pkg.dev/cloudrun/container/hello"
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# Firebase resources only. The Firebase APIs refuse user credentials without a quota project.
provider "google-beta" {
  project               = var.project_id
  region                = var.region
  user_project_override = true
  billing_project       = var.project_id
}
