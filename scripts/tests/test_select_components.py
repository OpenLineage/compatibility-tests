"""scripts/select_components.sh with a stub `curl`: a new OpenLineage release is picked up only once it's published."""
import json
import os
import shutil
import subprocess

import pytest

from conftest import REPO_ROOT

CURRENT_OL = "1.56.0"
CURL = """#!/bin/bash
for arg in "$@"; do [[ "$arg" == http* ]] && url="$arg"; done
echo "$url" >> "$CALLS"
case "$url" in
  *api.github.com*) echo "{\\"tag_name\\": \\"$GITHUB_TAG\\"}" ;;
  *pypi.org/pypi/dbt-core/json) echo '{"info": {"version": "1.12.8"}}' ;;
  *)
    for missing in $UNPUBLISHED; do [[ "$url" == *"/$missing/"* ]] && exit 22; done
    echo ok ;;
esac
"""


@pytest.fixture
def select(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "curl").write_text(CURL)
    (bin_dir / "curl").chmod(0o755)
    work = tmp_path / "work"
    (work / "generated-files").mkdir(parents=True)
    releases = json.loads((REPO_ROOT / "generated-files" / "releases.json").read_text())
    for r in releases:
        if r["name"] == "openlineage":
            r["latest_version"] = CURRENT_OL
        if r["name"] == "dbt":
            r["latest_version"] = "1.12.8"
    (work / "generated-files" / "releases.json").write_text(json.dumps(releases))

    def run(tag, unpublished=""):
        output = tmp_path / "output"
        output.write_text("")
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(output),
               "GITHUB_TAG": tag, "UNPUBLISHED": unpublished, "CALLS": str(tmp_path / "calls"), "DATAPROC_IMAGES": "[]"}
        result = subprocess.run(["bash", str(REPO_ROOT / "scripts" / "select_components.sh")], cwd=work, env=env,
                                capture_output=True, text=True)
        values = dict(line.split("=", 1) for line in output.read_text().splitlines() if "=" in line)
        updated = work / "generated-files" / "updated-releases.json"
        tracked = {r["name"]: r["latest_version"] for r in json.loads(updated.read_text())}
        return result, values, tracked
    return run


def test_published_release_is_picked_up(select):
    result, out, tracked = select("1.57.0")
    assert out["ol_release"] == "1.57.0"
    assert out["ol_changed"] == "true"
    assert tracked["openlineage"] == "1.57.0"
    assert "not published yet" not in result.stdout


@pytest.mark.parametrize("unpublished", ["openlineage-spark_2.12", "transports-gcs", "openlineage-hive",
                                         "openlineage-dbt", "openlineage-spark_2.12 openlineage-hive"])
def test_release_waits_until_every_artifact_is_published(select, unpublished):
    """Release check 49359674941 tested 1.56.0 before its Spark and Hive jars were on Maven: every pair failed."""
    result, out, tracked = select("1.57.0", unpublished)
    assert out["ol_release"] == CURRENT_OL
    assert "ol_changed" not in out
    assert tracked["openlineage"] == CURRENT_OL  # so the next run sees 1.57.0 as new again
    assert "::notice title=OpenLineage 1.57.0 not published yet::" in result.stdout
    for name in unpublished.split():
        assert name in result.stdout


def test_same_release_checks_nothing_on_maven(select, tmp_path):
    _, out, _ = select(CURRENT_OL, "openlineage-spark_2.12")
    assert out["ol_release"] == CURRENT_OL
    assert not any("repo1.maven.org" in line for line in (tmp_path / "calls").read_text().splitlines())


@pytest.mark.parametrize("tag", ["", "null"])
def test_github_failure_keeps_the_current_release(select, tag):
    result, out, _ = select(tag)
    assert out["ol_release"] == CURRENT_OL
    assert "Could not get the latest OpenLineage release" in result.stdout
