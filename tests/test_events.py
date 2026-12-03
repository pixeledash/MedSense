import json
import logging

import pytest

from medsense import events


class FakeBQ:
    def __init__(self, errors=None, boom=None):
        self.rows, self.errors, self.boom = [], errors or [], boom

    def insert_rows_json(self, table, rows, **kw):
        self.kw = kw
        if self.boom:
            raise self.boom
        self.rows.append((table, rows))
        return self.errors


@pytest.fixture
def bq(monkeypatch):
    monkeypatch.setenv("BQ_TABLE", "p.medsense.events")
    fake = FakeBQ()
    monkeypatch.setattr(events, "_client", lambda: fake)
    return fake


def test_writes_one_row_with_only_given_fields(bq):
    events.log_event("call.ended", lab_id="lab1", call_id="c1", status="completed", score=4)
    (table, rows), = bq.rows
    (row,) = rows
    assert table == "p.medsense.events"
    assert set(row) == {"ts", "type", "labId", "callId", "reportId", "data"}
    assert (row["type"], row["labId"], row["callId"], row["reportId"]) == ("call.ended", "lab1", "c1", None)
    assert '"status": "completed"' in row["data"]


@pytest.mark.parametrize("key", [
    "name", "patient_name", "patientName", "first_name", "last_name", "full_name", "phone",
    "phoneNumber", "mobile", "email", "home_address", "year_of_birth", "birthYear", "yob", "dob"])
def test_personal_keys_are_dropped_not_raised(bq, key, caplog):
    with caplog.at_level(logging.WARNING):
        events.log_event("x", lab_id="lab1", status="ok", **{key: "Asha Rao 4411"})
    (_, (row,)), = bq.rows
    assert row["data"] == '{"status": "ok"}'
    assert key in caplog.text and "Asha Rao" not in caplog.text and "4411" not in caplog.text


def test_harmless_name_keys_and_nested_values(bq):
    events.log_event("x", lab_id="lab1", lab_name="L", test_name="HGB", filename="a.pdf",
                     nested={"a": 1}, items=[1], tup=(1,))
    (_, (row,)), = bq.rows
    assert json.loads(row["data"]) == {"lab_name": "L", "test_name": "HGB", "filename": "a.pdf"}


def test_unserializable_data_never_raises(bq):
    events.log_event("x", lab_id="lab1", bad=object(), n=float("nan"))


def test_call_has_short_timeout_and_no_retry(bq):
    events.log_event("x", lab_id="lab1")
    assert bq.kw == {"timeout": 5, "retry": None}


def test_bigquery_failure_is_logged_by_type_only(bq, monkeypatch, caplog):
    monkeypatch.setattr(events, "_client", lambda: FakeBQ(boom=RuntimeError("secret detail")))
    with caplog.at_level(logging.WARNING):
        events.log_event("x", lab_id="lab1")  # must not raise
    assert "RuntimeError" in caplog.text and "secret detail" not in caplog.text


def test_insert_errors_and_missing_table_never_raise(bq, monkeypatch, caplog):
    bq.errors = [{"index": 0, "errors": [{"message": "patient 4411"}]}]
    events.log_event("x", lab_id="lab1")
    monkeypatch.delenv("BQ_TABLE")
    events.log_event("x", lab_id="lab1")
    assert "patient 4411" not in caplog.text


def test_import_and_failed_credentials_do_not_raise(monkeypatch):
    # conftest makes Application Default Credentials fail; the real client path must be swallowed
    monkeypatch.setenv("BQ_TABLE", "p.medsense.events")
    events.log_event("x", lab_id="lab1")
