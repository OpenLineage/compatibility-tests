# assuming the version will not exceed 1000 this is the quickest way to get comparable values
version_sum() {
  IFS='.' read -r var1 var2 var3 <<< "$1"
  echo $(( var1 * 1000000 + var2 * 1000 + var3))
}

update_version() {
  local name="$1"
  local new_version="$2"

  jq --arg name "$name" \
     --arg version "$new_version" \
        'if any(.name == $name) then map(if .name == $name then .latest_version = $version else . end)
         else . + [{name: $name, latest_version: $version}] end' \
        generated-files/updated-releases.json > /tmp/releases.json \
  && mv /tmp/releases.json generated-files/updated-releases.json
}

# A release is tagged on GitHub hours before its artifacts are published (1.56.0: tagged 2026-12-14 15:49 UTC, the
# Spark and Hive jars on Maven Central 2026-12-15 09:31 UTC). Prints what the producers download that isn't published
# yet for the given version, comma separated; nothing when all of it is.
ol_artifacts_missing() {
  local version="$1" missing=()
  local maven="https://repo1.maven.org/maven2/io/openlineage"
  for artifact in openlineage-spark_2.12 transports-gcs openlineage-hive; do
    curl -sfI -o /dev/null "$maven/$artifact/$version/$artifact-$version.jar" > /dev/null || missing+=("$artifact (Maven)")
  done
  curl -sf -o /dev/null "https://pypi.org/pypi/openlineage-dbt/$version/json" > /dev/null || missing+=("openlineage-dbt (PyPI)")
  (IFS=','; echo "${missing[*]}" | sed 's/,/, /g')
}

ol_version() {
  current_ol=$(jq -r '.[] | select(.name | contains("openlineage")) | .latest_version ' generated-files/releases.json)
  latest_ol=$(curl https://api.github.com/repos/OpenLineage/OpenLineage/releases/latest -s | jq .tag_name -r)

  if [[ ! "$latest_ol" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "::error::Could not get the latest OpenLineage release from GitHub, keeping ${current_ol}"
    echo "ol_release=${current_ol}" >> $GITHUB_OUTPUT
    return 1
  fi

  if (( $(version_sum $latest_ol) > $(version_sum $current_ol) )); then
    unpublished=$(ol_artifacts_missing "$latest_ol")
    if [[ -n "$unpublished" ]]; then
      echo "::notice title=OpenLineage ${latest_ol} not published yet::Released on GitHub, but not yet available: ${unpublished}. This run keeps ${current_ol}; a later run picks ${latest_ol} up."
      echo "ol_release=${current_ol}" >> $GITHUB_OUTPUT
      return 1
    fi
    update_version "openlineage" "$latest_ol"
    echo "ol_release=${latest_ol}" >> $GITHUB_OUTPUT
    echo "ol_changed=true" >> $GITHUB_OUTPUT
    return 0
  fi
  echo "ol_release=${current_ol}" >> $GITHUB_OUTPUT
  return 1
}

dbt_version() {
  current_dbt=$(jq -r '.[] | select(.name | contains("dbt")) | .latest_version ' generated-files/releases.json)
  # PyPI JSON API instead of the output of the experimental `pip index`, whose format changed
  latest_dbt=$(curl -s https://pypi.org/pypi/dbt-core/json | jq -r '.info.version // empty')

  if [[ -z "$latest_dbt" ]]; then
    echo "::error::Could not get the latest dbt-core version from PyPI, keeping ${current_dbt}"
    echo "dbt_release=${current_dbt}" >> $GITHUB_OUTPUT
    return 1
  fi

  if (( $(version_sum $latest_dbt) > $(version_sum $current_dbt) )); then
    update_version "dbt" "$latest_dbt"
    echo "dbt_release=${latest_dbt}" >> $GITHUB_OUTPUT
    echo "dbt_changed=true" >> $GITHUB_OUTPUT
    return 0
  fi
  echo "dbt_release=${current_dbt}" >> $GITHUB_OUTPUT
  return 1
}

# Dataproc has no release numbers we could compare, but every release publishes a new image in each image family,
# so a family whose newest image differs from the one in releases.json got a new release.
# DATAPROC_IMAGES holds the newest images as a JSON list of [family, image] pairs (see get_dataproc_images.sh).
dataproc_version() {
  local changed=()
  while IFS=$'\t' read -r family latest_image; do
    [[ -z "$family" ]] && continue
    current_image=$(jq -r --arg name "$family" '.[] | select(.name == $name) | .latest_version' generated-files/releases.json)

    if [[ "$latest_image" != "$current_image" ]]; then
      update_version "$family" "$latest_image"
      changed+=("$family")
    fi
  done < <(jq -r '.[] | @tsv' <<< "${DATAPROC_IMAGES:-[]}")

  echo "dataproc_changed_families=$(printf '%s\n' "${changed[@]}" | jq -R . | jq -sc 'map(select(. != ""))')" >> $GITHUB_OUTPUT
  (( ${#changed[@]} > 0 ))
}

cp generated-files/releases.json generated-files/updated-releases.json

ol_version
ol_version_changed=$?
dbt_version
dbt_version_changed=$?

dataproc_version
dataproc_version_changed=$?

if ((ol_version_changed == 0)) || ((dbt_version_changed == 0)) || ((dataproc_version_changed == 0)); then
  echo "releases_updated=true" >> $GITHUB_OUTPUT
fi