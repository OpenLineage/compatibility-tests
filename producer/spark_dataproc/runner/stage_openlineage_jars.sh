#!/bin/bash

# Makes sure the OpenLineage spark jar (for the --scala binary version, default 2.12) and GCS transport jar of the given
# versions are in the shared GCS jar directory, and prints '<version>:<spark jar>:<gcs transport jar>' entries separated by semicolons,
# as expected by runner/create_cluster.sh --openlineage-jars and runner/run_scenarios.sh.
#
# Released jars are downloaded from Maven and uploaded only when they are missing from the directory.
# With --snapshots the newest snapshots of OpenLineage's main (from Sonatype, dev/dataproc/get_openlineage_jars.py)
# are uploaded, replacing the previous snapshot with the same version, and used for every version.

set -euo pipefail

usage() {
  echo "Usage: $0 [--snapshots] [--scala 2.12|2.13] [--jars-dir gs://...] <version>..." >&2
  exit 1
}

jars_dir="gs://open-lineage-e2e/jars"
snapshots=false
scala=2.12
versions=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --snapshots) snapshots=true; shift ;;
    --jars-dir) jars_dir="${2%/}"; shift 2 ;;
    --scala) scala="$2"; shift 2 ;;
    -*) usage ;;
    *) versions+=("$1"); shift ;;
  esac
done
[[ ${#versions[@]} -gt 0 ]] || usage

readonly MAVEN_URL="https://repo1.maven.org/maven2/io/openlineage"
download_dir=$(mktemp -d)
trap 'rm -rf "$download_dir"' EXIT

# Prints the file name of the released jar, uploading it first when it is not in the jar directory.
# It runs in $(...), where bash ignores `set -e`, so every failure returns explicitly: a jar that isn't on Maven
# yet (a release is tagged hours before its jars reach Maven Central) must fail here, not on every cluster.
release_jar() {
  local artifact="$1" version="$2"
  local file="$artifact-$version.jar"
  local url="$MAVEN_URL/$artifact/$version/$file"
  if gcloud storage ls "$jars_dir/$file" > /dev/null 2>&1; then
    echo "$file already in $jars_dir" >&2
  else
    echo "$file not in $jars_dir, downloading from Maven" >&2
    if ! curl -fsSL -o "$download_dir/$file" "$url"; then
      echo "::error title=OpenLineage jar not available::$file could not be downloaded from $url (not on Maven yet?)" >&2
      return 1
    fi
    gcloud storage cp "$download_dir/$file" "$jars_dir/$file" >&2 || return 1
  fi
  echo "$file"
}

snapshot_spark=""
snapshot_gcs=""
if [[ "$snapshots" == "true" ]]; then
  python3 "$(dirname "$0")/../../../dev/dataproc/get_openlineage_jars.py" spark --snapshot --scala "$scala" \
    --path "$download_dir/snapshots" > /dev/null
  snapshot_spark=$(cd "$download_dir/snapshots" && ls "openlineage-spark_$scala"-*.jar 2> /dev/null | head -n 1 || true)
  snapshot_gcs=$(cd "$download_dir/snapshots" && ls transports-gcs-*.jar 2> /dev/null | head -n 1 || true)
  for file in $snapshot_spark $snapshot_gcs; do
    gcloud storage cp "$download_dir/snapshots/$file" "$jars_dir/$file" >&2
  done
fi

entries=()
for version in "${versions[@]}"; do
  spark_jar="$snapshot_spark"
  if [[ -z "$spark_jar" ]]; then spark_jar=$(release_jar "openlineage-spark_$scala" "$version"); fi
  gcs_jar="$snapshot_gcs"
  if [[ -z "$gcs_jar" ]]; then gcs_jar=$(release_jar transports-gcs "$version"); fi
  entries+=("$version:$spark_jar:$gcs_jar")
done

(IFS=';'; echo "${entries[*]}")
