def release_between(release, min_version, max_version):
    max_ver = 999999999 if max_version is None else version_to_number(max_version)
    min_ver = 0 if min_version is None else version_to_number(min_version)
    rel = version_to_number(release)

    return min_ver <= rel <= max_ver


def version_to_number(version):
    """A release as a number to compare. x.y counts as x.y.0: Dataproc versions (2.3, 3.0) have two parts."""
    parts = [int(p) for p in version.split('.')]
    if len(parts) not in (2, 3):
        raise ValueError(f"not a release: {version!r}")
    major, minor, patch = (parts + [0])[:3]
    return major * 1000000 + minor * 1000 + patch
