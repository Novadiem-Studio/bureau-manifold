-- 0003_webhook_deliveries.sql
-- Adds bureau.webhook_deliveries: one row per applied inbound webhook delivery key. The store
-- claims the key in the same transaction as the command or checkpoint decision it carries, so a
-- replayed delivery writes nothing and a failed effect leaves the key free for a retry.
-- Rules enforced by tests/schema/test_schema_catalog.py:
--   * Plain DDL only: no functions, triggers, procedures, views, or DO blocks.
--   * bigint identity primary key; no json/jsonb.
--   * Grants are select and insert only (rows are never updated or deleted at runtime), so the
--     schema-wide grant in 0001_initial.sql is deliberately not re-issued.
-- No foreign key to commands: a claim is independent of whichever row its effect writes.

create table bureau.webhook_deliveries (
    id bigint generated always as identity primary key,
    delivery_key text not null unique check (delivery_key ~ '^[A-Za-z0-9._:-]{1,128}$'),
    received_at timestamptz not null default now()
);

grant select, insert on bureau.webhook_deliveries to bureau_service;
grant usage on sequence bureau.webhook_deliveries_id_seq to bureau_service;
