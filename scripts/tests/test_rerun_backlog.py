import json

import pytest

import rerun_backlog
from rerun_backlog import backlog, batches, dispatch_inputs, matrices

SPARK_CONFIGS = {
    "spanner": {"component_versions": {"min": "3.5.0", "max": "3.5.1"}},
    "hive": {"openlineage_versions": {"min": "1.55.0"}},
    "hive_insert": {},
}


def scenario(name, status="SUCCESS"):
    return {"name": name, "status": status, "tests": []}


def entry(cv, ol, *scenarios, name="spark_dataproc"):
    return {"name": name, "component_type": "producer", "component_version": cv, "openlineage_version": ol,
            "scenarios": list(scenarios)}


def everything_published(component, ol):
    return True


def run(report, configs=None, versions=None, published=everything_published, pending=()):
    return backlog(report, {"spark_dataproc": configs or SPARK_CONFIGS}, versions or {}, published, pending)


def test_complete_passing_pairs_are_not_rerun():
    report = [entry("3.5.1", "1.40.0", scenario("spanner"), scenario("hive_insert")),
              entry("3.5.1", "1.55.0", scenario("spanner"), scenario("hive"), scenario("hive_insert"))]
    assert run(report) == {}


def test_two_part_component_versions_are_rerun():
    report = [entry("2.3", "1.40.0", scenario("spanner"), scenario("hive_insert", "FAILURE"))]
    configs = {"spanner": {"component_versions": {"min": "2.3"}}, "hive_insert": {}}
    assert run(report, configs=configs) == {"spark_dataproc": {("2.3", "1.40.0"): "failing: hive_insert"}}


def test_spark_reruns_only_the_tested_dataproc_versions():
    report = [entry("3.5.1", "1.40.0", scenario("hive_insert", "FAILURE")),
              entry("2.3", "1.40.0", scenario("hive_insert", "FAILURE"))]
    versions = {"spark_dataproc": {"component_version": ["2.3"], "component_version_source": "dataproc",
                                   "openlineage_versions": []}}
    assert run(report, configs={"hive_insert": {}}, versions=versions) == {
        "spark_dataproc": {("2.3", "1.40.0"): "failing: hive_insert"}}


def test_openlineage_versions_below_the_matrix_are_not_rerun():
    report = [entry("2.3", "1.40.0", scenario("hive_insert", "FAILURE")),
              entry("2.3", "1.45.0", scenario("hive_insert", "FAILURE"))]
    versions = {"spark_dataproc": {"component_version": ["2.3"], "component_version_source": "dataproc",
                                   "openlineage_versions": ["1.45.0"]}}
    assert run(report, configs={"hive_insert": {}}, versions=versions) == {
        "spark_dataproc": {("2.3", "1.45.0"): "failing: hive_insert"}}


def test_failing_pair_is_rerun():
    report = [entry("3.5.1", "1.40.0", scenario("spanner", "FAILURE"), scenario("hive_insert"))]
    assert run(report) == {"spark_dataproc": {("3.5.1", "1.40.0"): "failing: spanner"}}


def test_scenario_added_later_is_a_gap_for_older_pairs():
    report = [entry("3.1.3", "1.40.0", scenario("hive")), entry("3.1.3", "1.55.0", scenario("hive"),
                                                                scenario("hive_insert"))]
    assert run(report) == {"spark_dataproc": {("3.1.3", "1.40.0"): "missing: hive_insert"}}


def test_scenario_gated_to_other_versions_is_not_a_gap():
    report = [entry("3.1.3", "1.40.0", scenario("hive_insert"))]  # hive applies from 1.55.0, spanner from Spark 3.5.0
    assert run(report) == {}


def test_missing_pair_for_a_known_component_version_and_ol_version():
    report = [entry("3.1.3", "1.40.0", scenario("hive_insert")), entry("3.5.1", "1.41.0", scenario("spanner"),
                                                                       scenario("hive_insert"))]
    assert run(report) == {"spark_dataproc": {("3.1.3", "1.41.0"): "no result",
                                              ("3.5.1", "1.40.0"): "no result"}}


def test_component_versions_from_versions_json_count_too():
    report = [entry("3.5.1", "1.40.0", scenario("spanner"), scenario("hive_insert"))]
    todo = run(report, versions={"spark_dataproc": {"component_version": ["3.3.2"], "openlineage_versions": []}})
    assert todo == {"spark_dataproc": {("3.3.2", "1.40.0"): "no result"}}


def test_unpublished_artifacts_and_pending_parts_are_skipped():
    report = [entry("3.1.3", "1.40.0", scenario("hive_insert")), entry("3.1.3", "1.44.1", scenario("x")),
              entry("3.1.3", "1.45.0", scenario("hive_insert", "FAILURE"))]
    pending = [{"component": "spark_dataproc", "component_version": "3.1.3", "openlineage_version": "1.45.0"}]
    todo = run(report, published=lambda c, ol: ol != "1.44.1", pending=pending)
    assert todo == {}


def test_snapshots_consumers_and_other_components_are_ignored():
    report = [entry("3.1.3", "1.40.0", scenario("hive_insert")), entry("3.1.3", "main", scenario("x", "FAILURE")),
              {"name": "dataplex", "component_type": "consumer", "component_version": "", "openlineage_version": "",
               "scenarios": [scenario("airflow", "FAILURE")]}]
    assert run(report) == {}


def test_spark_batches_cap_ol_versions_per_spark_version_and_share_one_matrix():
    pairs = [(cv, f"1.{v}.0") for cv in ("3.1.3", "3.5.1") for v in range(30, 40)]
    assert matrices(pairs, 7, per_component_version=True) == [
        {"openlineage_versions": [f"1.{v}.0" for v in range(30, 37)], "component_version": ["3.1.3", "3.5.1"]},
        {"openlineage_versions": [f"1.{v}.0" for v in range(37, 40)], "component_version": ["3.1.3", "3.5.1"]}]


def test_component_versions_with_different_ol_versions_get_matrices_of_their_own():
    pairs = [("3.1.3", "1.40.0"), ("3.1.3", "1.41.0"), ("3.5.1", "1.40.0")]
    assert matrices(pairs, 7, per_component_version=True) == [
        {"openlineage_versions": ["1.40.0", "1.41.0"], "component_version": ["3.1.3"]},
        {"openlineage_versions": ["1.40.0"], "component_version": ["3.5.1"]}]


def test_hive_batches_cap_the_pairs():
    pairs = [("3.1.3", f"1.{v}.0") for v in range(35, 47)]
    assert [len(m["openlineage_versions"]) for m in matrices(pairs, 5, per_component_version=False)] == [5, 5, 2]


def test_batches_combine_the_components_and_never_mix_pairs():
    todo = {"spark_dataproc": {("3.5.1", f"1.{v}.0"): "x" for v in range(30, 40)},
            "hive_dataproc": {("3.1.3", "1.40.0"): "x"}}
    planned = batches(todo, {"spark_dataproc": 7})
    assert [sorted(b) for b in planned] == [["hive_dataproc", "spark_dataproc"], ["spark_dataproc"]]
    covered = {(cv, ol) for b in planned for m in [b["spark_dataproc"]] for cv in m["component_version"]
               for ol in m["openlineage_versions"]}
    assert covered == set(todo["spark_dataproc"])


def test_dispatch_inputs_turn_off_what_the_batch_lacks_and_hand_on_the_rest():
    batch = {"hive_dataproc": {"openlineage_versions": ["1.40.0"], "component_version": ["3.1.3"]}}
    rest = [{"dbt": {"openlineage_versions": ["1.30.0"], "component_version": ["1.8.0"]}}]
    inputs = dispatch_inputs(batch, rest)
    assert inputs["notify"] == "false" and inputs["run_dataplex"] == "false"
    assert inputs["run_hive_dataproc"] == "true" and json.loads(inputs["hive_matrix"]) == batch["hive_dataproc"]
    assert inputs["run_spark_dataproc"] == "false" and inputs["run_dbt"] == "false"
    assert "spark_matrix" not in inputs
    assert json.loads(inputs["backlog"]) == rest
    assert json.loads(dispatch_inputs(batch, [])["backlog"]) == []


def test_main_writes_batches_and_summary(tmp_path, monkeypatch):
    producers = tmp_path / "producer"
    for name, config in SPARK_CONFIGS.items():
        (producers / "spark_dataproc" / "scenarios" / name).mkdir(parents=True)
        (producers / "spark_dataproc" / "scenarios" / name / "config.json").write_text(json.dumps(config))
    report = tmp_path / "report.json"
    report.write_text(json.dumps([entry("3.1.3", "1.40.0", scenario("hive_insert", "FAILURE"))]))
    monkeypatch.setattr(rerun_backlog, "url_exists", lambda url: True)
    out, summary = tmp_path / "batches.json", tmp_path / "summary.md"
    assert rerun_backlog.main(["--report", str(report), "--pending", str(tmp_path / "none.json"),
                               "--producers-dir", str(producers), "--out", str(out), "--summary", str(summary)]) == 0
    assert json.loads(out.read_text()) == [
        {"spark_dataproc": {"openlineage_versions": ["1.40.0"], "component_version": ["3.1.3"]}}]
    assert "1 version pairs in 1 batches" in summary.read_text()


def test_pairs_below_the_component_versions_minimum_are_not_rerun():
    report = [entry(cv, ol, scenario("hive_insert", "FAILURE")) for cv in ("2.3", "3.0") for ol in ("1.45.0", "1.53.0")]
    versions = {"spark_dataproc": {"component_version": ["2.3", "3.0"], "component_version_source": "dataproc",
                                   "openlineage_versions": ["1.45.0"], "min_openlineage_version": {"3.0": "1.53.0"}}}
    assert set(run(report, configs={"hive_insert": {}}, versions=versions)["spark_dataproc"]) == {
        ("2.3", "1.45.0"), ("2.3", "1.53.0"), ("3.0", "1.53.0")}
