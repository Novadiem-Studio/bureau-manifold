-- One-time cluster role bootstrap run by a DBA / cluster admin prior to `ops.migrate`:
--   psql "$ADMIN_DATABASE_URL" -f ops/bootstrap_roles.sql
create role bureau_owner login nosuperuser nobypassrls nocreaterole nocreatedb noreplication;
create role bureau_service login nosuperuser nobypassrls nocreaterole nocreatedb noreplication;
