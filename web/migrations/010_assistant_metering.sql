-- Per-request assistant metering (tokens, rounds, tool calls, latency) for cost baselines,
-- and an atomic per-owner hourly counter so concurrent requests cannot overshoot the limit.
alter table assistant_usage add column if not exists model text;
alter table assistant_usage add column if not exists outcome text;
alter table assistant_usage add column if not exists rounds integer;
alter table assistant_usage add column if not exists tool_calls integer;
alter table assistant_usage add column if not exists tool_result_chars integer;
alter table assistant_usage add column if not exists input_tokens integer;
alter table assistant_usage add column if not exists output_tokens integer;
alter table assistant_usage add column if not exists cache_read_tokens integer;
alter table assistant_usage add column if not exists cache_write_tokens integer;
alter table assistant_usage add column if not exists latency_ms integer;

create table if not exists assistant_rate_window (
  owner_id text not null,
  window_start timestamptz not null,
  requests integer not null default 0,
  primary key (owner_id, window_start)
);
