import json

import compare_spec_versions
from compare_spec_versions import higher_than, parse_id_field


def v(version):
    major, minor, patch = version.split(".")
    return {"major": major, "minor": minor, "patch": patch}


def test_versions_compare_numerically_not_as_text():
    assert higher_than(v("1.0.10"), v("1.0.9"))
    assert higher_than(v("2.0.0"), v("1.10.10"))
    assert not higher_than(v("1.0.9"), v("1.0.10"))
    assert not higher_than(v("1.0.1"), v("1.0.1"))


def test_a_new_spec_is_higher():
    assert higher_than(v("1.0.0"), None)


def test_name_and_version_come_from_the_id():
    spec = {"$id": "https://openlineage.io/spec/facets/1-2-0/SchemaDatasetFacet.json"}
    assert parse_id_field(spec) == {"SchemaDatasetFacet": v("1.2.0")}


def run(tmp_path, monkeypatch, known, specs):
    spec_dir = tmp_path / "spec"
    spec_dir.mkdir()
    for name, version in specs.items():
        (spec_dir / f"{name}.json").write_text(json.dumps(
            {"$id": f"https://openlineage.io/spec/facets/{version.replace('.', '-')}/{name}.json"}))
    (spec_dir / "no-id.json").write_text("{}")
    versions = tmp_path / "spec_versions.json"
    versions.write_text(json.dumps({name: v(version) for name, version in known.items()}))
    out = tmp_path / "updated-spec-versions.json"
    monkeypatch.setattr("sys.argv", ["compare_spec_versions.py", f"--spec_base={spec_dir}",
                                     f"--versions_path={versions}", f"--new_versions_path={out}"])
    compare_spec_versions.main()
    return out


def test_no_file_when_nothing_changed(tmp_path, monkeypatch):
    out = run(tmp_path, monkeypatch, {"SchemaDatasetFacet": "1.2.0"}, {"SchemaDatasetFacet": "1.2.0"})
    assert not out.exists()


def test_a_newer_spec_writes_all_versions(tmp_path, monkeypatch):
    out = run(tmp_path, monkeypatch, {"SchemaDatasetFacet": "1.1.1", "OpenLineage": "2.0.2"},
              {"SchemaDatasetFacet": "1.2.0", "OpenLineage": "2.0.2", "TagsRunFacet": "1.0.0"})
    assert json.loads(out.read_text()) == {"SchemaDatasetFacet": v("1.2.0"), "OpenLineage": v("2.0.2"),
                                           "TagsRunFacet": v("1.0.0")}
