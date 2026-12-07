-- 0002_interview_turn_command.sql
-- Widens bureau.commands.kind with 'interview_turn': Q&A provenance for the optional spec
-- intake interview, kept apart from 'message' so revised answers never reach the build brief.
-- Rules enforced by tests/schema/test_schema_catalog.py:
--   * Plain DDL only: no functions, triggers, procedures, views, or DO blocks.
--   * No new table, so no new grants.
-- `commands_kind_check` is the name Postgres gave the unnamed inline check in 0001_initial.sql.

alter table bureau.commands drop constraint commands_kind_check;

alter table bureau.commands add constraint commands_kind_check check (kind in (
    'dispatch',
    'message',
    'checkpoint_decide',
    'set_full_tilt',
    'shift_workflow',
    'pause',
    'resume',
    'cancel',
    'interview_turn'
));
