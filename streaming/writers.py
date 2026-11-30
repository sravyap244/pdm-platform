"""Idempotent Delta writes (Rule 7). Writing the same batch twice must give the same table.

merge_insert(): insert rows whose KEY is not in the table yet (Lesson 3.3).
    For facts that never change once measured: Bronze/Silver readings, closed Gold minutes.
merge_upsert(): insert new keys AND overwrite existing ones (Lesson 3.8).
    For rows that can legitimately be recomputed or updated: a Gold minute rebuilt by a backfill
    after late readings arrived, or an SAP work order whose status changed.
"""
from delta.tables import DeltaTable


def _merge(spark, df, path, keys, update):
    df = df.dropDuplicates(keys)                       # a batch can carry the same key twice (at-least-once)
    if not DeltaTable.isDeltaTable(spark, path):
        df.write.format("delta").save(path)            # first write creates the table
        return
    cond = " AND ".join(f"t.{k} = s.{k}" for k in keys)
    m = DeltaTable.forPath(spark, path).alias("t").merge(df.alias("s"), cond)
    if update:
        m = m.whenMatchedUpdateAll()
    m.whenNotMatchedInsertAll().execute()


def merge_insert(spark, df, path, keys):
    _merge(spark, df, path, keys, update=False)


def merge_upsert(spark, df, path, keys):
    _merge(spark, df, path, keys, update=True)
