import socket
import os

import google.auth
import httpx
import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

PROJECT = "demo-medsense"  # a demo- id can never reach a real project


@pytest.fixture(autouse=True)
def no_adc(monkeypatch):
    """Tests never use Application Default Credentials."""
    def refuse(*a, **k):
        raise AssertionError("test tried to load Application Default Credentials")
    monkeypatch.setattr(google.auth, "default", refuse)


@pytest.fixture
def db():
    host = os.environ.get("FIRESTORE_EMULATOR_HOST")
    if not host:
        pytest.skip("Firestore emulator not running: see tests/README.md")
    try:
        h, port = host.rsplit(":", 1)
        socket.create_connection((h, int(port)), 1).close()
    except OSError:
        pytest.skip(f"Firestore emulator at {host} not reachable: see tests/README.md")
    httpx.delete(f"http://{host}/emulator/v1/projects/{PROJECT}/databases/(default)/documents")
    return firestore.Client(project=PROJECT, credentials=AnonymousCredentials())
