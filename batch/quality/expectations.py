"""Lesson 4.7: Great Expectations suites, one per machine family, GENERATED from the raw contract.

Great Expectations (GX) = a library of named, reusable checks ("expectations") that produce a readable
report. Why a library instead of our own if-statements:
  - every check has a name, a threshold and a result anyone can read (data docs / JSON)
  - the same suite runs in CI (Module 12), in the daily batch, and before training (Module 7)
Why GENERATED from schemas/raw_contract.py: one source of truth (Rule 1 + Rule 2). Add a channel to the
contract and every suite updates; nobody maintains a second list by hand.

Per family suite (on Silver rows):
  - identity columns never null: equipment_id, ts_device, seq
  - each REQUIRED channel: not null       (mostly 99%: short sensor dropouts are tolerated, Lesson 4.2)
  - each REQUIRED channel: within its physical limits (mostly 99.9%: rare sensor faults, Lesson 4.3)
  - channels the family does NOT have: always null (a wrong mapping would fill them)
  - (equipment_id, ts_device, seq) unique (Lesson 4.4)
"mostly" = the share of rows that must pass. 100% would fail the whole day for one glitch; the
thresholds say how much imperfection we accept before someone must look.

Run:  python -m batch.quality.expectations 2026-11-24
"""
import os
import sys

os.environ.setdefault("GX_ANALYTICS_ENABLED", "False")     # don't send usage stats to GX's servers
import great_expectations as gx  # noqa: E402

from schemas.raw_contract import CHANNELS, FAMILY_CHANNELS

NOT_NULL_MOSTLY = 0.99
IN_RANGE_MOSTLY = 0.999
ALL_CHANNELS = sorted({c for chans in FAMILY_CHANNELS.values() for c in chans})


def build_suite(family):
    E = gx.expectations
    suite = gx.ExpectationSuite(name=f"silver_{family}")
    for col in ("equipment_id", "ts_device", "seq"):
        suite.add_expectation(E.ExpectColumnValuesToNotBeNull(column=col))
    for ch in FAMILY_CHANNELS[family]:
        suite.add_expectation(E.ExpectColumnValuesToNotBeNull(column=ch, mostly=NOT_NULL_MOSTLY))
        suite.add_expectation(E.ExpectColumnValuesToBeBetween(
            column=ch, min_value=CHANNELS[ch]["min"], max_value=CHANNELS[ch]["max"], mostly=IN_RANGE_MOSTLY))
    for ch in ALL_CHANNELS:
        if ch not in FAMILY_CHANNELS[family]:
            suite.add_expectation(E.ExpectColumnValuesToBeNull(column=ch))
    suite.add_expectation(E.ExpectCompoundColumnsToBeUnique(column_list=["equipment_id", "ts_device", "seq"]))
    return suite


def validate(pdf_by_family):
    """pdf_by_family: {family: pandas DataFrame of Silver rows}. Returns {family: (success, failed checks)}."""
    context = gx.get_context(mode="ephemeral")
    source = context.data_sources.add_pandas("silver")
    results = {}
    for family, pdf in pdf_by_family.items():
        batch_def = source.add_dataframe_asset(name=family).add_batch_definition_whole_dataframe("day")
        result = batch_def.get_batch(batch_parameters={"dataframe": pdf}).validate(build_suite(family))
        failed = []
        for r in result.results:
            if not r.success:
                cfg = r.expectation_config
                col = cfg.kwargs.get("column") or cfg.kwargs.get("column_list")
                failed.append(f"{cfg.type}({col}): {r.result.get('unexpected_percent', 0):.2f}% bad")
        results[family] = (result.success, failed)
    return results


def print_report(results):
    for family, (ok, failed) in results.items():
        print(f"{family:20s} {'PASS' if ok else 'FAIL'}")
        for f in failed:
            print(f"    - {f}")


if __name__ == "__main__":
    from pyspark.sql import functions as F

    from streaming.spark_session import get_spark
    day = sys.argv[1]
    spark = get_spark("gx-silver")
    silver = (spark.read.format("delta").load("data/lake/silver/telemetry").filter(F.col("event_date") == day)
              .select("equipment_id", "equipment_type", "ts_device", "seq", *ALL_CHANNELS))
    families = [r.equipment_type for r in silver.select("equipment_type").distinct().collect()]
    print_report(validate({f: silver.filter(F.col("equipment_type") == f).drop("equipment_type").toPandas()
                           for f in families if f in FAMILY_CHANNELS}))
    spark.stop()
