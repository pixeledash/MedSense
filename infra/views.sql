-- medsense.call_facts: one row per call, built from medsense.events. For Looker Studio.
-- Event fields: see the comment above compute_metrics in shared/medsense/events.py.
-- Cost is not here: token prices live in infra/prices.json (read 2026-12-03), so Looker shows tokens only.
-- Staff minutes saved is not here either: its manual-call minutes figure is an unconfirmed assumption.
CREATE OR REPLACE VIEW `grestok-hack.medsense.call_facts` AS
WITH
  scheduled AS (
    SELECT labId, callId, MIN(ts) AS scheduled_ts
    FROM `grestok-hack.medsense.events` WHERE type = 'call_scheduled' GROUP BY labId, callId),
  ended AS (  -- last call_ended per call
    SELECT * EXCEPT (rn) FROM (
      SELECT labId, callId, ts AS ended_ts,
        JSON_VALUE(data, '$.status') AS status,
        SAFE_CAST(JSON_VALUE(data, '$.duration_s') AS FLOAT64) AS duration_s,
        JSON_VALUE(data, '$.language') AS language,
        SAFE_CAST(JSON_VALUE(data, '$.latency_p50_ms') AS FLOAT64) AS latency_p50_ms,
        SAFE_CAST(JSON_VALUE(data, '$.latency_p95_ms') AS FLOAT64) AS latency_p95_ms,
        ROW_NUMBER() OVER (PARTITION BY labId, callId ORDER BY ts DESC) AS rn
      FROM `grestok-hack.medsense.events` WHERE type = 'call_ended') WHERE rn = 1),
  outcome AS (
    SELECT * EXCEPT (rn) FROM (
      SELECT labId, callId,
        SAFE_CAST(JSON_VALUE(data, '$.actions') AS INT64) AS actions,
        SAFE_CAST(JSON_VALUE(data, '$.escalations') AS INT64) AS escalations,
        SAFE_CAST(JSON_VALUE(data, '$.feedback_score') AS INT64) AS feedback_score,
        SAFE_CAST(JSON_VALUE(data, '$.flags') AS INT64) AS safety_flags,
        ROW_NUMBER() OVER (PARTITION BY labId, callId ORDER BY ts DESC) AS rn
      FROM `grestok-hack.medsense.events` WHERE type = 'action_outcome') WHERE rn = 1),
  esc AS (
    SELECT labId, callId, COUNT(DISTINCT JSON_VALUE(data, '$.reason')) AS escalation_count,
      STRING_AGG(DISTINCT JSON_VALUE(data, '$.reason')) AS escalation_reasons
    FROM `grestok-hack.medsense.events` WHERE type = 'escalation_created' GROUP BY labId, callId),
  tokens AS (
    SELECT labId, callId,
      SUM(SAFE_CAST(JSON_VALUE(data, '$.input_text_tokens') AS INT64)) AS input_text_tokens,
      SUM(SAFE_CAST(JSON_VALUE(data, '$.input_audio_tokens') AS INT64)) AS input_audio_tokens,
      SUM(SAFE_CAST(JSON_VALUE(data, '$.output_text_tokens') AS INT64)) AS output_text_tokens,
      SUM(SAFE_CAST(JSON_VALUE(data, '$.output_audio_tokens') AS INT64)) AS output_audio_tokens
    FROM `grestok-hack.medsense.events` WHERE type = 'call_usage' GROUP BY labId, callId)
SELECT
  s.labId, s.callId, s.scheduled_ts, e.ended_ts, e.status, e.duration_s, e.language,
  e.latency_p50_ms, e.latency_p95_ms,
  e.status IN ('completed', 'escalated') AS reached,
  o.actions, o.escalations, o.feedback_score, o.safety_flags,
  x.escalation_count, x.escalation_reasons,
  -- NULL when the outcome event is missing, not FALSE
  IF(e.status = 'completed' AND o.callId IS NOT NULL,
     COALESCE(o.actions, 0) = 0 AND COALESCE(o.escalations, 0) = 0 AND COALESCE(x.escalation_count, 0) = 0,
     NULL) AS no_staff_work,
  t.input_text_tokens, t.input_audio_tokens, t.output_text_tokens, t.output_audio_tokens
FROM scheduled s
LEFT JOIN ended e USING (labId, callId)
LEFT JOIN outcome o USING (labId, callId)
LEFT JOIN esc x USING (labId, callId)
LEFT JOIN tokens t USING (labId, callId);
