import json

import pytest

from medsense import events

PRICES = {"models": {
    "gemini-3.8-live": {"input_text": 0.75, "input_audio": 3.0, "output_text": 4.5, "output_audio": 12.0},
    "gemini-4-hydrogen": {"input_text": 1.5, "input_audio": None, "output_text": 7.5, "output_audio": None}},
    "manual_call_minutes": None, "source": "https://example.test/pricing", "read_on": "2026-12-03"}


def row(type, call, lab="lab1", **data):
    return {"ts": "2026-12-01T10:00:00+00:00", "type": type, "labId": lab, "callId": call,
            "reportId": None, "data": json.dumps(data)}


def ended(call, status, dur=None, lang=None, p50=None, p95=None):
    return row("call_ended", call, status=status, duration_s=dur, language=lang,
               latency_p50_ms=p50, latency_p95_ms=p95)


def outcome(call, actions, esc, fb, flags):
    return row("action_outcome", call, sentiment="neutral", actions=actions, escalations=esc,
               feedback_score=fb, flags=flags)


def usage(call, model, **t):
    return row("call_usage", call, model=model, **t)


ROWS = [row("call_scheduled", f"c{i}") for i in range(1, 8)] + [
    ended("c1", "completed", 120, "en-hi", 800, 1500), outcome("c1", 1, 0, 5, 0),
    ended("c2", "completed", 180, "en-hi", 900, 2000), outcome("c2", 0, 0, 4, 1),
    ended("c3", "completed", 240, "ta", 1000, 2500), outcome("c3", 0, 0, None, 0),
    ended("c4", "no_answer"),
    ended("c5", "escalated", 60, "en-hi", 700, 1200), row("escalation_created", "c5", reason="identity_failed"),
    ended("c6", "completed", 300, "en-hi"), outcome("c6", 0, 0, 3, 2),
    row("escalation_created", "c6", reason="medical_question"),
    usage("c1", "gemini-3.8-live", input_audio_tokens=100000, output_audio_tokens=50000,
          input_text_tokens=20000, output_text_tokens=10000),
    usage("c1", "gemini-4-hydrogen", input_text_tokens=40000, output_text_tokens=2000),
    usage("c2", "gemini-3.8-live", input_audio_tokens=200000, output_audio_tokens=100000),
]


def test_hand_computed_metrics():
    m = events.compute_metrics(ROWS, prices=PRICES)
    assert m["calls_scheduled"] == 7
    assert m["calls_completed"] == 4
    assert m["reach_rate"] == pytest.approx(5 / 6)  # c7 is still pending, so 6 finished
    assert (m["calls_finished"], m["calls_pending"]) == (6, 1)
    assert m["unreached"] == 1
    assert m["no_staff_work"] == 2  # c2, c3; c1 has an action, c6 an escalation
    assert m["call_length_median_s"] == 180
    assert m["call_length_p95_s"] == 300
    assert m["latency_p50_ms"] == 850   # median of 800, 900, 1000, 700
    assert m["latency_p95_ms"] == 2500
    assert m["languages"] == {"en-hi": 4, "ta": 1}
    assert m["feedback_avg"] == 4.0
    assert m["escalations_by_reason"] == {"identity_failed": 1, "medical_question": 1}
    assert m["safety_flags"] == 3
    # c1 0.96 + 0.075, c2 1.8; two calls with usage
    assert m["cost_per_call_usd"] == pytest.approx(2.835 / 2)
    assert m["staff_minutes_saved"] is None
    assert m["staff_minutes_assumption"] is True
    assert m["samples"] == {"call_length": 5, "latency": 4, "feedback": 3}
    assert m["no_staff_work_of"] == 4  # completed calls with an outcome: c1, c2, c3, c6
    assert m["calls_with_usage"] == 2
    assert m["cost_basis"]["source"] == PRICES["source"] and m["cost_basis"]["read_on"] == PRICES["read_on"]
    assert "estimate" in m["cost_basis"]["note"] and "not a bill" in m["cost_basis"]["note"]


def test_staff_minutes_when_figure_given():
    m = events.compute_metrics(ROWS, prices={**PRICES, "manual_call_minutes": 10})
    assert m["staff_minutes_saved"] == 40


def test_missing_inputs_are_none_not_zero():
    m = events.compute_metrics([row("call_scheduled", "a"), ended("a", "completed")], prices=PRICES)
    assert m["calls_completed"] == 1 and m["reach_rate"] == 1.0
    for k in ("call_length_median_s", "call_length_p95_s", "latency_p50_ms", "latency_p95_ms", "languages",
              "feedback_avg", "safety_flags", "no_staff_work", "no_staff_work_of", "cost_per_call_usd",
              "calls_with_usage", "cost_basis", "staff_minutes_saved"):
        assert m[k] is None, k
    assert m["samples"] == {"call_length": 0, "latency": 0, "feedback": 0}
    empty = events.compute_metrics([], prices=PRICES)
    assert empty["reach_rate"] is None and empty["escalations_by_reason"] is None


def test_unpriced_token_kind_gives_no_cost():
    rows = [row("call_scheduled", "a"), usage("a", "gemini-4-hydrogen", input_audio_tokens=10)]
    assert events.compute_metrics(rows, prices=PRICES)["cost_per_call_usd"] is None
    rows = [row("call_scheduled", "a"), usage("a", "mystery-model", input_text_tokens=10)]
    assert events.compute_metrics(rows, prices=PRICES)["cost_per_call_usd"] is None


def test_real_prices_file_records_source_and_date():
    p = events._load_prices()
    assert p["source"].startswith("https://") and p["read_on"]
    assert p["manual_call_minutes"] is None
    assert p["models"]["gemini-4-hydrogen"]["input_audio"] is None


def test_pending_is_not_a_miss_and_failed_is_unreached():
    rows = [row("call_scheduled", c) for c in "abcd"] + [ended("a", "completed"), ended("b", "failed")]
    m = events.compute_metrics(rows, prices=PRICES)
    assert (m["calls_finished"], m["calls_pending"], m["unreached"]) == (2, 2, 1)
    assert m["reach_rate"] == 0.5
    assert events.compute_metrics([row("call_scheduled", "a")], prices=PRICES)["reach_rate"] is None


def test_call_scheduled_before_window_is_excluded():
    rows = [row("call_scheduled", "in"), ended("in", "completed"), ended("old", "completed"),
            outcome("old", 1, 0, 5, 1), row("escalation_created", "old", reason="distress"),
            usage("old", "gemini-3.8-live", input_text_tokens=1000)]
    m = events.compute_metrics(rows, prices=PRICES)
    assert m["calls_completed"] == 1 and m["reach_rate"] == 1.0
    assert m["no_staff_work"] is None and m["safety_flags"] is None and m["feedback_avg"] is None
    assert m["escalations_by_reason"] == {} and m["cost_per_call_usd"] is None


def ts_row(r, ts):
    return {**r, "ts": ts}


def test_out_of_order_rows_resolve_by_ts():
    rows = [row("call_scheduled", "a"),
            ts_row(ended("a", "completed", 100), "2026-12-01T11:00:00+00:00"),
            ts_row(ended("a", "failed"), "2026-12-01T10:00:00+00:00")]  # arrives last, happened first
    m = events.compute_metrics(rows, prices=PRICES)
    assert m["calls_completed"] == 1 and m["unreached"] == 0


def test_duplicated_usage_row_not_double_counted():
    u = usage("a", "gemini-3.8-live", input_text_tokens=1_000_000)
    m = events.compute_metrics([row("call_scheduled", "a"), u, u], prices=PRICES)
    assert m["cost_per_call_usd"] == pytest.approx(0.75)


def test_query_orders_by_ts(monkeypatch):
    monkeypatch.setenv("BQ_TABLE", "medsense.events")
    fake = FakeBQ([])
    events.get_metrics(7, lab_id="lab1", client=fake)
    assert "ORDER BY ts" in fake.calls[0][0]


class FakeJob:
    def __init__(self, rows): self.rows = rows
    def result(self): return iter(self.rows)


class FakeBQ:
    def __init__(self, rows): self.rows, self.calls = rows, []
    def query(self, sql, job_config=None):
        self.calls.append((sql, job_config))
        return FakeJob(self.rows)


def test_query_is_parameterised_and_other_lab_never_counts(monkeypatch):
    monkeypatch.setenv("BQ_TABLE", "medsense.events")
    other = [row("call_scheduled", "x", lab="lab2")]
    fake = FakeBQ(ROWS + other)
    m = events.get_metrics(7, lab_id="lab1", client=fake)
    (sql, cfg), = fake.calls
    assert "labId = @lab_id" in sql and "@days" in sql and "lab1" not in sql
    params = {p.name: p.value for p in cfg.query_parameters}
    assert params == {"lab_id": "lab1", "days": 7}
    assert m["calls_scheduled"] == 7  # lab2 row ignored even if the query returned it


def test_bad_days_rejected():
    for d in (0, -1, "7; DROP"):
        with pytest.raises(ValueError):
            events.get_metrics(d, lab_id="lab1", client=FakeBQ([]))
