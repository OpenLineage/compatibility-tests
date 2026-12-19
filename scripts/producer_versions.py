"""The versions a producer is tested on: its versions.json, where a Dataproc producer
("component_version_source": "dataproc") gets the tested Dataproc versions of generated-files/dataproc_versions.json
as its component_version.

  python3 scripts/producer_versions.py spark_dataproc   prints the resolved versions.json (compact JSON)
"""
import argparse
import json
import sys
from datetime import date
from os.path import join

from dataproc_versions import STATE_FILE, tested

DATAPROC = "dataproc"


def resolve(versions, state_file=STATE_FILE, today=None):
    """versions.json with component_version filled in (component_version_source stays, for readers that care)."""
    if versions.get("component_version_source") != DATAPROC:
        return versions
    with open(state_file) as f:
        state = json.load(f)
    return {**versions, "component_version": tested(state, today or date.today())}


def load(producer_dir, component, state_file=STATE_FILE, today=None):
    with open(join(producer_dir, component, "versions.json")) as f:
        return resolve(json.load(f), state_file, today)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("component")
    parser.add_argument("--producer-dir", default="producer")
    parser.add_argument("--state", default=STATE_FILE)
    parser.add_argument("--today", type=date.fromisoformat, default=None)
    args = parser.parse_args(argv)
    print(json.dumps(load(args.producer_dir, args.component, args.state, args.today), separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
