-- Precision in production, per week and family: TRUE / (TRUE + FALSE). INCONCLUSIVE and PENDING are left out
-- of the ratio but shown, because a rising INCONCLUSIVE share is a close-code problem (Module 5).
CREATE OR REPLACE VIEW pdm_gold.v_alert_precision_weekly AS
SELECT date_trunc('week', prediction_time)                        AS week,
       family,
       COUNT(*)                                                   AS alerts,
       SUM(CASE WHEN outcome = 'TRUE' THEN 1 ELSE 0 END)          AS true_alerts,
       SUM(CASE WHEN outcome = 'FALSE' THEN 1 ELSE 0 END)         AS false_alerts,
       SUM(CASE WHEN outcome = 'INCONCLUSIVE' THEN 1 ELSE 0 END)  AS inconclusive,
       SUM(CASE WHEN outcome = 'PENDING' THEN 1 ELSE 0 END)       AS pending,
       CAST(SUM(CASE WHEN outcome = 'TRUE' THEN 1 ELSE 0 END) AS DOUBLE)
         / NULLIF(SUM(CASE WHEN outcome IN ('TRUE', 'FALSE') THEN 1 ELSE 0 END), 0) AS precision
FROM pdm_gold.v_alerts
WHERE severity IN ('HIGH', 'CRITICAL')
GROUP BY 1, 2
