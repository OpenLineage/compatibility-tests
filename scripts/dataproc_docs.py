"""Read Dataproc's image version docs: the version list (support dates) and a version's release page (components).

The pages are static HTML tables. Anything that doesn't look as expected raises DocsLayoutError, so a layout change
becomes an issue instead of wrong data.
"""
import re
from html.parser import HTMLParser
from urllib.parse import urljoin

DOCS = "https://docs.cloud.google.com/managed-spark/docs/concepts/versioning/"
VERSION_LIST = DOCS + "image-version-lists"
DEBIAN_SECTION = "debian_images"
LIST_COLUMNS = ["Version", "Released on", "Supported until", "Available until"]
# report key -> component name on the release pages (without "installed" / "optional component" / ...)
COMPONENTS = {
    "spark": "Apache Spark",
    "hive": "Apache Hive",
    "scala": "Scala",
    "java": "Java",
    "bigquery_connector": "BigQuery Connector",
    "iceberg": "Apache Iceberg",
    "delta": "Delta Lake",
}
COMPONENT_SUFFIXES = (" installed", " optional component", " initialization action")


class DocsLayoutError(Exception):
    pass


class _Tables(HTMLParser):
    """The page as a flat list of ("heading", id) and ("table", rows); a row is a list of (text, [hrefs])."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items = []
        self._rows = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("h1", "h2", "h3", "h4") and attrs.get("id"):
            self.items.append(("heading", attrs["id"]))
        elif tag == "table":
            self._rows = []
        elif tag == "tr" and self._rows is not None:
            self._rows.append([])
        elif tag in ("td", "th") and self._rows is not None and self._rows:
            self._cell = ([], [])
        elif tag == "a" and self._cell is not None and attrs.get("href"):
            self._cell[1].append(attrs["href"])
        elif tag == "br" and self._cell is not None:
            self._cell[0].append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._rows[-1].append((" ".join("".join(self._cell[0]).split()), self._cell[1]))
            self._cell = None
        elif tag == "table" and self._rows is not None:
            self.items.append(("table", [row for row in self._rows if row]))
            self._rows = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell[0].append(data)


def _items(html):
    parser = _Tables()
    parser.feed(html)
    return parser.items


def _date(text):
    """'2027/06/09' -> '2027-06-09'; anything else (empty, 'TBD') -> None."""
    match = re.fullmatch(r"(\d{4})/(\d{2})/(\d{2})", text.strip())
    return "-".join(match.groups()) if match else None


def parse_version_list(html, base=VERSION_LIST):
    """{version: {image_version, release_page, released_on, supported_until, available_until}} of the Debian table."""
    items = _items(html)
    try:
        start = items.index(("heading", DEBIAN_SECTION))
    except ValueError:
        raise DocsLayoutError(f"no #{DEBIAN_SECTION} section")
    table = next((rows for kind, rows in items[start:] if kind == "table"), None)
    if not table:
        raise DocsLayoutError(f"no table after #{DEBIAN_SECTION}")
    header = [text for text, _ in table[0]]
    missing = [c for c in LIST_COLUMNS if c not in header]
    if missing:
        raise DocsLayoutError(f"the #{DEBIAN_SECTION} table has no {', '.join(missing)} column (has {header})")
    col = {c: header.index(c) for c in LIST_COLUMNS}
    versions = {}
    for row in table[1:]:
        if len(row) < len(header):
            raise DocsLayoutError(f"short row in the #{DEBIAN_SECTION} table: {row}")
        image_version, links = row[col["Version"]]
        match = re.fullmatch(r"(\d+\.\d+)-debian\d+", image_version)
        if not match or not links:
            raise DocsLayoutError(f"unexpected version cell {image_version!r} {links}")
        versions[match.group(1)] = {
            "image_version": image_version,
            "release_page": urljoin(base, links[0]),
            "released_on": _date(row[col["Released on"]][0]),
            "supported_until": _date(row[col["Supported until"]][0]),
            "available_until": _date(row[col["Available until"]][0]),
        }
    if not versions:
        raise DocsLayoutError(f"the #{DEBIAN_SECTION} table is empty")
    return versions


def parse_release_page(html, version):
    """The newest release of `version` on its release page: {release, release_date, components}."""
    for kind, rows in _items(html):
        if kind != "table" or not rows or rows[0][0][0] != "Component":
            continue
        releases = []  # (column, release, date) from headers like "2.3.39-debian12/ -ubuntu22/ ... 2026/11/23"
        for i, (text, _) in enumerate(rows[0][1:], start=1):
            match = re.match(rf"({re.escape(version)}\.\d+)-debian\d+", text)
            if match:
                date = re.search(r"\d{4}/\d{2}/\d{2}", text)
                releases.append((i, match.group(1), _date(date.group(0)) if date else None))
        if not releases:
            continue
        column, release, date = max(releases, key=lambda r: int(r[1].split(".")[2]))
        names = {}
        for row in rows[1:]:
            name = row[0][0]
            for suffix in COMPONENT_SUFFIXES:
                name = name.removesuffix(suffix)
            if column < len(row):
                names[name] = row[column][0]
        components = {key: names[name] for key, name in COMPONENTS.items() if names.get(name)}
        if "spark" not in components:
            raise DocsLayoutError(f"no Apache Spark row for {release}")
        return {"release": release, "release_date": date, "components": components}
    raise DocsLayoutError(f"no component table with a {version}.x-debian column")
