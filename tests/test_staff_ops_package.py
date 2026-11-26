import io
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).parent.parent / "agents" / "staff-ops"
sys.path.insert(0, str(HERE))
import deploy  # noqa: E402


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


def test_packed_names_are_bare_files_in_staff_ops(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # a real deploy runs from anywhere
    eng = FakeEngines()
    deploy.deploy_engine(SimpleNamespace(agent_engines=eng), None, deploy.build_config("p", "b"))
    assert {"agent.py", "global_gemini.py"} <= set(eng.packed)
    assert all("/" not in n and (HERE / n).is_file() for n in eng.packed), eng.packed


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


def test_main_checks_project_before_building_adkapp(monkeypatch):
    from google.cloud.aiplatform import initializer

    monkeypatch.setenv("PROJECT_ID", "mine")
    monkeypatch.setenv("MEDSENSE_ACCOUNT", "acct")
    monkeypatch.setattr(deploy.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="tok"))
    monkeypatch.setattr(deploy.vertexai, "Client", lambda **k: None)
    monkeypatch.setattr(deploy, "init_vertexai", lambda project, creds: None)
    monkeypatch.setattr(initializer.global_config, "_project", "other-project")

    def adkapp(**k):
        pytest.fail("AdkApp built before the project check")

    monkeypatch.setattr(deploy, "AdkApp", adkapp)
    with pytest.raises(SystemExit) as e:
        deploy.main()
    assert "other-project" in str(e.value) and "mine" in str(e.value)
