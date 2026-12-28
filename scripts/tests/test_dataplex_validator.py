import sys

from conftest import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT / "consumer" / "consumers" / "dataplex" / "validator"))

import validator as dataplex  # noqa: E402
from report import Scenario, Test  # noqa: E402


class FakeHandler:
    def start_scenario(self):
        pass

    def read_scenario_config(self, scenario_name):
        return {"openlineage_version": "1.15.0"}

    def send_ol_events(self, scenario_name):
        return [("event.json", [])]

    def read_consumer_config(self, scenario_name):
        return {}

    def load_validation_events(self, scenario_name, config):
        return {}, {}, {}, {}

    def clean_up(self):
        pass


def semantics(details):
    return Scenario.simplified("simple_run_event", [
        Test.simplified("process", "semantics", "process", details, {"facets": ["run_event"]})])


def test_semantic_results_keep_the_syntax_tests_and_their_openlineage_version(monkeypatch):
    monkeypatch.setattr(dataplex, "validate_with_link_retries", lambda *args: semantics([]))

    scenario = dataplex.process_scenario(dataplex.Validator(), FakeHandler(), "simple_run_event", dump=False)

    assert set(scenario.tests) == {"event.json", "process"}
    assert scenario.tests["event.json"].tags["openlineage_version"] == "1.15.0"
    # the compatibility tables read the version from these tags
    assert scenario.get_consumer_tag_summary("") is not None


def test_a_semantic_failure_fails_the_scenario(monkeypatch):
    monkeypatch.setattr(dataplex, "validate_with_link_retries", lambda *args: semantics(["no matching entity"]))

    scenario = dataplex.process_scenario(dataplex.Validator(), FakeHandler(), "simple_run_event", dump=False)

    assert scenario.status == "FAILURE"
    assert scenario.tests["event.json"].status == "SUCCESS"
