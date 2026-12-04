-- Instagram PVT connector — Supabase tables
-- Run once in Supabase → SQL Editor → New query → paste → Run.
-- Safe to run again (uses IF NOT EXISTS). Touches only tables starting with ig_
-- and the storage bucket "ig-media". Nothing else in the PVT project is changed.

-- 1) Daily snapshot: one row per day, saved at 23:30 IST.
create table if not exists public.ig_daily_snapshot (
  snapshot_date date primary key,                 -- IST date
  followers     integer,                          -- followers at 23:30 IST
  follows       integer,                          -- accounts we follow
  media_count   integer,                          -- total posts on the profile
  reach_day     integer,                          -- accounts reached that day (00:00–23:30 IST)
  views_day     integer,                          -- views that day (00:00–23:30 IST)
  captured_at   timestamptz not null default now()
);
comment on table public.ig_daily_snapshot is
  'Instagram PVT connector: daily follower/reach snapshot for @herbalhillscompany (IST dates).';

-- 2) Stories: Instagram deletes story data after 24 h, so we save it.
create table if not exists public.ig_stories (
  story_id           text primary key,             -- Instagram media id
  date               date not null,                -- IST date the story was posted
  posted_at          timestamptz,
  media_type         text,                         -- IMAGE / VIDEO
  permalink          text,
  caption            text,
  reach              integer,
  views              integer,
  replies            integer,
  shares             integer,
  total_interactions integer,
  exits              integer,                      -- tap_exit
  taps_forward       integer,
  taps_back          integer,
  swipes_forward     integer,
  captured_at        timestamptz not null default now()  -- last time metrics were refreshed
);
create index if not exists ig_stories_date_idx on public.ig_stories (date);
comment on table public.ig_stories is
  'Instagram PVT connector: stories with metrics, captured while live (every 3 h + 23:30 IST).';

-- 3) Post queue for publishing/scheduling (Version 2, off until PUBLISHING_ENABLED=true).
create table if not exists public.ig_post_queue (
  id            uuid primary key default gen_random_uuid(),
  post_type     text not null check (post_type in ('image','carousel','reel','story')),
  media         jsonb not null,                    -- [{kind, url, storage_path?, filename?}]
  caption       text not null default '',
  publish_at    timestamptz not null,              -- shown to users in IST
  status        text not null default 'scheduled'
                check (status in ('scheduled','publishing','posted','failed','cancelled')),
  error         text,                              -- plain-English failure reason
  attempts      integer not null default 0,
  ig_media_id   text,
  ig_permalink  text,
  posted_at     timestamptz,
  source        text,                              -- create_post / schedule_post
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);
create index if not exists ig_post_queue_due_idx on public.ig_post_queue (status, publish_at);
comment on table public.ig_post_queue is
  'Instagram PVT connector: scheduled/posted/failed Instagram posts (times stored UTC, shown IST).';

-- Lock the tables: only the service_role key (used by the connector) can read/write.
alter table public.ig_daily_snapshot enable row level security;
alter table public.ig_stories        enable row level security;
alter table public.ig_post_queue     enable row level security;

-- 4) Public storage bucket for media waiting to be posted (Instagram must fetch a public URL).
--    Files are deleted automatically after a successful post.
insert into storage.buckets (id, name, public)
values ('ig-media', 'ig-media', true)
on conflict (id) do nothing;
