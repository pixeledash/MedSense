import json
import logging
import os
from datetime import datetime, timezone

log = logging.getLogger(__name__)
# No personal data in the event table. A bare "name" is patient-ish; lab_name, test_name, filename are fine.
_EXACT = {"name", "patientname", "firstname", "lastname", "fullname"}
_PARTS = ("phone", "mobile", "email", "address", "birth", "yob", "dob")
_bq = None


def _client():
    global _bq
    if _bq is None:  # lazy: importing this module never needs credentials
        from google.cloud import bigquery
        _bq = bigquery.Client()
    return _bq


def _personal(key):
    k = key.lower().replace("_", "")
    return k in _EXACT or any(p in k for p in _PARTS)


def log_event(type, *, lab_id, call_id=None, report_id=None, **data) -> None:
    """Never raises. Blocking (BigQuery call): async callers must use asyncio.to_thread."""
    try:
        drop = [k for k, v in data.items() if _personal(k) or isinstance(v, (dict, list, tuple, set))]
        if drop:  # key names only, never values
            log.warning("log_event: dropped keys %s", drop)
        data = {k: v for k, v in data.items() if k not in drop}
        row = {"ts": datetime.now(timezone.utc).isoformat(), "type": type, "labId": lab_id,
               "callId": call_id, "reportId": report_id, "data": json.dumps(data, default=str)}
        # timeout and no retry: the default retry runs for 10 minutes and would stall a live call
        errors = _client().insert_rows_json(os.environ["BQ_TABLE"], [row], timeout=5, retry=None)
        if errors:  # row errors can echo values, so log only how many
            log.warning("log_event: BigQuery rejected %d row(s)", len(errors))
    except Exception as e:
        log.warning("log_event failed: %s", e.__class__.__name__)


# ---- metrics -------------------------------------------------------------------------------------
# Events read (type: data fields). Anything absent leaves its metric None, never 0.
#   call_scheduled; call_ended: status, duration_s, language, latency_p50_ms, latency_p95_ms
#   call_usage: model, input_text_tokens, input_audio_tokens, output_text_tokens, output_audio_tokens
#   action_outcome: actions, escalations, feedback_score, flags; escalation_created: reason
import math
import re
import statistics
from pathlib import Path

_TOKEN_KINDS = ("input_text", "input_audio", "output_text", "output_audio")


def _load_prices():
    return json.loads((Path(__file__).resolve().parents[2] / "infra" / "prices.json").read_text())


def _pct(vals, p):  # nearest rank; shortcut: fine for small per-lab samples
    return sorted(vals)[math.ceil(p / 100 * len(vals)) - 1] if vals else None


def _cost(usage_rows, models):
    total = 0.0
    for d in usage_rows:
        price = models.get(d.get("model")) or {}
        for k in _TOKEN_KINDS:
            n = d.get(f"{k}_tokens") or 0
            if n and price.get(k) is None:
                return None  # an unpriced token kind: no honest total
            total += n * (price.get(k) or 0) / 1e6
    return total


def compute_metrics(rows, prices=None) -> dict:
    prices = _load_prices() if prices is None else prices
    by = {}
    # stable sort by ts so "last row per call wins" is true even when rows arrive out of order
    for r in sorted(rows, key=lambda r: (r.get("ts") is not None, r.get("ts") or 0)):
        d = r["data"]
        d = json.loads(d) if isinstance(d, str) and d else (d or {})
        by.setdefault(r["type"], []).append((r.get("callId"), d))
    scheduled = {c for c, _ in by.get("call_scheduled", [])}
    # every metric describes the calls scheduled in the window; rows of other calls are dropped
    for t in ("call_ended", "action_outcome", "escalation_created", "call_usage"):
        by[t] = [(c, d) for c, d in by.get(t, []) if c in scheduled]
    ended = dict(by["call_ended"])  # last row per call wins
    outcomes = dict(by["action_outcome"])
    esc = {(c, d.get("reason")) for c, d in by["escalation_created"]}
    done = {c for c, d in ended.items() if d.get("status") == "completed"}
    reached = {c for c, d in ended.items() if d.get("status") in ("completed", "escalated")}
    finished = {c for c, d in ended.items() if d.get("status") in ("completed", "escalated", "no_answer", "failed")}
    known = [c for c in done if c in outcomes]
    esc_calls = {c for c, _ in esc}
    quiet = [c for c in known if not outcomes[c].get("actions") and not outcomes[c].get("escalations")
             and c not in esc_calls]

    def col(src, key):
        return [d[key] for d in src if d.get(key) is not None]

    dur, p50, p95 = (col(ended.values(), k) for k in ("duration_s", "latency_p50_ms", "latency_p95_ms"))
    langs = col(ended.values(), "language")
    fb = col(outcomes.values(), "feedback_score")
    usage = list({(c, d.get("model")): (c, d) for c, d in by["call_usage"]}.values())  # a retried insert counts once
    n_usage = len({c for c, _ in usage})
    usage = [d for _, d in usage]
    cost = _cost(usage, prices.get("models", {})) if usage else None
    minutes = prices.get("manual_call_minutes")
    return {
        "calls_scheduled": len(scheduled),
        "calls_completed": len(done),
        "calls_finished": len(finished),
        "calls_pending": len(scheduled) - len(finished),
        "reach_rate": len(reached) / len(finished) if finished else None,  # pending calls are not misses
        "unreached": sum(d.get("status") in ("no_answer", "failed") for d in ended.values()),
        "no_staff_work": len(quiet) if known else None,
        "no_staff_work_of": len(known) if known else None,
        "call_length_median_s": statistics.median(dur) if dur else None,
        "call_length_p95_s": _pct(dur, 95),
        # per-call percentiles aggregated: median of p50s, p95 of p95s (not a true pooled percentile)
        "latency_p50_ms": statistics.median(p50) if p50 else None,
        "latency_p95_ms": _pct(p95, 95),
        "languages": {k: langs.count(k) for k in sorted(set(langs))} if langs else None,
        "feedback_avg": sum(fb) / len(fb) if fb else None,
        "escalations_by_reason": ({k: sum(r == k for _, r in esc) for k in sorted({r for _, r in esc})}
                                  if scheduled else None),
        "safety_flags": sum(col(outcomes.values(), "flags")) if outcomes else None,
        "cost_per_call_usd": cost / n_usage if cost is not None else None,
        "calls_with_usage": n_usage if cost is not None else None,
        "cost_basis": {"source": prices.get("source"), "read_on": prices.get("read_on"),
                       "note": "List-price estimate from the AI Studio pricing page, not a bill."}
                      if cost is not None else None,
        "samples": {"call_length": len(dur), "latency": len(p50), "feedback": len(fb)},
        "staff_minutes_saved": len(done) * minutes if minutes is not None else None,
        "staff_minutes_assumption": True,  # manual call length is an assumption until a lab gives a figure
    }


def get_metrics(days, *, lab_id, client=None) -> dict:
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ValueError("days must be a positive integer")
    table = os.environ["BQ_TABLE"]
    if not re.fullmatch(r"[\w.-]+", table):
        raise ValueError("bad BQ_TABLE")
    from google.cloud import bigquery
    sql = (f"SELECT ts, type, labId, callId, reportId, TO_JSON_STRING(data) AS data FROM `{table}` "
           "WHERE labId = @lab_id AND ts >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @days DAY) ORDER BY ts")
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("lab_id", "STRING", lab_id),
        bigquery.ScalarQueryParameter("days", "INT64", days)])
    rows = [dict(r) for r in (client or _client()).query(sql, job_config=cfg).result()]
    return compute_metrics([r for r in rows if r["labId"] == lab_id])
