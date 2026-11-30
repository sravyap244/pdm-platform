-- Was each real failure predicted? A failure counts as DETECTED if a HIGH/CRITICAL alert on that machine came
-- in the 7 days before it AND after the machine's previous repair; lead time = failure time - first such alert.
-- The "after the previous repair" part matters: two failures 6 days apart would otherwise share alerts, and the
-- warnings for the FIRST failure would be counted as a 160-hour lead for the second (we made exactly that
-- mistake first: Lesson 13.4).
CREATE OR REPLACE VIEW pdm_gold.v_failure_detection AS
WITH f AS (
  SELECT failure_id, equipment_id, failure_ts, root_cause,
         LAG(repaired_ts) OVER (PARTITION BY equipment_id ORDER BY failure_ts) AS previous_repair_ts
  FROM pdm_gold.failures)
SELECT f.failure_id,
       f.equipment_id,
       regexp_replace(f.equipment_id, '_[0-9]+$', '')             AS family,
       f.failure_ts,
       f.root_cause,
       MIN(a.prediction_time)                                     AS first_alert_ts,
       CASE WHEN MIN(a.prediction_time) IS NULL THEN 0 ELSE 1 END AS detected,
       date_diff('minute', MIN(a.prediction_time), f.failure_ts) / 60.0 AS lead_time_h
FROM f
LEFT JOIN pdm_gold.v_alerts a
       ON a.equipment_id = f.equipment_id
      AND a.severity IN ('HIGH', 'CRITICAL')
      AND a.prediction_time <  f.failure_ts
      AND a.prediction_time >= f.failure_ts - INTERVAL '7' DAY
      AND (f.previous_repair_ts IS NULL OR a.prediction_time > f.previous_repair_ts)
WHERE f.failure_ts >= (SELECT MIN(prediction_time) FROM pdm_gold.prediction_events) + INTERVAL '7' DAY
GROUP BY f.failure_id, f.equipment_id, f.failure_ts, f.root_cause
