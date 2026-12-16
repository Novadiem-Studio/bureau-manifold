-- ops/run_report.sql
-- Read-only report over one run: six result sets (run, spawns, spawn_totals, verdicts,
-- gate_runs, checkpoints). Plain select statements only, so it runs as the non-superuser
-- service role in a read-only transaction and adds no schema object.
--
-- The run id comes from the custom setting `bureau_report.run_id`. When it is unset,
-- current_setting() raises, so the report never falls back to another run.
--
-- From psql:
--   PGOPTIONS='-c bureau_report.run_id=<id> -c default_transaction_read_only=on' psql ... -f ops/run_report.sql
-- From Python:
--   python -m ops.first_live_check --run-slug <slug> --report
--
-- Columns that are known to be empty or approximate are listed under "Report gaps" in the
-- run spec (for example outcome_tag, which nothing writes yet).

-- 1. run
select r.id as run_id,
       r.slug,
       r.workflow,
       r.status,
       r.phase,
       r.created_at,
       r.closed_at,
       coalesce(r.closed_at, now()) - r.created_at as elapsed
  from bureau.runs r
 where r.id = current_setting('bureau_report.run_id')::bigint;

-- 2. spawns
select s.id as spawn_id,
       s.role,
       s.host,
       s.configured_model,
       s.actual_model,
       s.override_reason,
       s.attempt_no,
       s.is_rework,
       s.status,
       s.turns,
       s.input_tokens,
       s.cache_create_tokens,
       s.cache_read_tokens,
       s.output_tokens,
       s.advisor_tokens,
       s.started_at,
       s.ended_at,
       s.ended_at - s.started_at as wall_time
  from bureau.spawns s
 where s.run_id = current_setting('bureau_report.run_id')::bigint
 order by s.id;

-- 3. spawn_totals
select s.role,
       count(*) as spawns,
       sum(s.turns) as turns,
       sum(s.input_tokens) as input_tokens,
       sum(s.cache_create_tokens) as cache_create_tokens,
       sum(s.cache_read_tokens) as cache_read_tokens,
       sum(s.output_tokens) as output_tokens,
       sum(s.advisor_tokens) as advisor_tokens,
       sum(s.ended_at - s.started_at) as wall_time
  from bureau.spawns s
 where s.run_id = current_setting('bureau_report.run_id')::bigint
 group by s.role
 order by s.role;

-- 4. verdicts
select v.id as verdict_id,
       v.review_mode,
       v.decision,
       v.spawn_id,
       v.git_head_sha,
       v.diff_sha,
       count(f.id) filter (where f.severity = 'blocker') as blockers,
       count(f.id) filter (where f.severity = 'warning') as warnings,
       count(f.id) filter (where f.status = 'raised') as findings_open
  from bureau.verdicts v
  left join bureau.findings f on f.verdict_id = v.id
 where v.run_id = current_setting('bureau_report.run_id')::bigint
 group by v.id
 order by v.id;

-- 5. gate_runs
select g.id as gate_run_id,
       g.gate_name,
       g.mode,
       g.head_sha,
       g.exit_code,
       g.duration_ms,
       g.outcome_tag,
       g.created_at
  from bureau.gate_runs g
 where g.run_id = current_setting('bureau_report.run_id')::bigint
 order by g.id;

-- 6. checkpoints
select c.id as checkpoint_id,
       c.seq_no,
       c.kind,
       c.status,
       c.raised_at,
       c.resolved_at,
       coalesce(c.resolved_at, now()) - c.raised_at as parked,
       c.decided_source,
       c.decision_text
  from bureau.checkpoints c
 where c.run_id = current_setting('bureau_report.run_id')::bigint
 order by c.seq_no;
