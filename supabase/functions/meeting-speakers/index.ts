// Who said what in a Gusan Cloud meeting (2.1.12). The founder (2026-11-29): "clearly identify the speakers ... specially
// in Gusan Cloud", with the speech models' own speaker labels. Four models were tried on a real room recording
// (docs/redesign: the 2026-11-30 test): ElevenLabs Scribe v2 was the fastest and the most right, so it is the one;
// Mistral's Voxtral Mini Transcribe 3, second, is its backup (2026-12-02: "add voxtral as backup").
//
// The app, after a Gusan Cloud meeting's notes (Pro, never in Privacy mode):
//   1. POST {action: "start", seconds, bytes}            -> {job, upload_url}   (a job row + a signed upload address)
//   2. PUT the meeting's sound (Ogg Opus, ~11 MB an hour) to upload_url
//   3. POST {action: "run", job, language?}              -> {status: "running"} (Scribe is asked, in the background)
//   4. POST {action: "result", job} every few seconds    -> {status: "running"} ... {status: "done", speakers, words}
//   5. POST {action: "names", transcript}                -> {names: [{speaker, name, quote}]}  (only names it proves)
// ElevenLabs answers 3. when it has finished, by its webhook (Developers > Webhooks, "Transcription completed", HMAC):
// a POST here with the ElevenLabs-Signature header, checked with the secret ELEVENLABS_WEBHOOK_SECRET. When that is slow
// (or not set up right), 4. also asks ElevenLabs for the result directly. When Scribe can't (no credits, down, an error,
// no answer in ten minutes), the job goes to Voxtral: the next 4. starts it in a call of its own (it answers in one go,
// and a call has 150 s), for a meeting of up to 50 minutes. Otherwise 4. says failed and the app labels the speakers on
// the computer, as before.
// The words are kept in the private bucket "meeting-speakers" until the app takes them; the sound is deleted as soon as
// the words are in, the words as soon as the app has them, and anything left over after two hours by the next job of
// that person.
//
// Secrets: ELEVENLABS_API_KEY (or ELEVENLABS_KEY / ELEVEN_API_KEY / XI_API_KEY), ELEVENLABS_WEBHOOK_SECRET,
//          MISTRAL_STT_KEY (or MISTRAL_API_KEY / MISTRAL_KEY) for the backup, OPENAI_TOKEN (or OPENAI_API_KEY /
//          OPENAI_KEY) for the names; optional SPEAKERS_MODEL (default scribe_v2), VOXTRAL_MODEL (default
//          voxtral-mini-transcribe-3), NAMES_MODEL (default gpt-4.1). Auto-provided: SUPABASE_URL, SUPABASE_ANON_KEY,
//          SUPABASE_SERVICE_ROLE_KEY. Which of them are set (never their values) is logged when the function starts.
// Deployed with verify_jwt false: ElevenLabs' webhook has no Supabase token. Every other call checks the person's own
// token here (and refuses an AI assistant's).
import { createClient } from "jsr:@supabase/supabase-js@2";

import { assistantRefusal, isAssistantToken } from "../_shared/assistant_token.ts";
import {
  checkNames, compactSegments, compactWords, DAY_JOBS, DAY_SECONDS, ELEVEN_CHECK_AFTER_MS, ELEVEN_CHECK_EVERY_MS,
  ELEVEN_WAIT_MS, jobOf, MAX_BYTES, MAX_SECONDS, MAX_TRANSCRIPT, NAMES_SYSTEM, RUN_TIMEOUT_MS, STALE_MS, verifySignature,
  VOXTRAL_DEAD_MS, VOXTRAL_MAX_SECONDS, VOXTRAL_MODEL, VOXTRAL_TIMEOUT_MS,
} from "./logic.ts";

const env = (k: string) => (Deno.env.get(k) ?? "").trim();
const SUPABASE_URL = env("SUPABASE_URL");
const ANON_KEY = env("SUPABASE_ANON_KEY");
const SERVICE_KEY = env("SUPABASE_SERVICE_ROLE_KEY");
const BUCKET = "meeting-speakers";
const ELEVEN_URL = "https://api.elevenlabs.io/v1/speech-to-text";
const MISTRAL_URL = "https://api.mistral.ai/v1/audio/transcriptions";
const elevenKey = () => env("ELEVENLABS_API_KEY") || env("ELEVENLABS_KEY") || env("ELEVEN_API_KEY") || env("XI_API_KEY");
const mistralKey = () => env("MISTRAL_STT_KEY") || env("MISTRAL_API_KEY") || env("MISTRAL_KEY");
const openaiKey = () => env("OPENAI_TOKEN") || env("OPENAI_API_KEY") || env("OPENAI_KEY");
const admin = () => createClient(SUPABASE_URL, SERVICE_KEY, { auth: { persistSession: false } });
type Db = ReturnType<typeof admin>;
type Job = {
  id: string; user_id: string; status: string; provider: string | null; seconds: number; language: string | null;
  transcription_id: string | null; created_at: string; started_at: string | null; checked_at: string | null;
  error: string | null;
};
const JOB = "id,user_id,status,provider,seconds,language,transcription_id,created_at,started_at,checked_at,error";

const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
};
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { ...cors, "Content-Type": "application/json" } });
const log = (fields: Record<string, unknown>) => console.log(JSON.stringify(fields));
const isJob = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f-]{36}$/i.test(v);
const nowIso = () => new Date().toISOString();
const hideKeys = (s: string) => s.replace(/[A-Za-z0-9_-]{24,}/g, "…");

log({ speakers_config: { elevenlabs_key: !!elevenKey(), webhook_secret: !!env("ELEVENLABS_WEBHOOK_SECRET"),
                         mistral_key: !!mistralKey(), openai_key: !!openaiKey() } });

/** Work that goes on after the answer (the call's 150 s still apply). */
function inBackground(work: Promise<unknown>) {
  const runtime = (globalThis as any).EdgeRuntime;
  if (runtime && typeof runtime.waitUntil === "function") runtime.waitUntil(work);
}

async function removeFiles(db: Db, uid: string, job: string) {
  await db.storage.from(BUCKET).remove([`${uid}/${job}.ogg`, `${uid}/${job}.json`]).catch(() => {});
}

async function fail(db: Db, row: Job, error: string): Promise<Job> {
  await db.from("speaker_jobs").update({ status: "failed", error, finished_at: nowIso() }).eq("id", row.id);
  await removeFiles(db, row.user_id, row.id);
  return { ...row, status: "failed", error };
}

/** A finished job's words into the bucket, the job done, its sound deleted. False when they couldn't be kept. */
async function storeWords(db: Db, row: Job, words: { speakers: string[]; words: unknown[] }, language: string,
                          by: string): Promise<boolean> {
  const up = await db.storage.from(BUCKET).upload(`${row.user_id}/${row.id}.json`,
                                                   new Blob([JSON.stringify({ language, ...words })]),
                                                   { contentType: "application/json", upsert: true });
  if (up.error) {
    log({ speakers_job: "store_failed", by });
    return false;
  }
  await db.from("speaker_jobs").update({ status: "done", finished_at: nowIso() }).eq("id", row.id);
  await db.storage.from(BUCKET).remove([`${row.user_id}/${row.id}.ogg`]).catch(() => {});
  log({ speakers_job: "done", by, words: words.words.length, speakers: words.speakers.length });
  return true;
}

/** Hand ``row`` to the backup (Voxtral, started by the next "result" call). False when it can't take it: no key, or the
 * meeting is too long for it. ``why``: what happened to Scribe, kept in the job. */
async function toBackup(db: Db, row: Job, why: string): Promise<boolean> {
  const seconds = Number(row.seconds) || 0;
  if (!mistralKey() || !(seconds > 0 && seconds <= VOXTRAL_MAX_SECONDS)) return false;
  const { error } = await db.from("speaker_jobs")
    .update({ provider: "voxtral", status: "running", checked_at: null, error: why }).eq("id", row.id);
  if (error) return false;
  log({ speakers_job: "backup", why });
  return true;
}

// ── Voxtral, the backup: one call, the whole meeting ──────────────────────────────────────────────────────────────
async function voxtral(db: Db, row: Job) {
  try {
    const link = await db.storage.from(BUCKET).createSignedUrl(`${row.user_id}/${row.id}.ogg`, 3600);
    if (link.error || !link.data) throw new Error("no_sound");
    const ask = (language: string) => {
      const f = new FormData();
      f.append("model", env("VOXTRAL_MODEL") || VOXTRAL_MODEL);
      f.append("file_url", link.data!.signedUrl);
      f.append("diarize", "true");
      f.append("timestamp_granularities", "segment");
      if (language) f.append("language", language);
      return fetch(MISTRAL_URL, { method: "POST", headers: { Authorization: `Bearer ${mistralKey()}` }, body: f,
                                  redirect: "error", signal: AbortSignal.timeout(VOXTRAL_TIMEOUT_MS) });
    };
    const language = typeof row.language === "string" && /^[a-z]{2}$/.test(row.language) ? row.language : "";
    let r = await ask(language);
    if (!r.ok && language && (r.status === 400 || r.status === 422)) {
      await r.body?.cancel();
      r = await ask("");                                      // a language it doesn't take: it finds it itself
    }
    if (!r.ok) throw new Error(`mistral ${r.status} ${hideKeys((await r.text()).slice(0, 300)).slice(0, 160)}`);
    const d = await r.json();
    const words = compactSegments(d?.segments);
    if (!words.words.length && typeof d?.text === "string" && d.text.trim()) throw new Error("no_segments");
    const { data: still } = await db.from("speaker_jobs").select("status,provider").eq("id", row.id).maybeSingle();
    if (still?.status !== "running" || still?.provider !== "voxtral") return;   // Scribe answered after all, or it ended
    const lang = typeof d?.language === "string" && d.language ? d.language : language;
    if (!(await storeWords(db, row, words, lang, "voxtral"))) await fail(db, row, "store_failed");
  } catch (e) {
    log({ speakers_job: "backup_failed", why: String(e).slice(0, 200) });
    await fail(db, row, "provider_failed");
  }
}

/** Scribe's words asked of ElevenLabs directly (its webhook is slow, or not set up right): kept when they are ready. */
async function askEleven(db: Db, row: Job): Promise<boolean> {
  const key = elevenKey();
  if (!key || !row.transcription_id) return false;
  await db.from("speaker_jobs").update({ checked_at: nowIso() }).eq("id", row.id);
  try {
    const r = await fetch(`${ELEVEN_URL}/transcripts/${encodeURIComponent(row.transcription_id)}`, {
      headers: { "xi-api-key": key }, redirect: "error", signal: AbortSignal.timeout(20_000) });
    if (!r.ok) {
      await r.body?.cancel();
      return false;                                           // not ready yet (or not there): the webhook may still come
    }
    const t = await r.json();
    if (!Array.isArray(t?.words)) return false;
    const { data: still } = await db.from("speaker_jobs").select("status").eq("id", row.id).maybeSingle();
    if (still?.status !== "running") return still?.status === "done";
    return await storeWords(db, row, compactWords(t.words), typeof t.language_code === "string" ? t.language_code : "",
                            "elevenlabs_direct");
  } catch {
    return false;
  }
}

/** A running job moved on when it should: Voxtral started (once) or given up on, ElevenLabs asked directly, Scribe
 * handed to the backup after ten minutes, anything after 45 minutes failed. The job as it is after. */
async function advance(db: Db, row: Job): Promise<Job> {
  const now = Date.now();
  if (now - Date.parse(row.created_at) > RUN_TIMEOUT_MS) return await fail(db, row, "timeout");
  if (row.provider === "voxtral") {
    if (!row.checked_at) {
      const { data: mine } = await db.from("speaker_jobs").update({ checked_at: nowIso() })
        .eq("id", row.id).eq("status", "running").eq("provider", "voxtral").is("checked_at", null).select("id");
      if (Array.isArray(mine) && mine.length === 1) inBackground(voxtral(db, row));   // only one call starts it
      return row;
    }
    if (now - Date.parse(row.checked_at) > VOXTRAL_DEAD_MS) return await fail(db, row, "timeout");
    return row;
  }
  const since = now - Date.parse(row.started_at ?? row.created_at);
  if (since > ELEVEN_WAIT_MS) {
    if (await askEleven(db, row)) return { ...row, status: "done" };
    if (await toBackup(db, row, "elevenlabs_timeout")) return { ...row, provider: "voxtral", checked_at: null };
    return await fail(db, row, "timeout");
  }
  if (since > ELEVEN_CHECK_AFTER_MS && (!row.checked_at || now - Date.parse(row.checked_at) > ELEVEN_CHECK_EVERY_MS)) {
    if (await askEleven(db, row)) return { ...row, status: "done" };
  }
  return row;
}

// ── ElevenLabs' answer (no person's token: its signature) ────────────────────────────────────────────────────
async function webhook(req: Request): Promise<Response> {
  const raw = await req.text();
  if (!(await verifySignature(req.headers.get("elevenlabs-signature"), raw, env("ELEVENLABS_WEBHOOK_SECRET")))) {
    log({ speakers_webhook: "bad_signature" });
    return json({ error: "unauthorized" }, 401);
  }
  let event: any;
  try { event = JSON.parse(raw); } catch { return json({ ok: true }); }
  const failed = event?.type === "webhook_error";
  const job = jobOf(failed ? event?.webhook_metadata : event?.data?.webhook_metadata);
  if (!job) return json({ ok: true });                       // not one of ours (another use of the same account)
  const db = admin();
  const { data: row } = await db.from("speaker_jobs").select(JOB).eq("id", job).maybeSingle();
  if (!row || row.status !== "running") return json({ ok: true });    // gone, or already answered (a retry)
  if (failed) {
    if (row.provider === "elevenlabs") {
      log({ speakers_job: "failed", reason: String(event?.error_message ?? "").slice(0, 120) });
      if (!(await toBackup(db, row, "provider_failed"))) await fail(db, row, "provider_failed");
    }
    return json({ ok: true });
  }
  const t = event?.data?.transcription ?? {};
  const language = typeof t.language_code === "string" ? t.language_code : "";
  if (!(await storeWords(db, row, compactWords(t.words), language, "elevenlabs"))) {
    return json({ error: "store_failed" }, 500);              // ElevenLabs tries again when retries are on
  }
  return json({ ok: true });
}

// ── the person's own calls ───────────────────────────────────────────────────────────────────────────────────
async function start(db: Db, uid: string, body: any): Promise<Response> {
  const seconds = Math.round(Number(body?.seconds));
  const bytes = Math.round(Number(body?.bytes));
  if (!(seconds > 0 && seconds <= MAX_SECONDS)) return json({ error: "bad_length" }, 400);
  if (!(bytes > 0 && bytes <= MAX_BYTES)) return json({ error: "too_large" }, 413);
  // Housekeeping first: this person's jobs that ended (or never did) more than two hours ago lose their files.
  const old = new Date(Date.now() - STALE_MS).toISOString();
  const { data: stale } = await db.from("speaker_jobs").select("id,status").eq("user_id", uid)
    .lt("created_at", old).in("status", ["uploading", "running", "done"]).limit(50);
  for (const s of stale ?? []) {
    await removeFiles(db, uid, s.id);
    await db.from("speaker_jobs").update({ status: s.status === "done" ? "fetched" : "failed", error: "expired" })
      .eq("id", s.id);
  }
  const day = new Date(Date.now() - 24 * 3600 * 1000).toISOString();
  const { data: today } = await db.from("speaker_jobs").select("seconds").eq("user_id", uid).gte("created_at", day);
  const used = (today ?? []).reduce((n: number, r: any) => n + (Number(r.seconds) || 0), 0);
  if ((today ?? []).length >= DAY_JOBS || used + seconds > DAY_SECONDS) return json({ error: "daily_cap" }, 429);
  const { data: row, error } = await db.from("speaker_jobs").insert({ user_id: uid, seconds, bytes })
    .select("id").single();
  if (error || !row) return json({ error: "server_error" }, 500);
  const signed = await db.storage.from(BUCKET).createSignedUploadUrl(`${uid}/${row.id}.ogg`);
  if (signed.error || !signed.data) return json({ error: "server_error" }, 500);
  return json({ job: row.id, upload_url: signed.data.signedUrl });
}

async function run(db: Db, uid: string, body: any): Promise<Response> {
  if (!isJob(body?.job)) return json({ error: "bad_job" }, 400);
  const { data: found } = await db.from("speaker_jobs").select(JOB).eq("id", body.job).eq("user_id", uid)
    .maybeSingle();
  if (!found) return json({ error: "bad_job" }, 404);
  if (found.status !== "uploading") return json({ status: found.status });
  const link = await db.storage.from(BUCKET).createSignedUrl(`${uid}/${found.id}.ogg`, 3 * 3600);
  if (link.error || !link.data) return json({ error: "not_uploaded" }, 409);
  const language = typeof body?.language === "string" && /^[a-z]{2,3}$/.test(body.language) ? body.language : "";
  const row: Job = { ...found, language: language || null, started_at: nowIso(), provider: "elevenlabs" };
  await db.from("speaker_jobs").update({ language: row.language, started_at: row.started_at, provider: "elevenlabs" })
    .eq("id", row.id);
  let code = "not_configured";
  const key = elevenKey();
  if (key) {
    const ask = (field: string) => {
      const f = new FormData();
      f.append("model_id", env("SPEAKERS_MODEL") || "scribe_v2");
      f.append(field, link.data!.signedUrl);
      f.append("diarize", "true");
      f.append("timestamps_granularity", "word");
      f.append("tag_audio_events", "false");
      f.append("webhook", "true");
      f.append("webhook_metadata", JSON.stringify({ job: row.id }));
      if (language) f.append("language_code", language);
      return fetch(ELEVEN_URL, { method: "POST", headers: { "xi-api-key": key }, body: f, redirect: "error",
                                 signal: AbortSignal.timeout(60_000) });
    };
    try {
      let r = await ask("cloud_storage_url");
      let why = r.ok ? "" : (await r.text()).slice(0, 300);
      if (!r.ok && (r.status === 400 || r.status === 422) && /cloud_storage_url|source_url/i.test(why)) {
        r = await ask("source_url");                          // (cloud_storage_url is being retired for source_url)
        why = r.ok ? "" : (await r.text()).slice(0, 300);
      }
      if (r.ok) {
        const answer = await r.json().catch(() => ({}));
        await db.from("speaker_jobs").update({
          status: "running",
          request_id: typeof answer?.request_id === "string" ? answer.request_id : null,
          transcription_id: typeof answer?.transcription_id === "string" ? answer.transcription_id : null,
        }).eq("id", row.id);
        return json({ status: "running" });
      }
      code = r.status === 401 || r.status === 402 || /credit|quota/i.test(why) ? "provider_credits"
        : /webhook/i.test(why) ? "not_configured" : "provider_failed";
      log({ speakers_job: "start_failed", status: r.status, why: hideKeys(why).slice(0, 160) });
    } catch (e) {
      code = "provider_failed";
      log({ speakers_job: "start_failed", why: String(e).slice(0, 160) });
    }
  }
  if (await toBackup(db, row, code)) return json({ status: "running" });
  await fail(db, row, code);
  return json({ status: "failed", error: code });
}

async function result(db: Db, uid: string, body: any): Promise<Response> {
  if (!isJob(body?.job)) return json({ error: "bad_job" }, 400);
  const { data: found } = await db.from("speaker_jobs").select(JOB).eq("id", body.job).eq("user_id", uid)
    .maybeSingle();
  if (!found) return json({ error: "bad_job" }, 404);
  const row: Job = found.status === "running" ? await advance(db, found) : found;
  if (row.status === "failed") return json({ status: "failed", error: row.error || "provider_failed" });
  if (row.status === "fetched") return json({ status: "failed", error: "already_fetched" });
  if (row.status !== "done") return json({ status: row.status });
  const file = await db.storage.from(BUCKET).download(`${uid}/${row.id}.json`);
  if (file.error || !file.data) return json({ status: "failed", error: "lost" });
  const words = JSON.parse(await file.data.text());
  await removeFiles(db, uid, row.id);
  await db.from("speaker_jobs").update({ status: "fetched" }).eq("id", row.id);
  return json({ status: "done", ...words });
}

async function names(body: any): Promise<Response> {
  const transcript = typeof body?.transcript === "string" ? body.transcript : "";
  if (!transcript.trim()) return json({ names: [] });
  if (transcript.length > MAX_TRANSCRIPT) return json({ error: "too_large" }, 413);
  const key = openaiKey();
  if (!key) return json({ error: "not_configured" }, 503);
  const r = await fetch("https://api.openai.com/v1/chat/completions", {
    method: "POST",
    headers: { Authorization: `Bearer ${key}`, "Content-Type": "application/json" },
    body: JSON.stringify({
      model: env("NAMES_MODEL") || "gpt-4.1",
      temperature: 0,
      response_format: { type: "json_object" },
      messages: [{ role: "system", content: NAMES_SYSTEM }, { role: "user", content: transcript }],
    }),
    signal: AbortSignal.timeout(110_000),
  });
  if (!r.ok) {
    log({ speakers_names: "failed", status: r.status });
    return json({ error: "provider_failed" }, 502);
  }
  const d = await r.json().catch(() => ({}));
  let raw: unknown = {};
  try { raw = JSON.parse(d?.choices?.[0]?.message?.content ?? "{}"); } catch { raw = {}; }
  const found = checkNames(raw, transcript);
  log({ speakers_names: "ok", proposed: Array.isArray((raw as any)?.names) ? (raw as any).names.length : 0,
        kept: found.length });
  return json({ names: found });
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors });
  if (req.method !== "POST") return json({ error: "method_not_allowed" }, 405);
  if (req.headers.get("elevenlabs-signature") !== null) return await webhook(req);

  const authHeader = req.headers.get("Authorization") ?? "";
  if (!authHeader.startsWith("Bearer ")) return json({ error: "unauthorized" }, 401);
  if (isAssistantToken(authHeader)) return assistantRefusal(cors);
  const supa = createClient(SUPABASE_URL, ANON_KEY, { global: { headers: { Authorization: authHeader } } });
  const { data: userData, error: userErr } = await supa.auth.getUser();
  if (userErr || !userData?.user) return json({ error: "unauthorized" }, 401);
  const { data: pro, error: proErr } = await supa.rpc("is_pro");
  if (proErr) return json({ error: "entitlement_check_failed" }, 500);
  if (pro !== true) return json({ error: "pro_required" }, 403);

  let body: any;
  try { body = await req.json(); } catch { return json({ error: "bad_request" }, 400); }
  const uid = userData.user.id;
  try {
    switch (body?.action) {
      case "start": return await start(admin(), uid, body);
      case "run": return await run(admin(), uid, body);
      case "result": return await result(admin(), uid, body);
      case "names": return await names(body);
      default: return json({ error: "bad_action" }, 400);
    }
  } catch (e) {
    log({ speakers_error: String(e).slice(0, 200) });
    return json({ error: "server_error" }, 500);
  }
});
