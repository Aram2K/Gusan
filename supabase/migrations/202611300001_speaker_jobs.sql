-- Who said what in a Gusan Cloud meeting (2.1.12, the founder 2026-11-29: "clearly identify the speakers ...
-- specially in Gusan Cloud"). After Stop the app sends the meeting's sound once to the `meeting-speakers` function,
-- which has ElevenLabs Scribe tell the speakers apart (diarization) and hands the words back.
--
--   * speaker_jobs: one row per meeting sent. Only the function (service role) reads or writes it: RLS is on and there
--     is no policy, so a person's own token (or an AI assistant's) sees nothing.
--   * the private bucket "meeting-speakers": <user id>/<job id>.ogg (the sound, compressed) while ElevenLabs reads it,
--     then <user id>/<job id>.json (the words) until the app has fetched them. Both are deleted at once after that; the
--     function also deletes anything a job left behind for more than two hours.

create table if not exists public.speaker_jobs (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  created_at timestamptz not null default now(),
  seconds integer not null default 0 check (seconds >= 0),
  bytes bigint not null default 0 check (bytes >= 0),
  status text not null default 'uploading'
    check (status in ('uploading', 'running', 'done', 'failed', 'fetched')),
  request_id text,
  transcription_id text,
  error text,
  finished_at timestamptz
);

create index if not exists speaker_jobs_user_created on public.speaker_jobs (user_id, created_at desc);
create index if not exists speaker_jobs_request on public.speaker_jobs (request_id);

alter table public.speaker_jobs enable row level security;
revoke all on public.speaker_jobs from anon, authenticated;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('meeting-speakers', 'meeting-speakers', false, 52428800, array['audio/ogg', 'application/json'])
on conflict (id) do nothing;
