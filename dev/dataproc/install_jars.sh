#!/bin/bash

# Dataproc initialization action shared by every Dataproc producer. It copies the jars the cluster metadata lists: which
# jars a component version needs is decided by the producer (runner/cluster.json), so there are no defaults here. A jar
# that can't be copied fails the init action, and with it the cluster creation.
#
# It also raises the heap of Spark's launcher (spark-class runs it with -Xmx128m). The launcher opens the jars in
# /usr/lib/spark/jars in directory order until it reaches spark-launcher, and that order differs between image builds.
# On images where spark-launcher comes late it opens nearly all of them, among them the 725 MB AWS SDK bundle (411k
# entries) that 3.0 and 4.0 images ship, runs out of memory, and the Spark history server, hence the cluster, doesn't
# start (Dataproc 4.0 images of 2026-12-22). A later -Xmx overrides the 128m.
#
# Metadata:
#   JARS             gs:// URLs separated by semicolons, copied to JARS_TARGET_DIR on every node
#   JARS_TARGET_DIR  e.g. /usr/lib/spark/jars; default: the Dataproc lib dir if present, otherwise /usr/lib/hadoop/lib
#   MASTER_JARS      <local dir>=<gs:// URL> entries separated by semicolons, copied on the master only
#                    (e.g. one OpenLineage jar per version, chosen per job)

set -euxo pipefail

readonly GET_METADATA="${GET_METADATA:-/usr/share/google/get_metadata_value}"
readonly DATAPROC_LIB_DIR="${DATAPROC_LIB_DIR:-/usr/local/share/google/dataproc/lib}"
readonly HADOOP_LIB_DIR="${HADOOP_LIB_DIR:-/usr/lib/hadoop/lib}"
readonly SPARK_ENV="${SPARK_ENV:-/etc/spark/conf/spark-env.sh}"
readonly SPARK_LAUNCHER_HEAP=512m

metadata() {
  "$GET_METADATA" "attributes/$1" 2> /dev/null || true
}

jars=$(metadata JARS)
master_jars=$(metadata MASTER_JARS)
SAME_MTIME=200001010000  # 2000-01-01 00:00 UTC, [[CC]YY]MMDDhhmm for touch -t (GNU and BSD)
target_dir=$(metadata JARS_TARGET_DIR)
role=$(metadata dataproc-role)

if [[ -z "$target_dir" ]]; then
  if [[ -d "$DATAPROC_LIB_DIR" ]]; then
    target_dir="$DATAPROC_LIB_DIR"
  else
    target_dir="$HADOOP_LIB_DIR"
  fi
fi

# spark-env.sh is read by spark-class before it starts the launcher, the history server starts after the init actions
if [[ -f "$SPARK_ENV" ]] && ! grep -q '^export SPARK_LAUNCHER_OPTS=' "$SPARK_ENV"; then
  echo "export SPARK_LAUNCHER_OPTS=\"\${SPARK_LAUNCHER_OPTS:-} -Xmx$SPARK_LAUNCHER_HEAP\"" >> "$SPARK_ENV"
fi

if [[ -n "$jars" ]]; then
  IFS=';' read -ra jar_urls <<< "$jars"
  for url in "${jar_urls[@]}"; do
    [[ -z "$url" ]] && continue
    gsutil cp "$url" "$target_dir/"
    # the same mtime on every node: YARN/Tez localize these jars and refuse one whose mtime differs between nodes
    # ("changed on src filesystem"). cp -P would take it from the object's metadata, which a manual upload may lack.
    TZ=UTC touch -m -t "$SAME_MTIME" "$target_dir/$(basename "$url")"
  done
fi

if [[ "$role" == "Master" && -n "$master_jars" ]]; then
  IFS=';' read -ra entries <<< "$master_jars"
  for entry in "${entries[@]}"; do
    [[ -z "$entry" ]] && continue
    dir="${entry%%=*}"
    mkdir -p "$dir"
    gsutil cp "${entry#*=}" "$dir/"
  done
fi
