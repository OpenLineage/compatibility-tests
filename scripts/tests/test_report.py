from report import Report, Scenario, Test as ReportTest

TAGS = {"facets": ["sql"], "lineage_level": {"bigquery": ["dataset"]}}


def scenario(*tests):
    return Scenario.simplified("s", list(tests))


def make_test(name, status, tags=None):
    return ReportTest(name, status, "semantics", "openlineage", [] if status == "SUCCESS" else ["detail"], tags or {})


def report(*tests, component_version="1.0.0", ol="1.40.0"):
    return Report.from_dict([{
        "name": "p", "component_type": "producer", "component_version": component_version,
        "openlineage_version": ol, "scenarios": [scenario(*tests).to_dict()]}])


def test_skipped_and_warning_keep_the_scenario_green():
    assert scenario(make_test("a", "SUCCESS"), make_test("semantics", "WARNING")).status == "SUCCESS"
    assert scenario(make_test("a", "SUCCESS"), make_test("semantics", "SKIPPED")).status == "SUCCESS"
    assert scenario(make_test("a", "FAILURE"), make_test("semantics", "SKIPPED")).status == "FAILURE"


def test_skipped_and_warning_are_not_new_failures():
    new = report(make_test("a", "SUCCESS"), make_test("semantics", "WARNING"))
    assert new.get_new_failures(None).to_dict() == []


def test_skipped_and_warning_are_not_counted_in_tag_summaries():
    summary = report(make_test("a", "SUCCESS", TAGS), make_test("semantics", "WARNING", TAGS),
                     make_test("skipped", "SKIPPED", {"facets": ["other"]})).get_producer_tag_summary()
    [producer] = summary
    assert producer.component_versions["1.0.0"]["1.40.0"]["facets"] == {"sql"}


def test_round_trip_keeps_new_statuses():
    original = report(make_test("a", "SUCCESS"), make_test("semantics", "SKIPPED"))
    assert Report.from_dict(original.to_dict()).to_dict() == original.to_dict()


def test_a_rerun_replaces_the_scenarios_results():
    """A test the new run didn't produce (renamed or gated by version since) must not keep its old failure."""
    merged = report(make_test("columnLineage_test", "FAILURE"), make_test("schema_test", "SUCCESS"))
    merged.update(report(make_test("columnLineage_test_1.37.0", "SUCCESS"), make_test("schema_test", "SUCCESS")))
    [component] = merged.to_dict()
    [scenario_] = component["scenarios"]
    assert [t["name"] for t in scenario_["tests"]] == ["columnLineage_test_1.37.0", "schema_test"]
    assert scenario_["status"] == "SUCCESS"


def test_other_scenarios_and_pairs_are_kept_by_a_merge():
    merged = report(make_test("a", "FAILURE"), ol="1.36.0")
    merged.update(report(make_test("a", "SUCCESS"), ol="1.56.0"))
    assert sorted(c["openlineage_version"] for c in merged.to_dict()) == ["1.36.0", "1.56.0"]


def test_a_rerun_drops_scenarios_it_no_longer_runs():
    """The Spark hive scenario is gated to OL >= 1.55.0 now: a rerun of an older pair doesn't produce it."""
    merged = Report.from_dict([{"name": "p", "component_type": "producer", "component_version": "3.1.3",
                                "openlineage_version": "1.40.1",
                                "scenarios": [Scenario.simplified("hive", [make_test("a", "FAILURE")]).to_dict(),
                                              Scenario.simplified("spanner", [make_test("b", "SUCCESS")]).to_dict()]}])
    merged.update(Report.from_dict([{"name": "p", "component_type": "producer", "component_version": "3.1.3",
                                     "openlineage_version": "1.40.1",
                                     "scenarios": [Scenario.simplified("spanner", [make_test("b", "SUCCESS")]).to_dict()]}]))
    [component] = merged.to_dict()
    assert [s["name"] for s in component["scenarios"]] == ["spanner"]
