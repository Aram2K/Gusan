"""Who said what in a Gusan Cloud meeting, told apart in the cloud (Gusan 2.1.12).

The founder (2026-11-29), after a hackathon recorded in one room came out as one long "You": "we need to clearly
identify the speakers ... both in free local mode and specially in Gusan Cloud" - "the models I am using have that
feature inside them". Four were tried on 20 minutes of that recording (French and English, 4-5 people at one
microphone): ElevenLabs Scribe v2 was the fastest (15 s) and the most right (Voxtral 3 close, Gladia missed a third of
the speech, the models on this computer told 47 "people" apart). So a Gusan Cloud meeting is sent ONCE, whole, to Scribe
after its notes (supabase/functions/meeting-speakers): one file, so "Speaker 2" is the same person from the first
minute to the last.

What comes back replaces the meeting's transcript: Scribe's words (better than the live pieces'), a speaker on every
word. Who is "You" (his answer: "don't guess"):

  * a meeting with a call (its call sound held at least MIN_CALL_SEC of speech): each voice is put on the side its
    words were loudest on - the microphone or the call (speaker_labels.classify_frames, echo-aware). When exactly ONE
    voice is mostly on the microphone it is "You"; everybody else is "Speaker 1, 2 ...";
  * a meeting without a call (one room): nobody is "You" - "Speaker 1, 2 ..." in the order they first speak.

Then the names: the transcript goes to the function's "names" step, which keeps a name only with a quote the
transcript has that holds it ("I'm Thomas"; "Thomas, what do you think?" and that speaker answers). Those become the
speakers' names ("heard", speaker_map.BY_HEARD); a name the person typed is never overwritten.

When: the meeting session's speaker follow-up runs this instead of the local pass for a meeting ``wanted`` says yes to
(Gusan Cloud words, Pro, signed in, not in Privacy mode) - after Stop, and again on Identify speakers (``ask_again``).
That includes a meeting recorded from the microphone only (one room): at Stop it is not told apart on this computer
any more, its segments wait as kind "room" (meeting_session._room_entry). A meeting that kept no segments at all (one
from before 2.1.12) is sent whole and its transcript replaced whole (``_entries``, ``write``).
Anything that stops it before the end (offline, ElevenLabs' credits, not set up yet) raises Unavailable and leaves the
meeting exactly as it was. A stopped pass keeps its job (meta ``speakers_cloud_job``): the next try collects what the
cloud finished meanwhile instead of sending the sound again.

The sound leaves this computer only for this: Ogg Opus at 24 kbit/s (16 kbit/s past 3.5 hours, so six hours stay under
Gusan Cloud's 50 MB), deleted there as soon as Scribe has read it.
"""
import io
import json
import logging
import math
import time
import wave
from pathlib import Path

import meeting_store
import speaker_map

logger = logging.getLogger("transcribe")

FUNCTION = "/functions/v1/meeting-speakers"
RATE = 16000
BITRATE, LONG_BITRATE, LONG_S = 24000, 16000, 3.5 * 3600
MAX_S = 6 * 3600
MAX_BYTES = 50 * 1024 * 1024
BLOCK_S = 20                    # sound read and encoded this many seconds at a time
POLL_S = 4.0                    # how often the cloud is asked whether it has finished
WAIT_S = 50 * 60                # the longest a pass waits for it (the server gives up after 45 minutes)
JOB_KEEP_S = 2 * 3600           # a stopped pass's job is collected by the next try for this long
HTTP_TIMEOUT = 40
UPLOAD_TIMEOUT = 900
MIN_CALL_SEC = 20.0             # call sound with this much speech: an online call (else one room)
YOU_MIN_SEC, YOU_MIN_SHARE = 3.0, 0.1      # a voice counts on the microphone side from this much of its speech
PIECE_GAP_S = 1.5               # a pause this long in one voice starts a new piece (a segment)
PIECE_MAX_S = 30.0              # ... and a piece this long ends at the next sentence end
NAMES_MAX = 390_000             # characters of transcript sent to find the names

META_ENGINE, ENGINE_CLOUD = "speakers_engine", "cloud"
META_AGAIN = "speakers_cloud_again"
META_JOB = "speakers_cloud_job"
STAGE_SENDING, STAGE_CLOUD, STAGE_NAMES = "sending", "cloud", "names"
R_CLOUD = "cloud"               # PassResult.reason of a pass this module finished (meeting_speakers.R_CLOUD)


class Unavailable(Exception):
    """The cloud cannot do it now (offline, signed out, not Pro, ElevenLabs' credits, not set up): the meeting is
    unchanged. ``code`` is a fixed word for the log."""

    def __init__(self, code):
        super().__init__(code)
        self.code = str(code or "unavailable")


# ── whether a meeting gets it ─────────────────────────────────────────────────────────────────────────────────────
def wanted(meta, cfg, auth):
    """A meeting whose words came from Gusan Cloud, for a signed-in Pro account, Privacy mode off."""
    meta = meta if isinstance(meta, dict) else {}
    cfg = cfg if isinstance(cfg, dict) else {}
    if meta.get("transcribed_with") != "cloud" or cfg.get("privacy_mode"):
        return False
    try:
        import entitlements
        return bool(getattr(auth, "is_authenticated", False)) and bool(entitlements.has_pro_access(auth, cfg))
    except Exception:
        return False


def pending(meta):
    """Not told apart in the cloud yet - or asked again (Identify speakers)."""
    meta = meta if isinstance(meta, dict) else {}
    return meta.get(META_ENGINE) != ENGINE_CLOUD or bool(meta.get(META_AGAIN))


def ask_again(folder):
    """Identify speakers on a meeting: the next pass sends it to the cloud again (even one it did before)."""
    meeting_store.update_meta(folder, **{META_AGAIN: True})


def language_of(meta):
    """The meeting's one language as a code Scribe takes ("fr"), or "" (several, or detect it)."""
    lang = str((meta or {}).get("language") or "").strip().lower()
    return lang if lang.isalpha() and 2 <= len(lang) <= 3 and lang not in ("auto", "multi") else ""


# ── the sound ─────────────────────────────────────────────────────────────────────────────────────────────────────
def _is_sound(p):
    try:
        return p.suffix.lower() == ".wav" and p.is_file() and p.stat().st_size > 44
    except OSError:
        return False


def _entries(folder):
    """(segments.json data, its parts that have their mixed recording) - the parts sent, in order. A meeting that
    kept no segments (a microphone-only one before 2.1.12, or one whose notes were written another way) is sent
    WHOLE: one entry per recording part ("whole": its transcript is replaced as a whole, see write)."""
    data = meeting_store.load_segments(folder)
    out = []
    for e in (data or {}).get("parts") or []:
        if not (isinstance(e, dict) and e.get("audio")):
            continue
        if _is_sound(Path(folder) / str(e["audio"])):
            out.append(e)
    if out or (data or {}).get("parts"):
        return data, out
    whole = []
    for p in meeting_store.audio_parts(folder):
        if not _is_sound(p):
            continue
        both = meeting_store.track_file(p, "mic") is not None and meeting_store.track_file(p, "system") is not None
        whole.append({"audio": p.name, "kind": "sources" if both else "room", "seconds": 0.0, "text": "",
                      "done": False, "segments": [], "whole": True})
    return {"version": 1, "parts": whole}, whole


def _seconds(path):
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate() or RATE)


def _blocks(path, block_s=BLOCK_S):
    """The WAV's sound as int16 mono at RATE, block_s seconds at a time (a two-hour meeting never sits in memory)."""
    import numpy as np
    with wave.open(str(path), "rb") as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        if width != 2:
            raise Unavailable("audio_format")
        step = max(1, int(rate * block_s))
        while True:
            raw = w.readframes(step)
            if not raw:
                return
            a = np.frombuffer(raw, dtype="<i2")
            if ch > 1:
                a = a[: len(a) // ch * ch].reshape(-1, ch).mean(axis=1)
            if rate != RATE and len(a):
                n = max(1, int(round(len(a) * RATE / float(rate))))
                a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a.astype(np.float32))
            yield np.asarray(a).astype(np.int16)


def encode(folder, entries, should_cancel=None, on_progress=None):
    """(Ogg Opus bytes, [start second of each part in it], [seconds of each part]) of the parts one after another."""
    import av
    paths = [Path(folder) / str(e["audio"]) for e in entries]
    lengths = [_seconds(p) for p in paths]
    total = sum(lengths)
    if total <= 0:
        raise Unavailable("no_audio")
    if total > MAX_S:
        raise Unavailable("too_long")
    buf = io.BytesIO()
    out = av.open(buf, "w", format="ogg")
    stream = out.add_stream("libopus", rate=RATE, options={"compression_level": "0"})
    stream.layout = "mono"
    stream.bit_rate = LONG_BITRATE if total > LONG_S else BITRATE
    pts, offsets = 0, []
    for path, length in zip(paths, lengths):
        offsets.append(pts / float(RATE))
        start = pts
        for block in _blocks(path):
            if should_cancel is not None and should_cancel():
                out.close()
                return None, [], []
            frame = av.AudioFrame.from_ndarray(block.reshape(1, -1), format="s16", layout="mono")
            frame.rate, frame.pts = RATE, pts
            pts += len(block)
            for packet in stream.encode(frame):
                out.mux(packet)
            if on_progress is not None:
                on_progress(pts / float(RATE), total)
        lengths[len(offsets) - 1] = (pts - start) / float(RATE)
    for packet in stream.encode(None):
        out.mux(packet)
    out.close()
    blob = buf.getvalue()
    if len(blob) > MAX_BYTES:
        raise Unavailable("too_large")
    return blob, offsets, lengths


# ── Gusan Cloud ───────────────────────────────────────────────────────────────────────────────────────────────────
class Api:
    """The meeting-speakers function, with the person's own sign-in."""

    def __init__(self, token_fn, session=None):
        self._token_fn = token_fn
        self._session = session

    def _http(self):
        if self._session is None:
            import requests
            self._session = requests.Session()
        return self._session

    def _post(self, body, timeout=HTTP_TIMEOUT):
        import auth
        token = self._token_fn()
        if not token:
            raise Unavailable("signed_out")
        headers = {"apikey": auth.SUPABASE_PUBLISHABLE_KEY, "Authorization": "Bearer %s" % token,
                   "Content-Type": "application/json"}
        try:
            r = self._http().post(auth.SUPABASE_URL.rstrip("/") + FUNCTION, headers=headers, timeout=timeout,
                                  data=json.dumps(body, ensure_ascii=False).encode("utf-8"))
        except Exception:
            raise Unavailable("network")
        try:
            d = r.json()
        except Exception:
            d = {}
        d = d if isinstance(d, dict) else {}
        if r.status_code == 401:
            raise Unavailable("signed_out")
        if r.status_code >= 400:
            raise Unavailable(str(d.get("error") or "http_%d" % r.status_code)[:40])
        return d

    def start(self, seconds, size):
        d = self._post({"action": "start", "seconds": int(math.ceil(seconds)), "bytes": int(size)})
        if not d.get("job") or not d.get("upload_url"):
            raise Unavailable("bad_answer")
        return str(d["job"]), str(d["upload_url"])

    def upload(self, url, blob):
        import auth
        try:
            r = self._http().put(url, data=blob, timeout=UPLOAD_TIMEOUT,
                                 headers={"Content-Type": "audio/ogg", "x-upsert": "true",
                                          "apikey": auth.SUPABASE_PUBLISHABLE_KEY})
        except Exception:
            raise Unavailable("network")
        if r.status_code not in (200, 201):
            raise Unavailable("upload_%d" % r.status_code)

    def run(self, job, language=""):
        return self._post({"action": "run", "job": job, "language": language or ""}, timeout=90)

    def result(self, job):
        return self._post({"action": "result", "job": job}, timeout=120)

    def names(self, transcript):
        got = self._post({"action": "names", "transcript": transcript}, timeout=150).get("names")
        return got if isinstance(got, list) else []


# ── words -> pieces -> speakers ───────────────────────────────────────────────────────────────────────────────────
def words_of(answer):
    """[(start, end, speaker index, text)] of the cloud's answer ({"words": [[s, e, k, text], ...]})."""
    out = []
    for w in (answer or {}).get("words") or []:
        try:
            s, e, k, t = float(w[0]), float(w[1]), int(w[2]), str(w[3])
        except (TypeError, ValueError, IndexError):
            continue
        if t.strip() and math.isfinite(s) and math.isfinite(e):
            out.append((s, max(s, e), k, t))
    return out


def _join(texts):
    """The words of a piece as text: the cloud gives each word its leading space (an older answer had none)."""
    if any(t[:1].isspace() for t in texts):
        return " ".join("".join(texts).split())
    return " ".join(t.strip() for t in texts)


def pieces(words, offsets, lengths):
    """The words grouped into pieces (segments) per part: [[{"s", "e", "k", "t"}, ...] per part], times in the part.
    A piece is one voice's words: a new one at every change of voice, a pause of PIECE_GAP_S, or past PIECE_MAX_S at
    the next sentence end. A word nobody was heard on (k = -1) stays with the piece it falls in."""
    out = [[] for _ in offsets]
    cur, texts = None, []

    def close():
        if cur is not None and texts:
            cur["t"] = _join(texts)
            if cur["t"]:
                out[cur["part"]].append({"s": round(cur["s"], 2), "e": round(cur["e"], 2), "k": cur["k"], "t": cur["t"]})

    for s, e, k, t in sorted(words, key=lambda w: w[0]):
        part = 0
        for i, off in enumerate(offsets):
            if s >= off - 1e-6:
                part = i
        rs, re_ = s - offsets[part], e - offsets[part]
        if lengths and part < len(lengths):
            rs, re_ = min(rs, lengths[part]), min(re_, lengths[part])
        same = (cur is not None and cur["part"] == part
                and (k < 0 or cur["k"] < 0 or k == cur["k"]))      # (a word with no voice joins the piece it is in)
        if same:
            sentence_end = bool(texts) and texts[-1].rstrip()[-1:] in ".?!…"
            length = cur["e"] - cur["s"]
            if (rs - cur["e"] >= PIECE_GAP_S or (length >= PIECE_MAX_S and sentence_end)
                    or length >= 2 * PIECE_MAX_S):
                same = False
            elif cur["k"] < 0 <= k:
                cur["k"] = k                              # (its first words had no voice: now it has one)
        if not same:
            close()
            cur, texts = {"part": part, "s": rs, "e": re_, "k": k}, []
        cur["e"] = max(cur["e"], re_)
        texts.append(t)
    close()
    return out


def order_of(per_part):
    """The voices in the order they first speak (-1, nobody, last)."""
    seen = []
    for segs in per_part:
        for seg in segs:
            if seg["k"] not in seen:
                seen.append(seg["k"])
    return [k for k in seen if k >= 0] + ([-1] if -1 in seen else [])


def sides(folder, entries, per_part, read=None):
    """({voice: [seconds on the microphone, seconds on the call]}, seconds of call speech in the meeting) from each
    part's two tracks (a mic + system sound part) or its kind (a call-only part); a part without them adds nothing."""
    import speaker_labels as sl
    read = read or _read_track
    tally, call_s = {}, 0.0
    hop = sl.HOP_SEC
    for entry, segs in zip(entries, per_part):
        kind = entry.get("kind")
        if kind == "call":
            for seg in segs:
                t = tally.setdefault(seg["k"], [0.0, 0.0])
                t[1] += max(0.0, seg["e"] - seg["s"])
                call_s += max(0.0, seg["e"] - seg["s"])
            continue
        if kind != "sources":
            continue
        part = Path(folder) / str(entry.get("audio"))
        mic_p, sys_p = meeting_store.track_file(part, "mic"), meeting_store.track_file(part, "system")
        if mic_p is None or sys_p is None:
            continue
        try:
            mic, system = sl.frame_rms(read(mic_p)), sl.frame_rms(read(sys_p))
        except Exception:
            logger.info("Speakers in Gusan Cloud: the tracks of %s could not be read", entry.get("audio"))
            continue
        labels, _info = sl.classify_frames(mic, system)
        call_s += labels.count(sl.THEM_F) * hop
        for seg in segs:
            a, b = max(0, int(seg["s"] / hop)), min(len(labels), int(seg["e"] / hop) + 1)
            window = labels[a:b]
            t = tally.setdefault(seg["k"], [0.0, 0.0])
            t[0] += window.count(sl.YOU_F) * hop
            t[1] += window.count(sl.THEM_F) * hop
    return tally, call_s


def _read_track(path):
    import audio_export
    samples, _rate = audio_export.read_wav_int16(path)
    return samples


def ids_for(order, tally, call_s):
    """{voice: speaker id}. With a call: the ONE voice mostly on the microphone (with at least YOU_MIN_SEC, or
    YOU_MIN_SHARE of the microphone's speech) is "you"; without a call - or with two such voices - nobody is. The rest
    are s1, s2 ... in the order they first speak; -1 is "s?"."""
    you = None
    if call_s >= MIN_CALL_SEC:
        mic_total = sum(max(0.0, t[0]) for k, t in tally.items() if k >= 0)
        floor = max(YOU_MIN_SEC, YOU_MIN_SHARE * mic_total)
        mic_side = [k for k in order if k >= 0 and tally.get(k, [0.0, 0.0])[0] > tally.get(k, [0.0, 0.0])[1]
                    and tally.get(k, [0.0, 0.0])[0] >= floor]
        you = mic_side[0] if len(mic_side) == 1 else None
    out, n = {}, 0
    for k in order:
        if k < 0:
            out[k] = speaker_map.UNKNOWN
        elif k == you:
            out[k] = speaker_map.YOU
        else:
            n += 1
            out[k] = "s%d" % n
    return out


def render(per_part, ids):
    """The canonical block of each part ("Speaker 1: ...\\nYou: ..."), the pieces' ids put on them ("spk")."""
    import diarization
    blocks = []
    for segs in per_part:
        labelled = []
        for seg in segs:
            sid = ids.get(seg["k"], speaker_map.UNKNOWN)
            seg["spk"] = sid
            labelled.append({"text": seg["t"], "speaker": sid})
        names = {sid: speaker_map.canonical(sid) for sid in set(ids.values())}
        blocks.append(diarization.build_speaker_transcript(labelled, names=names).strip())
    return blocks


def heard_names(api, blocks):
    """{speaker id: name} the names step proves from the transcript (``blocks`` joined); {} when it can't say."""
    text = "\n\n".join(b for b in blocks if b)
    if not text.strip():
        return {}
    if len(text) > NAMES_MAX:
        text = text[:NAMES_MAX].rsplit("\n", 1)[0]
    try:
        got = api.names(text)
    except Unavailable as e:
        logger.info("Speaker names from the transcript: not now (%s)", e.code)
        return {}
    out = {}
    for item in got:
        if not isinstance(item, dict):
            continue
        sid = speaker_map.id_of_canonical(item.get("speaker"))
        name = speaker_map.clean_name(item.get("name"))
        if speaker_map.number(sid) and name and sid not in out:
            out[sid] = name
    return out


# ── the pass ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _job_of(meta):
    """The job a stopped pass left ({job, at}) while it can still be collected, else None."""
    j = (meta or {}).get(META_JOB)
    if isinstance(j, dict) and isinstance(j.get("job"), str) and time.time() - float(j.get("at") or 0) < JOB_KEEP_S:
        return j
    return None


def refine(folder, *, api, language="", status=None, should_cancel=None, clock=time.monotonic, sleep=time.sleep,
           encoder=None, measure=None):
    """The pass for one saved meeting: send its sound, wait for Gusan Cloud, write the transcript with the speakers
    and their names. Returns a meeting_speakers.PassResult (DONE / CANCELLED / NOTHING); raises Unavailable when the
    cloud can't do it now (the meeting is unchanged). ``encoder`` (encode) and ``measure`` (sides): the two steps
    that read the sound, for tests."""
    import meeting_speakers as ms
    folder = Path(folder)
    cancelled = should_cancel or (lambda: False)
    encoder = encoder or encode
    measure = measure or sides

    def tell(stage, done=0, total=0):
        fn = getattr(status, "progress", None)
        if callable(fn):
            try:
                fn(stage, int(done), int(total))
            except Exception:
                logger.debug("progress failed", exc_info=True)

    if not folder.is_dir():
        return ms.PassResult(ms.PassResult.NOTHING, ms.R_NO_AUDIO)
    data, entries = _entries(folder)
    if not entries:
        return ms.PassResult(ms.PassResult.NOTHING, ms.R_NO_AUDIO)
    job = _job_of(meeting_store.load_meta(folder))
    if job is not None:
        offsets, lengths, jid = list(job.get("offsets") or []), list(job.get("lengths") or []), job["job"]
        if len(offsets) != len(entries):
            job = None
    if job is None:
        tell(STAGE_SENDING, 0, 100)
        blob, offsets, lengths = encoder(folder, entries, cancelled,
                                         lambda done, total: tell(STAGE_SENDING, 60 * done / max(total, 1), 100))
        if blob is None:
            return ms.PassResult(ms.PassResult.CANCELLED, ms.R_CANCELLED)
        jid, url = api.start(sum(lengths), len(blob))
        tell(STAGE_SENDING, 65, 100)
        api.upload(url, blob)
        tell(STAGE_SENDING, 95, 100)
        answer = api.run(jid, language)
        if answer.get("status") == "failed":
            raise Unavailable(answer.get("error") or "provider_failed")
        meeting_store.update_meta(folder, **{META_JOB: {"job": jid, "at": time.time(), "offsets": offsets,
                                                        "lengths": lengths}})
    tell(STAGE_CLOUD)
    end = clock() + WAIT_S
    while True:
        if cancelled():
            return ms.PassResult(ms.PassResult.CANCELLED, ms.R_CANCELLED)     # (the job stays: the next try takes it)
        answer = api.result(jid)
        state = answer.get("status")
        if state == "done":
            break
        if state != "running" or clock() >= end:
            meeting_store.update_meta(folder, **{META_JOB: None})
            raise Unavailable(answer.get("error") or ("timeout" if state == "running" else "provider_failed"))
        sleep(POLL_S)
    words = words_of(answer)
    per_part = pieces(words, offsets, lengths)
    order = order_of(per_part)
    if not order:
        meeting_store.update_meta(folder, **{META_JOB: None})
        raise Unavailable("no_words")
    for e, length in zip(entries, lengths):
        if e.get("whole"):
            e["seconds"] = round(float(length or 0.0), 2)         # (kept in segments.json for later passes)
    tally, call_s = measure(folder, entries, per_part)
    ids = ids_for(order, tally, call_s)
    blocks = render(per_part, ids)
    tell(STAGE_NAMES)
    heard = heard_names(api, blocks)
    found = len([k for k in order if k >= 0])
    if not write(folder, data, entries, per_part, blocks, heard, found):
        meeting_store.update_meta(folder, **{META_JOB: None})
        raise Unavailable("transcript_changed")
    logger.info("Speakers in Gusan Cloud: %s - %d voices (%s), %d names heard, call speech %.0f s",
                folder.name, found, ", ".join(sorted(set(ids.values()))), len(heard), call_s)
    return ms.PassResult(ms.PassResult.DONE, ms.R_CLOUD, "", found)


def carry_names(stored, entries, per_part):
    """The names a meeting has, moved to the voices the cloud found: a name the person gave a numbered speaker of an
    earlier pass goes to the new speaker that spoke most of that one's time (at least half of it), or is dropped -
    "Speaker 2" of the old numbering is rarely Speaker 2 of the new one. "You" and "Them" keep theirs; automatic
    names of numbered speakers are dropped (the names step finds them again). {id: (name, by)}"""
    out = {sid: v for sid, v in (stored or {}).items() if not speaker_map.number(sid)}
    asked = {sid: v for sid, v in (stored or {}).items() if speaker_map.number(sid) and v[1] == speaker_map.BY_USER}
    if not asked:
        return out
    overlap, total = {}, {}
    for entry, segs in zip(entries, per_part):
        old = [x for x in (entry.get("segments") or []) if isinstance(x, dict) and x.get("spk") in asked]
        for o in old:
            try:
                o_s, o_e = float(o.get("s", 0.0)), float(o.get("e", 0.0))
            except (TypeError, ValueError):
                continue
            total[o["spk"]] = total.get(o["spk"], 0.0) + max(0.0, o_e - o_s)
            for seg in segs:
                inter = min(o_e, seg["e"]) - max(o_s, seg["s"])
                if inter > 0 and speaker_map.number(seg.get("spk")):
                    key = (o["spk"], seg["spk"])
                    overlap[key] = overlap.get(key, 0.0) + inter
    taken = set(out)
    for old_sid, value in sorted(asked.items(), key=lambda kv: -total.get(kv[0], 0.0)):
        best = max(((new, t) for (o, new), t in overlap.items() if o == old_sid and new not in taken),
                   key=lambda nt: nt[1], default=None)
        if best and total.get(old_sid, 0.0) > 0 and best[1] >= 0.5 * total[old_sid]:
            out[best[0]] = value
            taken.add(best[0])
    return out


def write(folder, data, entries, per_part, blocks, heard, found):
    """Replace each part's block in transcript.txt by its new one (one atomic write, the old text kept as
    transcript.before_speakers.txt until it is done), then the names, segments.json and meta. False (nothing written)
    when a part's block is no longer in the transcript exactly once (it changed while the cloud worked)."""
    import meeting_speakers as ms
    with speaker_map.LOCK:
        now = ms._saved_transcript(folder)
        if not now.strip():
            return False
        meta = meeting_store.load_meta(folder)
        was = speaker_map.current_labels(meta)
        moved = dict(meta)
        moved.update(speaker_map._names_fields(carry_names(speaker_map.stored(meta), entries, per_part)))
        names = speaker_map.decide(moved, speaker_map.ids_in(blocks), auto=heard, by=speaker_map.BY_HEARD)
        labels = {sid: name for sid, (name, _by) in names.items()}
        text, done = now, []
        if entries and all(e.get("whole") for e in entries):
            # A meeting that kept no segments: the cloud read all of it - its words, with the speakers, are the
            # transcript now (the old one stays in transcript.before_speakers.txt until this is written).
            news = [speaker_map.relabel_canonical(b, labels) if b else "" for b in blocks]
            text = "\n\n".join(n for n in news if n).strip()
            if not text:
                return False
            done = [(i, e, n, b) for i, (e, n, b) in enumerate(zip(entries, news, blocks))]
        for i, (entry, block) in enumerate(zip(entries, blocks)):
            if entry.get("whole"):
                continue
            old = speaker_map.relabel_canonical(ms._entry_canon(entry), was).strip()
            if not old:
                if block:
                    return False
                continue
            if text.count(old) != 1:
                return False
            new = speaker_map.relabel_canonical(block, labels) if block else ""
            text = text.replace(old, new, 1)
            done.append((i, entry, new, block))
        kept = meeting_store.keep_before_speakers(folder, now)
        if text != now and not ms._write_transcript_patiently(folder, text):
            return False
        if names != speaker_map.stored(meta):
            meeting_store.edit_meta(folder, lambda _m: speaker_map._names_fields(names))
        for i, entry, new, block in done:
            entry.pop("whole", None)
            entry["text"], entry["canon"], entry["done"], entry["engine"] = new, block, True, ENGINE_CLOUD
            entry["segments"] = [{"s": s["s"], "e": s["e"], "t": s["t"], "spk": s.get("spk", speaker_map.UNKNOWN),
                                  "src": "you" if s.get("spk") == speaker_map.YOU else "them"} for s in per_part[i]]
        meeting_store.write_segments(folder, data)
        ms._record_notice(folder, "", concluded=True, found=found)
        meeting_store.update_meta(folder, **{META_ENGINE: ENGINE_CLOUD, META_AGAIN: None, META_JOB: None})
        if kept:
            meeting_store.drop_before_speakers(folder)
    return True
