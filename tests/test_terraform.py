"""infra/terraform safety rails, by scanning the .tf files: additive IAM, APIs never disabled,
the forbidden project refused, data resources kept, deploys reduced to an image swap, and GitHub's
cloud access limited to pushes to main."""
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent
TF = "\n".join(p.read_text() for p in sorted((ROOT / "infra" / "terraform").glob("*.tf")))


def blocks(kind):
    """{name: body} of every `resource "kind" "name" { ... }`; terraform fmt closes each at column 0."""
    return dict(re.findall(rf'^resource "{kind}" "([\w-]+)" \{{(.*?)^\}}', TF, re.M | re.S))


def has(body, attr, value):
    return re.search(rf"^\s*{attr}\s*=\s*{re.escape(value)}\s*(#.*)?$", body, re.M) is not None


def test_iam_is_additive_only():
    assert not re.search(r'resource "google_\w+_iam_(policy|binding)"', TF)
    assert re.search(r'resource "google_\w+_iam_member"', TF)


def test_apis_are_never_disabled():
    apis = blocks("google_project_service")
    assert apis
    for body in apis.values():
        assert has(body, "disable_on_destroy", "false") and has(body, "disable_dependent_services", "false")


def test_the_forbidden_project_is_refused():
    assert re.search(r'variable "project_id" \{.*?validation \{.*?var\.project_id != "tikthrough"', TF, re.S)
    assert re.search(r'provider "google" \{[^}]*project\s*=\s*var\.project_id', TF)


@pytest.mark.parametrize("kind,name", [
    ("google_storage_bucket", "medsense"), ("google_firestore_database", "default"),
    ("google_bigquery_dataset", "medsense"), ("google_bigquery_table", "events"),
    ("google_pubsub_topic", "call_ended"), ("google_cloud_tasks_queue", "calls")])
def test_data_resources_cannot_be_destroyed(kind, name):
    assert has(blocks(kind)[name], "prevent_destroy", "true")


def test_data_deletion_guards():
    assert has(blocks("google_firestore_database")["default"], "deletion_policy", '"ABANDON"')
    assert has(blocks("google_bigquery_table")["events"], "deletion_protection", "true")
    assert "force_destroy" not in TF


@pytest.mark.parametrize("path", ["infra/deploy.sh", ".github/workflows/ci.yml"])
def test_deploys_only_swap_the_image(path):
    sh = (ROOT / path).read_text()
    assert not re.search(r"env-vars|allow-unauthenticated|iam-policy-binding|run deploy|deploy --only (?!hosting\s)", sh)
    assert 'gcloud run services update "$SVC" --image "$IMAGE"' in sh


def test_github_can_only_deploy_from_main_of_this_repo():
    provider = blocks("google_iam_workload_identity_pool_provider")["github"]
    assert 'assertion.repository_id == \\"${var.github_repository_id}\\" && assertion.ref == \\"refs/heads/main\\"' in provider
    assert "attribute.repository_id/${var.github_repository_id}" in blocks("google_service_account_iam_member")["github_deploys_as_sa_deploy"]


def test_only_main_pushes_get_cloud_credentials():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    assert wf["permissions"] == {"contents": "read"}
    deploying = [j for j in wf["jobs"].values() if j.get("permissions", {}).get("id-token") == "write"]
    assert deploying
    for job in deploying:
        assert job["if"] == "github.event_name == 'push' && github.ref == 'refs/heads/main'"


def test_visitors_cannot_create_staff_accounts():
    assert has(blocks("google_identity_platform_config")["auth"], "disabled_user_signup", "true")
