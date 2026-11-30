"""Phase 2: python -m aws_live.lake_tables register | counts"""
import sys
import time

from aws_live.common import session

S = session()
ACCT = S.client("sts").get_caller_identity()["Account"]
LAKE = f"s3://pdm-lake-{ACCT}"
ath = S.client("athena")
TABLES = {"pdm_bronze.raw": "bronze/raw", "pdm_silver.readings": "silver/readings",
          "pdm_silver.quarantine": "quarantine/readings", "pdm_gold.minutes": "gold/minutes"}


def run(sql):
    q = ath.start_query_execution(QueryString=sql, WorkGroup="primary",
                                  ResultConfiguration={"OutputLocation": f"s3://pdm-athena-{ACCT}/results/"})["QueryExecutionId"]
    while True:
        st = ath.get_query_execution(QueryExecutionId=q)["QueryExecution"]["Status"]
        if st["State"] in ("SUCCEEDED", "FAILED", "CANCELLED"):
            break
        time.sleep(1)
    if st["State"] != "SUCCEEDED":
        return None, st.get("StateChangeReason", st["State"])
    rows = ath.get_query_results(QueryExecutionId=q)["ResultSet"]["Rows"]
    return [[c.get("VarCharValue") for c in r["Data"]] for r in rows], None


def register():
    for t, p in TABLES.items():
        _, err = run(f"CREATE EXTERNAL TABLE IF NOT EXISTS {t} LOCATION '{LAKE}/{p}/' TBLPROPERTIES ('table_type'='DELTA')")
        print(f"{t:24s} {'registered' if not err else 'NOT YET: ' + err[:150]}")


def counts():
    for t in TABLES:
        rows, err = run(f"SELECT count(*) FROM {t}")
        print(f"{t:24s} {rows[1][0] if rows else 'error: ' + err[:120]}")
    rows, err = run("SELECT equipment_id, window_start, n_rows, round(temperature_mean, 2) AS temp, "
                    "round(vib_rms, 3) AS vib_rms FROM pdm_gold.minutes ORDER BY window_start DESC LIMIT 8")
    if rows:
        print("\nlatest Gold minutes:")
        for r in rows:
            print("  " + " | ".join(str(c) for c in r))
    rows, err = run("SELECT reasons, count(*) FROM pdm_silver.quarantine GROUP BY reasons ORDER BY 2 DESC LIMIT 5")
    if rows and len(rows) > 1:
        print("\nquarantine reasons:")
        for r in rows[1:]:
            print(f"  {r[1]:>6} x {r[0]}")


if __name__ == "__main__":
    {"register": register, "counts": counts}[sys.argv[1] if len(sys.argv) > 1 else "counts"]()
