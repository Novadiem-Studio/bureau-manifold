-- 0001_initial.sql
-- Normalized Postgres 17 schema for The Bureau: Manifold (2.0).
-- Rules enforced by tests/schema/test_schema_catalog.py:
--   * No functions, triggers, procedures, views, or DO blocks.
--   * Internal primary keys are bigint GENERATED ALWAYS AS IDENTITY.
--   * No json/jsonb columns except unqueried ingest provenance (commands.raw_payload).

create role bureau_owner login nosuperuser nobypassrls nocreaterole nocreatedb noreplication;
create role bureau_service login nosuperuser nobypassrls nocreaterole nocreatedb noreplication;

create schema bureau;
revoke all on schema bureau from public;
grant usage on schema bureau to bureau_service;

-- 1. Projects & standing policies
create table bureau.projects (
    id bigint generated always as identity primary key,
    slug text not null unique check (slug ~ '^[a-z0-9][a-z0-9-]{0,62}$'),
    github_repo text not null check (github_repo ~ '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$'),
    default_base_branch text not null default 'main' check (length(btrim(default_base_branch)) > 0),
    allow_third_party_review boolean not null default false,
    ci_covers_full_suite boolean not null default false,
    encrypted_test_env bytea,
    created_at timestamptz not null default now()
);

create table bureau.project_gates (
    id bigint generated always as identity primary key,
    project_id bigint not null references bureau.projects(id) on delete cascade,
    name text not null check (name ~ '^[a-z0-9][a-z0-9_-]{0,62}$'),
    command text not null check (length(btrim(command)) > 0),
    local_only boolean not null default false,
    unique (project_id, name)
);

create table bureau.project_stack_tags (
    project_id bigint not null references bureau.projects(id) on delete cascade,
    tag text not null check (tag ~ '^[a-z0-9][a-z0-9_-]{0,62}$'),
    primary key (project_id, tag)
);

-- 2. Model routing & escalation policies
create table bureau.routing_tiers (
    runtime text not null check (runtime in ('claude', 'openai')),
    tier text not null check (tier in ('cheap', 'standard', 'strong', 'frontier', 'escalated')),
    model_slug text not null check (length(btrim(model_slug)) > 0),
    primary key (runtime, tier)
);

create table bureau.role_policies (
    role_key text primary key check (role_key ~ '^[a-z][a-z0-9_]{0,31}$'),
    default_tier text not null check (default_tier in ('cheap', 'standard', 'strong', 'frontier', 'escalated')),
    fresh_context_required boolean not null default true,
    floor_tier text not null check (floor_tier in ('cheap', 'standard', 'strong', 'frontier', 'escalated'))
);

create table bureau.escalation_rungs (
    runtime text not null check (runtime in ('claude', 'openai')),
    bounce_no integer not null check (bounce_no between 1 and 3),
    target_tier text not null check (target_tier in ('standard', 'strong', 'frontier', 'escalated')),
    primary key (runtime, bounce_no)
);

-- 3. Campaigns (multi-run series)
create table bureau.campaigns (
    id bigint generated always as identity primary key,
    slug text not null unique check (slug ~ '^[a-z0-9][a-z0-9-]{0,62}$'),
    title text not null check (length(btrim(title)) > 0),
    status text not null default 'active' check (status in ('active', 'paused', 'complete', 'cancelled')),
    quota_pause_pct integer not null default 80 check (quota_pause_pct between 10 and 100),
    created_at timestamptz not null default now()
);

-- 4. Runs
create table bureau.runs (
    id bigint generated always as identity primary key,
    slug text not null unique check (slug ~ '^[a-z0-9][a-z0-9-]{0,94}$'),
    project_id bigint not null references bureau.projects(id) on delete restrict,
    campaign_id bigint references bureau.campaigns(id) on delete set null,
    title text not null check (length(btrim(title)) > 0),
    workflow text not null check (workflow in (
        'feature',
        'execute-plan',
        'bureau-lite',
        'build-review-cold',
        'bug-fix',
        'code-review'
    )),
    status text not null default 'queued' check (status in (
        'queued',
        'running',
        'awaiting_human',
        'paused',
        'complete',
        'failed',
        'cancelled'
    )),
    phase text not null default 'queued' check (length(btrim(phase)) > 0),
    runtime text not null default 'claude' check (runtime in ('claude', 'openai')),
    full_tilt boolean not null default false,
    worktree_path text,
    branch text,
    base_sha text check (base_sha is null or base_sha ~ '^[0-9a-f]{40}$'),
    head_sha text check (head_sha is null or head_sha ~ '^[0-9a-f]{40}$'),
    issue_number integer check (issue_number is null or issue_number > 0),
    pr_number integer check (pr_number is null or pr_number > 0),
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    closed_at timestamptz
);

create index runs_status_updated_idx on bureau.runs (status, updated_at desc);
create index runs_project_idx on bureau.runs (project_id, created_at desc);

create table bureau.campaign_runs (
    id bigint generated always as identity primary key,
    campaign_id bigint not null references bureau.campaigns(id) on delete cascade,
    seq_no integer not null check (seq_no > 0),
    run_id bigint references bureau.runs(id) on delete set null,
    brief_text text not null check (length(btrim(brief_text)) > 0),
    unique (campaign_id, seq_no)
);

create table bureau.campaign_dependencies (
    campaign_run_id bigint not null references bureau.campaign_runs(id) on delete cascade,
    depends_on_seq_no integer not null check (depends_on_seq_no > 0),
    primary key (campaign_run_id, depends_on_seq_no)
);

create table bureau.run_scope_paths (
    run_id bigint not null references bureau.runs(id) on delete cascade,
    path_glob text not null check (length(btrim(path_glob)) > 0),
    primary key (run_id, path_glob)
);

create table bureau.run_decisions (
    id bigint generated always as identity primary key,
    run_id bigint not null references bureau.runs(id) on delete cascade,
    decision_key text not null check (decision_key ~ '^[a-z0-9][a-z0-9_.-]{0,62}$'),
    decision_value text not null,
    created_at timestamptz not null default now(),
    unique (run_id, decision_key)
);

-- 5. Commands inbox (append-only steering & decisions across Web, MCP, Webhook)
create table bureau.commands (
    id bigint generated always as identity primary key,
    run_id bigint not null references bureau.runs(id) on delete cascade,
    source text not null check (source in ('web', 'mcp', 'webhook', 'system')),
    kind text not null check (kind in (
        'dispatch',
        'message',
        'checkpoint_decide',
        'set_full_tilt',
        'shift_workflow',
        'pause',
        'cancel'
    )),
    actor text not null default 'operator' check (length(btrim(actor)) > 0),
    body_text text not null default '',
    raw_payload jsonb,
    processed_at timestamptz,
    created_at timestamptz not null default now()
);

create index commands_unprocessed_idx on bureau.commands (run_id, id) where processed_at is null;

-- 6. Worker jobs (burst-and-park queue, SKIP LOCKED lease)
create table bureau.worker_jobs (
    id bigint generated always as identity primary key,
    run_id bigint not null references bureau.runs(id) on delete cascade,
    status text not null default 'pending' check (status in ('pending', 'leased', 'done', 'failed')),
    leased_by text,
    lease_expires_at timestamptz,
    attempts integer not null default 0 check (attempts >= 0),
    last_error text,
    created_at timestamptz not null default now()
);

create unique index worker_jobs_active_run_idx
    on bureau.worker_jobs (run_id)
    where status in ('pending', 'leased');

create index worker_jobs_claimable_idx
    on bureau.worker_jobs (id)
    where status = 'pending';

-- 7. Spawns (guaranteed per-invocation token accounting)
create table bureau.spawns (
    id bigint generated always as identity primary key,
    run_id bigint not null references bureau.runs(id) on delete cascade,
    role text not null check (role ~ '^[a-z][a-z0-9_]{0,31}$'),
    host text not null check (host in ('claude', 'openai', 'openrouter')),
    configured_model text not null check (length(btrim(configured_model)) > 0),
    actual_model text not null check (length(btrim(actual_model)) > 0),
    override_reason text,
    attempt_no integer not null check (attempt_no >= 1),
    is_rework boolean not null default false,
    status text not null default 'started' check (status in (
        'started',
        'complete',
        'failed',
        'timed_out',
        'terminated'
    )),
    turns integer check (turns is null or turns >= 0),
    input_tokens bigint check (input_tokens is null or input_tokens >= 0),
    cache_create_tokens bigint check (cache_create_tokens is null or cache_create_tokens >= 0),
    cache_read_tokens bigint check (cache_read_tokens is null or cache_read_tokens >= 0),
    output_tokens bigint check (output_tokens is null or output_tokens >= 0),
    advisor_tokens bigint check (advisor_tokens is null or advisor_tokens >= 0),
    started_at timestamptz not null default now(),
    ended_at timestamptz
);

create index spawns_run_idx on bureau.spawns (run_id, id);

-- 8. Immutable versioned artifacts
create table bureau.artifact_versions (
    id bigint generated always as identity primary key,
    run_id bigint not null references bureau.runs(id) on delete cascade,
    kind text not null check (kind in (
        'spec',
        'plan',
        'prompt',
        'design_brief',
        'design_manifest',
        'diff',
        'repro'
    )),
    name text not null check (length(btrim(name)) > 0),
    version_no integer not null check (version_no >= 1),
    sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
    content_text text not null,
    git_base_sha text check (git_base_sha is null or git_base_sha ~ '^[0-9a-f]{40}$'),
    git_head_sha text check (git_head_sha is null or git_head_sha ~ '^[0-9a-f]{40}$'),
    created_by_spawn_id bigint references bureau.spawns(id) on delete set null,
    created_at timestamptz not null default now(),
    unique (run_id, kind, name, version_no)
);

-- 9. Checkpoints & normalized options / escalation signals
create table bureau.checkpoints (
    id bigint generated always as identity primary key,
    run_id bigint not null references bureau.runs(id) on delete cascade,
    seq_no integer not null check (seq_no >= 1),
    kind text not null check (kind in (
        'grill',
        'design_model',
        'design_handoff',
        'routine',
        'integration',
        'genuine_fork',
        'external_action'
    )),
    status text not null default 'open' check (status in ('open', 'resolved', 'superseded')),
    artifact_version_id bigint references bureau.artifact_versions(id) on delete set null,
    question text not null check (length(btrim(question)) > 0),
    decision_text text,
    decided_source text check (decided_source is null or decided_source in (
        'web',
        'mcp',
        'webhook',
        'cold_reviewer'
    )),
    raised_at timestamptz not null default now(),
    resolved_at timestamptz,
    unique (run_id, seq_no)
);

create index checkpoints_open_idx on bureau.checkpoints (run_id, seq_no) where status = 'open';

create table bureau.checkpoint_options (
    id bigint generated always as identity primary key,
    checkpoint_id bigint not null references bureau.checkpoints(id) on delete cascade,
    ordinal integer not null check (ordinal >= 1),
    option_key text not null check (option_key ~ '^[A-Za-z0-9_-]{1,32}$'),
    label text not null check (length(btrim(label)) > 0),
    unique (checkpoint_id, ordinal),
    unique (checkpoint_id, option_key)
);

create table bureau.checkpoint_signals (
    checkpoint_id bigint not null references bureau.checkpoints(id) on delete cascade,
    signal_code integer not null check (signal_code between 1 and 9),
    primary key (checkpoint_id, signal_code)
);

-- 10. Gate runs & risk surfaces
create table bureau.gate_runs (
    id bigint generated always as identity primary key,
    run_id bigint not null references bureau.runs(id) on delete cascade,
    checkpoint_id bigint references bureau.checkpoints(id) on delete set null,
    mode text not null check (mode in ('local', 'ci')),
    head_sha text not null check (head_sha ~ '^[0-9a-f]{40}$'),
    gate_name text not null check (length(btrim(gate_name)) > 0),
    exit_code integer not null,
    duration_ms integer not null check (duration_ms >= 0),
    log_text text not null default '',
    outcome_tag text check (outcome_tag is null or outcome_tag in ('clean', 'true_positive', 'false_positive')),
    created_at timestamptz not null default now()
);

create index gate_runs_run_sha_idx on bureau.gate_runs (run_id, head_sha);

create table bureau.gate_run_surfaces (
    gate_run_id bigint not null references bureau.gate_runs(id) on delete cascade,
    surface_code text not null check (surface_code in ('S1', 'S2', 'S3', 'S4', 'S5')),
    primary key (gate_run_id, surface_code)
);

-- 11. Verdicts & findings
create table bureau.verdicts (
    id bigint generated always as identity primary key,
    run_id bigint not null references bureau.runs(id) on delete cascade,
    checkpoint_id bigint references bureau.checkpoints(id) on delete set null,
    spawn_id bigint not null references bureau.spawns(id) on delete restrict,
    review_mode text not null check (review_mode in (
        'spec_plan',
        'prompts',
        'build_diff',
        'code_review',
        'cold_checkpoint'
    )),
    artifact_version_id bigint references bureau.artifact_versions(id) on delete set null,
    git_head_sha text check (git_head_sha is null or git_head_sha ~ '^[0-9a-f]{40}$'),
    diff_sha text check (diff_sha is null or diff_sha ~ '^[0-9a-f]{64}$'),
    decision text not null check (decision in (
        'APPROVED',
        'APPROVED_WITH_WARNINGS',
        'BLOCKED',
        'PROCEED',
        'REVISE',
        'ESCALATE'
    )),
    created_at timestamptz not null default now()
);

create index verdicts_run_sha_idx on bureau.verdicts (run_id, git_head_sha);

create table bureau.findings (
    id bigint generated always as identity primary key,
    verdict_id bigint not null references bureau.verdicts(id) on delete cascade,
    code text not null check (code ~ '^[a-z0-9][a-z0-9_-]{0,62}$'),
    severity text not null check (severity in ('blocker', 'warning')),
    root_domain text not null check (root_domain in ('requirements', 'architecture', 'prompts', 'code')),
    anchor_path text not null,
    anchor_quote text not null default '',
    summary text not null check (length(btrim(summary)) > 0),
    status text not null default 'raised' check (status in ('raised', 'closed', 'overruled')),
    closed_by_spawn_id bigint references bureau.spawns(id) on delete set null,
    overrule_reason text,
    created_at timestamptz not null default now(),
    unique (verdict_id, code)
);

-- 12. Lessons & generic external health probes
create table bureau.lessons (
    id bigint generated always as identity primary key,
    run_id bigint not null references bureau.runs(id) on delete cascade,
    failure_signature text not null check (failure_signature ~ '^[a-z0-9][a-z0-9_-]{2,120}$'),
    status text not null check (status in ('promoted', 'deferred', 'scoped_local')),
    artifact_patched text,
    defer_reason text,
    created_at timestamptz not null default now()
);

create index lessons_signature_idx on bureau.lessons (failure_signature, run_id);

create table bureau.health_probes (
    id bigint generated always as identity primary key,
    slug text not null unique check (slug ~ '^[a-z0-9][a-z0-9-]{0,62}$'),
    display_name text not null check (length(btrim(display_name)) > 0),
    target_url text not null check (target_url ~ '^https?://'),
    expected_status integer not null default 200 check (expected_status between 100 and 599),
    enabled boolean not null default true,
    created_at timestamptz not null default now()
);

-- Runtime service privileges (explicit; no superuser runtime access)
grant select, insert, update, delete on all tables in schema bureau to bureau_service;
grant usage, select on all sequences in schema bureau to bureau_service;

-- Seed baseline provider-neutral routing policies
insert into bureau.routing_tiers (runtime, tier, model_slug) values
    ('claude', 'cheap', 'haiku'),
    ('claude', 'standard', 'sonnet'),
    ('claude', 'strong', 'opus'),
    ('claude', 'frontier', 'opus'),
    ('claude', 'escalated', 'fable'),
    ('openai', 'cheap', 'gpt-5.6-terra'),
    ('openai', 'standard', 'gpt-5.6-sol'),
    ('openai', 'strong', 'gpt-5.6-sol'),
    ('openai', 'frontier', 'gpt-6-astra'),
    ('openai', 'escalated', 'gpt-6-astra');

insert into bureau.role_policies (role_key, default_tier, fresh_context_required, floor_tier) values
    ('conductor', 'strong', false, 'standard'),
    ('analizer', 'standard', true, 'standard'),
    ('architect', 'strong', true, 'strong'),
    ('challenger', 'strong', true, 'strong'),
    ('cold_reviewer', 'strong', true, 'strong'),
    ('spellwright', 'standard', true, 'standard'),
    ('cleric', 'standard', true, 'standard'),
    ('mage', 'standard', true, 'standard'),
    ('systemsmith', 'strong', true, 'standard'),
    ('mechanic', 'standard', true, 'standard'),
    ('scoot', 'cheap', true, 'cheap'),
    ('tally', 'standard', true, 'standard');

insert into bureau.escalation_rungs (runtime, bounce_no, target_tier) values
    ('claude', 1, 'strong'),
    ('claude', 2, 'escalated'),
    ('openai', 1, 'strong'),
    ('openai', 2, 'escalated');
