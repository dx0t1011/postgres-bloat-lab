-- SQL equivalent of the principal laboratory schema; lab.py is the runner.
CREATE EXTENSION IF NOT EXISTS pgstattuple;
CREATE TABLE operations (
    id bigint PRIMARY KEY,
    sort_key bigint NOT NULL,
    amount integer NOT NULL,
    payload text NOT NULL
) WITH (fillfactor=100, autovacuum_enabled=false);
CREATE INDEX operations_sort_idx ON operations(sort_key) WITH (fillfactor=90);
-- autovacuum is disabled ONLY for the controlled experimental object.
-- See autovacuum_demo.py for the automatic-maintenance comparison.
