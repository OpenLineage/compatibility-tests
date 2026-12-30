# Description
Scenario contains a spark job that executes spark sql queries

DROP TABLE IF EXISTS t1;
DROP TABLE IF EXISTS t2;

CREATE TABLE IF NOT EXISTS t1 (a INT, b STRING) STORED AS TEXTFILE;

INSERT INTO t1 VALUES (1,2),(3,4);
CREATE TABLE IF NOT EXISTS t2 STORED AS TEXTFILE AS SELECT * FROM t1;

The events checked are those of the CTAS (`execute_create_hive_table_as_select_command`). The insert into t2 that
Spark runs inside it gets an event or not depending on timing (no event on Dataproc 3.0 in run 52342998729); the insert
of a separate statement is covered by the hive_insert scenario.


# Entities

input entity is hive table

`default.t1`

output entity hive table
`default.t2`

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
