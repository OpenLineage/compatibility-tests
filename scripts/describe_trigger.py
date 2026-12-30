"""Describe what triggered a run of the release check or the spec-change check, as trigger.json for issue_sync.py.

  kind     release | spec_change | manual | historical_rerun
  changes  [{component: openlineage|dbt|dataproc, from, to, family?, version?}]: new releases picked up by this run
           (release check: releases.json vs updated-releases.json, Dataproc image families; dataproc_versions.json vs
           the detected one, Dataproc versions), or [{component: spec, name, from, to}] for spec changes
  commits  [{sha, subject, paths}]: commits to this repo since the last `[bot] update report` commit that touched a
           producer, a consumer or the shared code (bot commits left out)

Prints the JSON and writes it to --out.
"""
import argparse
import json
import subprocess
import sys

SHARED_PATHS = ["scripts/", ".github/", "dev/"]
WATCHED_PATHS = ["producer/", "consumer/", *SHARED_PATHS]
BOT_PREFIX = "[bot]"
LAST_REPORT_GREP = r"^\[bot\] update report"


def load(path, default):
    if not path:
        return default
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def release_changes(old, new):
    """old/new: releases.json lists of {name, latest_version}."""
    before = {r["name"]: r.get("latest_version", "") for r in old}
    changes = []
    for release in new:
        name, version = release["name"], release.get("latest_version", "")
        if before.get(name, "") == version:
            continue
        if name == "openlineage":
            changes.append({"component": "openlineage", "from": before.get(name, ""), "to": version})
        elif name == "dbt":
            changes.append({"component": "dbt", "from": before.get(name, ""), "to": version})
        elif name.startswith("dataproc-"):
            changes.append({"component": "dataproc", "family": name, "from": before.get(name, ""), "to": version})
    return changes


def dataproc_changes(old, new):
    """old/new: dataproc_versions.json states. A new version has from ""."""
    before = old.get("versions", {})
    return [{"component": "dataproc", "version": version, "from": before.get(version, {}).get("release", ""),
             "to": info.get("release", "")}
            for version, info in new.get("versions", {}).items()
            if before.get(version, {}).get("release") != info.get("release")]


def spec_version(v):
    return ".".join(str(v.get(p, "")) for p in ("major", "minor", "patch")) if isinstance(v, dict) else str(v)


def spec_changes(old, new):
    """old/new: spec_versions.json maps {name: {major, minor, patch}}."""
    return [{"component": "spec", "name": name, "from": spec_version(old[name]) if name in old else "",
             "to": spec_version(version)}
            for name, version in sorted(new.items()) if name not in old or spec_version(old[name]) != spec_version(version)]


def git(*args, cwd=None):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True, cwd=cwd).stdout


def repo_commits(cwd=None, run=git):
    """Commits since the last report update that touched WATCHED_PATHS, newest first, without bot commits."""
    last = run("log", "-1", "--format=%H", f"--grep={LAST_REPORT_GREP}", "--extended-regexp", cwd=cwd).strip()
    revision = f"{last}..HEAD" if last else "HEAD~20..HEAD"
    out = run("log", "--format=%x00%H%x09%s", "--name-only", revision, "--", *WATCHED_PATHS, cwd=cwd)
    commits = []
    for chunk in out.split("\x00"):
        lines = [line for line in chunk.splitlines() if line.strip()]
        if not lines:
            continue
        sha, _, subject = lines[0].partition("\t")
        if subject.startswith(BOT_PREFIX):
            continue
        commits.append({"sha": sha, "subject": subject, "paths": lines[1:]})
    return commits


def describe(kind, changes, commits, run_url="", event=""):
    return {"kind": kind, "event": event, "run_url": run_url, "changes": changes, "commits": commits}


def summary(trigger):
    """One line, for issue bodies and comments."""
    parts = []
    for c in trigger.get("changes", []):
        if c["component"] == "openlineage":
            parts.append(f"OpenLineage {c['from']} → {c['to']}")
        elif c["component"] == "dbt":
            parts.append(f"dbt {c['from']} → {c['to']}")
        elif c["component"] == "dataproc" and c.get("version"):
            parts.append(f"Dataproc {c['version']} {c['from'] or 'new'} → {c['to']}")
        elif c["component"] == "dataproc":
            parts.append(f"Dataproc image family {c['family']} updated")
        elif c["component"] == "spec":
            parts.append(f"spec {c['name']} {c['from'] or 'new'} → {c['to']}")
    kind = trigger.get("kind")
    if kind == "manual":
        parts.insert(0, "manual run")
    elif kind == "historical_rerun":
        parts.insert(0, "rerun of historical failures")
    elif kind == "spec_change" and not parts:
        parts.append("OpenLineage spec change")
    commits = trigger.get("commits", [])
    if commits:
        parts.append(f"{len(commits)} commit{'s' if len(commits) != 1 else ''} to this repo since the last report")
    return ", ".join(parts) or "scheduled run, no version change"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--kind", required=True, choices=["release", "spec_change", "manual", "historical_rerun"])
    parser.add_argument("--event", default="", help="github.event_name")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--releases", help="releases.json before this run")
    parser.add_argument("--updated-releases", help="updated-releases.json (missing when nothing changed)")
    parser.add_argument("--dataproc-versions", help="dataproc_versions.json before this run")
    parser.add_argument("--updated-dataproc-versions", help="the detected Dataproc versions (missing: none detected)")
    parser.add_argument("--spec-versions", help="spec_versions.json before this run")
    parser.add_argument("--updated-spec-versions", help="updated spec versions (missing when nothing changed)")
    parser.add_argument("--no-commits", action="store_true", help="don't look at git history")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    changes = []
    if args.releases:
        old = load(args.releases, [])
        changes += release_changes(old, load(args.updated_releases, old))
    if args.dataproc_versions:
        old = load(args.dataproc_versions, {})
        changes += dataproc_changes(old, load(args.updated_dataproc_versions, old))
    if args.spec_versions:
        old = load(args.spec_versions, {})
        changes += spec_changes(old, load(args.updated_spec_versions, old))
    commits = []
    if not args.no_commits:
        try:
            commits = repo_commits()
        except subprocess.CalledProcessError as error:  # e.g. a shallow clone without the last report commit
            print(f"::warning::couldn't list the commits since the last report: {error.stderr.strip()}", file=sys.stderr)
    trigger = describe(args.kind, changes, commits, args.run_url, args.event)
    with open(args.out, "w") as f:
        json.dump(trigger, f, indent=2)
    print(json.dumps(trigger, indent=2))
    print(f"Trigger: {summary(trigger)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
