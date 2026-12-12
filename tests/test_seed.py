import json
import os
import re
import socket
import unittest.mock
from collections import Counter
from pathlib import Path

import httpx
import pytest
from pypdf import PdfReader

from medsense.enums import LANGUAGES, Flag
from medsense.flags import compute_flag, validate_thresholds
from seed import data, load, make_pdfs
from seed.data import ref_text

PDF_DIR = Path(__file__).parent.parent / "seed" / "pdfs"
P = "demo-medsense"


def test_counts_and_languages():
    assert len(data.PATIENTS) == 20 and len(data.PDFS) == 20
    assert {p["preferredLanguage"] for p in data.PATIENTS} <= set(LANGUAGES)
    assert Counter(p["group"] for p in data.PATIENTS) == {"english": 5, "hinglish": 5, "second": 5, "malayalam": 5}
    assert {p["preferredLanguage"] for p in data.PATIENTS if p["group"] == "malayalam"} == {"ml"}
    assert all(re.fullmatch(r"\+91 00000 000\d\d", p["phone"]) for p in data.PATIENTS)
    assert all(1950 <= p["yearOfBirth"] <= 2004 for p in data.PATIENTS)


def test_each_group_has_one_critical_and_a_mix():
    group = {p["id"]: p["group"] for p in data.PATIENTS}
    kinds = {g: Counter() for g in set(group.values())}
    for r in data.PDFS:
        flags = {t["flag"] for t in r["tests"]}
        kind = "critical" if "critical" in flags else "abnormal" if flags & {"low", "high"} else "normal"
        kinds[group[r["patient"]]][kind] += 1
    for g, c in kinds.items():
        assert c == {"normal": 2, "abnormal": 2, "critical": 1}, (g, c)


def test_expected_flags_equal_compute_flag():
    for r in data.PDFS:
        for t in r["tests"]:
            got = compute_flag(t["name"], t["value"], t["unit"], t["refLow"], t["refHigh"], data.LAB["criticalThresholds"])
            assert got == Flag(t["flag"]), (r["file"], t["name"])


def test_g_per_l_hemoglobin_is_unknown_and_not_the_critical_case():
    r = next(r for r in data.PDFS if any(t["unit"] == "g/L" for t in r["tests"]))
    assert [t["flag"] for t in r["tests"] if t["unit"] == "g/L"] == ["unknown"]
    assert not any(t["flag"] == "critical" for t in r["tests"])


def test_thresholds_valid():
    assert set(validate_thresholds(data.LAB["criticalThresholds"])) == {"HGB", "PLT", "GLU_F", "K", "NA"}


def test_pdfs():
    assert len(list(PDF_DIR.glob("*.pdf"))) == 20
    pages = {}
    for r in data.PDFS:
        rd = PdfReader(PDF_DIR / r["file"])
        pages[r["file"]] = len(rd.pages)
        text = "".join(p.extract_text() for p in rd.pages)
        if r["layout"] == "scan":
            assert text.strip() == "" and all(p.images for p in rd.pages)
            continue
        assert text.count("SYNTHETIC DATA") >= len(rd.pages)
        for p in re.findall(r"\+91[ \d]+", text):
            assert p.strip().startswith("+91 00000 000"), p
        lines = text.splitlines()
        for t in r["tests"]:
            i = next(i for i, ln in enumerate(lines) if ln.startswith(t["name"]))
            row = " ".join(lines[i:i + 3] if r["layout"] == "two-column" else lines[i:i + 1])  # this test's own row
            for want in (t["value"], t["unit"], ref_text(t)):
                assert want in row, (r["file"], t["name"], want, row)
    assert sorted(pages.values()) == [1] * 19 + [2]
    assert {r["layout"] for r in data.PDFS} == {"table", "two-column", "list", "scan"}


def test_slots():
    slots = load.make_slots()
    assert len(slots) == 40 and {s["type"] for s in slots} <= {"book_retest", "home_collection"}
    assert {s["capacity"] for s in slots} <= {1, 2, 3} and any(s["booked"] == s["capacity"] for s in slots)
    assert len({s["start"].date() for s in slots}) == 10 and all(s["start"].weekday() < 5 for s in slots)
    # ids carry the date: a later rerun keeps the days it shares and adds new ones
    sat, mon = (load.datetime.date(2026, 12, d) for d in (12, 14))
    a, b = ({s["id"] for s in load.make_slots(d)} for d in (sat, mon))
    assert len(a & b) == 36 and len(b - a) == 4


def test_load_refuses_bad_targets(monkeypatch):
    monkeypatch.setattr(load, "run", lambda *a, **k: pytest.fail("ran"))
    for argv in (["--project", "grestok-hack"], ["--project", "tikthrough"], ["--project", "tikthrough", "--real"],
                 ["--project", "other", "--real"], ["--project", "demo-medsense", "--real"]):
        with pytest.raises(SystemExit):
            load.main(argv)


def test_pdfs_are_reproducible(tmp_path):
    make_pdfs.main(tmp_path / "a")
    make_pdfs.main(tmp_path / "b")
    for r in data.PDFS:
        assert (tmp_path / "a" / r["file"]).read_bytes() == (tmp_path / "b" / r["file"]).read_bytes(), r["file"]


@pytest.fixture
def no_run(monkeypatch):
    monkeypatch.setattr(load, "run", lambda *a, **k: pytest.fail("ran"))


def test_emulator_guard_refuses_non_localhost(no_run, monkeypatch):
    monkeypatch.setenv("FIRESTORE_EMULATOR_HOST", "localhost:8080")
    for bad in ("evil.example.com:9099", "", "localhost.evil.com:9099"):
        monkeypatch.setenv("FIREBASE_AUTH_EMULATOR_HOST", bad)
        with pytest.raises(SystemExit):
            load.main(["--project", P])


def test_real_refuses_when_emulator_hosts_are_set(no_run, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda *_: "grestok-hack")
    for var in ("FIRESTORE_EMULATOR_HOST", "FIREBASE_AUTH_EMULATOR_HOST"):
        monkeypatch.delenv("FIRESTORE_EMULATOR_HOST", raising=False)
        monkeypatch.delenv("FIREBASE_AUTH_EMULATOR_HOST", raising=False)
        monkeypatch.setenv(var, "localhost:1234")
        with pytest.raises(SystemExit):
            load.main(["--project", "grestok-hack", "--real"])


def test_real_needs_the_exact_confirmation(no_run, monkeypatch):
    for v in ("FIRESTORE_EMULATOR_HOST", "FIREBASE_AUTH_EMULATOR_HOST"):
        monkeypatch.delenv(v, raising=False)
    for answer in ("yes", "", "grestok-hack "):
        monkeypatch.setattr("builtins.input", lambda *_, a=answer: a)
        with pytest.raises(SystemExit):
            load.main(["--project", "grestok-hack", "--real"])


def test_real_path_uses_gcloud_token_never_adc(monkeypatch, tmp_path):
    """google.auth.default is already refused by conftest; the fake clients record what the real path asks for."""
    for v in ("FIRESTORE_EMULATOR_HOST", "FIREBASE_AUTH_EMULATOR_HOST"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(load, "ACCOUNTS_FILE", tmp_path / "accounts.json")
    monkeypatch.setattr("builtins.input", lambda *_: "grestok-hack")
    cmds, clients, posts = [], [], []
    monkeypatch.setattr(load.subprocess, "run", lambda cmd, **k: cmds.append(cmd) or type("R", (), {"stdout": "tok\n"})())
    monkeypatch.setattr(load.firestore, "Client", lambda **k: clients.append(k) or unittest.mock.MagicMock())

    class Resp:
        def json(self):
            return {}

        def raise_for_status(self):
            pass
    monkeypatch.setattr(load.httpx, "post", lambda url, **k: posts.append((url, k["headers"])) or Resp())
    load.main(["--project", "grestok-hack", "--real"])
    assert cmds == [["gcloud", "auth", "print-access-token"]]
    assert clients[0]["project"] == "grestok-hack" and clients[0]["credentials"].token == "tok"
    assert posts and all("/projects/grestok-hack/accounts" in u and h["Authorization"] == "Bearer tok" for u, h in posts)
    assert oct((tmp_path / "accounts.json").stat().st_mode & 0o777) == "0o600"


@pytest.fixture
def emulators(db, monkeypatch, tmp_path):
    host = os.environ.get("FIREBASE_AUTH_EMULATOR_HOST")
    if not host:
        pytest.skip("Auth emulator not running: see tests/README.md")
    h, port = host.rsplit(":", 1)
    socket.create_connection((h, int(port)), 1).close()
    httpx.delete(f"http://{host}/emulator/v1/projects/{P}/accounts")
    monkeypatch.setattr(load, "ACCOUNTS_FILE", tmp_path / "accounts.json")
    return host


def test_load_into_emulators_is_idempotent(db, emulators):
    first = load.main(["--project", P])
    assert first == {"labs": 1, "patients": 20, "slots": 40, "users": 3}
    assert db.collection("labs").document(data.LAB_ID).get().to_dict()["timezone"] == "Asia/Kolkata"
    assert len(list(db.collection("patients").stream())) == 20
    assert len(list(db.collection("slots").stream())) == 40
    users =httpx.post(f"http://{emulators}/identitytoolkit.googleapis.com/v1/projects/{P}/accounts:query",
                       headers={"Authorization": "Bearer owner"}, json={}).json()["userInfo"]
    claims = sorted((json.loads(u["customAttributes"])["role"], json.loads(u["customAttributes"])["labId"], u["email"])
                    for u in users)
    assert claims == [("manager", data.LAB_ID, "manager@example.com"), ("staff", data.LAB_ID, "staff@example.com"),
                      ("supervisor", data.LAB_ID, "supervisor@example.com")]
    assert load.main(["--project", P]) == {"labs": 0, "patients": 0, "slots": 0, "users": 0}
    assert len(list(db.collection("slots").stream())) == 40
