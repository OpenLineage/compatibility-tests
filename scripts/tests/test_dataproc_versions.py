import json
from datetime import date
from pathlib import Path

import pytest

import dataproc_versions
from dataproc_docs import VERSION_LIST
from dataproc_versions import detect, issue_checks
from issue_common import Issue, render_body

DOCS = Path(__file__).parent / "data" / "dataproc_docs"
PAGE = "https://docs.cloud.google.com/managed-spark/docs/concepts/versioning/image-release-"
TODAY = date(2026, 12, 19)


def pages(**changes):
    """get(url) over the saved pages; changes: {page name: (old, new)} or {page name: OSError}."""
    def get(url):
        name = "image-version-lists" if url == VERSION_LIST else "image-release-" + url.removeprefix(PAGE)
        change = changes.get(name.replace("-", "_").replace(".", "_"))
        if isinstance(change, Exception):
            raise change
        path = DOCS / f"{name}.html"
        if not path.exists():
            raise OSError(f"404 {url}")
        html = path.read_text()
        return html.replace(*change) if change else html
    return get


def state(**versions):
    return {"min_version": "2.3", "versions": versions}


def alarms(checks):
    return {c.key: c for c in checks if c.alarm}


def known_23(release="2.3.39", **components):
    return {"release": release, "components": {"spark": "3.5.3", "hive": "3.1.3", "scala": "2.12.18", "java": "11",
                                               "bigquery_connector": "0.42.3", "iceberg": "1.6.1", "delta": "3.2.1",
                                               **components}}


def test_versions_from_min_version_up_are_kept_with_their_release_and_components():
    new, checks = detect(state(), TODAY, pages())
    assert list(new["versions"]) == ["2.3", "3.0"]  # 2.2 and 2.1 are below 2.3; 4.0's page isn't saved
    assert new["versions"]["2.3"]["release"] == "2.3.39"
    assert new["versions"]["2.3"]["components"]["hive"] == "3.1.3"
    assert new["versions"]["3.0"]["supported_until"] == "2028-07-15"
    assert list(alarms(checks)) == ["dataproc:docs-unreadable:4.0"]  # a new version waits for its components


def test_unchanged_docs_change_nothing():
    first, _ = detect(state(), TODAY, pages())
    again, checks = detect(first, TODAY, pages())
    assert again == first
    assert set(alarms(checks)) == {"dataproc:docs-unreadable:4.0"}


def test_a_new_release_with_the_same_components_raises_nothing():
    new, checks = detect(state(**{"2.3": known_23("2.3.38")}), TODAY, pages())
    assert new["versions"]["2.3"]["release"] == "2.3.39"
    assert "dataproc:components-changed:2.3" not in alarms(checks)


def test_a_new_release_changing_a_watched_component_raises_an_issue():
    _, checks = detect(state(**{"2.3": known_23("2.3.38", bigquery_connector="0.42.1")}), TODAY, pages())
    changed = alarms(checks)["dataproc:components-changed:2.3"]
    assert changed.title == "Dataproc 2.3: components changed in 2.3.39"
    assert "| bigquery_connector | 0.42.1 | 0.42.3 |" in changed.text
    assert changed.signature == ["2.3.39", "bigquery_connector=0.42.3"]


def test_components_changed_is_not_closed_by_later_runs():
    first, _ = detect(state(**{"2.3": known_23("2.3.38", bigquery_connector="0.42.1")}), TODAY, pages())
    _, checks = detect(first, TODAY, pages())
    assert not any(c.key == "dataproc:components-changed:2.3" for c in checks)  # no close: closed by hand


def test_an_unreadable_release_page_keeps_the_known_release():
    old = {**known_23("2.3.38"), "release_date": "2026-11-02"}
    new, checks = detect(state(**{"2.3": old}), TODAY, pages(image_release_2_3=("2.3.", "9.9.")))
    assert new["versions"]["2.3"]["release"] == "2.3.38"
    assert new["versions"]["2.3"]["supported_until"] == "2027-06-09"  # dates still come from the list
    assert "no component table with a 2.3.x-debian column" in alarms(checks)["dataproc:docs-unreadable:2.3"].text


def test_an_unreadable_version_list_keeps_the_state():
    old = state(**{"2.3": known_23()})
    new, checks = detect(old, TODAY, pages(image_version_lists=OSError("timed out")))
    assert new == old
    assert [c.key for c in checks] == ["dataproc:docs-unreadable:list"]
    assert "timed out" in checks[0].text


def test_readable_pages_close_their_issues():
    _, checks = detect(state(), TODAY, pages())
    closing = {c.key for c in checks if not c.alarm}
    assert {"dataproc:docs-unreadable:list", "dataproc:docs-unreadable:2.3"} <= closing


@pytest.mark.parametrize("today, alarm, resolved", [
    (date(2027, 5, 9), False, "now ends on"),       # 31 days left
    (date(2027, 5, 10), True, ""),                  # 30 days left
    (date(2027, 6, 8), True, ""),
    (date(2027, 6, 9), False, "Support ended on 2027-06-09"),
])
def test_support_ending_within_30_days_is_an_issue_until_support_ends(today, alarm, resolved):
    _, checks = detect(state(), today, pages())
    [ending] = [c for c in checks if c.key == "dataproc:support-ending:2.3"]
    assert ending.alarm is alarm
    assert resolved in ending.resolved_comment


def test_no_support_date_is_an_issue():
    _, checks = detect(state(), TODAY, pages(image_version_lists=("<td>2027/06/09</td>", "<td>TBD</td>")))
    assert alarms(checks)["dataproc:no-support-dates:2.3"].title == "Dataproc 2.3: no support end date"


def test_tested_versions_are_the_supported_ones():
    new, _ = detect(state(), TODAY, pages())
    assert dataproc_versions.tested(new, TODAY) == ["2.3", "3.0"]
    assert dataproc_versions.tested(new, date(2027, 6, 9)) == ["3.0"]


def issue(number, key, state="OPEN"):
    return Issue(number=number, title=key, body=render_body(key, "text", {"signature": []}), state=state)


def test_issues_of_versions_no_longer_kept_are_closed():
    issues = [issue(1, "dataproc:support-ending:2.2"), issue(2, "dataproc:components-changed:2.3"),
              issue(3, "dataproc:docs-unreadable:list")]
    checks = issue_checks([], state(**{"2.3": known_23()}), issues)
    assert [(c.key, c.alarm) for c in checks] == [("dataproc:support-ending:2.2", False)]


def test_main_detects_and_plans_the_issues(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(dataproc_versions, "fetch", pages())
    seed = tmp_path / "state.json"
    seed.write_text(json.dumps(state(**{"2.3": known_23("2.3.38", java="8")})))
    out, checks = tmp_path / "updated.json", tmp_path / "checks.json"
    dataproc_versions.main(["detect", "--state", str(seed), "--out", str(out), "--checks", str(checks),
                            "--today", "2026-12-19"])
    summary = capsys.readouterr().out
    assert "- **2.3**: new release 2.3.38 → 2.3.39" in summary
    assert "- new version **3.0**: release 3.0.7, Spark 4.1.2, Hive 4.2.0" in summary
    assert "- tested: 2.3, 3.0" in summary
    assert "- problem: Dataproc 2.3: components changed in 2.3.39" in summary
    assert json.loads(out.read_text())["versions"]["2.3"]["release"] == "2.3.39"
    assert "{" not in summary  # job summaries and outputs stay free of braces

    issues = tmp_path / "issues.json"
    issues.write_text("[]")
    dataproc_versions.main(["issues", "--checks", str(checks), "--state", str(out), "--repo", "o/r", "--dry-run",
                            "--issues-file", str(issues)])
    planned = capsys.readouterr().out
    assert "### create new issue (dataproc:components-changed:2.3)" in planned
    assert "### create new issue (dataproc:docs-unreadable:4.0)" in planned
    assert planned.count("### ") == 2
