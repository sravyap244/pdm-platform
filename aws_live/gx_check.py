"""Phase 2: python -m aws_live.gx_check   (GX suites from Module 4, run on the Silver Delta table in S3)"""
import pandas as pd
from deltalake import DeltaTable

from aws_live.common import REGION, session
from batch.quality.expectations import ALL_CHANNELS, print_report, validate


def main():
    s = session()
    acct = s.client("sts").get_caller_identity()["Account"]
    c = s.get_credentials().get_frozen_credentials()
    opts = {"AWS_ACCESS_KEY_ID": c.access_key, "AWS_SECRET_ACCESS_KEY": c.secret_key, "AWS_REGION": REGION}
    if c.token:
        opts["AWS_SESSION_TOKEN"] = c.token
    df = DeltaTable(f"s3://pdm-lake-{acct}/silver/readings", storage_options=opts).to_pandas()
    print(f"silver rows read from S3: {len(df):,}")
    readings = df["readings"].map(lambda m: dict(m) if m is not None else {})
    wide = pd.DataFrame(list(readings), index=df.index).reindex(columns=ALL_CHANNELS)
    df = pd.concat([df[["equipment_id", "family", "ts_device", "seq"]], wide], axis=1)
    print_report(validate({fam: g.drop(columns="family") for fam, g in df.groupby("family")}))


if __name__ == "__main__":
    main()
