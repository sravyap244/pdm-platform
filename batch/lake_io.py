"""Small helpers to read and write Delta tables from pandas with the `deltalake` package (no Spark).

Why two engines in one lake: the streams (millions of rows a day, continuous) need Spark. The daily
label jobs work on a few thousand SAP orders and one machine at a time, which pandas does in seconds
without starting a JVM. Both read and write the same Delta format, so every table is readable by both.
(On AWS the same split is EMR/Glue Spark for streams and big backfills, small jobs on ECS or Lambda.)
"""
import os

import pandas as pd
import pyarrow as pa
from deltalake import DeltaTable, write_deltalake


def exists(path):
    return os.path.exists(os.path.join(path, "_delta_log"))


def read(path, columns=None, filters=None):
    df = DeltaTable(path).to_pandas(columns=columns, filters=filters)
    if "features" in df.columns:                               # map<string,double> comes back as pairs
        df["features"] = df["features"].map(lambda kv: dict(kv) if kv is not None else {})
    return df


def overwrite(path, df, partition_by=None):
    write_deltalake(path, pa.Table.from_pandas(df, preserve_index=False), mode="overwrite",
                    partition_by=partition_by, schema_mode="overwrite")


def merge(path, df, keys, update=False):
    """Idempotent write (Rule 7): insert new keys; with update=True also overwrite existing keys."""
    table = pa.Table.from_pandas(df.drop_duplicates(keys), preserve_index=False)
    if not exists(path):
        write_deltalake(path, table)
        return
    m = DeltaTable(path).merge(table, " AND ".join(f"t.{k} = s.{k}" for k in keys),
                               source_alias="s", target_alias="t")
    if update:
        m = m.when_matched_update_all()
    m.when_not_matched_insert_all().execute()
