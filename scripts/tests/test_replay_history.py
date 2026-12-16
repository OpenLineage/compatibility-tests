"""Replays the git history of generated-files/report.json through issue_sync.plan() and compares it with the old
mechanism (one new issue per run with a "new" failure) over the same commits.

The new mechanism is meant to stay noisy (a comment for every new failing version pair), but aggregated: one issue per
scenario instead of a new issue per run. The numbers are printed for the PR description.

Local only: skipped when the history isn't there (CI checks out one commit)."""
import json
import subprocess
from collections import Counter

import pytest

from conftest import REPO_ROOT
from issue_common import Issue
from issue_sync import failing_scenarios, plan
from report import Report

REPORT = "generated-files/report.json"


def git(*args):
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout


def history():
    try:
        shas = git("log", "--reverse", "--format=%H", "--", REPORT).split()
    except subprocess.CalledProcessError:
        return []
    return shas


def entry_key(c):
    return (c["name"], c.get("component_version"), c.get("openlineage_version"))


def changed_entries(old, new):
    """The entries a run must have produced to turn `old` into `new` (an approximation of that run's reports)."""
    before = {entry_key(c): c for c in old}
    return [c for c in new if before.get(entry_key(c)) != c]


def apply(issues, actions):
    for action in actions:
        if action.kind == "create":
            number = max(issues, default=0) + 1
            issues[number] = Issue(number, action.title, action.body, "OPEN")
            continue
        issue = issues[action.issue]
        state = "CLOSED" if action.kind == "close" else "OPEN" if action.kind == "reopen" else issue.state
        issues[action.issue] = Issue(issue.number, action.title or issue.title, action.body or issue.body, state)


def test_replay_aggregates_failures_into_one_issue_per_scenario():
    shas = history()
    if len(shas) < 20:
        pytest.skip("the history of generated-files/report.json isn't available (shallow clone)")
    issues, kinds, old_issues, failing_keys = {}, Counter(), 0, set()
    previous = []
    for i, sha in enumerate(shas):
        try:
            report = json.loads(git("show", f"{sha}:{REPORT}"))
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            continue
        if not isinstance(report, list):
            continue
        run_report = changed_entries(previous, report)
        try:
            old_new = Report.from_dict(run_report).get_new_failures(Report.from_dict(previous))
            old_issues += 1 if old_new.components else 0
        except (KeyError, TypeError):
            pass  # entries in old formats the old Report can't read
        failing_keys |= set(failing_scenarios(report))
        actions = plan(report, run_report, {"kind": "release", "changes": [], "commits": []}, list(issues.values()),
                       run_url=f"run-{i}", today=f"step-{i:03d}", root=str(REPO_ROOT))
        kinds.update(a.kind for a in actions)
        apply(issues, actions)
        previous = report
    print(f"\nreplayed {len(shas)} report versions: old mechanism {old_issues} issues; new: {len(issues)} issues, "
          f"{kinds['comment']} comments, {kinds['reopen']} reopens, {kinds['close']} closes")
    assert kinds["create"] == len(issues) == len(failing_keys)
    assert len(issues) * 4 < old_issues
