"""Lesson 12.4: test the Athena views locally and export what Power BI reads.

On AWS, Power BI connects to Athena (ODBC connector) and imports the views in sql/athena/. Here, the same SQL
runs in DuckDB (an in-process SQL engine) over the local Delta tables, so the views are TESTED before they
ever reach Athena, and Power BI Desktop on your laptop can load the results as CSV files:
  data/bi/v_alerts.csv, v_alert_precision_weekly.csv, v_failure_detection.csv, v_maintenance_mix_monthly.csv,
  v_fleet_kpi.csv
Dialect: the views use functions both engines know; the one difference (approx_percentile, Trino only) is
swapped for DuckDB's quantile_cont here.
Run:  python -m scripts.bi_extract        (after the serving demo + the outcomes job of Module 11)
"""
from pathlib import Path

import duckdb

from batch import lake_io

TABLES = {"pdm_gold.prediction_events": "data/lake/gold/prediction_events",
          "pdm_gold.outcomes": "data/lake/gold/labels/outcomes",
          "pdm_gold.failures": "data/lake/gold/labels/failures",
          "pdm_silver.work_orders": "data/lake/silver/work_orders"}
OUT = Path("data/bi")


def main():
    con = duckdb.connect()
    con.execute("CREATE SCHEMA pdm_gold; CREATE SCHEMA pdm_silver;")
    for name, path in TABLES.items():
        if not lake_io.exists(path):
            raise SystemExit(f"{path} missing: run the serving demo and build_prediction_outcomes first (Module 11)")
        df = lake_io.read(path)
        con.register("tmp_df", df)
        con.execute(f"CREATE TABLE {name} AS SELECT * FROM tmp_df")
        con.unregister("tmp_df")
    OUT.mkdir(parents=True, exist_ok=True)
    for sql_file in sorted(Path("sql/athena").glob("*.sql")):
        sql = sql_file.read_text().replace("approx_percentile(", "quantile_cont(")
        con.execute(sql)
        view = sql.split("VIEW ")[1].split()[0]
        df = con.execute(f"SELECT * FROM {view}").df()
        df.to_csv(OUT / f"{view.split('.')[1]}.csv", index=False)
        print(f"{view:36s} {len(df):5d} rows -> {OUT / (view.split('.')[1] + '.csv')}")
    print("\nfleet KPIs:")
    print(con.execute("SELECT * FROM pdm_gold.v_fleet_kpi ORDER BY family").df().round(2).to_string(index=False))


if __name__ == "__main__":
    main()
