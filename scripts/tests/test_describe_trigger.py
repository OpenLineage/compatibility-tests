import json
import subprocess

import pytest

import describe_trigger
from describe_trigger import release_changes, spec_changes, summary

RELEASES = [{"name": "dbt", "latest_version": "1.12.7"}, {"name": "openlineage", "latest_version": "1.55.0"},
            {"name": "dataproc-2-2-ubu22", "latest_version": "img-1"}, {"name": "spark_dataproc", "latest_version": ""}]


def updated(**versions):
    return [{**r, "latest_version": versions.get(r["name"].replace("-", "_"), r["latest_version"])} for r in RELEASES]


def test_ol_bump():
    assert release_changes(RELEASES, updated(openlineage="1.56.0")) == [
        {"component": "openlineage", "from": "1.55.0", "to": "1.56.0"}]


def test_dbt_bump():
    assert release_changes(RELEASES, updated(dbt="1.12.8")) == [{"component": "dbt", "from": "1.12.7", "to": "1.12.8"}]


def test_dataproc_family_change():
    assert release_changes(RELEASES, updated(dataproc_2_2_ubu22="img-2")) == [
        {"component": "dataproc", "family": "dataproc-2-2-ubu22", "from": "img-1", "to": "img-2"}]


def test_new_dataproc_family():
    new = RELEASES + [{"name": "dataproc-2-3-deb12", "latest_version": "img-9"}]
    assert release_changes(RELEASES, new) == [
        {"component": "dataproc", "family": "dataproc-2-3-deb12", "from": "", "to": "img-9"}]


def test_dataproc_version_changes():
    old = {"versions": {"2.3": {"release": "2.3.39"}, "3.0": {"release": "3.0.7"}}}
    new = {"versions": {"2.3": {"release": "2.3.40"}, "3.0": {"release": "3.0.7"}, "4.0": {"release": "4.0.2"}}}
    changes = describe_trigger.dataproc_changes(old, new)
    assert changes == [{"component": "dataproc", "version": "2.3", "from": "2.3.39", "to": "2.3.40"},
                       {"component": "dataproc", "version": "4.0", "from": "", "to": "4.0.2"}]
    assert summary(describe_trigger.describe("release", changes, [])) == "Dataproc 2.3 2.3.39 → 2.3.40, Dataproc 4.0 new → 4.0.2"


def test_no_change_and_dispatch_is_a_manual_run():
    trigger = describe_trigger.describe("manual", release_changes(RELEASES, RELEASES), [])
    assert trigger["changes"] == []
    assert summary(trigger) == "manual run"


def test_no_change_on_schedule():
    assert summary(describe_trigger.describe("release", [], [])) == "scheduled run, no version change"


def test_spec_version_diff():
    old = {"OpenLineage": {"major": "2", "minor": "0", "patch": "1"}, "ColumnLineageDatasetFacet": {"major": "1",
                                                                                                    "minor": "0",
                                                                                                    "patch": "2"}}
    new = {**old, "ColumnLineageDatasetFacet": {"major": "1", "minor": "1", "patch": "0"},
           "NewFacet": {"major": "1", "minor": "0", "patch": "0"}}
    changes = spec_changes(old, new)
    assert changes == [{"component": "spec", "name": "ColumnLineageDatasetFacet", "from": "1.0.2", "to": "1.1.0"},
                       {"component": "spec", "name": "NewFacet", "from": "", "to": "1.0.0"}]
    assert summary(describe_trigger.describe("spec_change", changes, [])) == (
        "spec ColumnLineageDatasetFacet 1.0.2 → 1.1.0, spec NewFacet new → 1.0.0")


def test_spec_change_without_details():
    assert summary(describe_trigger.describe("spec_change", [], [])) == "OpenLineage spec change"


def test_summary_lists_everything():
    trigger = describe_trigger.describe("release", release_changes(RELEASES, updated(openlineage="1.56.0", dbt="1.12.8")),
                                        [{"sha": "a", "subject": "x", "paths": []}])
    assert summary(trigger) == ("dbt 1.12.7 → 1.12.8, OpenLineage 1.55.0 → 1.56.0, 1 commit to this repo since the "
                                "last report")


@pytest.fixture
def git_repo(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True,
                       env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                            "GIT_COMMITTER_EMAIL": "t@t", "HOME": str(tmp_path), "PATH": "/usr/bin:/bin"})

    def commit(message, path):
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(message)
        git("add", "-A")
        git("commit", "-q", "-m", message)

    git("init", "-q")
    commit("initial", "README.md")
    commit("spark: old change", "producer/spark_dataproc/a.sh")
    commit("[bot] update report with data from run 1 execution time: 1", "generated-files/report.json")
    commit("dbt: fix assertion", "producer/dbt/b.json")
    commit("docs only", "README.md")
    commit("[bot] update releases", "producer/spark_dataproc/versions.json")
    commit("ci: shared change", "scripts/x.py")
    return tmp_path


def test_repo_commits_since_the_last_report_filtered_by_path_without_bot_commits(git_repo):
    commits = describe_trigger.repo_commits(cwd=str(git_repo))
    assert [(c["subject"], c["paths"]) for c in commits] == [("ci: shared change", ["scripts/x.py"]),
                                                             ("dbt: fix assertion", ["producer/dbt/b.json"])]


def test_main_writes_the_trigger(tmp_path):
    releases = tmp_path / "releases.json"
    releases.write_text(json.dumps(RELEASES))
    new = tmp_path / "updated-releases.json"
    new.write_text(json.dumps(updated(openlineage="1.56.0")))
    out = tmp_path / "trigger.json"
    describe_trigger.main(["--kind", "release", "--releases", str(releases), "--updated-releases", str(new),
                           "--no-commits", "--run-url", "u", "--out", str(out)])
    trigger = json.loads(out.read_text())
    assert trigger["kind"] == "release" and trigger["run_url"] == "u"
    assert trigger["changes"] == [{"component": "openlineage", "from": "1.55.0", "to": "1.56.0"}]


def test_main_without_updated_releases_means_no_change(tmp_path):
    releases = tmp_path / "releases.json"
    releases.write_text(json.dumps(RELEASES))
    out = tmp_path / "trigger.json"
    describe_trigger.main(["--kind", "release", "--releases", str(releases), "--updated-releases",
                           str(tmp_path / "missing.json"), "--no-commits", "--out", str(out)])
    assert json.loads(out.read_text())["changes"] == []
