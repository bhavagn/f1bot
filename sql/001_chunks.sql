-- Run this once in the Supabase SQL editor before the first ingest.

create extension if not exists vector;

create table if not exists chunks (
  id             bigint generated always as identity primary key,
  source_type    text         not null,  -- 'kb' (knowledge base) or 'fia_regs' (rulebook)
  source_file    text         not null,
  doc_title      text,
  doc_type       text,                    -- 'evergreen', 'season' or 'regulation'
  season         int,                     -- null for evergreen docs
  issue          text,                    -- FIA rulebook issue number
  section_id     text         not null,  -- e.g. 'qualifying' or 'B3.1'
  part           int          not null default 1,  -- above 1 when a long section was split
  title          text         not null,  -- section heading
  parent         text,                    -- doc title, or the FIA article
  content        text         not null,  -- what gets embedded and sent to Claude
  word_count     int          not null,
  chunk_version  text         not null,  -- which chunking rules made this row
  embed_model    text         not null,
  embedding      vector(1024) not null,  -- must match EMBED_DIM in ingest.py
  created_at     timestamptz  default now()
);

create index if not exists chunks_source on chunks (source_type, source_file, chunk_version);
create index if not exists chunks_season on chunks (season);

-- Block public access. The scripts use the service key, which still works.
alter table chunks enable row level security;
