# MedSense infrastructure (Terraform)

Run from this folder with gcloud's active account (the project owner), never Application Default Credentials. `terraform init` once, then:

    export GOOGLE_OAUTH_ACCESS_TOKEN="$(gcloud auth print-access-token)"
    terraform plan -out=medsense.tfplan
    terraform apply medsense.tfplan

State is local (`terraform.tfstate` here) and never committed; the lock file is.

**Terraform owns** APIs, service accounts and every IAM grant (additive `*_iam_member` only), the bucket, Pub/Sub topic and push subscription, Cloud Tasks queue, Artifact Registry repo, Firestore `(default)` database, indexes (`../../firestore.indexes.json`) and rules (`../../firestore.rules`), the BigQuery dataset, `events` table and `call_facts` view (`../views.sql`), the Hosting site, the Eventarc trigger, the Cloud Scheduler sweep, and the four Cloud Run services' settings, env vars and invokers. Existing resources are adopted by `imports.tf`.

**GitHub Actions deploys code** (`.github/workflows/ci.yml`): every push and pull request runs the tests; a push to `main` also builds the four service images, swaps them in, and publishes Hosting. It signs in through Workload Identity Federation (`github.tf`) as `sa-deploy`, which only accepts pushes to `main` of this repository and can only push images, update the four services and publish Hosting. Apply Terraform before the first push that should deploy.

**Scripts still do code and content:** `infra/deploy.sh <service>` builds an image and swaps it in (run it for all four right after the first apply: until then new services run a placeholder that accepts and drops events), `firebase deploy --only hosting` publishes the portal, `agents/staff-ops/deploy.py` deploys the Agent Engine staff agent, `seed/load.py` loads seed data.
