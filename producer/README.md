# Producer tests

## Producers

Each directory represents a producer and contains:

- `runner` directory with the validation logic (unlike producers where produced Openlineage events can be validated
  by generic component)
- `maintainers.json` file with the list of people responsible for the component
- `scenarios` directory containing scenario directories with following structure:
    - `config.json` file with the scenario configuration
    - `scenario.md` file with description of the scenario
    - `maintainers.json` file with the list of people responsible for the scenario

#### config

config file contains the metadata of the tests

```json
{
  "tests": [
    {
      "name": "name",
      "path": "path/to/file.json",
      "tags": {
        "facets": [
          "list",
          "of",
          "supported",
          "facets"
        ],
        "max_version": "9.99.9",
        "min_version": "0.0.1",
        "lineage_level": {
          "bigquery": [
            "dataset",
            "column",
            "transformation"
          ]
        }
      }
    }
  ]
}
```

Each entry in the config file represents a single test. `name`, `path` and `entity` are fields used to identify the
test.
The `tags` field is used to specify the different kinds of tags `min_version`, `max_version` are filtering tags,
if the version of OpenLineage used in tests in outside of the range specified by these values, the test will be skipped.
`producer` and `facets` are tags used to define what part of OpenLineage compatibility is being tested i.e. which facets
are supported by the consumer and how extensive the data lineage is supported.

Two scenario-level keys leave a facet out of the validation for some OpenLineage versions:

```json
{
  "unchecked_facets": {
    "dbt_run": ["1.40.0", "1.40.1"]
  },
  "known_failures": {
    "catalog": {
      "min": "1.33.0",
      "max": "1.33.0",
      "reason": "OpenLineage 1.33.0 emits the catalog facet without its required type (fixed in 1.34.0)"
    }
  }
}
```

- `unchecked_facets`: the facet can't be checked against the spec of the listed versions (e.g. the schema OpenLineage
  shipped there is broken). Its syntax check is skipped; the semantic tests still run.
- `known_failures`: the facet is known not to work from `min` to `max` (either can be left out). It is neither
  syntax-checked nor tested: the semantic tests that tag it in `tags.facets` don't run, so the facet doesn't show as
  supported for those versions, and the rest of the scenario is still validated. Say why in `reason`.

## Testing a scenario before committing

Each producer can run its scenarios on your machine the same way CI does, with the helpers in [`dev/`](../dev/README.md)
(prerequisites are listed there). Pick the versions from the producer's `versions.json`, run the scenarios, then
validate the events:

```bash
dev/validation/validate_locally.sh --component <producer> --component-version <version> \
  --openlineage-version <OpenLineage release> --events-dir <directory with the events>
```

It prints a status per scenario and exits 1 if one failed. The report has the same format and name as the CI artifact.

Producers with a one-command local run, described step by step in their README ("Run locally, as CI does"):

| Producer | Command |
|---|---|
| dbt | `producer/dbt/run_dbt_tests.sh --component-version 1.8.0 --openlineage-version 1.55.0` ([playbook](dbt/README.md#run-locally-as-ci-does)) |
| hive_dataproc | `producer/hive_dataproc/run_hive_dataproc_tests.sh --component-version 3.1.3 --openlineage-version 1.55.0` ([playbook](hive_dataproc/README.md#run-locally-as-ci-does)); needs GCP access |
| spark_dataproc | `producer/spark_dataproc/run_spark_dataproc_tests.sh --component-version 2.3 --openlineage-version 1.55.0` (a Dataproc version) ([playbook](spark_dataproc/README.md#run-locally-as-ci-does)); needs GCP access |

A new producer starts from `producer/template/run_template_tests.sh` and the sections in `producer/template/README.md`.
