-- Run this once in the Supabase SQL editor. The test UI logs every answer
-- and every thumbs up or down here.

create table if not exists traces (
  id          bigint generated always as identity primary key,
  type        text        not null,  -- 'answer' or 'feedback'
  trace_id    text        not null,  -- links feedback to its answer
  record      jsonb       not null,  -- the full logged record
  created_at  timestamptz default now()
);

create index if not exists traces_trace_id on traces (trace_id);

-- Block public access. The app uses the service key, which still works.
alter table traces enable row level security;
