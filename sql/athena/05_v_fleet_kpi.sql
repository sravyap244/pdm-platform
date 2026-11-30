-- One row per family for the KPI cards: detection rate, median lead time, precision, alerts per failure.
CREATE OR REPLACE VIEW pdm_gold.v_fleet_kpi AS
WITH d AS (
  SELECT family, COUNT(*) AS failures, SUM(detected) AS detected,
         approx_percentile(lead_time_h, 0.5) AS median_lead_h
  FROM pdm_gold.v_failure_detection GROUP BY family),
a AS (
  SELECT family, COUNT(*) AS alerts,
         SUM(CASE WHEN outcome = 'TRUE' THEN 1 ELSE 0 END) AS true_alerts,
         SUM(CASE WHEN outcome IN ('TRUE', 'FALSE') THEN 1 ELSE 0 END) AS decided
  FROM pdm_gold.v_alerts WHERE severity IN ('HIGH', 'CRITICAL') GROUP BY family)
SELECT d.family, d.failures, d.detected,
       CAST(d.detected AS DOUBLE) / NULLIF(d.failures, 0)  AS detection_rate,
       d.median_lead_h,
       a.alerts,
       CAST(a.true_alerts AS DOUBLE) / NULLIF(a.decided, 0) AS precision,
       CAST(a.alerts AS DOUBLE) / NULLIF(d.failures, 0)     AS alerts_per_failure
FROM d LEFT JOIN a ON a.family = d.family
