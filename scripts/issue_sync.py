"""Keep one `compat-failure` issue per failing component + scenario in sync with the merged report.

The old notification opened a new issue for every run with a failure it hadn't seen for that exact component version ×
OpenLineage version, so a known failure came back as "new" with every release. Here an issue belongs to a scenario:

- created when the scenario first fails, @-mentioning its maintainers;
- commented on only when something is new: a test failing for a version pair it didn't fail for, or a new message.
  A repeat only refreshes the description (no notification);
- closed when the merged report has no failing test left for the scenario, reopened when it fails again.
- labelled `flaky` by a maintainer: never closed automatically, so a flaky scenario doesn't go through a close and
  a reopen every time its runs pass and fail in turn. A maintainer closes it by hand.

The description lists the failing tests with their version pairs and, per version pair, when it was first seen failing
and when a run last ran it: the daily check reruns only what changed, so an old failure stays until a run covers it
again. The report has no dates, so `--run-report` (this run's reports before the merge) says which pairs this run ran;
the others keep their date from the issue's hidden state.

Only issues with this script's marker are touched. --dry-run prints the plan.
"""
import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date

from describe_trigger import SHARED_PATHS, summary as trigger_summary
from issue_common import Action, Gh, Issue, component_path, format_actions, maintainers, owned_issues, render_body

LABEL = "compat-failure"
LABEL_COLOR = "D93F0B"
LABEL_DESCRIPTION = "A compatibility test fails (one issue per component and scenario, kept in sync by CI)"
FLAKY = "flaky"
MAX_BODY = 60000  # GitHub's limit is 65536 characters
MAX_DETAIL = 600
MAX_LISTED = 20  # new failures listed in one comment


VOLATILE = [(re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?"), "<time>"),
            (re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"), "<uuid>"),
            (re.compile(r"\b[0-9a-f]{16,}\b"), "<hex>"),
            (re.compile(r"\d{6,}"), "<n>")]


def normalize(detail):
    """Whitespace, and the IDs and timestamps that differ between runs (a job ID `attempt_timestamp_1747540808813`, the
    time of the event a consumer couldn't match).
    Short numbers stay: they carry meaning (e.g. "expected 2 result: 1")."""
    text = re.sub(r"\s+", " ", str(detail)).strip()
    for pattern, replacement in VOLATILE:
        text = pattern.sub(replacement, text)
    return text


def fingerprint(details):
    # distinct messages: a consumer missing 2 or 3 events of the same kind is the same failure
    joined = "\n".join(sorted({normalize(d) for d in details}))
    return hashlib.sha1(joined.encode()).hexdigest()[:10]


def pair_label(component_version, openlineage_version):
    parts = [component_version or "", f"OL {openlineage_version}" if openlineage_version else ""]
    return " × ".join(p for p in parts if p) or "any version"


@dataclass
class Failure:
    component_version: str
    openlineage_version: str
    test: str
    validation_type: str
    details: list

    @property
    def pair(self):
        return pair_label(self.component_version, self.openlineage_version)

    @property
    def fingerprint(self):
        return fingerprint(self.details)


@dataclass
class ScenarioFailures:
    component: str
    component_type: str
    scenario: str
    failures: list = field(default_factory=list)

    @property
    def key(self):
        return f"scenario:{self.component}/{self.scenario}"

    @property
    def title(self):
        return f"[{self.component}/{self.scenario}] failing"


def failing_scenarios(report):
    """{key: ScenarioFailures} for every scenario with a failing test in the report (a list of component entries)."""
    result = {}
    for component in report:
        name, ctype = component.get("name", ""), component.get("component_type", "producer")
        for scenario in component.get("scenarios", []):
            failed = [t for t in scenario.get("tests", []) if t.get("status") == "FAILURE"]
            if not failed:
                continue
            entry = ScenarioFailures(name, ctype, scenario.get("name", ""))
            entry = result.setdefault(entry.key, entry)
            for test in failed:
                entry.failures.append(Failure(component.get("component_version") or "",
                                              component.get("openlineage_version") or "", test.get("name", ""),
                                              test.get("validation_type", ""), list(test.get("details") or [])))
    return result


def all_scenarios(report):
    """Every (component, scenario) in the report, failing or not."""
    return {f"scenario:{c.get('name', '')}/{s.get('name', '')}" for c in report for s in c.get("scenarios", [])}


def ran_pairs(run_report):
    """{(component, component_version, openlineage_version)} this run produced a report for."""
    return {(c.get("name", ""), c.get("component_version") or "", c.get("openlineage_version") or "")
            for c in run_report}


# ---------- culprit ----------

def culprit(component, failure, trigger, ran):
    """The likely reason a failure is new, by the first matching rule (design: suite-1, Behaviour 2)."""
    if not ran:
        return "not run in this run (found in the report)"
    changes = trigger.get("changes", [])
    for change in changes:
        if change["component"] == "openlineage" and change.get("to") and change["to"] == failure.openlineage_version:
            return f"OpenLineage release ({change['from']} → {change['to']})"
    for change in changes:
        if component == "dbt" and change["component"] == "dbt":
            return f"dbt release ({change['from']} → {change['to']})"
    if component in ("spark_dataproc", "hive_dataproc"):
        for c in changes:  # Dataproc versions (Spark): only the failing pair's version
            if c["component"] == "dataproc" and c.get("version") and c["version"] == failure.component_version:
                return f"Dataproc release ({c['version']}: {c['from'] or 'new'} → {c['to']})"
        families = [c["family"] for c in changes if c["component"] == "dataproc" and c.get("family")]
        if families:
            return f"Dataproc image update ({', '.join(families)})"
    own = [component_path("producer", component) + "/", component_path("consumer", component) + "/",
           "consumer/scenarios/", *SHARED_PATHS]
    commits = [c for c in trigger.get("commits", []) if any(p.startswith(tuple(own)) for p in c.get("paths", []))]
    if commits:
        listed = ", ".join(f"{c['sha'][:7]} {c['subject']}" for c in commits[:5])
        return f"change in this repo ({listed}{', …' if len(commits) > 5 else ''})"
    if trigger.get("kind") == "historical_rerun":
        return "historical rerun (this version pair isn't in the daily matrices)"
    if any(c["component"] == "spec" for c in changes):
        return "OpenLineage spec change"
    return "unknown (no version change: a flaky run or the environment)"


# ---------- rendering ----------

def code_block(text):
    text = str(text)
    if len(text) > MAX_DETAIL:
        text = text[:MAX_DETAIL] + " …"
    return "```\n" + text.replace("```", "'''") + "\n```"


def grouped(failures):
    """[(test, validation_type, details, [pairs])]: one group per test and message, version pairs merged."""
    groups = {}
    for f in failures:
        group = groups.setdefault((f.test, f.fingerprint), [f.test, f.validation_type, f.details, []])
        group[3].append(f.pair)
    return sorted((tuple(g) for g in groups.values()), key=lambda g: (g[0], g[3]))


def pairs_text(pairs):
    """`3.5.1 × OL 1.33.0, 1.34.0; 3.3.2 × OL 1.55.0` (component version first)."""
    by_component = {}
    for pair in pairs:
        head, _, tail = pair.partition(" × ")
        if tail:
            by_component.setdefault(head, []).append(tail.removeprefix("OL "))
        else:
            by_component.setdefault("", []).append(head)
    parts = []
    for head, tails in by_component.items():
        if head:
            parts.append(f"{head} × OL {', '.join(sorted(tails, key=version_key))}")
        else:
            parts.extend(sorted(tails, key=version_key))
    return "; ".join(parts)


def version_key(v):
    return [int(p) if p.isdigit() else p for p in re.split(r"[.\- ]", v.removeprefix("OL "))]


def when(entry, since):
    if not entry:
        return f"before {since}"
    return f"[{entry['date']}]({entry['url']})" if entry.get("url") else entry["date"]


def render_text(scenario, state, run_url, trigger, mentions, with_details=True, news=""):
    failures = scenario.failures
    pairs = sorted({f.pair for f in failures}, key=version_key)
    lines = [f"**{scenario.component} / {scenario.scenario}** fails: {len({f.test for f in failures})} test(s) in "
             f"{len(pairs)} version pair(s) of the merged report (`generated-files/report.json`).",
             "",
             f"**Latest sync:** {run_url or 'local'} (triggered by: {trigger_summary(trigger)})"]
    if news:
        lines += ["", news]
    lines += ["", "### Failing tests", ""]
    for test, validation_type, details, test_pairs in grouped(failures):
        lines.append(f"- `{test}` ({validation_type or 'unknown'}) on {pairs_text(test_pairs)}")
        if with_details:
            for detail in details[:3]:
                lines.append("")
                lines.append("  " + code_block(detail).replace("\n", "\n  "))
            if len(details) > 3:
                lines.append(f"  … {len(details) - 3} more, see the report")
    lines += ["", "### Version pairs", "",
              "The daily check reruns only what changed: a pair stays failing here until a run covers it again "
              "(a manual full run, or the monthly rerun of historical failures).", "",
              "| Version pair | First seen failing | Last run |", "|---|---|---|"]
    since = state.get("since", "")
    for pair in pairs:
        lines.append(f"| {pair} | {when(state.get('first_seen', {}).get(pair), since)} "
                     f"| {when(state.get('last_run', {}).get(pair), since)} |")
    component, scenario_only = mentions
    if component or scenario_only:
        lines += ["", f"**Maintainers:** {' '.join(component)}"
                      + (f" (scenario: {' '.join(scenario_only)})" if scenario_only else "")]
    if state.get("supersedes"):
        lines += ["", "Supersedes the earlier per-run issues " + ", ".join(f"#{n}" for n in state["supersedes"]) + "."]
    lines += ["", "Closed automatically when no failing test is left for this scenario in the report. "
                  f"A flaky scenario can be labelled `{FLAKY}`: it then stays open until closed by hand."]
    return "\n".join(lines)


def render(scenario, state, run_url, trigger, mentions, news=""):
    body = render_body(scenario.key, render_text(scenario, state, run_url, trigger, mentions, news=news), state)
    if len(body) > MAX_BODY:
        text = render_text(scenario, state, run_url, trigger, mentions, with_details=False)
        body = render_body(scenario.key, text + "\n\n_Failure messages left out (too long); see the report._", state)
    if len(body) > MAX_BODY:
        room = MAX_BODY - len(render_body(scenario.key, "", state)) - 200
        text = render_text(scenario, state, run_url, trigger, mentions, with_details=False)[:max(room, 0)]
        body = render_body(scenario.key, text + "\n\n… _cut (too long); see `generated-files/report.json`._", state)
    return body


def news_text(scenario, new, changed, trigger, ran, run_url):
    """What's new in this run, for a comment (or the body of a new issue)."""
    lines = [f"**New in {run_url or 'this run'}** (triggered by: {trigger_summary(trigger)})", ""]
    items = [(f, "fails") for f in new] + [(f, "fails with a new message") for f in changed]
    for f, what in items[:MAX_LISTED]:
        is_ran = (scenario.component, f.component_version, f.openlineage_version) in ran
        lines.append(f"- `{f.test}` {what} on {f.pair}. Likely culprit: {culprit(scenario.component, f, trigger, is_ran)}")
        if f.details:
            lines.append("")
            lines.append("  " + code_block(normalize(f.details[0])).replace("\n", "\n  "))
    if len(items) > MAX_LISTED:
        lines.append(f"- … and {len(items) - MAX_LISTED} more (see the description)")
    return "\n".join(lines)


# ---------- plan ----------

def encode_failures(failures):
    """{pair: {test: fingerprint}} → {pairs: [...], failures: {test: {fingerprint: [pair index]}}}: the state block of
    a scenario failing in 60 tests × 26 version pairs would otherwise not fit into the issue."""
    pairs = sorted(failures, key=version_key)
    index = {p: i for i, p in enumerate(pairs)}
    encoded = {}
    for pair, tests in failures.items():
        for test, fp in tests.items():
            encoded.setdefault(test, {}).setdefault(fp, []).append(index[pair])
    for tests in encoded.values():
        for indices in tests.values():
            indices.sort()
    return {"pairs": pairs, "failures": encoded}


def decode_failures(state):
    pairs = state.get("pairs", [])
    decoded = {}
    for test, fps in state.get("failures", {}).items():
        for fp, indices in fps.items():
            for i in indices:
                if i < len(pairs):
                    decoded.setdefault(pairs[i], {})[test] = fp
    return decoded


def plan(report, run_report, trigger, issues, run_url="", today=None, supersedes=None, root="."):
    """The actions that bring the `compat-failure` issues in line with `report` (the merged report.json).

    run_report: the reports of this run only (for the "last run" dates and the culprit); trigger: describe_trigger.py's
    JSON; issues: the existing issues with the label; supersedes: {key: [old issue numbers]} (the one-off cleanup)."""
    today = today or date.today().isoformat()
    supersedes = supersedes or {}
    failing = failing_scenarios(report)
    ran = ran_pairs(run_report)
    owned = owned_issues(issues)
    actions = []
    run_entry = {"date": today, "url": run_url} if run_url else {"date": today}

    for key, scenario in sorted(failing.items()):
        existing = owned.get(key)
        old = existing.stored_state if existing else {}
        old_failures = decode_failures(old)  # empty after the bot closed the issue: what fails then fails again
        current = {}
        for f in scenario.failures:
            current.setdefault(f.pair, {})[f.test] = f.fingerprint
        new = [f for f in scenario.failures if f.test not in old_failures.get(f.pair, {})]
        changed = [f for f in scenario.failures if f.test in old_failures.get(f.pair, {})
                   and old_failures[f.pair][f.test] != f.fingerprint]

        state = {**encode_failures(current), "since": old.get("since", today)}
        first_seen, last_run = old.get("first_seen", {}), old.get("last_run", {})
        state["first_seen"] = {p: first_seen[p] for p in current if p in first_seen}
        state["last_run"] = {p: last_run[p] for p in current if p in last_run}
        for f in scenario.failures:
            if (scenario.component, f.component_version, f.openlineage_version) in ran:
                state["last_run"][f.pair] = run_entry
                if f.pair not in old_failures:
                    state["first_seen"][f.pair] = run_entry
        old_supersedes = old.get("supersedes", [])
        if old_supersedes or supersedes.get(key):
            state["supersedes"] = sorted(set(old_supersedes) | set(supersedes.get(key, [])))

        component_m, scenario_m = maintainers(scenario.component_type, scenario.component, scenario.scenario, root)
        if existing is None:
            news = news_text(scenario, new, [], trigger, ran, run_url) if any(
                (scenario.component, f.component_version, f.openlineage_version) in ran for f in new) else ""
            mentions = ([f"@{m}" for m in component_m], [f"@{m}" for m in scenario_m])
            actions.append(Action("create", key, title=scenario.title, labels=[LABEL],
                                  body=render(scenario, state, run_url, trigger, mentions, news)))
            continue
        # mentions only at creation (it subscribes them); later bodies name them without notifying again
        mentions = ([f"`{m}`" for m in component_m], [f"`{m}`" for m in scenario_m])
        body = render(scenario, state, run_url, trigger, mentions)
        title = scenario.title if scenario.title != existing.title else None
        if not existing.is_open:
            if new or changed:
                actions.append(Action("reopen", key, existing.number, title=title, body=body,
                                      comment="Failing again.\n\n" + news_text(scenario, new, changed, trigger, ran,
                                                                               run_url)))
            continue  # closed by hand while failing: left alone until something new fails
        if new or changed:
            actions.append(Action("comment", key, existing.number, title=title, body=body,
                                  comment=news_text(scenario, new, changed, trigger, ran, run_url)))
        elif body != existing.body or title:
            actions.append(Action("update", key, existing.number, title=title, body=body))

    for key, existing in sorted(owned.items()):
        if key in failing or not existing.is_open or not key.startswith("scenario:"):
            continue
        old = existing.stored_state
        reason = "no failing test is left for this scenario in the report"
        if key not in all_scenarios(report):
            reason = "the scenario is no longer in the report"
        state = {"failures": {}, "since": old.get("since", today)}
        if old.get("supersedes"):
            state["supersedes"] = old["supersedes"]
        body = render_body(key, f"No failures left after {run_url or 'the latest sync'}: {reason}.", state)
        if FLAKY in existing.labels:
            # stays open; the description says so, without a notification
            body = render_body(key, f"No failures left after {run_url or 'the latest sync'}: {reason}. Labelled "
                                    f"`{FLAKY}`, so it stays open: close it by hand once the flakiness is fixed.", state)
            if body != existing.body:
                actions.append(Action("update", key, existing.number, body=body))
            continue
        actions.append(Action("close", key, existing.number, body=body,
                              comment=f"No failures left after {run_url or 'the latest sync'}: {reason}."))
    return actions


def load(path, default):
    if not path:
        return default
    with open(path) as f:
        return json.load(f)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", required=True, help="the merged report (updated-report.json or report.json)")
    parser.add_argument("--run-report", help="this run's reports before the merge (new-report.json)")
    parser.add_argument("--trigger", help="describe_trigger.py's trigger.json")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--supersedes", help="JSON {key: [old issue numbers]} listed in the new issues (cleanup)")
    parser.add_argument("--issues-file", help="JSON list of {number, title, body, state} instead of asking GitHub")
    parser.add_argument("--dry-run", action="store_true", help="print the planned changes, change nothing")
    args = parser.parse_args(argv)

    gh = Gh(args.repo)
    issues = [Issue(**i) for i in load(args.issues_file, [])] if args.issues_file else gh.list_issues(LABEL)
    actions = plan(load(args.report, []), load(args.run_report, []), load(args.trigger, {"kind": "manual"}), issues,
                   run_url=args.run_url, supersedes=load(args.supersedes, {}))
    if args.dry_run:
        print(format_actions(actions))
        return 0
    if actions:
        gh.ensure_label(LABEL, LABEL_COLOR, LABEL_DESCRIPTION)
        gh.apply(actions)
    for action in actions:
        print(f"{action.kind} {f'#{action.issue}' if action.issue else ''} {action.key}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
