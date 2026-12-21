"""The Spark runner scripts (producer/spark_dataproc/runner/) with stub `python`, `gcloud` and `curl`."""
import json
import os
import subprocess
import sys

import pytest

from conftest import REPO_ROOT

RUNNER = REPO_ROOT / "producer" / "spark_dataproc" / "runner"
OL_JARS = ("1.32.0:openlineage-spark_2.12-1.32.0.jar:transports-gcs-1.32.0.jar;"
           "1.55.0:openlineage-spark_2.12-1.55.0.jar:transports-gcs-1.55.0.jar")


@pytest.fixture
def stubs(tmp_path):
    """Stub commands on PATH; returns (run, recorded). STUB_RUNNER=crash makes run-scenarios fail without status.json,
    STUB_GCS_HAS lists the gs:// objects that exist, curl fails (like a 404) for URLs containing STUB_MAVEN_MISSING."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls.jsonl"
    record = f"""python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "$(basename "$0")" "$@" >> {calls}"""
    (bin_dir / "python").write_text(f"""#!/bin/bash
{record}
if [[ "$2" == run-scenarios ]]; then
  [[ "${{STUB_RUNNER:-}}" == crash ]] && exit 1
  logs=""; while [[ $# -gt 0 ]]; do [[ "$1" == --logs-directory ]] && logs="$2"; shift; done
  echo '[{{"scenario": "bigquery", "state": "DONE", "job_id": "j1"}}]' > "$logs/status.json"
  echo "driver output" > "$logs/bigquery.log"
fi
exit 0
""")
    (bin_dir / "gcloud").write_text(f"""#!/bin/bash
{record}
if [[ "$1 $2" == "storage ls" ]]; then [[ " ${{STUB_GCS_HAS:-}} " == *" $3 "* ]]; exit; fi
exit 0
""")
    (bin_dir / "curl").write_text(f"""#!/bin/bash
{record}
for url in "$@"; do [[ -n "${{STUB_MAVEN_MISSING:-}}" && "$url" == *"$STUB_MAVEN_MISSING"* ]] && exit 22; done
while [[ $# -gt 0 ]]; do [[ "$1" == -o ]] && touch "$2"; shift; done
""")
    for stub in bin_dir.iterdir():
        stub.chmod(0o755)

    def run(script, *args, env=None):
        full_env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", **(env or {})}
        for name in ("GITHUB_ACTIONS", "POSTGRESQL_USER", "POSTGRESQL_PASSWORD"):
            full_env.pop(name, None)
        full_env.update(env or {})
        return subprocess.run(["bash", str(RUNNER / script), *args], env=full_env, capture_output=True, text=True)

    def recorded(command=None):
        lines = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
        return [c for c in lines if command is None or c[0] == command]

    return run, recorded


def option(argv, name):
    return argv[argv.index(name) + 1]


def metadata(create):
    return dict(item.split("=", 1) for item in option(create, "--metadata").split(","))


def test_create_cluster_for_2_3(stubs):
    """Image and Spark version from generated-files/dataproc_versions.json, jars from cluster.json."""
    run, recorded = stubs
    result = run("create_cluster.sh", "--dataproc-version", "2.3", "--cluster-name", "c1", "--openlineage-jars", OL_JARS,
                 env={"STUB_GCS_HAS": "gs://open-lineage-e2e/jars/spark-3.5-bigquery-0.42.0.jar"})
    assert result.returncode == 0, result.stderr

    assert recorded("curl") == []  # the connector is already staged
    [create] = recorded("python")
    assert create[2] == "create-cluster"
    assert option(create, "--dataproc-image-version") == "2.3-debian12"
    assert option(create, "--master-machine-type") == "n1-standard-4"
    assert metadata(create) == {
        "SPARK_BQ_CONNECTOR_URL": "gs://open-lineage-e2e/jars/spark-3.5-bigquery-0.42.0.jar",
        "JARS": ";".join([
            "gs://open-lineage-e2e/jars/spark-3.5-bigquery-0.42.0.jar",
            "gs://open-lineage-e2e/jars/postgresql-42.5.6.jar",
            "gs://spark-lib/spanner/spark-3.1-spanner-1.1.0.jar",
            "gs://open-lineage-e2e/jars/spark-bigtable_2.12-0.5.0-SNAPSHOT.jar",
            "gs://open-lineage-e2e/jars/delta-spark_2.12-3.3.1.jar",
            "gs://open-lineage-e2e/jars/delta-storage-3.3.1.jar",
            "gs://open-lineage-e2e/jars/iceberg-spark-runtime-3.5_2.12-1.10.0.jar",
            "gs://open-lineage-e2e/jars/iceberg-gcp-bundle-1.10.0.jar",
            "gs://open-lineage-e2e/jars/iceberg-bigquery-1.10.0.jar",
        ]),
        "JARS_TARGET_DIR": "/usr/lib/spark/jars",
        "MASTER_JARS": "/opt/openlineage/1.32.0=gs://open-lineage-e2e/jars/openlineage-spark_2.12-1.32.0.jar;"
                       "/opt/openlineage/1.55.0=gs://open-lineage-e2e/jars/openlineage-spark_2.12-1.55.0.jar",
        "enable-cloud-sql-hive-metastore": "false",
        "additional-cloud-sql-instances": "gcp-open-lineage-testing:us-central1:open-lineage-e2e=tcp:3307",
    }
    scripts = "gs://open-lineage-e2e/scripts/c1"
    assert option(create, "--initialization-actions") == f"{scripts}/install_jars.sh,{scripts}/cloud_sql_proxy.sh"
    gcloud = recorded("gcloud")
    assert ["gcloud", "storage", "cp", str(REPO_ROOT / "dev/dataproc/install_jars.sh"), f"{scripts}/install_jars.sh"] in gcloud
    assert gcloud[-1] == ["gcloud", "storage", "rm", "-r", scripts]  # removed once the cluster is created


def test_create_cluster_for_3_0_uses_dataproc_components_and_maven_jars(stubs):
    """3.0 (Spark 4.1, Scala 2.13): Delta and Iceberg from Dataproc's optional components, the Iceberg BigQuery catalog
    staged from Maven Central like the connector."""
    run, recorded = stubs
    result = run("create_cluster.sh", "--dataproc-version", "3.0", "--cluster-name", "c1", "--openlineage-jars", OL_JARS,
                 env={"STUB_GCS_HAS": "gs://open-lineage-e2e/jars/spark-4.1-bigquery-0.46.2.jar"})
    assert result.returncode == 0, result.stderr

    assert [c[-1] for c in recorded("curl")] == [
        "https://repo1.maven.org/maven2/org/apache/iceberg/iceberg-gcp-bundle/1.11.0/iceberg-gcp-bundle-1.11.0.jar",
        "https://repo1.maven.org/maven2/org/apache/iceberg/iceberg-bigquery/1.11.0/iceberg-bigquery-1.11.0.jar"]
    [create] = recorded("python")
    assert option(create, "--dataproc-image-version") == "3.0-debian13"
    assert option(create, "--optional-components") == "DELTA,ICEBERG"
    assert metadata(create)["JARS"].split(";") == [
        "gs://open-lineage-e2e/jars/spark-4.1-bigquery-0.46.2.jar",
        "gs://open-lineage-e2e/jars/postgresql-42.5.6.jar",
        "gs://spark-lib/spanner/spark-4.1-spanner-1.6.0.jar",
        "gs://open-lineage-e2e/jars/iceberg-gcp-bundle-1.11.0.jar",
        "gs://open-lineage-e2e/jars/iceberg-bigquery-1.11.0.jar"]
    assert "--cluster-properties" not in create


def test_create_cluster_for_4_0_keeps_spark_catalog_the_default(stubs):
    """4.0's ICEBERG component makes BigLake's Iceberg REST catalog the default; the Delta scenario's tables are in
    spark_catalog."""
    run, recorded = stubs
    result = run("create_cluster.sh", "--dataproc-version", "4.0", "--cluster-name", "c1", "--openlineage-jars", OL_JARS)
    assert result.returncode == 0, result.stderr
    [create] = recorded("python")
    assert option(create, "--cluster-properties") == "^#^spark:spark.sql.defaultCatalog=spark_catalog"


def test_create_cluster_fails_when_a_maven_jar_is_missing(stubs):
    run, recorded = stubs
    result = run("create_cluster.sh", "--dataproc-version", "3.0", "--cluster-name", "c1", "--openlineage-jars", OL_JARS,
                 env={"STUB_GCS_HAS": "gs://open-lineage-e2e/jars/spark-4.1-bigquery-0.46.2.jar",
                      "STUB_MAVEN_MISSING": "iceberg-bigquery"})
    assert result.returncode != 0
    assert "org.apache.iceberg:iceberg-bigquery:1.11.0 is not on Maven Central" in result.stderr
    assert recorded("python") == []


def test_create_cluster_stages_the_connector_missing_from_gcs(stubs):
    run, recorded = stubs
    result = run("create_cluster.sh", "--dataproc-version", "2.3", "--cluster-name", "c1", "--openlineage-jars", OL_JARS,
                 "--bucket", "mine")
    assert result.returncode == 0, result.stderr

    [curl] = recorded("curl")
    assert curl[-1] == ("https://repo1.maven.org/maven2/com/google/cloud/spark/spark-3.5-bigquery/0.42.0/"
                        "spark-3.5-bigquery-0.42.0.jar")
    [create] = recorded("python")
    jars = metadata(create)["JARS"].split(";")
    assert jars[0] == "gs://mine/jars/spark-3.5-bigquery-0.42.0.jar"
    assert metadata(create)["SPARK_BQ_CONNECTOR_URL"] == "gs://mine/jars/spark-3.5-bigquery-0.42.0.jar"
    assert metadata(create)["MASTER_JARS"].startswith("/opt/openlineage/1.32.0=gs://mine/jars/")


def test_create_cluster_sets_no_properties_for_versions_without_them(stubs):
    run, recorded = stubs
    result = run("create_cluster.sh", "--dataproc-version", "2.3", "--cluster-name", "c1", "--openlineage-jars", OL_JARS)
    assert result.returncode == 0, result.stderr

    [create] = recorded("python")
    assert "--cluster-properties" not in create
    assert "--optional-components" not in create


@pytest.mark.parametrize("args, message", [
    (["--dataproc-version", "9.9", "--openlineage-jars", OL_JARS], "Dataproc 9.9 is not in"),
    (["--dataproc-version", "2.3", "--openlineage-jars", "1.55.0"], "Bad --openlineage-jars entry"),
])
def test_create_cluster_rejects_bad_input(stubs, args, message):
    run, recorded = stubs
    result = run("create_cluster.sh", "--cluster-name", "c1", *args,
                 env={"STUB_GCS_HAS": "gs://open-lineage-e2e/jars/spark-3.5-bigquery-0.42.0.jar"})
    assert result.returncode != 0
    assert message in result.stderr
    assert recorded("python") == []


RUN_ARGS = ["--cluster-name", "c1", "--dataproc-version", "2.3", "--ol-release", "1.55.0", "--scenarios", "bigquery;hive",
            "--openlineage-jars", OL_JARS, "--run-key", "123-1"]


def test_run_scenarios_runs_one_openlineage_version(stubs, tmp_path):
    run, recorded = stubs
    logs = tmp_path / "logs"
    result = run("run_scenarios.sh", *RUN_ARGS, "--logs-dir", str(logs),
                 env={"POSTGRESQL_USER": "u", "POSTGRESQL_PASSWORD": "p"})
    assert result.returncode == 0, result.stderr

    [job] = recorded("python")
    assert job[2] == "run-scenarios"
    assert option(job, "--scenarios") == "bigquery;hive"
    assert option(job, "--scenarios-dir") == str(REPO_ROOT / "producer/spark_dataproc/scenarios")
    assert option(job, "--openlineage-jars-dir") == "/opt/openlineage/1.55.0"
    assert option(job, "--jars") == "gs://open-lineage-e2e/jars/transports-gcs-1.55.0.jar"
    assert option(job, "--events-prefix") == "events/123-1/2.3/1.55.0"
    assert option(job, "--max-concurrency") == "3"
    assert "--output-directory" not in job
    assert option(job, "--spark-properties").split(",") == [
        "spark.scenario.suffix=23-1550", "spark.driver.POSTGRESQL_USER=u", "spark.driver.POSTGRESQL_PASSWORD=p"]
    assert ["gcloud", "storage", "cp", "-r", f"{logs}/*", "gs://open-lineage-e2e/logs/123-1/2.3/1.55.0/"] in recorded("gcloud")
    assert json.loads((logs / "status.json").read_text())[0]["state"] == "DONE"


def test_run_scenarios_downloads_events_for_local_runs(stubs, tmp_path):
    run, recorded = stubs
    events = tmp_path / "events"
    (events / "bigquery").mkdir(parents=True)
    (events / "bigquery" / "stale.json").write_text("{}")  # from an earlier run into the same directory
    result = run("run_scenarios.sh", *RUN_ARGS, "--logs-dir", str(tmp_path / "logs"), "--events-dir", str(events),
                 "--scenario-suffix", "me-351-1550")
    assert result.returncode == 0, result.stderr

    [job] = recorded("python")
    assert option(job, "--output-directory") == str(events)
    assert option(job, "--spark-properties") == "spark.scenario.suffix=me-351-1550"
    assert not (events / "bigquery" / "stale.json").exists()
    assert json.loads((events / "status.json").read_text()) == [{"scenario": "bigquery", "state": "DONE", "job_id": "j1"}]


def test_run_scenarios_records_runner_failed_when_the_runner_crashes(stubs, tmp_path):
    run, _ = stubs
    logs = tmp_path / "logs"
    (logs).mkdir()
    (logs / "status.json").write_text("[]")  # from an earlier run, must not count as this run's status
    result = run("run_scenarios.sh", *RUN_ARGS, "--logs-dir", str(logs), env={"STUB_RUNNER": "crash"})
    assert result.returncode == 0, result.stderr
    assert json.loads((logs / "status.json").read_text()) == [
        {"scenario": "bigquery", "state": "RUNNER_FAILED", "job_id": ""},
        {"scenario": "hive", "state": "RUNNER_FAILED", "job_id": ""},
    ]


def test_run_scenarios_needs_the_transport_of_the_version(stubs, tmp_path):
    run, recorded = stubs
    args = [a if a != "1.55.0" else "1.99.0" for a in RUN_ARGS]
    result = run("run_scenarios.sh", *args, "--logs-dir", str(tmp_path / "logs"))
    assert result.returncode != 0
    assert "No GCS transport jar for 1.99.0" in result.stderr
    assert recorded("python") == []


# ---------- stage_openlineage_jars.sh ----------

def test_stage_uploads_released_jars_missing_from_gcs(stubs):
    run, recorded = stubs
    result = run("stage_openlineage_jars.sh", "1.56.0")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "1.56.0:openlineage-spark_2.12-1.56.0.jar:transports-gcs-1.56.0.jar"
    uploads = [c[-1] for c in recorded("gcloud") if c[1:3] == ["storage", "cp"]]
    assert uploads == ["gs://open-lineage-e2e/jars/openlineage-spark_2.12-1.56.0.jar",
                       "gs://open-lineage-e2e/jars/transports-gcs-1.56.0.jar"]


def test_stage_takes_the_spark_jar_of_the_scala_version(stubs):
    run, recorded = stubs
    result = run("stage_openlineage_jars.sh", "--scala", "2.13", "1.56.0")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "1.56.0:openlineage-spark_2.13-1.56.0.jar:transports-gcs-1.56.0.jar"


@pytest.mark.parametrize("missing", ["openlineage-spark_2.12-1.56.0.jar", "transports-gcs-1.56.0.jar"])
def test_stage_fails_when_a_jar_is_not_on_maven(stubs, missing):
    """Release check 49359674941: the 1.56.0 Spark jar wasn't on Maven yet, staging passed anyway and every
    cluster's init action failed on the missing jar."""
    run, recorded = stubs
    result = run("stage_openlineage_jars.sh", "1.32.0", "1.56.0", env={
        "STUB_GCS_HAS": "gs://open-lineage-e2e/jars/openlineage-spark_2.12-1.32.0.jar "
                        "gs://open-lineage-e2e/jars/transports-gcs-1.32.0.jar",
        "STUB_MAVEN_MISSING": missing})
    assert result.returncode != 0
    assert result.stdout == ""
    assert f"{missing} could not be downloaded" in result.stderr
    assert not any(c[-1].endswith(missing) for c in recorded("gcloud") if c[1:3] == ["storage", "cp"])


def test_stage_snapshots_uploads_the_snapshot_jars_for_every_version(stubs, tmp_path):
    """--snapshots: dev/dataproc/get_openlineage_jars.py spark --snapshot (python3 stubbed to write the two jars)."""
    run, recorded = stubs
    py_dir = tmp_path / "py"
    py_dir.mkdir()
    (py_dir / "python3").write_text(f"""#!/bin/bash
[[ "$1" != *get_openlineage_jars.py ]] && exec {sys.executable} "$@"  # e.g. the stubs recording their calls
echo "$*" >> "$PY_CALLS"
path=""; while [[ $# -gt 0 ]]; do [[ "$1" == --path ]] && path="$2"; shift; done
mkdir -p "$path"; touch "$path/openlineage-spark_2.12-1.57.0-SNAPSHOT.jar" "$path/transports-gcs-1.57.0-SNAPSHOT.jar"
""")
    (py_dir / "python3").chmod(0o755)
    calls = tmp_path / "py_calls"
    gcloud_dir = next(p for p in tmp_path.iterdir() if p.name == "bin")
    result = run("stage_openlineage_jars.sh", "--snapshots", "1.32.0", "1.56.0",
                 env={"PATH": f"{py_dir}:{gcloud_dir}:/usr/bin:/bin", "PY_CALLS": str(calls)})
    assert result.returncode == 0, result.stderr
    assert "get_openlineage_jars.py spark --snapshot" in calls.read_text()
    entry = "openlineage-spark_2.12-1.57.0-SNAPSHOT.jar:transports-gcs-1.57.0-SNAPSHOT.jar"
    assert result.stdout.strip() == f"1.32.0:{entry};1.56.0:{entry}"
    uploads = [c[-1] for c in recorded("gcloud") if c[1:3] == ["storage", "cp"]]
    assert uploads == ["gs://open-lineage-e2e/jars/openlineage-spark_2.12-1.57.0-SNAPSHOT.jar",
                       "gs://open-lineage-e2e/jars/transports-gcs-1.57.0-SNAPSHOT.jar"]
