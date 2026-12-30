"""dev/dataproc/get_openlineage_jars.py with stubbed HTTP: releases from Maven Central, snapshots from Sonatype."""
import importlib.util
from urllib.error import HTTPError

import pytest

from conftest import REPO_ROOT

spec = importlib.util.spec_from_file_location("get_openlineage_jars", REPO_ROOT / "dev/dataproc/get_openlineage_jars.py")
jars = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jars)

S = jars.SNAPSHOTS
VERSIONS = """<metadata><versioning><versions>
  <version>1.9.0-SNAPSHOT</version><version>1.10.0</version><version>1.10.0-SNAPSHOT</version><version>1.2.0-SNAPSHOT</version>
</versions></versioning></metadata>"""


def snapshot_metadata(artifact, stamp):
    return f"""<metadata><versioning><snapshotVersions>
      <snapshotVersion><classifier>sources</classifier><extension>jar</extension><value>1.10.0-{stamp}</value></snapshotVersion>
      <snapshotVersion><extension>pom</extension><value>1.10.0-{stamp}</value></snapshotVersion>
      <snapshotVersion><extension>jar</extension><value>1.10.0-{stamp}</value></snapshotVersion>
    </snapshotVersions></versioning></metadata>"""


def http(pages):
    """A stub `get`: the bytes of a known URL, else 404."""
    def get(url):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", None, None)
        return pages[url] if isinstance(pages[url], bytes) else pages[url].encode()
    return get


def sonatype(artifacts):
    pages = {}
    for artifact, stamp in artifacts.items():
        pages[f"{S}/{artifact}/maven-metadata.xml"] = VERSIONS
        pages[f"{S}/{artifact}/1.10.0-SNAPSHOT/maven-metadata.xml"] = snapshot_metadata(artifact, stamp)
        pages[f"{S}/{artifact}/1.10.0-SNAPSHOT/{artifact}-1.10.0-{stamp}.jar"] = f"{artifact} jar"
    return pages


def test_spark_release_jars_come_from_maven_central():
    assert jars.jar_urls("spark", "1.56.0") == [
        ("https://repo1.maven.org/maven2/io/openlineage/openlineage-spark_2.12/1.56.0/openlineage-spark_2.12-1.56.0.jar",
         "openlineage-spark_2.12-1.56.0.jar"),
        ("https://repo1.maven.org/maven2/io/openlineage/transports-gcs/1.56.0/transports-gcs-1.56.0.jar",
         "transports-gcs-1.56.0.jar")]


def test_spark_jar_for_scala_2_13():
    assert [name for _, name in jars.jar_urls("spark", "1.56.0", scala="2.13")] == [
        "openlineage-spark_2.13-1.56.0.jar", "transports-gcs-1.56.0.jar"]


def test_hive_needs_only_the_hive_jar():
    assert [name for _, name in jars.jar_urls("hive", "1.56.0")] == ["openlineage-hive-1.56.0.jar"]


def test_snapshot_is_the_newest_version_and_its_timestamped_jar():
    """1.10.0 is newer than 1.9.0 (not a string comparison); the sources jar and the pom are not the jar."""
    get = http(sonatype({"openlineage-hive": "20261215.131739-5"}))
    assert jars.jar_urls("hive", snapshot=True, get=get) == [
        (f"{S}/openlineage-hive/1.10.0-SNAPSHOT/openlineage-hive-1.10.0-20261215.131739-5.jar",
         "openlineage-hive-1.10.0-SNAPSHOT.jar")]


def test_cli_downloads_and_prints_the_paths(tmp_path, capsys):
    get = http(sonatype({"openlineage-spark_2.12": "20261215.134909-10", "transports-gcs": "20261215.130715-10"}))
    assert jars.main(["spark", "--snapshot", "--path", str(tmp_path)], get) == 0
    assert capsys.readouterr().out.split() == [str(tmp_path / "openlineage-spark_2.12-1.10.0-SNAPSHOT.jar"),
                                               str(tmp_path / "transports-gcs-1.10.0-SNAPSHOT.jar")]
    assert (tmp_path / "transports-gcs-1.10.0-SNAPSHOT.jar").read_text() == "transports-gcs jar"


def test_release_not_on_maven_yet_fails_naming_the_jar(tmp_path, capsys):
    assert jars.main(["hive", "--version", "1.57.0", "--path", str(tmp_path)], http({})) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert "::error title=OpenLineage jar not available::" in out.err and "openlineage-hive-1.57.0.jar" in out.err


def test_no_snapshot_fails(tmp_path, capsys):
    pages = {f"{S}/openlineage-hive/maven-metadata.xml": "<metadata><versions><version>1.56.0</version></versions></metadata>"}
    assert jars.main(["hive", "--snapshot", "--path", str(tmp_path)], http(pages)) == 1
    assert "no snapshot of openlineage-hive" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["spark", "--path", "x"], ["spark", "--version", "1.56.0", "--snapshot", "--path", "x"],
                                  ["flink", "--version", "1.56.0", "--path", "x"]])
def test_one_producer_and_one_of_version_or_snapshot(argv):
    with pytest.raises(SystemExit):
        jars.main(argv)


class Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self.body


def flaky(*outcomes):
    """A stub urlopen answering with outcomes in order (an exception is raised, bytes are returned); records calls."""
    calls = []

    def open_url(url, timeout):
        calls.append(url)
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return Response(outcome)
    return open_url, calls


def too_many_requests(retry_after=None):
    headers = {"Retry-After": retry_after} if retry_after else {}
    return HTTPError("u", 429, "Too Many Requests", headers, None)


def test_rate_limited_download_is_retried_with_backoff():
    open_url, calls = flaky(too_many_requests(), HTTPError("u", 503, "Unavailable", {}, None), b"jar")
    waits = []
    assert jars.fetch("u", open_url, waits.append) == b"jar"
    assert waits == [10, 20]


def test_retry_after_header_is_honoured_up_to_two_minutes():
    open_url, _ = flaky(too_many_requests("7"), too_many_requests("3600"), b"jar")
    waits = []
    jars.fetch("u", open_url, waits.append)
    assert waits == [7, 120]


def test_missing_jar_is_not_retried():
    open_url, calls = flaky(HTTPError("u", 404, "Not Found", {}, None))
    with pytest.raises(HTTPError):
        jars.fetch("u", open_url, lambda s: None)
    assert len(calls) == 1


def test_gives_up_after_the_last_attempt():
    open_url, calls = flaky(*[too_many_requests()] * jars.ATTEMPTS)
    waits = []
    with pytest.raises(HTTPError):
        jars.fetch("u", open_url, waits.append)
    assert len(calls) == jars.ATTEMPTS
    assert waits == [10, 20, 40, 80]
