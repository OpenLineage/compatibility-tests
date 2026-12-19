import json

import pytest

import issue_sync
from issue_common import Issue, render_body
from issue_sync import LABEL, plan

RUN = "https://github.com/o/r/actions/runs/2"
TODAY = "2026-12-16"
NO_TRIGGER = {"kind": "release", "changes": [], "commits": []}


def make_test(name, details=(), status="FAILURE", validation_type="semantics"):
    return {"name": name, "status": status, "validation_type": validation_type, "entity_type": "openlineage",
            "details": list(details), "tags": {}}


def component(cv, ol, scenarios, name="spark_dataproc", ctype="producer"):
    return {"name": name, "component_type": ctype, "component_version": cv, "openlineage_version": ol,
            "scenarios": [{"name": s, "status": "FAILURE" if any(t["status"] == "FAILURE" for t in tests) else "SUCCESS",
                           "tests": tests} for s, tests in scenarios.items()]}


SPANNER = {"spanner": [make_test("columnLineage_test", ["Length does not match: expected 2 result: 1"])]}


@pytest.fixture
def repo(tmp_path):
    """Maintainer files of spark_dataproc and its spanner scenario."""
    producer = tmp_path / "producer" / "spark_dataproc"
    (producer / "scenarios" / "spanner").mkdir(parents=True)
    (producer / "maintainers.json").write_text(json.dumps([{"github-name": "alice"}, {"github-name": "bob"}]))
    (producer / "scenarios" / "spanner" / "maintainers.json").write_text(
        json.dumps([{"github-name": "bob"}, {"github-name": "carol"}]))
    return str(tmp_path)


def sync(report, run_report=None, issues=(), trigger=NO_TRIGGER, root=".", **kw):
    return plan(report, run_report if run_report is not None else report, trigger, list(issues), run_url=RUN,
                today=TODAY, root=root, **kw)


def as_issue(action, number=7, state="OPEN"):
    return Issue(number=number, title=action.title or "", body=action.body, state=state)


def apply(issue, action):
    """The issue after the action, as GitHub would have it."""
    return Issue(number=issue.number, title=action.title or issue.title, body=action.body or issue.body,
                 state="CLOSED" if action.kind == "close" else "OPEN" if action.kind == "reopen" else issue.state)


def test_new_failing_scenario_creates_one_issue_with_maintainers_versions_and_marker(repo):
    report = [component("3.5.1", "1.55.0", SPANNER)]
    trigger = {"kind": "release", "changes": [{"component": "openlineage", "from": "1.54.0", "to": "1.55.0"}],
               "commits": []}
    [action] = sync(report, trigger=trigger, root=repo)
    assert action.kind == "create"
    assert action.title == "[spark_dataproc/spanner] failing"
    assert action.labels == [LABEL]
    assert "<!-- compat-tests:issue key=scenario:spark_dataproc/spanner -->" in action.body
    assert "@alice @bob (scenario: @carol)" in action.body
    assert "3.5.1 × OL 1.55.0" in action.body
    assert "OpenLineage 1.54.0 → 1.55.0" in action.body
    assert "Likely culprit: OpenLineage release (1.54.0 → 1.55.0)" in action.body


def test_same_failure_for_a_new_ol_version_comments_with_only_the_new_pair(repo):
    first = sync([component("3.5.1", "1.55.0", SPANNER)], root=repo)[0]
    report = [component("3.5.1", "1.55.0", SPANNER), component("3.5.1", "1.56.0", SPANNER)]
    [action] = sync(report, run_report=[report[1]], issues=[as_issue(first)], root=repo)
    assert action.kind == "comment" and action.issue == 7
    assert "on 3.5.1 × OL 1.56.0" in action.comment
    assert "1.55.0" not in action.comment
    assert "OL 1.55.0, 1.56.0" in action.body


def test_identical_repeat_only_updates_the_body(repo):
    """The old mechanism opened a new issue here: get_new_failures keyed by version and the run said 'new'."""
    report = [component("3.5.1", "1.55.0", SPANNER)]
    first = sync(report, root=repo)[0]
    actions = sync(report, issues=[as_issue(first)], root=repo)
    assert [a.kind for a in actions] in ([], ["update"])
    assert all(a.comment is None for a in actions)


def test_identical_repeat_with_the_same_run_changes_nothing(repo):
    report = [component("3.5.1", "1.55.0", SPANNER)]
    first = sync(report, root=repo)[0]
    second = sync(report, issues=[as_issue(first)], root=repo)
    issue = apply(as_issue(first), second[0]) if second else as_issue(first)
    assert sync(report, issues=[issue], root=repo) == []


def test_new_failure_message_for_a_known_test_comments(repo):
    first = sync([component("3.5.1", "1.55.0", SPANNER)], root=repo)[0]
    changed = {"spanner": [make_test("columnLineage_test", ["Length does not match: expected 3 result: 1"])]}
    [action] = sync([component("3.5.1", "1.55.0", changed)], issues=[as_issue(first)], root=repo)
    assert action.kind == "comment"
    assert "fails with a new message" in action.comment
    assert "expected 3 result: 1" in action.comment


def test_whitespace_only_change_in_the_message_is_not_new(repo):
    first = sync([component("3.5.1", "1.55.0", SPANNER)], root=repo)[0]
    spaced = {"spanner": [make_test("columnLineage_test", ["Length  does not match:\nexpected 2 result: 1 "])]}
    actions = sync([component("3.5.1", "1.55.0", spaced)], issues=[as_issue(first)], root=repo)
    assert all(a.kind == "update" for a in actions)


def test_no_failures_left_closes_the_issue(repo):
    first = sync([component("3.5.1", "1.55.0", SPANNER)], root=repo)[0]
    passing = {"spanner": [make_test("columnLineage_test", status="SUCCESS")]}
    [action] = sync([component("3.5.1", "1.55.0", passing)], issues=[as_issue(first)], root=repo)
    assert action.kind == "close" and action.issue == 7
    assert "No failures left after " + RUN in action.comment
    assert "no failing test is left" in action.comment


def test_closed_issue_failing_again_is_reopened_with_a_comment(repo):
    report = [component("3.5.1", "1.55.0", SPANNER)]
    first = sync(report, root=repo)[0]
    passing = [component("3.5.1", "1.55.0", {"spanner": [make_test("columnLineage_test", status="SUCCESS")]})]
    close = sync(passing, issues=[as_issue(first)], root=repo)[0]
    closed = apply(as_issue(first), close)
    [action] = sync(report, issues=[closed], root=repo)
    assert action.kind == "reopen" and action.issue == 7
    assert action.comment.startswith("Failing again.")


def test_issue_closed_by_hand_while_failing_is_left_alone_until_something_new_fails(repo):
    report = [component("3.5.1", "1.55.0", SPANNER)]
    first = sync(report, root=repo)[0]
    closed_by_hand = as_issue(first, state="CLOSED")
    assert sync(report, issues=[closed_by_hand], root=repo) == []
    more = report + [component("3.5.1", "1.56.0", SPANNER)]
    assert [a.kind for a in sync(more, issues=[closed_by_hand], root=repo)] == ["reopen"]


def test_issues_without_the_marker_are_never_touched(repo):
    human = Issue(number=292, title="[spark_dataproc/spanner] failing", body="written by a person", state="OPEN")
    old_auto = Issue(number=350, title="new failures in report from run 41033966188", body="# Failures", state="OPEN")
    actions = sync([component("3.5.1", "1.55.0", SPANNER)], issues=[human, old_auto], root=repo)
    assert [a.kind for a in actions] == ["create"]
    assert sync([], issues=[human, old_auto], root=repo) == []


def test_other_owned_keys_are_not_closed(repo):
    alarm = Issue(number=369, title="CI pipeline failing: Release check",
                  body=render_body("workflow:Release check", "x", {}), state="OPEN")
    assert sync([], issues=[alarm], root=repo) == []


def test_one_issue_per_scenario_across_versions_and_components(repo):
    hive = {"hive": [make_test("t")]}
    report = [component("3.5.1", "1.55.0", {**SPANNER, **hive}), component("3.3.2", "1.55.0", SPANNER),
              component("1.8.0", "1.55.0", {"csv_to_postgres": [make_test("t")]}, name="dbt")]
    keys = sorted(a.key for a in sync(report, root=repo))
    assert keys == ["scenario:dbt/csv_to_postgres", "scenario:spark_dataproc/hive", "scenario:spark_dataproc/spanner"]


def test_maintainers_are_mentioned_only_at_creation(repo):
    first = sync([component("3.5.1", "1.55.0", SPANNER)], root=repo)[0]
    report = [component("3.5.1", "1.55.0", SPANNER), component("3.5.1", "1.56.0", SPANNER)]
    [action] = sync(report, issues=[as_issue(first)], root=repo)
    assert "@alice" not in action.body and "@alice" not in action.comment
    assert "`alice`" in action.body


# ---------- culprit ----------

FAILURE = issue_sync.Failure("3.5.1", "1.56.0", "t", "semantics", ["x"])
DBT_FAILURE = issue_sync.Failure("1.8.0", "1.55.0", "t", "semantics", ["x"])


@pytest.mark.parametrize("component, failure, trigger, expected", [
    ("spark_dataproc", FAILURE,
     {"changes": [{"component": "openlineage", "from": "1.55.0", "to": "1.56.0"},
                  {"component": "dataproc", "family": "dataproc-2-2-ubu22", "from": "a", "to": "b"}]},
     "OpenLineage release (1.55.0 → 1.56.0)"),
    ("dbt", DBT_FAILURE, {"changes": [{"component": "openlineage", "from": "1.55.0", "to": "1.56.0"},
                                      {"component": "dbt", "from": "1.12.7", "to": "1.12.8"}]},
     "dbt release (1.12.7 → 1.12.8)"),
    ("spark_dataproc", FAILURE, {"changes": [{"component": "dataproc", "family": "dataproc-2-2-ubu22", "from": "a",
                                              "to": "b"}]},
     "Dataproc image update (dataproc-2-2-ubu22)"),
    ("spark_dataproc", issue_sync.Failure("2.3", "1.56.0", "t", "semantics", ["x"]),
     {"changes": [{"component": "dataproc", "version": "3.0", "from": "3.0.7", "to": "3.0.8"},
                  {"component": "dataproc", "version": "2.3", "from": "2.3.39", "to": "2.3.40"}]},
     "Dataproc release (2.3: 2.3.39 → 2.3.40)"),
    ("spark_dataproc", issue_sync.Failure("2.3", "1.56.0", "t", "semantics", ["x"]),
     {"changes": [{"component": "dataproc", "version": "3.0", "from": "3.0.7", "to": "3.0.8"}]},
     "unknown (no version change: a flaky run or the environment)"),
    ("spark_dataproc", FAILURE, {"changes": [], "commits": [
        {"sha": "abcdef123", "subject": "dbt: fix", "paths": ["producer/dbt/runner/run.sh"]},
        {"sha": "1234567aa", "subject": "spark: new scenario", "paths": ["producer/spark_dataproc/scenarios/x/config.json"]}]},
     "change in this repo (1234567 spark: new scenario)"),
    ("spark_dataproc", FAILURE, {"changes": [], "commits": [
        {"sha": "abcdef123", "subject": "validation: fix", "paths": ["scripts/validate_ol_events.py"]}]},
     "change in this repo (abcdef1 validation: fix)"),
    ("spark_dataproc", FAILURE, {"kind": "historical_rerun", "changes": [], "commits": [
        {"sha": "abcdef123", "subject": "dbt: fix", "paths": ["producer/dbt/x"]}]},
     "historical rerun (this version pair isn't in the daily matrices)"),
    ("spark_dataproc", FAILURE, {"kind": "release", "changes": [], "commits": []},
     "unknown (no version change: a flaky run or the environment)"),
])
def test_culprit_rules(component, failure, trigger, expected):
    assert issue_sync.culprit(component, failure, trigger, ran=True) == expected


def test_culprit_for_a_failure_this_run_did_not_run():
    assert issue_sync.culprit("spark_dataproc", FAILURE, NO_TRIGGER, ran=False).startswith("not run in this run")


# ---------- last run dates ----------

def test_last_run_is_set_for_pairs_this_run_ran_and_carried_over_for_the_others(repo):
    seeded = sync([component("3.5.1", "1.40.0", SPANNER)], run_report=[], root=repo)[0]
    assert "| 3.5.1 × OL 1.40.0 | before 2026-12-16 | before 2026-12-16 |" in seeded.body

    report = [component("3.5.1", "1.40.0", SPANNER), component("3.5.1", "1.56.0", SPANNER)]
    later = plan(report, [report[1]], NO_TRIGGER, [as_issue(seeded)], run_url=RUN, today="2026-12-20", root=repo)[0]
    assert "| 3.5.1 × OL 1.40.0 | before 2026-12-16 | before 2026-12-16 |" in later.body
    assert f"| 3.5.1 × OL 1.56.0 | [2026-12-20]({RUN}) | [2026-12-20]({RUN}) |" in later.body

    rerun = "https://github.com/o/r/actions/runs/3"
    last = plan(report, [report[0]], NO_TRIGGER, [apply(as_issue(seeded), later)], run_url=rerun, today="2027-01-01",
                root=repo)[0]
    assert f"| 3.5.1 × OL 1.40.0 | before 2026-12-16 | [2027-01-01]({rerun}) |" in last.body
    assert f"| 3.5.1 × OL 1.56.0 | [2026-12-20]({RUN}) | [2026-12-20]({RUN}) |" in last.body


def test_old_reports_without_some_fields_still_parse(repo):
    old = [{"name": "spark_dataproc", "component_type": "producer", "component_version": "3.5.1",
            "openlineage_version": "1.30.0",
            "scenarios": [{"name": "spanner", "status": "FAILURE",
                           "tests": [{"name": "t", "status": "FAILURE", "tags": {}}]}]},
           {"name": "dataplex", "component_type": "consumer", "component_version": "", "openlineage_version": None,
            "scenarios": [{"name": "airflow", "status": "FAILURE", "tests": [
                {"name": "t", "status": "FAILURE", "validation_type": "semantics", "entity_type": "x", "details": None,
                 "tags": {}}]}]}]
    actions = sync(old, root=repo)
    assert sorted(a.key for a in actions) == ["scenario:dataplex/airflow", "scenario:spark_dataproc/spanner"]
    assert "any version" in next(a.body for a in actions if a.key == "scenario:dataplex/airflow")


def test_supersedes_lists_the_old_issues_and_keeps_them(repo):
    report = [component("3.5.1", "1.55.0", SPANNER)]
    first = sync(report, supersedes={"scenario:spark_dataproc/spanner": [350, 341]}, root=repo)[0]
    assert "Supersedes the earlier per-run issues #341, #350." in first.body
    second = sync(report + [component("3.5.1", "1.56.0", SPANNER)], issues=[as_issue(first)], root=repo)[0]
    assert "#341, #350" in second.body


def test_body_stays_under_githubs_limit(repo):
    tests = [make_test(f"test_{i}", ["x" * 2000, "y" * 2000, "z" * 2000]) for i in range(60)]
    report = [component("3.5.1", f"1.{v}.0", {"spanner": tests}) for v in range(30, 56)]
    [action] = sync(report, root=repo)
    assert len(action.body) <= issue_sync.MAX_BODY


def test_dry_run_prints_the_plan(repo, tmp_path, capsys):
    report = tmp_path / "report.json"
    report.write_text(json.dumps([component("3.5.1", "1.55.0", SPANNER)]))
    issues = tmp_path / "issues.json"
    issues.write_text("[]")
    assert issue_sync.main(["--report", str(report), "--repo", "o/r", "--issues-file", str(issues), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "### create new issue (scenario:spark_dataproc/spanner)" in out


# ---------- flaky ----------

def flaky(issue):
    return Issue(number=issue.number, title=issue.title, body=issue.body, state=issue.state,
                 labels=[{"name": LABEL}, {"name": "flaky"}])


def test_flaky_issue_is_not_closed_when_its_failures_pass(repo):
    report = [component("3.5.1", "1.55.0", SPANNER)]
    issue = flaky(as_issue(sync(report, root=repo)[0]))
    passing = [component("3.5.1", "1.55.0", {"spanner": [make_test("columnLineage_test", status="SUCCESS")]})]
    [update] = sync(passing, issues=[issue], root=repo)
    assert update.kind == "update" and update.comment is None
    assert "stays open" in update.body
    still_open = flaky(apply(issue, update))
    assert sync(passing, issues=[still_open], root=repo) == []
    # failing again: a comment (the state was cleared), no reopen
    [again] = sync(report, issues=[still_open], root=repo)
    assert again.kind == "comment"


def test_flaky_issue_still_gets_comments_for_new_pairs(repo):
    first = sync([component("3.5.1", "1.55.0", SPANNER)], root=repo)[0]
    report = [component("3.5.1", "1.55.0", SPANNER), component("3.5.1", "1.56.0", SPANNER)]
    [action] = sync(report, issues=[flaky(as_issue(first))], root=repo)
    assert action.kind == "comment" and "3.5.1 × OL 1.56.0" in action.comment


def test_labels_from_gh_are_read_as_names():
    assert Issue(1, "t", "b", "OPEN", labels=[{"name": "flaky", "color": "x"}]).labels == ["flaky"]


@pytest.mark.parametrize("a, b", [
    ("jobId: 'attempt_timestamp_1747540808813' is not UUID", "jobId: 'attempt_timestamp_1747627316067' is not UUID"),
    ("event 2024-11-26T13:05:34.123Z, no matching entity", "event 2024-11-26T13:10:46.981Z, no matching entity"),
    ("run 0a1b2c3d-1111-2222-3333-444455556666 missing", "run ffffffff-1111-2222-3333-444455556666 missing"),
])
def test_ids_and_timestamps_dont_make_a_message_new(a, b):
    assert issue_sync.normalize(a) == issue_sync.normalize(b)


def test_short_numbers_make_a_message_new():
    assert issue_sync.normalize("expected 2 result: 1") != issue_sync.normalize("expected 3 result: 1")


def test_the_same_message_repeated_more_often_is_not_new():
    one = ["event 2024-11-26T13:10:41.007315Z, no matching entity"]
    two = one + ["event 2024-11-26T13:10:44.755944Z, no matching entity"]
    assert issue_sync.fingerprint(one) == issue_sync.fingerprint(two)
