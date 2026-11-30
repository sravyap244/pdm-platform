"""Phase 2: python -m aws_live.emr_jobs start | status | stop"""
import gzip
import sys

from aws_live.common import REGION, session

S = session()
ACCT = S.client("sts").get_caller_identity()["Account"]
ARTIFACTS, LAKE = f"pdm-artifacts-{ACCT}", f"pdm-lake-{ACCT}"
LOGS = f"s3://{ARTIFACTS}/emr-logs/"
emr, s3 = S.client("emr-serverless"), S.client("s3")
PACKAGES = "org.apache.spark:spark-sql-kafka-0-10_2.12:3.5.2,software.amazon.msk:aws-msk-iam-auth:2.2.0"


def app_id():
    for a in emr.list_applications()["applications"]:
        if a["name"] == "pdm-lake" and a["state"] not in ("TERMINATED",):
            return a["id"]
    raise SystemExit("EMR application pdm-lake not found")


def kafka_bootstrap():
    k = S.client("kafka")
    for c in k.list_clusters_v2()["ClusterInfoList"]:
        if c["ClusterName"] == "pdm-kafka" and c["State"] == "ACTIVE":
            return k.get_bootstrap_brokers(ClusterArn=c["ClusterArn"])["BootstrapBrokerStringSaslIam"]
    raise SystemExit("Kafka pdm-kafka is not ACTIVE")


def redis_host():
    ec = S.client("elasticache")
    n = ec.describe_cache_clusters(CacheClusterId="pdm-redis", ShowCacheNodeInfo=True)["CacheClusters"][0]
    return n["CacheNodes"][0]["Endpoint"]["Address"]


def active_runs(a):
    return [r for r in emr.list_job_runs(applicationId=a)["jobRuns"]
            if r["state"] in ("SUBMITTED", "PENDING", "SCHEDULED", "RUNNING")]


def start():
    a = app_id()
    if active_runs(a):
        print("a job is already running: python -m aws_live.emr_jobs status")
        return
    role = S.client("iam").get_role(RoleName="pdm-emr-job")["Role"]["Arn"]
    params = " ".join([
        f"--py-files s3://{ARTIFACTS}/code/pdm_code_lake.zip",
        "--conf spark.jars=/usr/share/aws/delta/lib/delta-spark.jar,/usr/share/aws/delta/lib/delta-storage.jar",
        f"--conf spark.jars.packages={PACKAGES}",
        "--conf spark.sql.extensions=io.delta.sql.DeltaSparkSessionExtension",
        "--conf spark.sql.catalog.spark_catalog=org.apache.spark.sql.delta.catalog.DeltaCatalog",
        "--conf spark.driver.cores=1 --conf spark.driver.memory=4g",
        "--conf spark.executor.cores=2 --conf spark.executor.memory=4g",
        "--conf spark.dynamicAllocation.enabled=false --conf spark.executor.instances=2",
        "--conf spark.sql.shuffle.partitions=8"])
    r = emr.start_job_run(
        applicationId=a, executionRoleArn=role, name="pdm-lake-stream", mode="STREAMING",
        jobDriver={"sparkSubmit": {"entryPoint": f"s3://{ARTIFACTS}/code/emr_stream.py",
                                   "entryPointArguments": ["--lake", LAKE, "--bootstrap", kafka_bootstrap(),
                                                           "--redis", redis_host()],
                                   "sparkSubmitParameters": params}},
        configurationOverrides={"monitoringConfiguration": {"s3MonitoringConfiguration": {"logUri": LOGS}}})
    print(f"started job run {r['jobRunId']} on application {a} ({REGION}).")
    print("It takes 2-4 minutes to start. Then:  python -m aws_live.emr_jobs status")


def tail(key, n=15):
    try:
        body = s3.get_object(Bucket=ARTIFACTS, Key=key)["Body"].read()
        lines = gzip.decompress(body).decode(errors="replace").splitlines()
        return [l for l in lines if l.strip()][-n:]
    except Exception:
        return ["(no log yet: logs are copied to S3 every few minutes)"]


def status():
    a = app_id()
    runs = emr.list_job_runs(applicationId=a, maxResults=5)["jobRuns"]
    if not runs:
        print("no job runs yet: python -m aws_live.emr_jobs start")
        return
    r = runs[0]
    print(f"job {r['id']}  state {r['state']}  ({r.get('stateDetails', '')[:200]})")
    print("--- Spark driver output (stdout) ---")
    for l in tail(f"emr-logs/applications/{a}/jobs/{r['id']}/SPARK_DRIVER/stdout.gz"):
        print("  " + l)
    print("--- errors (stderr, last lines) ---")
    for l in tail(f"emr-logs/applications/{a}/jobs/{r['id']}/SPARK_DRIVER/stderr.gz", 8):
        print("  " + l[:220])


def stop():
    a = app_id()
    runs = active_runs(a)
    for r in runs:
        emr.cancel_job_run(applicationId=a, jobRunId=r["id"])
        print(f"cancelled {r['id']}")
    if not runs:
        print("no running job")
    try:
        emr.stop_application(applicationId=a)
        print("stopping the EMR application (takes ~1 minute)")
    except Exception as e:
        print(f"application: {str(e)[:120]}")


if __name__ == "__main__":
    {"start": start, "status": status, "stop": stop}[sys.argv[1] if len(sys.argv) > 1 else "status"]()