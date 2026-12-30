import pytest

from compare_releases import pair_is_tested, release_between, version_to_number


def test_two_part_versions_count_as_patch_zero():
    assert version_to_number("2.3") == version_to_number("2.3.0")


def test_two_and_three_part_versions_order_numerically():
    assert version_to_number("2.3") < version_to_number("2.10") < version_to_number("3.0") < version_to_number("4.0")
    assert version_to_number("1.9.0") < version_to_number("1.10.0")


@pytest.mark.parametrize("release, low, high, expected", [
    ("2.3", "2.3", None, True),
    ("3.0", "2.3", "3.0", True),
    ("2.2", "2.3", None, False),
    ("4.0", None, "3.0", False),
    ("3.5.1", "3.5.0", "3.5.1", True),
    ("2.3", None, None, True),
])
def test_release_between(release, low, high, expected):
    assert release_between(release, low, high) is expected


@pytest.mark.parametrize("version", ["main", "1.57.0-SNAPSHOT", "2", "1.2.3.4"])
def test_other_strings_are_not_releases(version):
    with pytest.raises(ValueError):
        version_to_number(version)


@pytest.mark.parametrize("component_version, openlineage_version, expected", [
    ("2.3", "1.45.0", True),
    ("3.0", "1.52.0", False),
    ("3.0", "1.53.0", True),
    ("4.0", "1.45.0", False),
    ("4.0", "1.56.0", True),
    ("5.0", "1.56.0", False),
    ("10.0", "1.60.0", True),
])
def test_min_openlineage_version_counts_from_its_component_version_up(component_version, openlineage_version, expected):
    versions = {"min_openlineage_version": {"5.0": "1.60.0", "3.0": "1.53.0"}}
    assert pair_is_tested(versions, component_version, openlineage_version) is expected


def test_every_pair_is_tested_without_a_minimum():
    assert pair_is_tested({}, "3.0", "1.0.0")
