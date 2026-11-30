"""Phase 2: one Spark Structured Streaming app on EMR Serverless, three queries.
Q1 Kafka -> BRONZE | Q2 BRONZE -> SILVER (merge, dedup) + QUARANTINE (bad rows + reasons) | Q3 SILVER -> GOLD (1 row/machine/minute) + REDIS
"""
import argparse
import json
import socket
import time

from pyspark.sql import SparkSession, functions as F, types as T

ENVELOPE = T.StructType([T.StructField(n, t) for n, t in [
    ("schema_version", T.StringType()), ("event_id", T.StringType()), ("plant_id", T.StringType()),
    ("shop_id", T.StringType()), ("line_id", T.StringType()), ("equipment_id", T.StringType()),
    ("equipment_type", T.StringType()), ("ts_device", T.StringType()), ("seq", T.LongType()),
    ("payload", T.StringType())]])
MIN_VALID = 30


def kafka_options(bootstrap, topic):
    return {"kafka.bootstrap.servers": bootstrap, "subscribe": topic, "startingOffsets": "earliest",
            "failOnDataLoss": "false", "kafka.security.protocol": "SASL_SSL", "kafka.sasl.mechanism": "AWS_MSK_IAM",
            "kafka.sasl.jaas.config": "software.amazon.msk.auth.iam.IAMLoginModule required;",
            "kafka.sasl.client.callback.handler.class": "software.amazon.msk.auth.iam.IAMClientCallbackHandler",
            "maxOffsetsPerTrigger": "20000"}


def to_bronze(kafka_df):
    return kafka_df.select(F.col("key").cast("string").alias("key"), F.col("value").cast("string").alias("value"),
                           "topic", "partition", "offset", F.col("timestamp").alias("kafka_ts"),
                           F.current_timestamp().alias("ingest_ts"))


def parse(bronze_df):
    from schemas.raw_contract import check_reading

    @F.udf(T.ArrayType(T.StringType()))
    def issues(family, version, payload):
        try:
            reading = json.loads(payload)
        except Exception:
            return ["bad_payload_json"]
        return check_reading(family, reading, version or "raw.v1")

    e = F.from_json("value", ENVELOPE)
    df = bronze_df.select(e.alias("e"), "partition", "offset", "kafka_ts").select("e.*", "partition", "offset", "kafka_ts")
    return (df.withColumn("ts", F.to_timestamp("ts_device"))
              .withColumn("readings", F.from_json("payload", T.MapType(T.StringType(), T.DoubleType())))
              .withColumn("dq_issues", issues("equipment_type", "schema_version", "payload"))
              .withColumn("ingest_ts", F.current_timestamp()))


def silver_columns(df):
    return df.select("event_id", "schema_version", "plant_id", "shop_id", "line_id", "equipment_id",
                     F.col("equipment_type").alias("family"), "ts_device", "ts", "seq", "readings", "ingest_ts")


def quarantine_columns(df):
    return df.select("equipment_id", "equipment_type", "schema_version", "ts_device", "seq", "payload",
                     F.concat_ws(";", "dq_issues").alias("reasons"), "partition", "offset", "ingest_ts")


def channel_minutes(silver_df):
    long = silver_df.select("equipment_id", "family", "ts", F.explode("readings").alias("channel", "value"))
    return (long.groupBy("equipment_id", "family", F.window("ts", "1 minute").alias("w"), "channel")
                .agg(F.count("value").alias("n"), F.avg("value").alias("mean"), F.stddev_pop("value").alias("std"),
                     F.min("value").alias("min"), F.max("value").alias("max"), F.max_by("value", "ts").alias("last"),
                     F.sqrt(F.avg(F.col("value") * F.col("value"))).alias("rms"),
                     (F.kurtosis("value") + F.lit(3.0)).alias("kurt")))


def gold_rows(cm):
    stats = ["mean", "std", "min", "max", "last", "rms", "kurt"]
    ok = cm.select("equipment_id", "family", F.col("w.start").alias("window_start"), "channel", "n",
                   *[F.when(F.col("n") >= MIN_VALID, F.col(s)).alias(s) for s in stats])
    wide = (ok.groupBy("equipment_id", "family", "window_start").pivot("channel")
              .agg(*[F.first(s).alias(s) for s in stats], F.first("n").alias("n")))
    cols = wide.columns
    keep = ["equipment_id", "family", "window_start"]
    for c in cols:
        ch, _, stat = c.rpartition("_")
        if stat in ("mean", "std", "min", "max", "last") and ch not in ("vib_1x", "vib_2x"):
            keep.append(c)
    out = wide.select(*keep,
                      *([F.col("vibration_rms").alias("vib_rms"), F.col("vibration_kurt").alias("vib_kurtosis")]
                        if "vibration_rms" in cols else []),
                      *[F.col(f"{b}_mean") for b in ("vib_1x", "vib_2x") if f"{b}_mean" in cols],
                      F.greatest(*[F.col(c) for c in cols if c.endswith("_n")]).cast("double").alias("n_rows"))
    return out.withColumn("gold_ts", F.current_timestamp())


def delta_exists(spark, p):
    try:
        spark.read.format("delta").load(p).limit(0).collect()
        return True
    except Exception:
        return False


def merge_insert(spark, df, p):
    if not delta_exists(spark, p):
        df.write.format("delta").mode("append").save(p)
        return
    df.createOrReplaceTempView("silver_batch")
    spark.sql(f"""MERGE INTO delta.`{p}` t USING silver_batch s
                  ON t.equipment_id = s.equipment_id AND t.ts_device = s.ts_device AND t.seq = s.seq
                  WHEN NOT MATCHED THEN INSERT *""")


class Redis:
    def __init__(self, host, port=6379):
        self.addr = (host, port)

    def _cmd(self, sock, *args):
        out = f"*{len(args)}\r\n".encode()
        for a in args:
            b = str(a).encode()
            out += f"${len(b)}\r\n".encode() + b + b"\r\n"
        sock.sendall(out)

    def write_cards(self, rows):
        if not rows:
            return 0
        with socket.create_connection(self.addr, timeout=5) as s:
            for r in rows:
                d = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.asDict().items() if v is not None}
                eq, score = d["equipment_id"], int(r["window_start"].timestamp())
                self._cmd(s, "SET", f"pdm:card:{eq}", json.dumps(d))
                self._cmd(s, "ZADD", f"pdm:minutes:{eq}", score, json.dumps(d))
                self._cmd(s, "ZREMRANGEBYRANK", f"pdm:minutes:{eq}", 0, -61)
            time.sleep(0.2)
            s.recv(65536)
        return len(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lake", required=True)
    ap.add_argument("--bootstrap", required=True)
    ap.add_argument("--redis", default="")
    ap.add_argument("--topic", default="raw.v1")
    a = ap.parse_args()
    spark = (SparkSession.builder.appName("pdm-lake-stream")
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.databricks.delta.schema.autoMerge.enabled", "true").getOrCreate())
    lake = f"s3://{a.lake}"
    path = {t: f"{lake}/{t}" for t in ("bronze/raw", "silver/readings", "quarantine/readings", "gold/minutes")}
    ck = lambda q: f"{lake}/_checkpoints/{q}"
    redis = Redis(a.redis) if a.redis else None

    raw = spark.readStream.format("kafka").options(**kafka_options(a.bootstrap, a.topic)).load()
    (to_bronze(raw).writeStream.format("delta").option("checkpointLocation", ck("q1_bronze"))
     .trigger(processingTime="30 seconds").queryName("q1_bronze").start(path["bronze/raw"]))
    print("Q1 started (kafka -> bronze)", flush=True)

    def silver_batch(df, batch_id):
        df = df.persist()
        bad = df.filter(F.size("dq_issues") > 0)
        quarantine_columns(bad).write.format("delta").mode("append").option("mergeSchema", "true").save(path["quarantine/readings"])
        good = silver_columns(df.filter(F.size("dq_issues") == 0)).dropDuplicates(["equipment_id", "ts_device", "seq"])
        merge_insert(spark, good, path["silver/readings"])
        print(f"Q2 batch {batch_id}: silver {good.count()} | quarantine {bad.count()}", flush=True)
        df.unpersist()

    def gold_batch(cm, batch_id):
        g = gold_rows(cm).persist()
        g.write.format("delta").mode("append").option("mergeSchema", "true").save(path["gold/minutes"])
        n = redis.write_cards(g.collect()) if redis else 0
        print(f"Q3 batch {batch_id}: gold rows {g.count()} | redis cards {n}", flush=True)
        g.unpersist()

    started = {"q2": False, "q3": False}
    while True:
        if not started["q2"]:
            try:
                b = spark.readStream.format("delta").load(path["bronze/raw"])
                (parse(b).writeStream.foreachBatch(silver_batch).option("checkpointLocation", ck("q2_silver"))
                 .trigger(processingTime="30 seconds").queryName("q2_silver").start())
                started["q2"] = True
                print("Q2 started (bronze -> silver + quarantine)", flush=True)
            except Exception as e:
                print(f"Q2 waiting for bronze: {str(e)[:120]}", flush=True)
        if started["q2"] and not started["q3"]:
            try:
                s = spark.readStream.format("delta").load(path["silver/readings"]).withWatermark("ts", "3 minutes")
                (channel_minutes(s).writeStream.outputMode("append").foreachBatch(gold_batch)
                 .option("checkpointLocation", ck("q3_gold")).trigger(processingTime="30 seconds")
                 .queryName("q3_gold").start())
                started["q3"] = True
                print("Q3 started (silver -> gold + redis)", flush=True)
            except Exception as e:
                print(f"Q3 waiting for silver: {str(e)[:120]}", flush=True)
        for q in spark.streams.active:
            if q.exception():
                raise q.exception()
        if started["q2"] and started["q3"]:
            break
        time.sleep(30)
    spark.streams.awaitAnyTermination()


if __name__ == "__main__":
    main()
