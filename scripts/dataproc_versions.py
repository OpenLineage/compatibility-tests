"""Which Dataproc versions exist, their current release and components, and what's wrong with them.

  detect  reads the docs (dataproc_docs.py) into the state file, generated-files/dataproc_versions.json:
          {min_version, versions: {"2.3": {image_version, release_page, released_on, supported_until, available_until,
          release, release_date, components}}}. Only Debian versions from min_version up are kept. The current release
          is the newest column of the version's release page: it's what a cluster created with the image version gets
          (the images' goog-dataproc-version labels lag behind). Also writes the problems found as checks (JSON).
          A version whose docs can't be read keeps its last known dates and components; its release is then the
          newest labelled image of its family in the GCP image list, when that's newer than the known one.
  changed prints the tested versions that are new or got a new release between two state files, as a JSON list.
  issues  keeps one `dataproc-check` issue per problem in sync with the checks (--dry-run prints the plan).

Problems (each an issue, key dataproc:<check>:<version or "list">):
  docs-unreadable     a docs page can't be fetched or parsed; the state keeps what it had. Closes when readable again.
  no-support-dates    the version list gives no "Supported until" date. Closes when it does.
  support-ending      support ends within SUPPORT_WARNING_DAYS; closes (saying so) when the version is no longer tested.
  components-changed  a new release changed a watched component within the version; closed by hand, once the
                      libraries the tests use were checked.
"""
import argparse
import json
import re
import subprocess
import sys
import time
import urllib.request
from datetime import date

from ci_alarm import Check, plan
from compare_releases import version_to_number
from dataproc_docs import COMPONENTS, VERSION_LIST, DocsLayoutError, parse_release_page, parse_version_list
from issue_common import Gh, Issue, format_actions, owned_issues

LABEL = "dataproc-check"
LABEL_COLOR = "1D76DB"
LABEL_DESCRIPTION = "A Dataproc version the tests run on needs attention"
SUPPORT_WARNING_DAYS = 30
KEY_PREFIX = "dataproc:"
STATE_FILE = "generated-files/dataproc_versions.json"


def fetch(url, attempts=3):
    for attempt in range(attempts):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "compatibility-tests"})
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read().decode("utf-8")
        except OSError:
            if attempt == attempts - 1:
                raise
            time.sleep(5 * (attempt + 1))


def family(image_version):
    """'2.3-debian12' -> 'dataproc-2-3-deb12', the image family in the cloud-dataproc project."""
    version, os_name = image_version.split("-", 1)
    return f"dataproc-{version.replace('.', '-')}-{os_name.replace('debian', 'deb')}"


def labelled_release(image_family):
    """The newest release with an image labelled goog-dataproc-version (e.g. 2-3-39-debian12 -> 2.3.39), or None."""
    result = subprocess.run(["gcloud", "compute", "images", "list", "--project", "cloud-dataproc",
                             "--no-standard-images", "--show-deprecated", f"--filter=family={image_family}",
                             "--format=json"], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"::warning::listing the {image_family} images failed: {result.stderr.strip()}", file=sys.stderr)
        return None
    releases = [m.group(1).replace("-", ".") for image in json.loads(result.stdout)
                if (m := re.fullmatch(r"(\d+-\d+-\d+)-.+", image.get("labels", {}).get("goog-dataproc-version", "")))]
    return max(releases, key=version_to_number, default=None)


def last_known(old, labelled):
    """The release part of the state when the docs can't be read: the known components, the release from the image
    labels if newer."""
    known = {k: old[k] for k in ("release", "release_date", "components") if k in old}
    label = labelled(family(old["image_version"]))
    if label and version_to_number(label) > version_to_number(old["release"]):
        return {**known, "release": label, "release_date": None}
    return known


def days_until(day, today):
    return (date.fromisoformat(day) - today).days


def tested(state, today):
    """Versions the tests run on: from min_version up, still supported."""
    return sorted((v for v, info in state["versions"].items()
                   if info.get("supported_until") and days_until(info["supported_until"], today) > 0),
                  key=version_to_number)


def check(key, alarm, title="", text="", signature=(), resolved=""):
    return Check(key=KEY_PREFIX + key, alarm=alarm, title=title, text=text, signature=list(signature),
                 changed_comment=lambda old: text, resolved_comment=resolved)


def unreadable(what, url, error):
    return check(f"docs-unreadable:{what}", True, f"Dataproc docs unreadable: {url}",
                 f"The Dataproc version detector (`scripts/dataproc_versions.py`) can't read {url}:\n\n"
                 f"```\n{error}\n```\n\n"
                 f"Until it can, `{STATE_FILE}` keeps the last known support dates and components, and new releases "
                 f"are taken from the images' `goog-dataproc-version` labels, which lag behind the docs by weeks. "
                 f"{'New Dataproc versions are not detected. ' if what == 'list' else ''}"
                 f"If the page layout changed, update `scripts/dataproc_docs.py`.",
                 [str(error)])


def readable(what, url):
    return check(f"docs-unreadable:{what}", False, resolved=f"{url} can be read again.")


def component_changes(old, new):
    """[(component, old version, new version)] of the watched components."""
    return [(key, old.get(key), new.get(key)) for key in COMPONENTS if old.get(key) != new.get(key)]


def version_checks(version, info, old, today):
    checks = []
    if info.get("supported_until") is None:
        checks.append(check(f"no-support-dates:{version}", True, f"Dataproc {version}: no support end date",
                            f"The [image version list]({VERSION_LIST}#debian_images) gives no \"Supported until\" "
                            f"date for `{info['image_version']}`, so it's tested without an end date."))
    else:
        checks.append(check(f"no-support-dates:{version}", False, resolved="The docs give a support end date now."))
        left = days_until(info["supported_until"], today)
        checks.append(check(
            f"support-ending:{version}", 0 < left <= SUPPORT_WARNING_DAYS,
            f"Dataproc {version} support ends on {info['supported_until']}",
            f"Dataproc `{info['image_version']}` is supported until {info['supported_until']} ({left} days), "
            f"available until {info.get('available_until') or 'unknown'} "
            f"([image version list]({VERSION_LIST}#debian_images)). From then on it's no longer tested; its results "
            f"stay in the report.",
            resolved=(f"Support ended on {info['supported_until']}: Dataproc {version} is no longer tested."
                      if left <= 0 else f"Support for Dataproc {version} now ends on {info['supported_until']}.")))
    if old and old.get("release") != info.get("release"):
        changes = component_changes(old.get("components", {}), info.get("components", {}))
        if changes:
            rows = "\n".join(f"| {key} | {a or '-'} | {b or '-'} |" for key, a, b in changes)
            checks.append(check(
                f"components-changed:{version}", True,
                f"Dataproc {version}: components changed in {info['release']}",
                f"Dataproc {info['release']} ([release page]({info['release_page']})) changed components that "
                f"releases of one version normally keep:\n\n"
                f"| Component | {old.get('release')} | {info['release']} |\n|---|---|---|\n{rows}\n\n"
                f"Check that the libraries the tests add still fit (`producer/spark_dataproc/runner/cluster.json`, "
                f"`producer/hive_dataproc/runner/cluster.json`), then close this issue.",
                [info["release"]] + [f"{key}={b}" for key, _, b in changes]))
    return checks


def detect(state, today, get, labelled):
    """(new state, checks). get(url) -> the page's HTML (fetch); labelled(image family) -> its newest labelled
    release or None (labelled_release), only asked when the docs can't be read."""
    min_version = state["min_version"]
    old_versions = state.get("versions", {})
    try:
        listed = parse_version_list(get(VERSION_LIST))
    except (OSError, DocsLayoutError) as error:
        versions = {v: {**old, **last_known(old, labelled)} for v, old in old_versions.items()}
        return {"min_version": min_version, "versions": versions}, [unreadable("list", VERSION_LIST, error)]
    checks = [readable("list", VERSION_LIST)]
    versions = {}
    for version, info in sorted(listed.items(), key=lambda item: version_to_number(item[0])):
        if version_to_number(version) < version_to_number(min_version):
            continue
        old = old_versions.get(version)
        try:
            release = parse_release_page(get(info["release_page"]), version)
        except (OSError, DocsLayoutError) as error:
            checks.append(unreadable(version, info["release_page"], error))
            if old is None:
                continue  # a new version is added once its components are known
            release = last_known(old, labelled)
        else:
            checks.append(readable(version, info["release_page"]))
        versions[version] = {**info, **release}
        checks += version_checks(version, versions[version], old, today)
    return {"min_version": min_version, "versions": versions}, checks


def changed(old, new, today):
    """Tested versions of `new` that `old` doesn't have, or with another release."""
    before = old.get("versions", {})
    return [v for v in tested(new, today)
            if v not in before or before[v].get("release") != new["versions"][v].get("release")]


def changes_summary(old, new, today):
    """Markdown: what changed and which versions are tested."""
    lines = []
    old_versions = old.get("versions", {})
    for version, info in new["versions"].items():
        before = old_versions.get(version)
        if before is None:
            lines.append(f"- new version **{version}**: release {info['release']}, Spark {info['components'].get('spark')}"
                         f", Hive {info['components'].get('hive', '-')}")
        elif before.get("release") != info["release"]:
            lines.append(f"- **{version}**: new release {before.get('release')} → {info['release']}")
    for version in old_versions.keys() - new["versions"].keys():
        lines.append(f"- **{version}** no longer listed")
    tested_versions = ", ".join(tested(new, today)) or "none"
    return "\n".join(["### Dataproc versions", *(lines or ["- no new versions or releases"]),
                      f"- tested: {tested_versions}"])


def check_to_json(c):
    return {"key": c.key, "alarm": c.alarm, "title": c.title, "text": c.text, "signature": c.signature,
            "resolved_comment": c.resolved_comment}


def check_from_json(d):
    return Check(key=d["key"], alarm=d["alarm"], title=d["title"], text=d["text"], signature=d["signature"],
                 changed_comment=lambda old: d["text"], resolved_comment=d["resolved_comment"])


def issue_checks(checks, state, issues):
    """The checks, plus closing the open issues of versions no longer kept in the state."""
    keys = {c.key for c in checks}
    for key, issue in owned_issues(issues).items():
        version = key.rsplit(":", 1)[-1]
        if (issue.is_open and key.startswith(KEY_PREFIX) and key not in keys and version != "list"
                and version not in state["versions"]):
            checks.append(Check(key=key, alarm=False,
                                resolved_comment=f"Dataproc {version} is no longer listed or tested."))
    return checks


def load(path):
    with open(path) as f:
        return json.load(f)


def write(path, data):
    with open(path, "w") as f:
        f.write(json.dumps(data, indent=2) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    det = sub.add_parser("detect", help="read the docs into the state file and list the problems")
    det.add_argument("--state", default=STATE_FILE)
    det.add_argument("--out", required=True, help="the updated state file")
    det.add_argument("--checks", required=True, help="the problems found, for `issues`")
    det.add_argument("--today", type=date.fromisoformat, default=date.today())
    chg = sub.add_parser("changed", help="tested versions that are new or got a new release, as a JSON list")
    chg.add_argument("--old", default=STATE_FILE)
    chg.add_argument("--new", required=True, help="missing: nothing changed")
    chg.add_argument("--today", type=date.fromisoformat, default=date.today())
    iss = sub.add_parser("issues", help="sync the dataproc-check issues with the checks")
    iss.add_argument("--checks", required=True)
    iss.add_argument("--state", required=True, help="the updated state file")
    iss.add_argument("--repo", required=True)
    iss.add_argument("--dry-run", action="store_true", help="print the planned changes, change nothing")
    iss.add_argument("--issues-file", help="JSON list of {number, title, body, state} instead of asking GitHub")
    args = parser.parse_args(argv)

    if args.command == "detect":
        old = load(args.state)
        new, checks = detect(old, args.today, fetch, labelled_release)
        write(args.out, new)
        write(args.checks, [check_to_json(c) for c in checks])
        print(changes_summary(old, new, args.today))
        for c in checks:
            if c.alarm:
                print(f"- problem: {c.title}")
        return 0

    if args.command == "changed":
        old = load(args.old)
        try:
            new = load(args.new)
        except FileNotFoundError:
            new = old
        print(json.dumps(changed(old, new, args.today)))
        return 0

    gh = Gh(args.repo)
    issues = [Issue(**i) for i in load(args.issues_file)] if args.issues_file else gh.list_issues(LABEL)
    checks = issue_checks([check_from_json(c) for c in load(args.checks)], load(args.state), issues)
    actions = plan(checks, issues, label=LABEL)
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
