import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "agents" / "staff-ops"))


def test_client_location_is_global_despite_env(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "p")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    from global_gemini import GlobalGemini

    client = GlobalGemini(model="gemini-4-hydrogen").api_client
    assert client._api_client.location == "global"
