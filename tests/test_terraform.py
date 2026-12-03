"""infra/terraform safety rails, by scanning the .tf files: additive IAM, APIs never disabled,
the forbidden project refused, data resources kept, and deploy.sh reduced to an image swap."""
import re
from pathlib import Path

import pytest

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


def test_deploy_sh_only_swaps_the_image():
    sh = (ROOT / "infra" / "deploy.sh").read_text()
    assert not re.search(r"env-vars|allow-unauthenticated|iam-policy-binding|run deploy", sh)
    assert 'gcloud run services update "$SVC" --image "$IMAGE"' in sh
