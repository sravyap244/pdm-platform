"""Lesson 3.2: Bronze -> Silver transforms (pure functions: DataFrame in, DataFrame out).

Silver = the payload unpacked into typed columns + timestamps parsed + contract problems FLAGGED.
We only FLAG problems here. WHAT to do with them (drop / NULL / keep) is decided by experiment
in Module 4 (X5, X7), so Silver keeps the raw value and a list of issues.

Rule 2 (no skew): the limits and channel lists come from schemas/raw_contract.py, the SAME file
the Python check uses. One source of truth, used by both.
"""
from pyspark.sql import functions as F
from pyspark.sql import types as T

from schemas.raw_contract import CHANNELS, FAMILY_CHANNELS, OPTIONAL_CHANNELS, SUPPORTED_VERSIONS

# Bronze = the envelope exactly as received (+ where it came from in Kafka). Declared, not guessed.
BRONZE_SCHEMA = T.StructType([
    T.StructField("schema_version", T.StringType()),
    T.StructField("event_id", T.StringType()),
    T.StructField("plant_id", T.StringType()),
    T.StructField("shop_id", T.StringType()),
    T.StructField("line_id", T.StringType()),
    T.StructField("equipment_id", T.StringType()),
    T.StructField("equipment_type", T.StringType()),
    T.StructField("ts_device", T.StringType()),
    T.StructField("seq", T.LongType()),
    T.StructField("payload", T.StringType()),
    T.StructField("ts_iot_core", T.StringType()),
    T.StructField("kafka_partition", T.IntegerType()),
    T.StructField("kafka_offset", T.LongType()),
])

# A map (channel -> value) keeps ANY key that was sent, so we can spot missing / unexpected channels.
PAYLOAD_SCHEMA = T.MapType(T.StringType(), T.DoubleType())


def parse(bronze):
    """Unpack the payload and parse the timestamps (still one row per reading)."""
    return (bronze
            .withColumn("p", F.from_json("payload", PAYLOAD_SCHEMA))
            .withColumn("ts_device", F.to_timestamp("ts_device"))
            .withColumn("ts_iot_core", F.to_timestamp("ts_iot_core")))


def contract_issues(df):
    """Same rules as raw_contract.check_reading(), written in Spark. Adds dq_issues: array<string>.
    Lesson 4.6: the allowed channels depend on the message's schema_version (raw.v1 / raw.v2)."""
    req_map = F.create_map(*[x for fam, chans in FAMILY_CHANNELS.items()
                             for x in (F.lit(fam), F.array(*[F.lit(c) for c in chans]))])
    allowed_map = F.create_map(*[x for ver, fams in OPTIONAL_CHANNELS.items() for fam in FAMILY_CHANNELS
                                 for x in (F.lit(f"{ver}|{fam}"),
                                           F.array(*[F.lit(c) for c in FAMILY_CHANNELS[fam] + fams[fam]]))])
    required = F.element_at(req_map, F.col("equipment_type"))
    allowed = F.element_at(allowed_map, F.concat_ws("|", "schema_version", "equipment_type"))
    sent = F.map_keys("p")
    missing = F.transform(F.array_except(required, sent), lambda c: F.concat(F.lit("missing:"), c))
    unexpected = F.transform(F.array_except(sent, allowed), lambda c: F.concat(F.lit("unexpected:"), c))
    out_of_range = F.array_compact(F.array(*[
        F.when(~F.col("p")[ch].between(lim["min"], lim["max"]),
               F.concat(F.lit(f"out_of_range:{ch}="), F.col("p")[ch].cast("string")))
        for ch, lim in CHANNELS.items()]))
    issues = (F.when(~F.col("schema_version").isin(list(SUPPORTED_VERSIONS)),
                     F.array(F.concat(F.lit("unknown_version:"), F.col("schema_version"))))
               .when(~F.col("equipment_type").isin(list(FAMILY_CHANNELS)),
                     F.array(F.concat(F.lit("unknown_family:"), F.col("equipment_type"))))
               .otherwise(F.concat(missing, unexpected, out_of_range)))
    return df.withColumn("dq_issues", issues)


def to_silver(bronze):
    """Bronze -> Silver: one typed row per reading, one column per channel (wide)."""
    df = contract_issues(parse(bronze))
    channel_cols = [F.col("p")[ch].alias(ch) for ch in CHANNELS]
    return df.select(
        "equipment_id", "equipment_type", "plant_id", "shop_id", "line_id",
        "ts_device", "ts_iot_core", "seq", "event_id", "schema_version",
        *channel_cols,
        "dq_issues",
        F.to_date("ts_device").alias("event_date"),          # for partitioning the table later
        "kafka_partition", "kafka_offset",
    )
