"""The backlog of version pairs to rerun, in batches the release check can be dispatched with.

The daily release check only runs what changed, so some results are never refreshed:
- failing pairs: a failure stays until a run covers the pair again (e.g. old OpenLineage versions no longer in any
  matrix), even when the expected events have been fixed since;
- gaps: pairs the scenario configs apply to that have no result, or lack a scenario that applies to them (e.g. a
  scenario added later only ran for the versions tested since).

A rerun replaces a pair's results (report.py), so it clears fixed failures and fills gaps. The universe is the
component versions of each producer (versions.json plus those in the report; for Spark only the tested Dataproc versions,
producer_versions.py) x the OpenLineage versions in the report, from the lowest of the producer's versions.json up (no
lower ones are tested; versions.json can set a higher minimum per component version);
a pair needs a scenario whose config applies to it and the OpenLineage artifacts the producer downloads.

Batches: the release check takes one matrix (component versions x OpenLineage versions) per producer, so pairs are
grouped by component versions with the same OpenLineage versions and cut into chunks. --spark-per-batch caps the
OpenLineage versions per Spark version (they run one after another on the version's cluster); --hive-per-batch and
--dbt-per-batch cap the pairs (each Hive pair is a cluster of its own, so it sets the quota used).
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from os.path import isdir, join

import producer_versions
from compare_releases import pair_is_tested, release_between

PRODUCERS = ["spark_dataproc", "hive_dataproc", "dbt"]
MAVEN = "https://repo1.maven.org/maven2/io/openlineage"
ARTIFACTS = {  # what each producer downloads for an OpenLineage version
    "spark_dataproc": lambda v: [f"{MAVEN}/openlineage-spark_2.12/{v}/openlineage-spark_2.12-{v}.jar"],
    "hive_dataproc": lambda v: [f"{MAVEN}/openlineage-hive/{v}/openlineage-hive-{v}.jar"],
    "dbt": lambda v: [f"https://pypi.org/pypi/openlineage-dbt/{v}/json"],
}
DEFAULT_SIZES = {"spark_dataproc": 7, "hive_dataproc": 5, "dbt": 20}


def version_key(v):
    return [int(p) for p in v.split(".")]


def plain_release(v):
    """x.y.z (OpenLineage, Spark) or x.y (Dataproc versions), not a snapshot or tag."""
    try:
        version_key(v)
        return len(v.split(".")) in (2, 3)
    except (AttributeError, ValueError):
        return False


def applies(config, component_version, openlineage_version):
    cv, ol = config.get("component_versions", {}), config.get("openlineage_versions", {})
    return (release_between(component_version, cv.get("min"), cv.get("max")) and
            release_between(openlineage_version, ol.get("min"), ol.get("max")))


def load_configs(producers_dir, component):
    scenarios_dir = join(producers_dir, component, "scenarios")
    configs = {}
    if not isdir(scenarios_dir):
        return configs
    for name in sorted(os.listdir(scenarios_dir)):
        path = join(scenarios_dir, name, "config.json")
        if os.path.isfile(path):
            with open(path) as f:
                configs[name] = json.load(f)
    return configs


def url_exists(url):
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=30):
            return True
    except urllib.error.HTTPError as error:
        if error.code == 405:  # PyPI's JSON API doesn't take HEAD
            try:
                with urllib.request.urlopen(url, timeout=30):
                    return True
            except urllib.error.URLError:
                return False
        return False
    except urllib.error.URLError:
        return False


def backlog(report, configs, versions, published, pending=()):
    """{component: {(component_version, openlineage_version): reason}}.

    configs: {component: {scenario: config}}; versions: {component: versions.json}; published(component, ol) -> bool;
    pending: pending_runs.json entries (the release check retries them anyway)."""
    ols = sorted({c.get("openlineage_version") for c in report if c.get("component_type") == "producer"
                  and plain_release(c.get("openlineage_version"))}, key=version_key)
    retried = {(p["component"], p.get("component_version"), p.get("openlineage_version")) for p in pending}
    result = {}
    for component in PRODUCERS:
        results = {(c.get("component_version"), c.get("openlineage_version")): c for c in report
                   if c.get("name") == component}
        component_versions = set(versions.get(component, {}).get("component_version", []))
        if versions.get(component, {}).get("component_version_source") != producer_versions.DATAPROC:
            component_versions |= {cv for cv, _ in results if plain_release(cv)}  # not those no longer tested
        floor = min(versions.get(component, {}).get("openlineage_versions", []), key=version_key, default=None)
        todo = {}
        for cv in sorted(component_versions, key=version_key):
            for ol in ols:
                if floor and version_key(ol) < version_key(floor):
                    continue
                if not pair_is_tested(versions.get(component, {}), cv, ol):
                    continue
                applicable = [s for s, config in configs.get(component, {}).items() if applies(config, cv, ol)]
                if not applicable or (component, cv, ol) in retried:
                    continue
                entry = results.get((cv, ol))
                if entry is None:
                    reason = "no result"
                else:
                    ran = {s["name"]: s for s in entry.get("scenarios", [])}
                    missing = [s for s in applicable if s not in ran]
                    failing = [s for s, r in ran.items() if r.get("status") == "FAILURE"]
                    if failing:
                        reason = "failing: " + ", ".join(sorted(failing))
                    elif missing:
                        reason = "missing: " + ", ".join(missing)
                    else:
                        continue
                if not published(component, ol):
                    continue
                todo[(cv, ol)] = reason
        if todo:
            result[component] = todo
    return result


def matrices(pairs, per_batch, per_component_version):
    """The pairs of one component as release-check matrices, in batch order.

    per_component_version: per_batch caps the OpenLineage versions per component version (Spark) instead of the pairs."""
    by_cv = {}
    for cv, ol in pairs:
        by_cv.setdefault(cv, []).append(ol)
    groups = {}  # component versions with the same OpenLineage versions share a matrix
    for cv, ols in by_cv.items():
        groups.setdefault(tuple(sorted(ols, key=version_key)), []).append(cv)
    result = []
    for ols, cvs in sorted(groups.items(), key=lambda g: (-len(g[0]), g[1])):
        cvs = sorted(cvs, key=version_key)
        step = per_batch if per_component_version else max(1, per_batch // len(cvs))
        for i in range(0, len(ols), step):
            result.append({"openlineage_versions": list(ols[i:i + step]), "component_version": cvs})
    return result


def batches(todo, sizes=None):
    """[{component: matrix}]: batch i takes the i-th matrix of each component."""
    sizes = {**DEFAULT_SIZES, **(sizes or {})}
    per_component = {c: matrices(list(pairs), sizes[c], c == "spark_dataproc") for c, pairs in todo.items()}
    count = max((len(m) for m in per_component.values()), default=0)
    return [{c: m[i] for c, m in per_component.items() if i < len(m)} for i in range(count)]


def dispatch_inputs(batch, remaining):
    """The release check's workflow_dispatch inputs for one batch; `backlog` hands the rest on."""
    inputs = {"run_dataplex": "false", "notify": "false", "backlog": json.dumps(remaining, separators=(",", ":"))}
    for component, run_input, matrix_input in [("spark_dataproc", "run_spark_dataproc", "spark_matrix"),
                                               ("hive_dataproc", "run_hive_dataproc", "hive_matrix"),
                                               ("dbt", "run_dbt", "dbt_matrix")]:
        if component in batch:
            inputs[run_input] = "true"
            inputs[matrix_input] = json.dumps(batch[component], separators=(",", ":"))
        else:
            inputs[run_input] = "false"
    return inputs


def summary(todo, planned):
    lines = [f"### Rerun backlog: {sum(len(p) for p in todo.values())} version pairs in {len(planned)} batches", ""]
    for component, pairs in todo.items():
        reasons = {}
        for (cv, ol), reason in pairs.items():
            reasons.setdefault(reason.split(":")[0], []).append(f"{cv} × {ol}")
        lines.append(f"- **{component}**: " + "; ".join(f"{r} {len(p)}" for r, p in sorted(reasons.items())))
    lines += ["", "| Batch | " + " | ".join(PRODUCERS) + " |", "|---|" + "---|" * len(PRODUCERS)]
    for i, batch in enumerate(planned, 1):
        cells = []
        for c in PRODUCERS:
            m = batch.get(c)
            cells.append(f"{', '.join(m['component_version'])} × {len(m['openlineage_versions'])} OL" if m else "")
        lines.append(f"| {i} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", default="generated-files/report.json")
    parser.add_argument("--pending", default="generated-files/pending_runs.json")
    parser.add_argument("--producers-dir", default="producer")
    for component, size in DEFAULT_SIZES.items():
        flag = {"spark_dataproc": "spark", "hive_dataproc": "hive", "dbt": "dbt"}[component]
        parser.add_argument(f"--{flag}-per-batch", type=int, default=size)
    parser.add_argument("--out", required=True, help="the batches, a JSON list")
    parser.add_argument("--summary", help="append the plan as Markdown (e.g. $GITHUB_STEP_SUMMARY)")
    args = parser.parse_args(argv)

    with open(args.report) as f:
        report = json.load(f)
    pending = []
    if os.path.isfile(args.pending):
        with open(args.pending) as f:
            pending = json.load(f)
    configs = {c: load_configs(args.producers_dir, c) for c in PRODUCERS}
    versions = {}
    for c in PRODUCERS:
        if os.path.isfile(join(args.producers_dir, c, "versions.json")):
            versions[c] = producer_versions.load(args.producers_dir, c)
    cache = {}

    def published(component, ol):
        if (component, ol) not in cache:
            cache[(component, ol)] = all(url_exists(u) for u in ARTIFACTS[component](ol))
        return cache[(component, ol)]

    todo = backlog(report, configs, versions, published, pending)
    planned = batches(todo, {"spark_dataproc": args.spark_per_batch, "hive_dataproc": args.hive_per_batch,
                             "dbt": args.dbt_per_batch})
    with open(args.out, "w") as f:
        json.dump(planned, f)
    text = summary(todo, planned)
    print(text)
    if args.summary:
        with open(args.summary, "a") as f:
            f.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
