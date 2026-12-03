import io
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).parent.parent / "agents" / "staff-ops"
sys.path.insert(0, str(HERE))
import deploy  # noqa: E402


@pytest.fixture(autouse=True)
def deploy_env(monkeypatch):
    monkeypatch.setenv("LAB_ID", "lab1")
    monkeypatch.setenv("BQ_TABLE", "p.medsense.events")


def engine(name):
    return SimpleNamespace(api_resource=SimpleNamespace(display_name=deploy.NAME, name=name))


class FakeEngines:
    def __init__(self, existing=()):
        self.existing, self.packed, self.updated = list(existing), None, None

    def list(self):
        return self.existing

    def create(self, agent, config):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w|gz") as tar:
            for f in config["extra_packages"]:
                tar.add(f)  # what vertexai _upload_extra_packages does
        self.packed = tarfile.open(fileobj=io.BytesIO(buf.getvalue())).getnames()
        return engine("projects/p/locations/l/reasoningEngines/new")

    def update(self, name, agent, config):
        self.updated = name
        return engine(name)


def test_packed_names_stay_inside_the_archive_and_include_shared_medsense(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # a real deploy runs from anywhere
    eng = FakeEngines()
    deploy.deploy_engine(SimpleNamespace(agent_engines=eng), None, deploy.build_config("p", "b"))
    names = set(eng.packed)
    assert {"agent.py", "global_gemini.py", "shared/medsense/events.py", "shared/medsense/enums.py", "infra/prices.json"} <= names
    assert not [n for n in names if n.startswith(("/", "..")) or ".." in n.split("/") or "__pycache__" in n], names
    assert Path.cwd() == tmp_path  # the staging directory is left again


def test_config_carries_lab_and_table_and_needs_them(monkeypatch):
    cfg = deploy.build_config("p", "b")
    assert cfg["env_vars"] == {"LAB_ID": "lab1", "BQ_TABLE": "p.medsense.events"}
    assert any(r.startswith("google-cloud-firestore==") for r in cfg["requirements"])
    monkeypatch.delenv("LAB_ID")
    with pytest.raises(SystemExit):
        deploy.build_config("p", "b")


def test_two_engines_with_the_name_exit_listing_both(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    eng = FakeEngines([engine("projects/p/locations/l/reasoningEngines/1"), engine("projects/p/locations/l/reasoningEngines/2")])
    with pytest.raises(SystemExit) as e:
        deploy.deploy_engine(SimpleNamespace(agent_engines=eng), None, {})
    assert "reasoningEngines/1" in str(e.value) and "reasoningEngines/2" in str(e.value)
    assert eng.updated is None


def test_one_engine_is_updated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    eng = FakeEngines([engine("projects/p/locations/l/reasoningEngines/1")])
    deploy.deploy_engine(SimpleNamespace(agent_engines=eng), None, {})
    assert eng.updated.endswith("/1")


def test_vertexai_project_beats_env_project(monkeypatch):
    import google.oauth2.credentials
    from google.cloud.aiplatform import initializer

    cfg = initializer.global_config
    saved = (cfg._project, cfg._location, cfg._credentials)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "other-project")
    try:
        deploy.init_vertexai("mine", google.oauth2.credentials.Credentials("x"))
        assert cfg.project == "mine"
    finally:
        cfg._project, cfg._location, cfg._credentials = saved


def test_check_project_exits_when_it_differs(monkeypatch):
    from google.cloud.aiplatform import initializer

    monkeypatch.setattr(initializer.global_config, "_project", "other-project")
    with pytest.raises(SystemExit):
        deploy.check_project("mine")
    deploy.check_project("other-project")


@pytest.mark.parametrize("account,flag", [("acct", ["--account", "acct"]), (None, [])])
def test_main_checks_project_before_building_adkapp(monkeypatch, account, flag):
    from google.cloud.aiplatform import initializer

    monkeypatch.setenv("PROJECT_ID", "mine")
    monkeypatch.delenv("MEDSENSE_ACCOUNT", raising=False) if account is None else monkeypatch.setenv("MEDSENSE_ACCOUNT", account)
    ran = []
    monkeypatch.setattr(deploy.subprocess, "run", lambda cmd, **k: ran.append(cmd) or SimpleNamespace(stdout="tok"))
    monkeypatch.setattr(deploy.vertexai, "Client", lambda **k: None)
    monkeypatch.setattr(deploy, "init_vertexai", lambda project, creds: None)
    monkeypatch.setattr(initializer.global_config, "_project", "other-project")

    def adkapp(**k):
        pytest.fail("AdkApp built before the project check")

    monkeypatch.setattr(deploy, "AdkApp", adkapp)
    with pytest.raises(SystemExit) as e:
        deploy.main()
    assert "other-project" in str(e.value) and "mine" in str(e.value)
    assert ran == [["gcloud", "auth", "print-access-token", *flag]]  # no account: gcloud's active one
