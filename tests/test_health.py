from call_agent import app
from fastapi.testclient import TestClient

c = TestClient(app)


def test_health():
    r = c.get("/health")
    assert r.status_code == 200 and r.json() == {"ok": True}


def test_api_docs_hidden():
    assert c.get("/openapi.json").status_code == 404
    assert c.get("/docs").status_code == 404
