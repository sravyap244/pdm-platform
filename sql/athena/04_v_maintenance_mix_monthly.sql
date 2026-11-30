-- The business story: work shifting from breakdowns (expensive, unplanned) to predictive orders (planned).
CREATE OR REPLACE VIEW pdm_gold.v_maintenance_mix_monthly AS
SELECT date_trunc('month', malfunction_start)                       AS month,
       regexp_replace(equipment_id, '_[0-9]+$', '')                 AS family,
       SUM(CASE WHEN is_breakdown THEN 1 ELSE 0 END)                AS breakdowns,
       SUM(CASE WHEN is_preventive THEN 1 ELSE 0 END)               AS preventive,
       SUM(CASE WHEN is_predictive THEN 1 ELSE 0 END)               AS predictive,
       SUM(CASE WHEN is_breakdown THEN repair_minutes ELSE 0 END) / 60.0 AS breakdown_repair_h
FROM pdm_silver.work_orders
WHERE NOT is_duplicate_ticket
GROUP BY 1, 2
