-- 0005_spawn_phase.sql
-- Adds a phase key to bureau.spawns so a run's spawns can be grouped by the worker phase that
-- started them (`coding`, `cold_review`, and the planning phases). Existing rows stay null.
-- Rules enforced by tests/schema/test_schema_catalog.py:
--   * Plain DDL only: no functions, triggers, procedures, views, or DO blocks.
--   * No new table, so no new grants: 0001_initial.sql already grants bureau_service
--     select, insert, update and delete on bureau.spawns.

alter table bureau.spawns add column phase text
    check (phase is null or phase ~ '^[a-z][a-z0-9_]{0,47}$');
