"""One place to build the Spark session (Delta Lake + UTC), reused by every job."""
from delta import configure_spark_with_delta_pip
from pyspark.sql import SparkSession

KAFKA_PACKAGE = "org.apache.spark:spark-sql-kafka-0-10_2.12:3.5.3"   # lets Spark read Kafka (Lesson 3.4)


def get_spark(app_name, kafka=False):
    builder = (SparkSession.builder.master("local[2]").appName(app_name)
               .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
               .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
               .config("spark.sql.session.timeZone", "UTC")          # all timestamps in UTC
               .config("spark.sql.shuffle.partitions", "4")          # small data locally
               # Lesson 4.6: let MERGE add NEW columns (e.g. vib_1x/vib_2x from raw.v2). Only additive
               # changes pass; a changed column TYPE still fails loudly, which is what we want.
               .config("spark.databricks.delta.schema.autoMerge.enabled", "true"))
    extra = [KAFKA_PACKAGE] if kafka else []
    spark = configure_spark_with_delta_pip(builder, extra_packages=extra).getOrCreate()
    spark.sparkContext.setLogLevel("ERROR")
    return spark
