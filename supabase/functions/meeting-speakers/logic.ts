// The parts of the meeting-speakers function that need no network: the words in a compact form, the check of
// ElevenLabs' signature on a finished job, and the names found in a transcript (only ones the transcript proves).
// node --test supabase/functions/meeting-speakers/logic.test.ts   (Node 22.18+ runs TypeScript as is)

export const MAX_SECONDS = 6 * 3600;            // one meeting sent at a time, up to six hours
export const MAX_BYTES = 50 * 1024 * 1024;      // the bucket's own limit (the app sends ~11 MB an hour)
export const DAY_JOBS = 24;                     // per person per day (Identify speakers again included)
export const DAY_SECONDS = 12 * 3600;
export const STALE_MS = 2 * 3600 * 1000;        // a job's files are deleted after this, whatever happened
export const RUN_TIMEOUT_MS = 45 * 60 * 1000;   // a job ElevenLabs never finished counts as failed after this
export const SIGNATURE_TOLERANCE_S = 30 * 60;   // as ElevenLabs' own SDK
export const MAX_TRANSCRIPT = 400_000;          // characters sent to find the names
export const MAX_NAME = 40;

// The backup (the founder 2026-12-02: "add voxtral as backup"): Mistral's Voxtral Mini Transcribe 3, second in the
// 2026-11-30 test, with its own speaker labels. It answers in one go, so it runs in a call of its own (the free plan
// gives a call 150 s). Its 65,536-token window holds the sound AND the words it writes: 20 minutes of French talk
// took 21,986 tokens and 28 s (2026-12-02, the app's Ogg Opus), so about 55 minutes fit; a longer meeting can't use it.
export const VOXTRAL_MODEL = "voxtral-mini-transcribe-3";
export const VOXTRAL_MAX_SECONDS = 50 * 60;
export const VOXTRAL_TIMEOUT_MS = 140_000;     // Mistral's answer, inside the call's 150 s
export const VOXTRAL_DEAD_MS = 170_000;        // a Voxtral run not done after this ended with its call: failed
export const ELEVEN_WAIT_MS = 10 * 60 * 1000;  // Scribe not done after this (it takes a minute or two): the backup
export const ELEVEN_CHECK_AFTER_MS = 30_000;   // then the result is also asked of ElevenLabs directly (no webhook)...
export const ELEVEN_CHECK_EVERY_MS = 20_000;   // ...at most this often

/** Voxtral's segments ({text, start, end, speaker_id}) in compactWords' form: one entry a segment, its text with one
 * leading space after the first. Segments with no text or no times are left out; no speaker gets -1. */
export function compactSegments(segments: unknown): { speakers: string[]; words: [number, number, number, string][] } {
  const speakers: string[] = [];
  const out: [number, number, number, string][] = [];
  if (!Array.isArray(segments)) return { speakers, words: out };
  for (const seg of segments) {
    if (!seg || typeof seg !== "object") continue;
    const o = seg as Record<string, unknown>;
    const text = typeof o.text === "string" ? o.text.replace(/\s+/g, " ").trim() : "";
    const start = Number(o.start), end = Number(o.end);
    if (!text || !Number.isFinite(start) || !Number.isFinite(end)) continue;
    let index = -1;
    if (typeof o.speaker_id === "string" && o.speaker_id) {
      index = speakers.indexOf(o.speaker_id);
      if (index < 0) { speakers.push(o.speaker_id); index = speakers.length - 1; }
    }
    out.push([Math.round(start * 100) / 100, Math.round(Math.max(start, end) * 100) / 100, index,
              (out.length ? " " : "") + text]);
  }
  return { speakers, words: out };
}

/** Words the app needs, compact: {speakers: ["speaker_0", ...], words: [[start, end, speaker index, text], ...]}.
 * Sound events are left out; a spacing becomes one leading space of the next word (so the words joined as they are
 * give Scribe's text back: "qu'est-ce", "démo," ...); a word with no speaker gets -1. */
export function compactWords(words: unknown): { speakers: string[]; words: [number, number, number, string][] } {
  const speakers: string[] = [];
  const out: [number, number, number, string][] = [];
  if (!Array.isArray(words)) return { speakers, words: out };
  let space = false;
  for (const w of words) {
    if (!w || typeof w !== "object") continue;
    const o = w as Record<string, unknown>;
    if (o.type === "spacing") { space = true; continue; }
    if (o.type !== undefined && o.type !== "word") continue;
    const text = typeof o.text === "string" ? o.text.trim() : "";
    const start = Number(o.start), end = Number(o.end);
    if (!text || !Number.isFinite(start) || !Number.isFinite(end)) continue;
    let index = -1;
    if (typeof o.speaker_id === "string" && o.speaker_id) {
      index = speakers.indexOf(o.speaker_id);
      if (index < 0) { speakers.push(o.speaker_id); index = speakers.length - 1; }
    }
    out.push([Math.round(start * 100) / 100, Math.round(Math.max(start, end) * 100) / 100, index,
              (space && out.length ? " " : "") + text]);
    space = false;
  }
  return { speakers, words: out };
}

function hex(bytes: ArrayBuffer): string {
  return Array.from(new Uint8Array(bytes)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

function sameText(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

/** Is ``header`` ("t=<seconds>,v0=<hex>", ElevenLabs-Signature) a valid signature of ``rawBody`` with ``secret``?
 * HMAC-SHA256 of `${t}.${rawBody}` in lowercase hex, the secret as UTF-8 (as ElevenLabs' SDK). Too old (more than 30
 * minutes) or from more than five minutes in the future: no. */
export async function verifySignature(header: string | null, rawBody: string, secret: string,
                                      nowMs = Date.now()): Promise<boolean> {
  if (!header || !secret) return false;
  const parts = header.split(",").map((p) => p.trim());
  const t = parts.find((p) => p.startsWith("t="))?.slice(2) ?? "";
  const given = parts.filter((p) => p.startsWith("v0="));
  if (!/^\d{1,12}$/.test(t) || given.length === 0) return false;
  const age = nowMs / 1000 - Number(t);
  if (age > SIGNATURE_TOLERANCE_S || age < -300) return false;
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false,
                                            ["sign"]);
  const want = "v0=" + hex(await crypto.subtle.sign("HMAC", key, enc.encode(`${t}.${rawBody}`)));
  return given.some((g) => sameText(g, want));
}

/** The job id an ElevenLabs webhook names (webhook_metadata {"job": ...}, an object or the JSON text of one). */
export function jobOf(metadata: unknown): string {
  let m = metadata;
  if (typeof m === "string") {
    try { m = JSON.parse(m); } catch { return ""; }
  }
  const job = m && typeof m === "object" ? (m as Record<string, unknown>).job : "";
  return typeof job === "string" && /^[0-9a-f-]{36}$/i.test(job) ? job.toLowerCase() : "";
}

export const NAMES_SYSTEM = [
  "You find the real names of the people speaking in a meeting transcript.",
  "Each paragraph starts with the speaker's label (\"Speaker 1:\", \"Speaker 2:\", \"You:\") and then what they said.",
  "Give a name for a label ONLY when the transcript proves it:",
  "- that speaker introduces themselves (\"I'm Thomas\", \"my name is Anna\", \"je m'appelle Hicham\", \"moi c'est Léa\",",
  "  \"this is Anna from ...\"), in any language; or",
  "- another speaker says the name to them (\"Thomas, what do you think?\") and that labelled speaker is clearly the one",
  "  who answers right after, with nothing else in between that could be the answer.",
  "Never guess from the topic, the voice or the order of speakers. Never use the name of someone who is only talked",
  "about. Never give two labels the same name. Never name \"You\". Leave a label out when there is any doubt.",
  "For every name give a quote: words copied EXACTLY from the transcript (at most 200 characters, no labels) that",
  "contain the name, where the introduction or the address happens.",
  "Answer with JSON only: {\"names\": [{\"speaker\": \"Speaker 2\", \"name\": \"Thomas\", \"quote\": \"...\"}]}",
  "and {\"names\": []} when nothing is proven.",
].join("\n");

function fold(s: string): string {
  return s.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/[\u2019\u2018`]/g, "'").replace(/\s+/g, " ")
    .trim().toLowerCase();
}

/** The labels a transcript uses ("Speaker 1", "Speaker 2" ... and "You"), in order. */
export function labelsIn(transcript: string): string[] {
  const out: string[] = [];
  for (const m of transcript.matchAll(/^(You|Speaker [1-9]\d{0,2}):/gm)) {
    if (!out.includes(m[1])) out.push(m[1]);
  }
  return out;
}

/** The names the model gave that the transcript backs: the label is a "Speaker N" of the transcript, the name is
 * a short name made of letters, the quote is in the transcript (spaces, case and accents aside) and holds the name,
 * and no two labels share a name (both are dropped then). [{speaker, name, quote}] */
export function checkNames(raw: unknown, transcript: string): { speaker: string; name: string; quote: string }[] {
  const list = raw && typeof raw === "object" ? (raw as Record<string, unknown>).names : null;
  if (!Array.isArray(list)) return [];
  const labels = new Set(labelsIn(transcript).filter((l) => l !== "You"));
  const body = fold(transcript.replace(/^(You|Speaker [1-9]\d{0,2}):\s*/gm, ""));
  const picked = new Map<string, { speaker: string; name: string; quote: string }>();
  const byName = new Map<string, string[]>();
  for (const item of list) {
    if (!item || typeof item !== "object") continue;
    const o = item as Record<string, unknown>;
    const speaker = typeof o.speaker === "string" ? o.speaker.trim() : "";
    const name = typeof o.name === "string" ? o.name.replace(/\s+/g, " ").trim() : "";
    const quote = typeof o.quote === "string" ? o.quote.replace(/\s+/g, " ").trim() : "";
    if (!labels.has(speaker) || picked.has(speaker)) continue;
    if (!name || name.length > MAX_NAME || !/^[\p{L}][\p{L}\p{M}'’ .-]*$/u.test(name)) continue;
    if (/^(you|speaker|them|me|moi|toi)$/i.test(name)) continue;
    if (quote.length < name.length || quote.length > 300) continue;
    if (!body.includes(fold(quote)) || !fold(quote).includes(fold(name))) continue;
    picked.set(speaker, { speaker, name, quote });
    const key = fold(name);
    byName.set(key, [...(byName.get(key) ?? []), speaker]);
  }
  for (const speakers of byName.values()) {
    if (speakers.length > 1) for (const s of speakers) picked.delete(s);
  }
  return [...picked.values()];
}
