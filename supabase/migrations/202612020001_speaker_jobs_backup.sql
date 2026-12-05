-- Voxtral as the backup of the speaker pass (the founder 2026-12-02: "add voxtral as backup"). See
-- supabase/functions/meeting-speakers/index.ts: when ElevenLabs Scribe can't, the same job goes to Mistral's Voxtral.
--
--   * provider:   who is telling the speakers apart now ('elevenlabs', or 'voxtral' once it went to the backup)
--   * language:   the language the app asked for (the backup is started later, by another call)
--   * started_at: when Scribe was asked (ten minutes without an answer: the backup)
--   * checked_at: Scribe: when ElevenLabs was last asked directly; Voxtral: when its run started (null: not yet)

alter table public.speaker_jobs
  add column if not exists provider text not null default 'elevenlabs'
    check (provider in ('elevenlabs', 'voxtral')),
  add column if not exists language text,
  add column if not exists started_at timestamptz,
  add column if not exists checked_at timestamptz;
