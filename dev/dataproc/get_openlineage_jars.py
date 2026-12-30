"""Downloads the OpenLineage jars a Dataproc producer installs on its cluster, and prints their paths, one per line.

  spark   openlineage-spark_<--scala, default 2.12> and transports-gcs
  hive    openlineage-hive (the GCS transport is a fixed snapshot, see producer/hive_dataproc/runner/create_cluster.sh)

--version takes the release from Maven Central. --snapshot takes the newest snapshot that OpenLineage's main build
published to Sonatype's snapshot repository, saved as <artifact>-<X.Y.Z>-SNAPSHOT.jar.

Only the standard library is used, so it runs before any dependencies are installed.
"""
import argparse
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

RELEASES = "https://repo1.maven.org/maven2/io/openlineage"
SNAPSHOTS = "https://central.sonatype.com/repository/maven-snapshots/io/openlineage"
JARS = {
    "spark": ["openlineage-spark_{scala}", "transports-gcs"],
    "hive": ["openlineage-hive"],
}
SNAPSHOT_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)-SNAPSHOT$")
ATTEMPTS = 5  # per download; waits 10, 20, 40, 80 s between them (or what Retry-After asks, up to 120 s)


def retry_after(error, attempt):
    """Seconds to wait before retrying, or None when retrying won't help (e.g. 404: the jar isn't there)."""
    if isinstance(error, urllib.error.HTTPError):
        if error.code != 429 and error.code < 500:
            return None
        header = error.headers.get("Retry-After", "") if error.headers else ""
        if header.isdigit():
            return min(int(header), 120)
    elif not isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError)):
        return None
    return 10 * 2 ** attempt


def fetch(url, open_url=urllib.request.urlopen, sleep=time.sleep):
    """The body of url. Maven Central answers bursts of downloads with 429, so those and network errors are retried."""
    for attempt in range(ATTEMPTS):
        try:
            with open_url(url, timeout=60) as response:
                return response.read()
        except Exception as error:
            wait = retry_after(error, attempt)
            if wait is None or attempt == ATTEMPTS - 1:
                raise
            print(f"{url}: {error}, retrying in {wait}s", file=sys.stderr)
            sleep(wait)


def latest_snapshot(artifact, get=fetch):
    """(X.Y.Z-SNAPSHOT, file name of its newest jar): Sonatype serves snapshots only under timestamped names."""
    versions = [v.text for v in ET.fromstring(get(f"{SNAPSHOTS}/{artifact}/maven-metadata.xml")).iter("version")]
    snapshots = [v for v in versions if v and SNAPSHOT_VERSION.match(v)]
    if not snapshots:
        raise RuntimeError(f"no snapshot of {artifact} in {SNAPSHOTS}")
    version = max(snapshots, key=lambda v: tuple(int(n) for n in SNAPSHOT_VERSION.match(v).groups()))
    metadata = ET.fromstring(get(f"{SNAPSHOTS}/{artifact}/{version}/maven-metadata.xml"))
    for snapshot in metadata.iter("snapshotVersion"):
        if snapshot.findtext("extension") == "jar" and not snapshot.findtext("classifier"):
            return version, f"{artifact}-{snapshot.findtext('value')}.jar"
    raise RuntimeError(f"no jar in {SNAPSHOTS}/{artifact}/{version}/maven-metadata.xml")


def jar_urls(producer, version=None, snapshot=False, get=fetch, scala="2.12"):
    """[(url, local file name)] of the producer's jars."""
    urls = []
    for artifact in (a.format(scala=scala) for a in JARS[producer]):
        if snapshot:
            snapshot_version, file = latest_snapshot(artifact, get)
            urls.append((f"{SNAPSHOTS}/{artifact}/{snapshot_version}/{file}", f"{artifact}-{snapshot_version}.jar"))
        else:
            file = f"{artifact}-{version}.jar"
            urls.append((f"{RELEASES}/{artifact}/{version}/{file}", file))
    return urls


def main(argv=None, get=fetch):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("producer", choices=sorted(JARS))
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--version", help="an OpenLineage release, e.g. 1.56.0")
    which.add_argument("--snapshot", action="store_true", help="the newest snapshot of OpenLineage's main")
    parser.add_argument("--scala", default="2.12", help="Scala binary version of the spark jar (2.12, 2.13)")
    parser.add_argument("--path", required=True, help="download directory")
    args = parser.parse_args(argv)

    path = Path(args.path)
    path.mkdir(parents=True, exist_ok=True)
    try:
        urls = jar_urls(args.producer, args.version, args.snapshot, get, args.scala)
    except Exception as error:  # Sonatype's metadata unreachable or unreadable
        print(f"::error title=OpenLineage snapshot not available::{error}", file=sys.stderr)
        return 1
    for url, name in urls:
        print(f"Downloading {url}", file=sys.stderr)
        try:
            (path / name).write_bytes(get(url))
        except Exception as error:  # e.g. a release whose jars aren't on Maven Central yet
            print(f"::error title=OpenLineage jar not available::{url}: {error}", file=sys.stderr)
            return 1
        print(path / name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
