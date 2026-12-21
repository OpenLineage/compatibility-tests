import json
from datetime import date

from producer_versions import load, resolve

STATE = {"min_version": "2.3", "versions": {
    "2.3": {"supported_until": "2027-06-09"}, "3.0": {"supported_until": "2028-07-15"},
    "2.4": {"supported_until": "2026-01-01"}}}


def test_other_producers_keep_their_versions_json():
    versions = {"openlineage_versions": ["1.30.0"], "component_version": ["1.8.0"]}
    assert resolve(versions, state_file="/nonexistent") == versions


def test_dataproc_producers_get_the_tested_dataproc_versions(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(json.dumps(STATE))
    versions = {"openlineage_versions": ["1.30.0"], "component_version_source": "dataproc"}
    assert resolve(versions, state, date(2026, 12, 19)) == {
        "openlineage_versions": ["1.30.0"], "component_version_source": "dataproc", "component_version": ["2.3", "3.0"]}
    assert resolve(versions, state, date(2027, 6, 9))["component_version"] == ["3.0"]


def test_load_reads_the_producer_directory(tmp_path):
    (tmp_path / "spark_dataproc").mkdir()
    (tmp_path / "spark_dataproc" / "versions.json").write_text(
        json.dumps({"openlineage_versions": [], "component_version_source": "dataproc"}))
    state = tmp_path / "state.json"
    state.write_text(json.dumps(STATE))
    assert load(tmp_path, "spark_dataproc", state, date(2026, 12, 19))["component_version"] == ["2.3", "3.0"]
