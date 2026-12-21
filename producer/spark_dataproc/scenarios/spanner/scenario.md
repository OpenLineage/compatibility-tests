# Description

Scenario contains a spark job that reads from a spanner table, aggregates the data and writes to a csv file (writes not supported for spark spanner connector)

# Entities

input entity is bigquery table

`test-database/test_table`

output entity local csv file

`/user/root/output`

# Facets

Facets present in the events:

- ColumnLineageDatasetFacet
- DatasourceDatasetFacet
- JobTypeJobFacet
- LifecycleStateChangeDatasetFacet
- ParentRunFacet
- SQLJobFacet
- SchemaDatasetFacet
- SymlinksDatasetFacet


# Known failures

The tests that check the Spanner namespace run only on Dataproc 2.3. From 3.0 on the scenario uses Spanner connector
1.6.0, which reports the namespace without the `spanner://` scheme.
