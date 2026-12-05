// node --test supabase/functions/meeting-speakers/logic.test.ts   (Node 22.18+ runs TypeScript as is)
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { test } from "node:test";

import { checkNames, compactSegments, compactWords, jobOf, labelsIn, verifySignature } from "./logic.ts";

test("compactWords keeps words, numbers the speakers in order and turns spacing into a leading space", () => {
  const out = compactWords([
    { text: "Hello", start: 0.1234, end: 0.5, type: "word", speaker_id: "speaker_3" },
    { text: " ", start: 0.5, end: 0.6, type: "spacing", speaker_id: "speaker_3" },
    { text: "(laughs)", start: 0.6, end: 0.9, type: "audio_event" },
    { text: "Bonjour", start: 1, end: 1.4, type: "word", speaker_id: "speaker_0" },
    { text: ",", start: 1.4, end: 1.4, type: "word", speaker_id: "speaker_0" },
    { text: " ", start: 1.4, end: 2, type: "spacing" },
    { text: "again", start: 2, end: 1.5, type: "word", speaker_id: "speaker_3" },
    { text: " ", start: 2.5, end: 3, type: "spacing" },
    { text: "nobody", start: 3, end: 3.2, type: "word" },
    { text: "", start: 4, end: 4.2, type: "word" },
    null,
  ]);
  assert.deepEqual(out.speakers, ["speaker_3", "speaker_0"]);
  assert.deepEqual(out.words, [[0.12, 0.5, 0, "Hello"], [1, 1.4, 1, " Bonjour"], [1.4, 1.4, 1, ","],
                               [2, 2, 0, " again"], [3, 3.2, -1, " nobody"]]);
  assert.deepEqual(compactWords("nope"), { speakers: [], words: [] });
});

function sign(secret: string, t: number, body: string) {
  return `t=${t},v0=` + createHmac("sha256", secret).update(`${t}.${body}`).digest("hex");
}

test("verifySignature accepts ElevenLabs' signature and nothing else", async () => {
  const now = 1_800_000_000_000, t = now / 1000, body = '{"type":"speech_to_text_transcription"}';
  assert.equal(await verifySignature(sign("wsec_abc", t, body), body, "wsec_abc", now), true);
  assert.equal(await verifySignature(sign("wsec_abc", t, body), body + " ", "wsec_abc", now), false);   // body changed
  assert.equal(await verifySignature(sign("other", t, body), body, "wsec_abc", now), false);           // wrong secret
  assert.equal(await verifySignature(sign("wsec_abc", t - 3600, body), body, "wsec_abc", now), false); // too old
  assert.equal(await verifySignature(sign("wsec_abc", t + 3600, body), body, "wsec_abc", now), false); // future
  assert.equal(await verifySignature(null, body, "wsec_abc", now), false);
  assert.equal(await verifySignature(sign("wsec_abc", t, body), body, "", now), false);                // no secret set
  assert.equal(await verifySignature(`v0=abc,t=${t}`, body, "wsec_abc", now), false);
});

test("jobOf reads the job id from the webhook metadata", () => {
  const id = "0b9a3c1e-5a52-4c1c-9d0e-3f1e2d3c4b5a";
  assert.equal(jobOf({ job: id }), id);
  assert.equal(jobOf(JSON.stringify({ job: id.toUpperCase() })), id);
  assert.equal(jobOf({ job: "../etc" }), "");
  assert.equal(jobOf("not json"), "");
  assert.equal(jobOf(null), "");
});

const T = [
  "Speaker 1: Bon, on commence. Thomas, qu'est-ce que tu en penses ?",
  "Speaker 2: Moi je pense qu'on doit faire la démo en vidéo.",
  "Speaker 3: Hi everyone, I'm Anna, I work on the app.",
  "You: Okay, thanks.",
].join("\n\n");

test("labelsIn lists the speakers of a transcript", () => {
  assert.deepEqual(labelsIn(T), ["Speaker 1", "Speaker 2", "Speaker 3", "You"]);
});

test("checkNames keeps only names the transcript proves", () => {
  const got = checkNames({ names: [
    { speaker: "Speaker 3", name: "Anna", quote: "Hi everyone, I’m Anna" },              // curly quote, same text
    { speaker: "Speaker 2", name: "Thomas", quote: "Thomas, qu'est-ce que tu en penses ?" },
    { speaker: "Speaker 1", name: "Léa", quote: "on commence" },                         // the quote lacks the name
    { speaker: "You", name: "Aram", quote: "Okay, thanks" },                              // never You
    { speaker: "Speaker 9", name: "Bob", quote: "Bob" },                                  // no such speaker
  ] }, T);
  assert.deepEqual(got.map((n) => [n.speaker, n.name]), [["Speaker 3", "Anna"], ["Speaker 2", "Thomas"]]);
  // a quote that is not in the transcript, a made-up name, two speakers with one name
  assert.deepEqual(checkNames({ names: [{ speaker: "Speaker 1", name: "Marc", quote: "I'm Marc" }] }, T), []);
  assert.deepEqual(checkNames({ names: [{ speaker: "Speaker 1", name: "x1!", quote: "x1!" }] }, T), []);
  assert.deepEqual(checkNames({ names: [
    { speaker: "Speaker 2", name: "Anna", quote: "I'm Anna" },
    { speaker: "Speaker 3", name: "Anna", quote: "I'm Anna" },
  ] }, T), []);
  assert.deepEqual(checkNames("junk", T), []);
});

test("compactSegments turns Voxtral's segments into the same form, one entry a segment", () => {
  const out = compactSegments([
    { type: "transcription_segment", text: "Le projet est validé.", start: 0.2, end: 2.6, speaker_id: "speaker_1" },
    { type: "transcription_segment", text: "  Ah bah   ouais.", start: 11, end: 12.3, speaker_id: "speaker_2" },
    { type: "transcription_segment", text: " ", start: 13, end: 13.1, speaker_id: "speaker_2" },
    { type: "transcription_segment", text: " Oui.", start: 14, end: 13.5, speaker_id: "speaker_1" },
    { type: "transcription_segment", text: " Hm.", start: 15, end: 15.2 },
    { text: "no times" },
    null,
  ]);
  assert.deepEqual(out.speakers, ["speaker_1", "speaker_2"]);
  assert.deepEqual(out.words, [[0.2, 2.6, 0, "Le projet est validé."], [11, 12.3, 1, " Ah bah ouais."],
                               [14, 14, 0, " Oui."], [15, 15.2, -1, " Hm."]]);
  assert.deepEqual(compactSegments(undefined), { speakers: [], words: [] });
});
