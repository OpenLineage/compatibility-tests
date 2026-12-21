#!/bin/bash

# Creates the Dataproc cluster the Spark scenarios run on, for one Dataproc version: its image version and Spark version
# from generated-files/dataproc_versions.json; connectors and other jars from runner/cluster.json, installed by
# dev/dataproc/install_jars.sh, plus the OpenLineage spark jar of every given version in /opt/openlineage/<version>/ on
# the master (a job picks one with spark.driver.extraClassPath). A Dataproc version without an entry in cluster.json's
# "dataproc_versions" gets the common jars only.
# Used by CI (producer_spark_dataproc.yml) and by run_spark_dataproc_tests.sh.

set -euo pipefail

SPARK_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$SPARK_DIR/../.." && pwd)"
CLUSTER_JSON="$SPARK_DIR/runner/cluster.json"
DATAPROC_VERSIONS="$REPO_ROOT/generated-files/dataproc_versions.json"
OPENLINEAGE_DIR=/opt/openlineage
# shellcheck source=dev/defaults.env
source "$REPO_ROOT/dev/defaults.env"

usage() {
  cat >&2 <<USAGE
Usage: $0 --dataproc-version V --cluster-name NAME --openlineage-jars 'v:spark jar:gcs jar;...' [options]

  --dataproc-version V         Dataproc version, a key of generated-files/dataproc_versions.json (e.g. 2.3)
  --cluster-name NAME          cluster to create
  --openlineage-jars LIST      as printed by runner/stage_openlineage_jars.sh for the version's Scala; the jars are in
                               gs://<bucket>/jars
  --project PROJECT            GCP project (default $GCP_PROJECT)
  --region REGION              region (default $GCP_REGION)
  --bucket BUCKET              bucket with the jars, and where the init actions are uploaded (default $GCS_BUCKET)
  --credentials-file PATH      service account key (default: application default credentials)
USAGE
  exit "${1:-1}"
}

dataproc_version="" cluster_name="" openlineage_jars="" credentials_file=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dataproc-version) dataproc_version="$2"; shift 2 ;;
    --cluster-name) cluster_name="$2"; shift 2 ;;
    --openlineage-jars) openlineage_jars="$2"; shift 2 ;;
    --project) GCP_PROJECT="$2"; shift 2 ;;
    --region) GCP_REGION="$2"; shift 2 ;;
    --bucket) GCS_BUCKET="$2"; shift 2 ;;
    --credentials-file) credentials_file="$2"; shift 2 ;;
    -h|--help) usage 0 ;;
    *) echo "Unknown option: $1" >&2; usage ;;
  esac
done
[[ -n "$dataproc_version" && -n "$cluster_name" && -n "$openlineage_jars" ]] || usage

version_info=$(jq -e --arg v "$dataproc_version" '.versions[$v]' "$DATAPROC_VERSIONS") \
  || { echo "Dataproc $dataproc_version is not in $DATAPROC_VERSIONS" >&2; exit 1; }
image=$(jq -r '.image_version' <<< "$version_info")
spark=$(jq -r '.components.spark' <<< "$version_info")
spark_short="${spark%.*}"
release=$(jq --arg v "$dataproc_version" '.dataproc_versions[$v] // {}' "$CLUSTER_JSON")
jars_dir="gs://$GCS_BUCKET/jars"

# stage_maven_jar group:artifact:version prints the jar's path in $jars_dir, uploading it from Maven Central the first
# time
stage_maven_jar() {
  local group artifact version jar download_dir
  IFS=':' read -r group artifact version <<< "$1"
  jar="$artifact-$version.jar"
  if ! gcloud storage ls "$jars_dir/$jar" > /dev/null 2>&1; then
    download_dir=$(mktemp -d)
    curl -fsSL -o "$download_dir/$jar" "https://repo1.maven.org/maven2/${group//.//}/$artifact/$version/$jar" \
      || { echo "$1 is not on Maven Central" >&2; return 1; }
    "$REPO_ROOT/dev/dataproc/gcs_upload.sh" "$download_dir/$jar" "$jars_dir" > /dev/null || return 1
    rm -rf "$download_dir"
  fi
  echo "$jars_dir/$jar"
}

# the BigQuery connector for the Spark version
connector_version=$(jq -r --argjson r "$release" '$r.bigquery_connector_version // .bigquery_connector_version' "$CLUSTER_JSON")
bq_jar=$(stage_maven_jar "com.google.cloud.spark:spark-$spark_short-bigquery:$connector_version")

# every node: the connector, the common jars and the Dataproc version's own jars (gs:// paths, then Maven coordinates)
jars="$bq_jar"
while read -r jar; do
  jars+=";$jar"
done < <(jq -r --argjson r "$release" '.common_jars[], ($r.jars // [])[]' "$CLUSTER_JSON")
while read -r coordinates; do
  jars+=";$(stage_maven_jar "$coordinates")"
done < <(jq -r '.maven_jars // [] | .[]' <<< "$release")

# master only: each OpenLineage version's spark jar in its own directory
master_jars=""
IFS=';' read -ra entries <<< "$openlineage_jars"
for entry in "${entries[@]}"; do
  IFS=':' read -r version spark_jar _ <<< "$entry"
  [[ -n "$version" && -n "$spark_jar" ]] || { echo "Bad --openlineage-jars entry: '$entry'" >&2; exit 1; }
  master_jars+="${master_jars:+;}$OPENLINEAGE_DIR/$version=$jars_dir/$spark_jar"
done

# SPARK_BQ_CONNECTOR_URL: Dataproc 2.1+ images replace their built-in BigQuery connector with this one; without it the
# built-in connector stays next to ours ("Multiple sources found for bigquery"). 2.0 images have none, hence also in JARS.
metadata="SPARK_BQ_CONNECTOR_URL=$bq_jar"
metadata+=",JARS=$jars,JARS_TARGET_DIR=/usr/lib/spark/jars,MASTER_JARS=$master_jars"
metadata+=$(jq -r '.metadata | to_entries | map(",\(.key)=\(.value)") | join("")' "$CLUSTER_JSON")

# a copy per cluster, so concurrent runs don't swap each other's init actions; only needed while the cluster starts
scripts_dir="gs://$GCS_BUCKET/scripts/$cluster_name"
trap 'gcloud storage rm -r "$scripts_dir" > /dev/null 2>&1 || true' EXIT
init_actions=""
for script in "$REPO_ROOT/dev/dataproc/install_jars.sh" "$SPARK_DIR/runner/cloud_sql_proxy.sh"; do
  init_actions+="${init_actions:+,}$("$REPO_ROOT/dev/dataproc/gcs_upload.sh" --force "$script" "$scripts_dir")"
done

# the Dataproc version's cluster properties ("properties" in cluster.json), '#'-separated as their values may contain commas
properties=$(jq -r '.properties // {} | to_entries | map("\(.key)=\(.value)") | join("#")' <<< "$release")
optional_components=$(jq -r '.optional_components // [] | join(",")' <<< "$release")

args=(--cluster-name "$cluster_name" --image-version "$image" --metadata "$metadata" --init-actions "$init_actions"
      --master-machine-type "$(jq -r '.master_machine_type' "$CLUSTER_JSON")" --project "$GCP_PROJECT" --region "$GCP_REGION")
[[ -n "$properties" ]] && args+=(--properties "^#^$properties")
[[ -n "$optional_components" ]] && args+=(--optional-components "$optional_components")
[[ -n "$credentials_file" ]] && args+=(--credentials-file "$credentials_file")
"$REPO_ROOT/dev/dataproc/create_cluster.sh" "${args[@]}"
