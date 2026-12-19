from pathlib import Path

import pytest

from dataproc_docs import DocsLayoutError, parse_release_page, parse_version_list

DOCS = Path(__file__).parent / "data" / "dataproc_docs"  # cut from the real pages on 2026-12-19


def page(name):
    return (DOCS / name).read_text()


def test_version_list_gives_the_debian_versions_and_their_dates():
    versions = parse_version_list(page("image-version-lists.html"))
    assert list(versions) == ["4.0", "3.0", "2.3", "2.2", "2.1"]  # not the Ubuntu table after it
    assert versions["2.3"] == {
        "image_version": "2.3-debian12",
        "release_page": "https://docs.cloud.google.com/managed-spark/docs/concepts/versioning/image-release-2.3",
        "released_on": "2025-06-09", "supported_until": "2027-06-09", "available_until": "2029-06-09"}


def test_release_page_gives_the_newest_release_and_its_components():
    assert parse_release_page(page("image-release-2.3.html"), "2.3") == {
        "release": "2.3.39", "release_date": "2026-11-23",
        "components": {"spark": "3.5.3", "hive": "3.1.3", "scala": "2.12.18", "java": "11",
                       "bigquery_connector": "0.42.3", "iceberg": "1.6.1", "delta": "3.2.1"}}
    # 3.0 skipped 3.0.6, and 3.0.7 changed the BigQuery connector
    newest = parse_release_page(page("image-release-3.0.html"), "3.0")
    assert (newest["release"], newest["components"]["bigquery_connector"]) == ("3.0.7", "0.46.2")


def test_the_newest_release_is_found_whatever_the_column_order():
    html = """<table><tr><th>Component</th><th>2.3.9-debian12 2026/01/01</th><th>2.3.10-debian12 2026/02/01</th></tr>
              <tr><td>Apache Spark installed</td><td>3.5.1</td><td>3.5.3</td></tr></table>"""
    assert parse_release_page(html, "2.3") == {"release": "2.3.10", "release_date": "2026-02-01",
                                               "components": {"spark": "3.5.3"}}


def test_missing_or_unknown_dates_are_none():
    html = page("image-version-lists.html").replace("<td>2027/06/09</td>", "<td>TBD</td>", 1)
    assert parse_version_list(html)["2.3"]["supported_until"] is None


@pytest.mark.parametrize("change, error", [
    (('id="debian_images"', 'id="debian"'), "no #debian_images section"),
    (("Supported until", "Support ends"), "no Supported until column"),
    ((">2.3-debian12<", ">2.3 (Debian 12)<"), "unexpected version cell"),
])
def test_layout_changes_in_the_version_list_raise(change, error):
    with pytest.raises(DocsLayoutError, match=error):
        parse_version_list(page("image-version-lists.html").replace(*change))


@pytest.mark.parametrize("change, error", [
    (("2.3.", "2.4."), "no component table with a 2.3.x-debian column"),
    ((">Component<", ">Name<"), "no component table"),
    (("Apache Spark", "Spark"), "no Apache Spark row"),
])
def test_layout_changes_in_the_release_page_raise(change, error):
    with pytest.raises(DocsLayoutError, match=error):
        parse_release_page(page("image-release-2.3.html").replace(*change), "2.3")
