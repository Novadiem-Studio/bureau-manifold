-- 0006_commit_scans.sql
-- Adds bureau.commit_scans with its two child tables: one scan per (run, commit) on a
-- bureau-lite run, holding the risk surfaces and project risk tags that commit touched. The store
-- writes a scan and its children in one transaction, and a repeat scan of the same commit writes
-- nothing, so a scan row is never observed without its children.
-- Rules enforced by tests/schema/test_schema_catalog.py:
--   * Plain DDL only: no functions, triggers, procedures, views, or DO blocks.
--   * bigint identity primary key; no json/jsonb (surfaces and tags are normalized child rows).
--   * Grants are select and insert only (rows are never updated or deleted at runtime), so the
--     schema-wide grant in 0001_initial.sql is deliberately not re-issued.

create table bureau.commit_scans (
    id bigint generated always as identity primary key,
    run_id bigint not null references bureau.runs(id) on delete cascade,
    commit_sha text not null check (commit_sha ~ '^[0-9a-f]{40}$'),
    scanned_at timestamptz not null default now(),
    unique (run_id, commit_sha)
);

create table bureau.commit_scan_surfaces (
    commit_scan_id bigint not null references bureau.commit_scans(id) on delete cascade,
    surface_code text not null check (surface_code in ('S1', 'S2', 'S3', 'S4', 'S5')),
    primary key (commit_scan_id, surface_code)
);

create table bureau.commit_scan_tags (
    commit_scan_id bigint not null references bureau.commit_scans(id) on delete cascade,
    tag_id text not null check (tag_id ~ '^[a-z0-9][a-z0-9_-]{0,62}$'),
    primary key (commit_scan_id, tag_id)
);

grant select, insert on bureau.commit_scans to bureau_service;
grant select, insert on bureau.commit_scan_surfaces to bureau_service;
grant select, insert on bureau.commit_scan_tags to bureau_service;
grant usage on sequence bureau.commit_scans_id_seq to bureau_service;
