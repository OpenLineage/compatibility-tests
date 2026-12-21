import json
import subprocess

import pytest

from conftest import SCRIPTS_DIR


@pytest.fixture
def scenarios_dir(tmp_path):
    path = tmp_path / "scenarios"
    for name, config in {"bigquery": {}, "hive": {"openlineage_versions": {"min": "1.55.0"}}}.items():
        (path / name).mkdir(parents=True)
        (path / name / "config.json").write_text(json.dumps(config))
    return path


def valid(scenarios_dir, component_version, openlineage_version):
    result = subprocess.run([str(SCRIPTS_DIR / "get_valid_test_scenarios.sh"), f"{scenarios_dir}/", component_version,
                             openlineage_version], capture_output=True, text=True, check=True)
    return result.stdout.strip()


def test_scenarios_whose_ranges_include_the_pair(scenarios_dir):
    assert valid(scenarios_dir, "2.3", "1.45.0") == "bigquery"
    assert valid(scenarios_dir, "2.3", "1.56.0") == "bigquery;hive"


@pytest.mark.parametrize("component_version, openlineage_version, expected", [
    ("2.3", "1.45.0", "bigquery"),
    ("3.0", "1.52.0", ""),
    ("3.0", "1.53.0", "bigquery"),
    ("4.0", "1.45.0", ""),
    ("5.0", "1.56.0", ""),
    ("10.0", "1.60.0", "bigquery;hive"),
])
def test_no_scenario_below_the_minimum_openlineage_version(scenarios_dir, component_version, openlineage_version,
                                                            expected):
    (scenarios_dir.parent / "versions.json").write_text(json.dumps(
        {"min_openlineage_version": {"5.0": "1.60.0", "3.0": "1.53.0"}}))
    assert valid(scenarios_dir, component_version, openlineage_version) == expected
