"""Lesson 3.2: run the Silver transforms on the Kafka sample (+ 3 deliberately broken rows) and check:
  1. the schema we get
  2. PARITY: Spark flags == Python raw_contract.check_reading() flags, on every row (Rule 2)
  3. experiment: WIDE (1 row per reading) vs LONG (1 row per channel value)
"""
import json

from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from schemas.raw_contract import check_reading
from streaming.silver_transforms import BRONZE_SCHEMA, to_silver

SAMPLE = "data/samples/bronze_sample.jsonl"

spark = (SparkSession.builder.master("local[2]").appName("silver-sample")
         .config("spark.sql.session.timeZone", "UTC").getOrCreate())
spark.sparkContext.setLogLevel("ERROR")

bronze = spark.read.schema(BRONZE_SCHEMA).json(SAMPLE)

# the same 3 broken readings as scripts/check_contract.py (Lesson 1.4)
base = json.loads(open(SAMPLE).readline())
bad = []
for i, (fam, payload) in enumerate([
        ("pump", {"temperature": 999.0, "vibration": 2.0, "pressure": 4.0, "motor_current": 12.0, "rpm": 1450.0}),
        ("pump", {"temperature": 55.0, "vibration": 2.0, "pressure": 4.0, "motor_current": 12.0}),
        ("toaster", {"temperature": 55.0})]):
    bad.append({**base, "equipment_type": fam, "equipment_id": f"bad_{i}", "payload": json.dumps(payload)})
bronze = bronze.unionByName(spark.createDataFrame(bad, schema=BRONZE_SCHEMA))

silver = to_silver(bronze).cache()
print("\n1) SILVER SCHEMA")
silver.printSchema()
silver.filter("equipment_id = 'pump_007'").select(
    "equipment_id", "ts_device", "seq", "temperature", "vibration", "rpm", "belt_speed", "dq_issues"
).orderBy("seq").show(3, truncate=False)

print("2) PARITY CHECK (Spark vs Python contract)")
rows = bronze.join(silver.select("event_id", "equipment_id", "dq_issues"), ["event_id", "equipment_id"]).collect()
mismatch = [r for r in rows
            if set(r.dq_issues) != set(check_reading(r.equipment_type, json.loads(r.payload), r.schema_version))]
print(f"rows checked {len(rows)} | mismatches {len(mismatch)}")
silver.filter(F.size("dq_issues") > 0).select("equipment_id", "dq_issues").show(truncate=False)

print("3) WIDE vs LONG")
long = (silver.select("equipment_id", "ts_device",
                      F.explode(F.map_from_arrays(
                          F.array(*[F.lit(c) for c in
                                    ["temperature", "vibration", "pressure", "motor_current", "rpm",
                                     "load", "belt_speed"]]),
                          F.array("temperature", "vibration", "pressure", "motor_current", "rpm",
                                  "load", "belt_speed"))).alias("channel", "value"))
        .filter("value IS NOT NULL"))
print(f"wide rows {silver.count()} | long rows {long.count()}")
spark.stop()
