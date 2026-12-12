-- 0004_probe_last_result_and_telemetry_indexes.sql
-- Adds the latest probe result to bureau.health_probes (one row per probe, no history table) and
-- two bureau.spawns indexes that keep the ops telemetry counts bounded as spawns grows.
-- Rules enforced by tests/schema/test_schema_catalog.py:
--   * Plain DDL only: no functions, triggers, procedures, views, or DO blocks.
--   * No new table, so no new grants: 0001_initial.sql already grants bureau_service
--     select, insert, update and delete on bureau.health_probes.

alter table bureau.health_probes add column last_checked_at timestamptz;

alter table bureau.health_probes add column last_outcome text
    check (last_outcome is null or last_outcome in ('up', 'down', 'error'));

alter table bureau.health_probes add column last_status integer
    check (last_status is null or last_status between 100 and 599);

alter table bureau.health_probes add column last_latency_ms integer
    check (last_latency_ms is null or last_latency_ms >= 0);

alter table bureau.health_probes add column last_error_class text
    check (last_error_class is null or last_error_class ~ '^[A-Za-z_][A-Za-z0-9_]{0,63}$');

create index spawns_started_at_idx on bureau.spawns (started_at);

create index spawns_open_idx on bureau.spawns (id) where status = 'started';
