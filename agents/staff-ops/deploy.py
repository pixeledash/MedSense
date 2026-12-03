"""Create or update the medsense-staff-ops Agent Engine. Prints its reasoningEngines/... name."""
import os
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

import google.oauth2.credentials
import vertexai
from google.cloud.aiplatform import initializer
from vertexai.agent_engines import AdkApp

NAME = "medsense-staff-ops"
REGION = "us-central1"
HERE = Path(__file__).parent
ROOT = HERE.parent.parent


def build_config(project: str, bucket: str) -> dict:
    lab_id, bq_table = os.environ.get("LAB_ID"), os.environ.get("BQ_TABLE")
    if not lab_id or not bq_table:
        sys.exit("Set LAB_ID and BQ_TABLE")
    return {
        "display_name": NAME,
        "service_account": f"sa-staff-ops@{project}.iam.gserviceaccount.com",
        "staging_bucket": f"gs://{bucket}",
        "gcs_dir_name": "staging",
        "requirements": [
            f"google-cloud-aiplatform[agent_engines,adk]=={version('google-cloud-aiplatform')}",
            f"google-adk=={version('google-adk')}",
            f"cloudpickle=={version('cloudpickle')}",
            f"pydantic=={version('pydantic')}",
            f"google-cloud-firestore=={version('google-cloud-firestore')}",
            f"google-cloud-bigquery=={version('google-cloud-bigquery')}",
        ],
        # the lab is fixed here, never by the model; the engine's runtime has no other way to get it
        "env_vars": {"LAB_ID": lab_id, "BQ_TABLE": bq_table},
        "extra_packages": ["agent.py", "global_gemini.py", "shared", "infra"],
        "min_instances": 0,
        "max_instances": 1,
    }


def init_vertexai(project: str, creds) -> None:
    # AdkApp pickles the global project; unset, it comes from ADC (another account's project).
    vertexai.init(project=project, location=REGION, credentials=creds)


def check_project(project: str) -> None:
    got = initializer.global_config.project
    if got != project:
        sys.exit(f"vertexai project is {got}, expected {project}")


def deploy_engine(client, app, config: dict):
    existing = [e for e in client.agent_engines.list() if e.api_resource.display_name == NAME]
    if len(existing) > 1:
        sys.exit(f"More than one engine named {NAME}: " + ", ".join(e.api_resource.name for e in existing))
    # The SDK tars extra_packages by the path as given, so a "../" path would unpack outside /code.
    # Stage everything under one directory: agent files, shared/medsense, and infra/prices.json
    # (events.py finds it three levels up from itself).
    with tempfile.TemporaryDirectory() as stage:
        for f in ("agent.py", "global_gemini.py"):
            shutil.copy(HERE / f, stage)
        shutil.copytree(ROOT / "shared" / "medsense", Path(stage) / "shared" / "medsense", ignore=shutil.ignore_patterns("__pycache__"))
        (Path(stage) / "infra").mkdir()
        shutil.copy(ROOT / "infra" / "prices.json", Path(stage) / "infra")
        here = os.getcwd()
        os.chdir(stage)
        try:
            if existing:
                return client.agent_engines.update(name=existing[0].api_resource.name, agent=app, config=config)
            return client.agent_engines.create(agent=app, config=config)
        finally:
            os.chdir(here)


def main() -> None:
    project, account = os.environ.get("PROJECT_ID"), os.environ.get("MEDSENSE_ACCOUNT")  # account optional
    if not project:
        sys.exit("Set PROJECT_ID")
    bucket = os.environ.get("BUCKET", f"{project}-medsense")

    # Not ADC: the ADC file may belong to another account.
    token = subprocess.run(
        ["gcloud", "auth", "print-access-token", *(["--account", account] if account else [])],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    creds = google.oauth2.credentials.Credentials(token)
    client = vertexai.Client(project=project, location=REGION, credentials=creds)
    init_vertexai(project, creds)

    sys.path.insert(0, str(HERE))
    from agent import root_agent

    check_project(project)
    app = AdkApp(agent=root_agent)
    print(deploy_engine(client, app, build_config(project, bucket)).api_resource.name)


if __name__ == "__main__":
    main()
