// The meeting-speakers function's steps, with a fake database and fake providers (fake_supabase.test-helper.ts):
// Scribe first, Voxtral when Scribe can't, ElevenLabs asked directly when its webhook doesn't come.
// node --test supabase/functions/meeting-speakers/index.test.ts   (Node 22.18+ runs TypeScript as is)
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { register } from "node:module";
import { beforeEach, test } from "node:test";

const fakeUrl = new URL("./fake_supabase.test-helper.ts", import.meta.url).href;
register("data:text/javascript," + encodeURIComponent(
  `export async function resolve(s, c, next) {
     if (s === "jsr:@supabase/supabase-js@2") return { url: ${JSON.stringify(fakeUrl)}, shortCircuit: true };
     return next(s, c);
   }`));

const env: Record<string, string> = {};
let handler: (req: Request) => Promise<Response>;
const later: Promise<unknown>[] = [];
(globalThis as any).Deno = { env: { get: (k: string) => env[k] }, serve: (h: any) => { handler = h; } };
(globalThis as any).EdgeRuntime = { waitUntil: (p: Promise<unknown>) => { later.push(p); } };

type Call = { url: string; init: any };
let calls: Call[] = [];
let answer: (url: string, init: any) => Response | Promise<Response>;
(globalThis as any).fetch = async (url: string, init: any) => {
  calls.push({ url: String(url), init });
  return await answer(String(url), init);
};

const fake: any = await import(fakeUrl);
await import("./index.ts");

const SECRET = "wsec_test";
const reply = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
const post = async (body: unknown) => {
  const r = await handler(new Request("https://fn.test/meeting-speakers", {
    method: "POST", headers: { Authorization: "Bearer a.b.c", "Content-Type": "application/json" },
    body: JSON.stringify(body) }));
  return { status: r.status, body: await r.json() };
};
const hook = async (event: unknown) => {
  const raw = JSON.stringify(event), t = Math.floor(Date.now() / 1000);
  const sig = `t=${t},v0=` + createHmac("sha256", SECRET).update(`${t}.${raw}`).digest("hex");
  const r = await handler(new Request("https://fn.test/meeting-speakers", {
    method: "POST", headers: { "elevenlabs-signature": sig, "Content-Type": "application/json" }, body: raw }));
  return r.status;
};
const settle = async () => { while (later.length) await later.shift(); };
const row = (job: string) => fake.state.rows.find((r: any) => r.id === job);
const ago = (ms: number) => new Date(Date.now() - ms).toISOString();

async function sent(seconds = 1200) {
  const s = await post({ action: "start", seconds, bytes: 1000 });
  assert.equal(s.status, 200);
  fake.state.files.set(`u1/${s.body.job}.ogg`, "OGG");          // the app's upload
  return s.body.job as string;
}

const VOXTRAL = { segments: [
  { type: "transcription_segment", text: "Bonjour à tous.", start: 0.2, end: 1.6, speaker_id: "speaker_1" },
  { type: "transcription_segment", text: " Merci, moi c'est Léa.", start: 2, end: 3.5, speaker_id: "speaker_2" },
], language: null };
const SCRIBE_WORDS = [
  { text: "Hello", start: 0, end: 0.4, type: "word", speaker_id: "speaker_0" },
  { text: " ", start: 0.4, end: 0.5, type: "spacing" },
  { text: "there", start: 0.5, end: 0.9, type: "word", speaker_id: "speaker_1" },
];

beforeEach(() => {
  fake.reset();
  calls = [];
  later.length = 0;
  for (const k of Object.keys(env)) delete env[k];
  Object.assign(env, { ELEVENLABS_API_KEY: "xi", ELEVENLABS_WEBHOOK_SECRET: SECRET, MISTRAL_STT_KEY: "mi" });
  answer = (url) => {
    if (url === "https://api.elevenlabs.io/v1/speech-to-text") {
      return reply(200, { message: "ok", request_id: "rq", transcription_id: "tr1" });
    }
    if (url.startsWith("https://api.elevenlabs.io/v1/speech-to-text/transcripts/")) return reply(404, { detail: "nope" });
    if (url === "https://api.mistral.ai/v1/audio/transcriptions") return reply(200, VOXTRAL);
    return reply(500, {});
  };
});

test("Scribe takes the job and its webhook brings the words", async () => {
  const job = await sent();
  assert.deepEqual((await post({ action: "run", job, language: "fr" })).body, { status: "running" });
  const ask = calls[0].init.body as FormData;
  assert.equal(ask.get("model_id"), "scribe_v2");
  assert.equal(ask.get("cloud_storage_url"), `https://store.test/u1/${job}.ogg?token=t`);
  assert.equal(ask.get("diarize"), "true");
  assert.equal(ask.get("language_code"), "fr");
  assert.equal(row(job).transcription_id, "tr1");
  assert.equal((await post({ action: "result", job })).body.status, "running");
  assert.equal(await hook({ type: "speech_to_text_transcription",
                            data: { webhook_metadata: JSON.stringify({ job }),
                                    transcription: { language_code: "en", words: SCRIBE_WORDS } } }), 200);
  assert.equal(fake.state.files.has(`u1/${job}.ogg`), false);   // the sound is gone once the words are in
  const done = await post({ action: "result", job });
  assert.deepEqual(done.body, { status: "done", language: "en", speakers: ["speaker_0", "speaker_1"],
                                words: [[0, 0.4, 0, "Hello"], [0.5, 0.9, 1, " there"]] });
  assert.equal(fake.state.files.size, 0);
  assert.equal(row(job).status, "fetched");
  assert.equal(calls.some((c) => c.url.includes("mistral")), false);
});

test("when Scribe can't (no credits), Voxtral does the same meeting in a call of its own", async () => {
  let release = () => {};
  const takesItsTime = new Promise<void>((ok) => { release = ok; });
  answer = (url) => url.includes("elevenlabs") ? reply(402, { detail: "quota exceeded" })
    : takesItsTime.then(() => reply(200, VOXTRAL));
  const job = await sent();
  assert.deepEqual((await post({ action: "run", job, language: "fr" })).body, { status: "running" });
  assert.equal(row(job).provider, "voxtral");
  assert.equal(row(job).error, "provider_credits");
  assert.equal(calls.some((c) => c.url.includes("mistral")), false);     // not in the run call: in the next one
  assert.equal((await post({ action: "result", job })).body.status, "running");
  assert.equal((await post({ action: "result", job })).body.status, "running");
  release();
  await settle();
  const mistral = calls.filter((c) => c.url.includes("mistral"));
  assert.equal(mistral.length, 1);                                         // started once, by one call
  const f = mistral[0].init.body as FormData;
  assert.equal(f.get("model"), "voxtral-mini-transcribe-3");
  assert.equal(f.get("file_url"), `https://store.test/u1/${job}.ogg?token=t`);
  assert.equal(f.get("diarize"), "true");
  assert.equal(f.get("timestamp_granularities"), "segment");
  assert.equal(f.get("language"), "fr");
  assert.equal(mistral[0].init.headers.Authorization, "Bearer mi");
  const done = await post({ action: "result", job });
  assert.deepEqual(done.body, { status: "done", language: "fr", speakers: ["speaker_1", "speaker_2"],
                                words: [[0.2, 1.6, 0, "Bonjour à tous."], [2, 3.5, 1, " Merci, moi c'est Léa."]] });
  assert.equal(fake.state.files.size, 0);
});

test("no ElevenLabs webhook set up, or no ElevenLabs key: Voxtral", async () => {
  answer = (url) => url.includes("elevenlabs")
    ? reply(400, { detail: { status: "no_webhooks_configured", message: "No speech-to-text webhooks are configured" } })
    : reply(200, VOXTRAL);
  let job = await sent();
  await post({ action: "run", job });
  assert.equal(row(job).provider, "voxtral");
  assert.equal(row(job).error, "not_configured");
  delete env.ELEVENLABS_API_KEY;
  job = await sent();
  assert.deepEqual((await post({ action: "run", job })).body, { status: "running" });
  await post({ action: "result", job });
  await settle();
  assert.equal((await post({ action: "result", job })).body.status, "done");
});

test("the backup is left out for a meeting longer than it can hold, or without its key: failed, nothing kept", async () => {
  answer = (url) => url.includes("elevenlabs") ? reply(500, { detail: "down" }) : reply(200, VOXTRAL);
  let job = await sent(51 * 60);
  assert.deepEqual((await post({ action: "run", job })).body, { status: "failed", error: "provider_failed" });
  assert.equal(fake.state.files.size, 0);
  delete env.MISTRAL_STT_KEY;
  job = await sent(600);
  assert.deepEqual((await post({ action: "run", job })).body, { status: "failed", error: "provider_failed" });
  assert.equal(calls.some((c) => c.url.includes("mistral")), false);
});

test("Voxtral failing too: failed (the app labels the speakers on the computer)", async () => {
  answer = (url) => url.includes("elevenlabs") ? reply(500, {}) : reply(503, { message: "busy" });
  const job = await sent();
  await post({ action: "run", job });
  await post({ action: "result", job });
  await settle();
  assert.deepEqual((await post({ action: "result", job })).body, { status: "failed", error: "provider_failed" });
  assert.equal(fake.state.files.size, 0);
});

test("a language Voxtral refuses is dropped and it is asked once more", async () => {
  let n = 0;
  answer = (url, init) => {
    if (url.includes("elevenlabs")) return reply(500, {});
    n += 1;
    return (init.body as FormData).get("language") ? reply(422, { detail: "language" }) : reply(200, VOXTRAL);
  };
  const job = await sent();
  await post({ action: "run", job, language: "hy" });
  await post({ action: "result", job });
  await settle();
  assert.equal(n, 2);
  assert.equal((await post({ action: "result", job })).body.status, "done");
});

test("a Voxtral run that ended with its call (no answer in time) is failed, not waited on forever", async () => {
  answer = (url) => url.includes("elevenlabs") ? reply(500, {}) : new Promise<Response>(() => {});
  const job = await sent();
  await post({ action: "run", job });
  await post({ action: "result", job });
  later.length = 0;                                     // the call's 150 s are over: its work is gone
  assert.equal((await post({ action: "result", job })).body.status, "running");
  row(job).checked_at = ago(171_000);
  assert.deepEqual((await post({ action: "result", job })).body, { status: "failed", error: "timeout" });
});

test("no webhook after 30 s: ElevenLabs is asked directly (at most every 20 s), and its words are kept", async () => {
  let ready = false;
  answer = (url) => {
    if (url === "https://api.elevenlabs.io/v1/speech-to-text") return reply(200, { request_id: "rq", transcription_id: "tr9" });
    if (url.endsWith("/transcripts/tr9")) return ready ? reply(200, { language_code: "fr", words: SCRIBE_WORDS }) : reply(404, {});
    return reply(500, {});
  };
  const job = await sent();
  await post({ action: "run", job });
  await post({ action: "result", job });
  assert.equal(calls.filter((c) => c.url.includes("/transcripts/")).length, 0);   // too early
  row(job).started_at = ago(31_000);
  assert.equal((await post({ action: "result", job })).body.status, "running");
  assert.equal((await post({ action: "result", job })).body.status, "running");
  assert.equal(calls.filter((c) => c.url.includes("/transcripts/")).length, 1);   // once, not every poll
  row(job).checked_at = ago(21_000);
  ready = true;
  const done = await post({ action: "result", job });
  assert.equal(done.body.status, "done");
  assert.deepEqual(done.body.speakers, ["speaker_0", "speaker_1"]);
  assert.equal(await hook({ type: "speech_to_text_transcription",                // the late webhook changes nothing
                            data: { webhook_metadata: { job }, transcription: { words: [] } } }), 200);
  assert.equal(row(job).status, "fetched");
});

test("Scribe silent for ten minutes, or its webhook says it failed: Voxtral", async () => {
  let job = await sent();
  await post({ action: "run", job });
  row(job).started_at = ago(10 * 60 * 1000 + 1000);
  assert.equal((await post({ action: "result", job })).body.status, "running");
  assert.equal(row(job).provider, "voxtral");
  assert.equal(row(job).error, "elevenlabs_timeout");
  await post({ action: "result", job });
  await settle();
  assert.equal((await post({ action: "result", job })).body.status, "done");

  job = await sent();
  await post({ action: "run", job });
  assert.equal(await hook({ type: "webhook_error", webhook_metadata: { job }, error_message: "boom" }), 200);
  assert.equal(row(job).provider, "voxtral");
  await post({ action: "result", job });
  await settle();
  assert.equal((await post({ action: "result", job })).body.status, "done");
});

test("a webhook with a wrong signature is refused and changes nothing", async () => {
  const job = await sent();
  await post({ action: "run", job });
  const r = await handler(new Request("https://fn.test/meeting-speakers", {
    method: "POST", headers: { "elevenlabs-signature": "t=1,v0=00" },
    body: JSON.stringify({ data: { webhook_metadata: { job } } }) }));
  assert.equal(r.status, 401);
  assert.equal(row(job).status, "running");
});

test("another person's job is not theirs", async () => {
  const job = await sent();
  fake.state.user = "u2";
  assert.equal((await post({ action: "run", job })).status, 404);
  assert.equal((await post({ action: "result", job })).status, 404);
});
