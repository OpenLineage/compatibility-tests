import pytest

from compare_releases import release_between, version_to_number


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
