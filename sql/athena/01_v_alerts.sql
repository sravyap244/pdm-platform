-- Lesson 12.4: one row per alert, with what happened afterwards. The fact table of the Power BI model.
-- Athena reads the Delta tables registered in the Glue catalog (database pdm_gold / pdm_silver).
CREATE OR REPLACE VIEW pdm_gold.v_alerts AS
SELECT e.alert_id,
       e.equipment_id,
       regexp_replace(e.equipment_id, '_[0-9]+$', '')            AS family,
       p.plant_id,
       e.severity,
       e.rule_id,
       e.prediction_time,
       CAST(e.prediction_time AS DATE)                            AS alert_date,
       e.anomaly_score,
       e.rul_p10,
       e.model_versions,
       e.rules_version,
       e.feedback,
       COALESCE(o.outcome, 'PENDING')                             AS outcome
FROM pdm_gold.prediction_events e
LEFT JOIN pdm_gold.outcomes o ON o.alert_id = e.alert_id
LEFT JOIN (SELECT DISTINCT equipment_id, plant_id FROM pdm_silver.work_orders) p ON p.equipment_id = e.equipment_id
