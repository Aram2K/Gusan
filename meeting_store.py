"""On-disk meeting library: %APPDATA%/Transcribe/meetings/<YYYYMMDD_HHMMSS>/.

Each folder holds meta.json, transcript.txt, notes.md, my_notes.md (what the
user typed during the meeting), chat.json (the questions the user asked about
the meeting and the answers: see load_chat), chunks.jsonl (live chunks) and
audio_partN.wav (one per recording segment - a resumed meeting adds a part;
a mic + system sound meeting also keeps audio_partN_mic.wav and
audio_partN_system.wav, the two sources apart, for later speaker labels) and
segments.json (what the re-read of the recording found, so "Them" can become
"Speaker 1..N" later without reading the recording again).
This module is the single reader used by the History tab, the detail view,
Resume and the Gusan 2.0 Meetings page.

meta.json keys (all optional - older builds wrote only the first four):
  title, attendees (comma string, kept for older builds), duration_sec
  (recorded time, pauses excluded), timestamp (last processing time - drifts,
  display ``started`` instead), started ("YYYY-MM-DD HH:MM:SS", the real
  start), language, notes_engine, notes_engine_label, notices (list of
  caveats to show above the notes), notes_notice (the one of them about the
  notes engine), notes_error, seen (False until the user opened the finished
  notes), calendar_event_id, attendees_list, source ("page", "live_assist",
  "calendar", "classic"), recording_cut_short (True: the saved recording ends
  before the transcript does - see recording_cut_short), attendees_screen
  (the names of people read off the call's screen during a Live Assistant
  session, a part of attendees_list: people_from_screen.py), attendees_removed
  (names the user took off the People card: the screen is never trusted for
  them again, not in a continued meeting either), title_source ("user", "calendar" or "auto": who named
  the meeting; none = the app's placeholder name), title_tried (True: asking the AI for a name came back
  empty - see meeting_titles.py).
Meta is only ever changed through ``update_meta`` (read, merge, atomic
write), so keys written by one step survive every other step.
"""
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import wave
from urllib.parse import urlsplit
from pathlib import Path

import meeting_titles
import storage

logger = logging.getLogger("transcribe")

_PART_RE = re.compile(r"^audio_part(\d+)\.wav$", re.I)
# A session the user aborted & discarded: its live chunks, kept on disk under
# this name (as before) but out of the History list.
DISCARDED_CHUNKS = "chunks.discarded.jsonl"
META_FILE = "meta.json"
MY_NOTES_FILE = "my_notes.md"
# "Ask about this meeting" (meeting_chat.py): the conversation, one file per meeting folder. It lives and
# dies with the folder (the trash moves the folder whole, a permanent delete removes it), and nothing else
# reads it: no export, no Notion send, no search.
CHAT_FILE = "chat.json"
CHAT_VERSION = 1
CHAT_MAX_MESSAGES = 200
CHAT_MAX_CHARS = 20000
CHAT_ROLES = ("user", "assistant")
CHAT_STATUSES = ("done", "stopped")       # an answer is kept only when it ended, or the user stopped it
CHAT_WHYS = ("dropped",)                  # why a stopped answer ended: the connection dropped (else the user stopped it)

# Row status for the Meetings list (see meeting_status).
STATUS_RECORDING = "recording"
STATUS_PROCESSING = "processing"
STATUS_NOTES_READY = "notes_ready"
STATUS_NOTES_FAILED = "notes_failed"      # transcript saved, no notes
STATUS_AUDIO_ONLY = "audio_only"          # recording or live chunks only

# Read-merge-write of meta.json happens on the processing worker and on the
# GUI thread (rename, seen): one lock keeps the merges from losing keys.
_META_LOCK = threading.Lock()


def meetings_dir():
    return Path(storage.path_for("meetings"))


def load_meta(folder):
    try:
        with open(Path(folder) / META_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_CHANGE_LISTENERS = []


def on_change(fn):
    """``fn(folder)`` after one of a meeting's files is written here, or a meeting is deleted, moved to the trash or
    restored (meeting_cloud keeps its cloud copy in step). Called on the writer's thread: it must be quick."""
    if fn not in _CHANGE_LISTENERS:
        _CHANGE_LISTENERS.append(fn)


def changed(folder):
    for fn in list(_CHANGE_LISTENERS):
        try:
            fn(str(folder))
        except Exception:
            logger.debug("a meeting change listener failed", exc_info=True)


def _atomic_write_text(path, text):
    """Write ``text`` to ``path`` through a temp file in the same folder and
    one rename, so a crash or a reader never sees half a file. Retries the
    rename briefly: on Windows a reader (or a virus scanner) holding the old
    file open makes os.replace fail for a moment."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                changed(path.parent)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def update_meta(folder, **fields):
    """Merge ``fields`` into the folder's meta.json and write it atomically.
    Keys not named are kept (an older build's, or another step's). A value of
    None removes that key. Returns the merged dict, or None when the folder
    can't be written."""
    return edit_meta(folder, lambda _meta: fields)


def edit_meta(folder, change):
    """``update_meta`` for a change that depends on what the file holds right now: ``change(meta)`` gets the current
    meta (a copy) and returns the fields to merge ({} or None: nothing; a value of None removes that key). It runs
    under the same lock as every other meta write, so nothing written meanwhile is lost. Returns the merged dict, or
    None when the folder can't be written."""
    folder = Path(folder)
    with _META_LOCK:
        meta = load_meta(folder)
        fields = change(dict(meta)) or {}
        for key, value in fields.items():
            if value is None:
                meta.pop(key, None)
            else:
                meta[key] = value
        try:
            _atomic_write_text(folder / META_FILE, json.dumps(meta, ensure_ascii=False))
        except OSError:
            return None
    return meta


def meta_people(meta):
    """The people a meeting's meta holds: attendees_list, else the attendees string split into names."""
    meta = meta if isinstance(meta, dict) else {}
    people = meta.get("attendees_list")
    if isinstance(people, list) and all(isinstance(p, str) for p in people):
        return list(people)
    return split_attendees(meta.get("attendees") or "")


def meta_names(meta, key):
    """The list of names a meta key holds (attendees_screen, attendees_removed): only the non-empty strings."""
    value = meta.get(key) if isinstance(meta, dict) else None
    return [str(v) for v in value if isinstance(v, str) and v.strip()] if isinstance(value, list) else []


def screen_people(meta):
    """The people of a meeting that were read off the call's screen (still on its People list), in order."""
    import people_from_screen
    meta = meta if isinstance(meta, dict) else {}
    keys = {people_from_screen.first_key(p) for p in meta_people(meta)}
    return [n for n in meta_names(meta, "attendees_screen") if people_from_screen.first_key(n) in keys]


PEOPLE_REMOVED_MAX = 50


def forget_person(folder, name):
    """The user took ``name`` off the meeting's People card: it leaves the people (and the attendees string every prompt is
    built from), and is kept in ``attendees_removed`` so a name read off the screen is not put back - not by a
    continued meeting, not by a rewrite of the notes. Everybody with that first name goes (one first name is one
    person here). Returns the merged meta, or None when the name is empty or the folder can't be written."""
    import people_from_screen
    key = people_from_screen.first_key(name)
    if not key:
        return None
    shown = str(name).strip()[:80]

    def change(meta):
        people = meta_people(meta)
        kept = [p for p in people if people_from_screen.first_key(p) != key]
        removed = meta_names(meta, "attendees_removed")
        if not any(people_from_screen.first_key(r) == key for r in removed):
            removed.append(shown)
        screen = [n for n in meta_names(meta, "attendees_screen") if people_from_screen.first_key(n) != key]
        return {"attendees": ", ".join(kept), "attendees_list": kept,
                "attendees_screen": screen or None, "attendees_removed": removed[-PEOPLE_REMOVED_MAX:]}
    return edit_meta(folder, change)


def split_attendees(text):
    """"Anna, David,  anna" -> ["Anna", "David"]: the people chips. Commas or
    semicolons separate names; blanks and repeats (any case) are dropped."""
    out, seen = [], set()
    for part in re.split(r"[,;\n]", str(text or "")):
        name = part.strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


def _read(folder, name):
    try:
        with open(Path(folder) / name, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


def load_notes(folder):
    return _read(folder, "notes.md")


def load_my_notes(folder):
    """What the user typed in "My notes" during the meeting ("" if nothing)."""
    return _read(folder, MY_NOTES_FILE)


def save_my_notes(folder, text):
    """Save "My notes" (atomic). Empty text removes the file. True when saved."""
    folder = Path(folder)
    text = text or ""
    try:
        if not text.strip():
            path = folder / MY_NOTES_FILE
            if path.is_file():
                path.unlink()
            return True
        if not folder.is_dir():
            return False
        _atomic_write_text(folder / MY_NOTES_FILE, text)
        return True
    except OSError:
        return False


def chat_path(folder):
    return Path(folder) / CHAT_FILE


CHAT_TS_MAX = 4102444800                 # 2100-01-01: a message's time is epoch seconds (about 1.8e9 today)


def _chat_int(value, low=0, high=10 ** 9):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if low <= n <= high else None


def clean_chat(messages):
    """The conversation as the file keeps it: only the user's questions and the answers that ended (``done``) or
    were stopped (``stopped``), in order, at most CHAT_MAX_MESSAGES of them (the newest) and CHAT_MAX_CHARS
    characters each. Anything else - another role, an unknown status, no text, a row that is not a dict - is
    dropped; an answer with a status this build does not know counts as stopped, never as complete."""
    out = []
    for m in messages if isinstance(messages, list) else []:
        if not isinstance(m, dict) or m.get("role") not in CHAT_ROLES:
            continue
        text = m.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        row = {"role": m["role"], "text": text[:CHAT_MAX_CHARS]}
        ts = _chat_int(m.get("ts"), high=CHAT_TS_MAX)
        if ts is not None:
            row["ts"] = ts
        if m["role"] == "assistant":
            sources = []
            for source in m.get("sources", []) if isinstance(m.get("sources"), list) else []:
                if not isinstance(source, dict):
                    continue
                try:
                    url = str(source.get("url") or "").strip()[:4000]
                    parsed = urlsplit(url)
                    if parsed.scheme in ("http", "https") and parsed.netloc:
                        sources.append({"title": str(source.get("title") or "").strip()[:200], "url": url})
                except ValueError:
                    continue
                if len(sources) == 5:
                    break
            if sources:
                row["sources"] = sources
            row["status"] = m.get("status") if m.get("status") in CHAT_STATUSES else "stopped"
            if m.get("why") in CHAT_WHYS and row["status"] == "stopped":
                row["why"] = m["why"]                      # the connection dropped: the answer may be cut short
            if m.get("cut") is True and row["status"] == "done":
                row["cut"] = True                          # it reached the longest answer Gusan writes
            for key in ("engine", "kind"):
                if isinstance(m.get(key), str) and m[key].strip():
                    row[key] = m[key].strip()[:120]
            cov = m.get("coverage")
            if isinstance(cov, dict):
                clean = {"complete": bool(cov.get("complete", True))}
                for key in ("pct", "covered_min", "total_min"):
                    n = _chat_int(cov.get(key))
                    if n is not None:
                        clean[key] = n
                row["coverage"] = clean
            try:
                secs = round(float(m.get("seconds")), 1)
                if 0 <= secs < 86400:
                    row["seconds"] = secs
            except (TypeError, ValueError):
                pass
        out.append(row)
    return out[-CHAT_MAX_MESSAGES:]


CHAT_OK, CHAT_MISSING, CHAT_UNREADABLE = "ok", "missing", "unreadable"


def read_chat(folder):
    """(the meeting's chat as a clean list - see clean_chat, how the file was): ``"ok"`` (a good chat.json),
    ``"missing"`` (a meeting with no chat yet) or ``"unreadable"`` (the file is there but could not be read now -
    locked by an antivirus or a sync tool, bad JSON, another version, not a list). The card tells them apart so a
    chat that could not be read is never overwritten as if it were empty. Never raises."""
    path = chat_path(folder)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return [], CHAT_MISSING
    except Exception:
        return [], (CHAT_UNREADABLE if os.path.exists(path) else CHAT_MISSING)
    if not isinstance(data, dict) or data.get("version") != CHAT_VERSION or not isinstance(data.get("messages"), list):
        return [], CHAT_UNREADABLE
    return clean_chat(data["messages"]), CHAT_OK


def load_chat(folder):
    """The meeting's chat (chat.json) as a clean list of messages (see clean_chat); [] when there is none or the
    file cannot be read (read_chat says which). Never raises."""
    return read_chat(folder)[0]


def keep_unreadable_chat(folder):
    """Copy a chat.json that cannot be read to ``chat.json.unreadable`` (``-2``, ``-3`` ... when that is taken) so
    the conversation that goes on may be saved over it without losing the old one. True when it is kept (or there is
    nothing to keep), False when it could not be copied. Never raises."""
    src = chat_path(folder)
    try:
        if not src.exists():
            return True
        for n in range(1, 50):
            dst = src.with_name(CHAT_FILE + ".unreadable" + ("" if n == 1 else "-%d" % n))
            if not dst.exists():
                shutil.copy2(str(src), str(dst))
                return True
    except OSError:
        pass
    return False


def open_chat(folder, wait=0.15):
    """(the chat's messages, whether new ones may be saved) for the card that opens a meeting: read_chat - a file
    that is there but cannot be read is read once more after ``wait`` seconds (a lock from an antivirus or a sync
    tool is short) - and when it still cannot be read it is kept aside (keep_unreadable_chat) and the chat starts
    empty, saveable only when that copy was made: a chat that could not even be put aside is never overwritten.
    Disk work: worker thread. Never raises."""
    rows, state = read_chat(folder)
    if state == CHAT_UNREADABLE:
        time.sleep(max(0.0, wait))
        rows, state = read_chat(folder)
    if state != CHAT_UNREADABLE:
        return rows, True
    return [], keep_unreadable_chat(folder)


def load_transcript(folder):
    """transcript.txt - or, for a meeting that never got that far (the app
    closed mid-meeting), what its live chunks captured, so it still shows
    and resumes with what was said."""
    text = _read(folder, "transcript.txt")
    return text if text.strip() else chunks_text(folder)


def has_transcript_file(folder):
    """True when transcript.txt holds text (a meeting that only has its live
    chunks - the app closed before it was finished - does not)."""
    return bool(_read(folder, "transcript.txt").strip())


def chunks_text(folder):
    """The text of chunks.jsonl in spoken order. Chunk indices restart with
    every recording segment, so they're only sorted when unique (one
    segment); otherwise the file order is kept."""
    rows = []
    try:
        with open(Path(folder) / "chunks.jsonl", "r", encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue            # a line cut short by a crash
                if isinstance(row, dict) and isinstance(row.get("text"), str) \
                        and row["text"].strip():
                    rows.append(row)
    except Exception:
        return ""
    idx = [r.get("index") for r in rows]
    if all(isinstance(i, int) for i in idx) and len(set(idx)) == len(idx):
        rows.sort(key=lambda r: r["index"])
    return " ".join(r["text"].strip() for r in rows)


def mark_discarded(folder):
    """Hide an aborted session's live chunks from History (see list_meetings)
    without deleting them. A chunk thread finishing after the rename can
    recreate chunks.jsonl - the marker still hides it."""
    folder = Path(folder)
    try:
        src = folder / "chunks.jsonl"
        if src.is_file():
            src.replace(folder / DISCARDED_CHUNKS)
        elif folder.is_dir():
            (folder / DISCARDED_CHUNKS).touch()
    except OSError:
        pass


def audio_parts(folder):
    """Recording segments in order (audio_part1.wav, audio_part2.wav, ...)."""
    folder = Path(folder)
    parts = []
    try:
        for p in folder.iterdir():
            m = _PART_RE.match(p.name)
            if m and p.is_file():
                parts.append((int(m.group(1)), p))
    except Exception:
        return []
    return [p for _, p in sorted(parts)]


def next_audio_part_path(folder):
    parts = audio_parts(folder)
    n = 1
    if parts:
        n = int(_PART_RE.match(parts[-1].name).group(1)) + 1
    return Path(folder) / f"audio_part{n}.wav"


# A mic + system sound meeting keeps the two sources apart next to each part's
# mixed recording: audio_part1.wav (the mix: playback, export, transcription),
# audio_part1_mic.wav and audio_part1_system.wav (16-bit, lossless; later
# re-labelling of who spoke uses them). They never match _PART_RE, so no list,
# export or player sees them as recording parts; deleting the meeting's folder
# removes them with it; an older meeting simply has none.
TRACK_KINDS = ("mic", "system")


def track_path(part_path, kind):
    """audio_part2.wav + "mic" -> audio_part2_mic.wav (same folder)."""
    if kind not in TRACK_KINDS:
        raise ValueError(kind)
    p = Path(part_path)
    return p.with_name(f"{p.stem}_{kind}{p.suffix}")


def track_file(part_path, kind):
    """The saved track of a part (track_path's .wav, or its .flac once it was compressed: compress_tracks), or None
    when there is none (or it is empty)."""
    wav = track_path(part_path, kind)
    for t in (wav.with_suffix(".flac"), wav):
        try:
            if t.is_file() and t.stat().st_size > 44:
                return t
        except OSError:
            continue
    return None


def audio_tracks(folder):
    """[(part path, mic track path or None, system track path or None)] for each
    recording part, in order. A track counts only when its file is non-empty."""
    out = []
    for part in audio_parts(folder):
        paths = [track_file(part, kind) for kind in TRACK_KINDS]
        out.append((part, paths[0], paths[1]))
    return out


# The two tracks of a finished meeting are stored losslessly compressed (FLAC: 2026-11-16 size audit - a mic +
# call meeting kept three uncompressed recordings, about 330 MB an hour; the tracks are more than half of it). The
# mix (audio_partN.wav) stays a WAV: the player, export and transcription read it. A track is converted only when
# the FLAC decodes back to exactly the same samples; until then, and if anything fails, the WAV stays.
TRACKS_SETTLE_S = 6 * 3600          # a meeting nothing changed in for this long (its speaker pass is long done)


def compress_track(wav):
    """One track WAV -> FLAC beside it, checked sample for sample, then the WAV is removed. Returns the bytes
    saved (0 when it was not converted). Never raises."""
    import audio_export
    wav = Path(wav)
    flac = wav.with_suffix(".flac")
    tmp = wav.with_name(".%s.flac.tmp" % wav.stem)
    try:
        samples, rate = audio_export.read_wav_int16(wav)
        audio_export.write_flac_int16(tmp, samples, rate)
        back, back_rate = audio_export.read_flac_int16(tmp)
        if back_rate != rate or back.shape != samples.shape or not (back == samples).all():
            raise ValueError("the FLAC does not decode to the same samples")
        before, after = wav.stat().st_size, tmp.stat().st_size
        if after >= before:
            raise ValueError("no smaller")
        os.replace(tmp, flac)
        try:
            wav.unlink()
        except OSError:
            flac.unlink()                    # (the WAV is held open: keep it, never two copies)
            return 0
        return before - after
    except Exception as e:
        logger.info("A recording track was left as it is (%s): %s", wav.name, type(e).__name__)
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return 0


def compress_tracks(folder):
    """Compress a meeting's mic / call tracks (compress_track). Returns the bytes saved."""
    saved = 0
    for part in audio_parts(folder):
        for kind in TRACK_KINDS:
            wav = track_path(part, kind)
            if wav.is_file() and not wav.with_suffix(".flac").exists():
                saved += compress_track(wav)
    return saved


def tracks_to_compress(skip=(), now=None, settle_s=TRACKS_SETTLE_S):
    """Meeting folders that still have WAV tracks and nothing changed in for ``settle_s`` (``skip``: folders in
    use - the one being recorded, a speaker pass)."""
    now = time.time() if now is None else now
    skip = {os.path.normcase(os.path.abspath(str(s))) for s in skip if s}
    out = []
    try:
        folders = [p for p in meetings_dir().iterdir() if p.is_dir() and not p.name.startswith(".")]
    except OSError:
        return out
    for folder in folders:
        if os.path.normcase(os.path.abspath(str(folder))) in skip:
            continue
        try:
            files = list(os.scandir(folder))
            newest = max((e.stat().st_mtime for e in files if e.is_file()), default=0)
            has_wav_track = any(e.name.lower().endswith(("_mic.wav", "_system.wav")) for e in files)
        except OSError:
            continue
        if has_wav_track and now - newest >= settle_s:
            out.append(folder)
    return sorted(out)


# transcript.txt is replaced atomically by Identify speakers; the old text is
# kept under this name for the length of the run (and left if the app dies in it).
BEFORE_SPEAKERS = "transcript.before_speakers.txt"


def write_transcript(folder, text):
    """Save transcript.txt (atomic). True when written."""
    try:
        _atomic_write_text(Path(folder) / "transcript.txt", text or "")
        return True
    except OSError:
        return False


def keep_before_speakers(folder, text):
    """Keep ``text`` (the transcript as it is) as transcript.before_speakers.txt
    while a speaker pass works (atomic). True when written."""
    try:
        _atomic_write_text(Path(folder) / BEFORE_SPEAKERS, text or "")
        return True
    except OSError:
        return False


def drop_before_speakers(folder):
    """Remove transcript.before_speakers.txt (the pass ended without needing it)."""
    try:
        (Path(folder) / BEFORE_SPEAKERS).unlink()
    except OSError:
        pass


# A recording that ends before the transcript does. The recorder keeps at most
# ~2 hours of one session's sound (main.py AudioRecorder._full_audio_max), while
# the live transcript goes on to the end; a part whose sound could not be saved
# has text and no recording at all. Reading such a recording again (Identify
# speakers) would REPLACE the whole transcript with a shorter one, so it is never
# done. Stop marks the meeting in meta.json since 2.0.1; a 2.0 meeting past the
# cap only carries the notice shown above its notes (it starts with
# CAP_NOTICE_START); anything older is told by its recording's length.
META_RECORDING_CUT_SHORT = "recording_cut_short"
CAP_NOTICE_START = "The saved recording ends at about"
RECORDING_CAP_SEC = 2 * 3600
CUT_SHORT_MARGIN_SEC = 60        # the meeting's clock and its sound may differ by a few seconds


def part_seconds(parts):
    """Each recording part's length in seconds, in order (None for a part whose
    WAV can't be read). Only the headers are read."""
    out = []
    for p in parts:
        try:
            with wave.open(str(p), "rb") as w:
                out.append(w.getnframes() / float(w.getframerate() or 1))
        except Exception:
            out.append(None)
    return out


def recording_cut_short(meta, seconds=None):
    """True when the meeting's saved recording ends before its transcript does,
    so building the transcript again from it would lose the rest: meta says so
    (META_RECORDING_CUT_SHORT), a 2.0 build's notice says the recording ends at
    the cap, or - ``seconds``: each part's length (part_seconds) - a part reached
    the cap and the meeting went on past what was saved. A recording that is just
    shorter than the meeting is not enough on its own: a meeting recorded from the
    system sound only keeps no sound while the computer is silent."""
    meta = meta if isinstance(meta, dict) else {}
    if meta.get(META_RECORDING_CUT_SHORT):
        return True
    notices = meta.get("notices")
    if isinstance(notices, list) and any(str(n).startswith(CAP_NOTICE_START) for n in notices):
        return True
    known = [float(s) for s in (seconds or ()) if s]
    if not any(s >= RECORDING_CAP_SEC - CUT_SHORT_MARGIN_SEC for s in known):
        return False
    return _int(meta.get("duration_sec")) > sum(known) + CUT_SHORT_MARGIN_SEC


# segments.json: what the re-read of a recording found, kept so that "Them" can become
# "Speaker 1..N" later WITHOUT reading the recording again (the speech model is the
# slow part). One entry per recording part:
#   {"version": 1, "parts": [{"audio": "audio_part1.wav", "kind": "sources" | "call",
#     "seconds": 2712.4, "text": "You: ...\nThem: ...", "done": false,
#     "segments": [{"s": 1.2, "e": 4.8, "t": "Hello", "src": "you" | "them"}, ...]}]}
# "text" is the block this part has in transcript.txt (the pass replaces exactly it);
# "kind" says where the call's own sound is: "sources" = audio_partN_system.wav,
# "call" = audio_partN.wav itself (a meeting recorded from the system sound only).
# Written atomically, like meta.json: a crash leaves the old file or the new one.
SEGMENTS_FILE = "segments.json"


def load_segments(folder):
    """segments.json as a dict ({"version": 1, "parts": [...]}), or None when the
    meeting has none (an older one, a mic-only meeting) or it can't be read."""
    try:
        with open(Path(folder) / SEGMENTS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("parts"), list):
        return None
    return data


def write_segments(folder, data):
    """Save segments.json (atomic, compact). True when written."""
    try:
        _atomic_write_text(Path(folder) / SEGMENTS_FILE,
                           json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        return True
    except (OSError, TypeError, ValueError):
        return False


def summary_preview(notes, limit=140):
    """First real line of the notes for the list card: no headings, quotes,
    list or task markers, and no **bold** / `code` symbols."""
    import rich_text
    for block in rich_text.parse_blocks(notes or ""):
        kind = block[0]
        if kind in ("head", "quote", "code"):
            continue
        text = block[2] if kind in ("num", "task") else block[1]
        for line in str(text).splitlines():
            s = rich_text.strip_inline(line).strip()
            if s:
                return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"
    return ""


def notes_preview(folder, limit=meeting_titles.PREVIEW_CHARS):
    """The first line of a meeting's notes for a list (read from the top of notes.md only), or ""."""
    try:
        with open(Path(folder) / "notes.md", "r", encoding="utf-8", errors="replace") as f:
            head = f.read(4000)
    except OSError:
        return ""
    return summary_preview(head, limit)


# One meeting folder's list entry, kept until anything in the folder changes (2026-11-16 speed audit: every list -
# Home after each dictation, the Meetings page - read every folder again: about 5 file checks, 2 reads and a
# listing each, 2 s for 300 meetings). The key is the folder's own listing: each file's name, size and time.
_ENTRIES = {}
_ENTRIES_LOCK = threading.Lock()


def _folder_listing(folder):
    """(key, names of its files) from one listing of a meeting folder, or (None, None) when it can't be read."""
    files = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                try:
                    if e.is_file():
                        st = e.stat()
                        files.append((e.name, st.st_size, st.st_mtime_ns))
                    elif e.name == DISCARDED_CHUNKS:
                        files.append((e.name, 0, 0))
                except OSError:
                    continue
    except OSError:
        return None, None
    files.sort()
    return tuple(files), {f[0] for f in files}


def _copy_entry(entry):
    out = dict(entry)
    for k in ("audio_parts", "attendees_list", "notices"):
        if isinstance(out.get(k), list):
            out[k] = list(out[k])
    return out


def list_meetings(preview=False):
    """Newest first. Every folder that holds any of a meeting is listed -
    including one with only its recording or live chunks (transcription or
    notes failed, or the app closed mid-meeting), so a saved recording is
    always reachable. Empty and discarded folders are skipped.
    ``preview`` adds each meeting's first notes line as "preview" (a list's second line, and the name of a
    meeting nobody named: meeting_titles.display_title); it reads a little of every notes file. A folder nothing
    changed in since the last list is not read again."""
    root = meetings_dir()
    out = []
    try:
        # (".trash" is where a deleted meeting waits for its Undo: meeting_trash.py)
        folders = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")]
    except Exception:
        return out
    seen = set()
    for folder in sorted(folders, key=lambda p: p.name, reverse=True):
        key, names = _folder_listing(folder)
        if key is None:
            continue
        cache_key = str(folder)
        seen.add(cache_key)
        with _ENTRIES_LOCK:
            hit = _ENTRIES.get(cache_key)
        if hit is not None and hit[0] == key and (hit[2] or not preview):
            if hit[1] is not None:
                entry = _copy_entry(hit[1])
                if not preview:
                    entry.pop("preview", None)
                out.append(entry)
            continue
        entry = _read_entry(folder, names, preview)
        with _ENTRIES_LOCK:
            _ENTRIES[cache_key] = (key, entry, bool(preview))
        if entry is not None:
            out.append(_copy_entry(entry))
    with _ENTRIES_LOCK:
        for k in [k for k in _ENTRIES if k not in seen and os.path.dirname(k) == str(root)]:
            del _ENTRIES[k]                   # a folder that went (deleted, moved to the trash)
    return out


def _read_entry(folder, names, preview):
    """One meeting folder's list entry (list_meetings), or None when it holds no meeting. ``names``: its files."""
    meta = load_meta(folder) if META_FILE in names else {}
    has_transcript = "transcript.txt" in names
    has_notes = "notes.md" in names
    parts = [folder / n for _i, n in sorted((int(m.group(1)), n) for n in names for m in [_PART_RE.match(n)] if m)]
    has_chunks = "chunks.jsonl" in names and DISCARDED_CHUNKS not in names
    # Live chunks alone don't make a meeting: that is the one being
    # recorded right now, or a session discarded before 1.9.1 (no marker
    # then) - both must stay out of History. With meta.json (written when
    # processing starts) they are a meeting whose transcription failed.
    # meta.json alone (nothing was captured) is no meeting either.
    if not (has_transcript or has_notes or parts or (meta and has_chunks)):
        return None
    attendees = str(meta.get("attendees") or "")
    people = meta.get("attendees_list")
    if not (isinstance(people, list) and all(isinstance(p, str) for p in people)):
        people = split_attendees(attendees)
    notices = meta.get("notices")
    entry = {
        "dir": str(folder),
        "id": folder.name,
        "title": str(meta.get("title") or "Untitled Meeting").strip(),
        "attendees": attendees,
        "timestamp": str(meta.get("timestamp") or _folder_timestamp(folder.name)),
        # No meta.json (it's written when processing starts): the
        # recording's own length beats a "0 s" card.
        "duration_sec": _int(meta.get("duration_sec")) or _wav_seconds(parts),
        "has_transcript": has_transcript,
        "has_notes": has_notes,
        "audio_parts": [str(p) for p in parts],
        # Gusan 2.0 fields. The folder name is the real start; "timestamp"
        # is rewritten on every processing run.
        "started": str(meta.get("started") or _folder_timestamp(folder.name)),
        "attendees_list": list(people),
        "language": str(meta.get("language") or ""),
        "notes_engine": str(meta.get("notes_engine") or ""),
        "notes_engine_label": str(meta.get("notes_engine_label") or ""),
        "notices": [str(n) for n in notices] if isinstance(notices, list) else [],
        "notes_error": str(meta.get("notes_error") or ""),
        # Meetings from before 2.0 were all seen in the old window.
        "seen": meta.get("seen") is not False,
        "source": str(meta.get("source") or ""),
        "calendar_event_id": str(meta.get("calendar_event_id") or ""),
        # who named it (meeting_titles.SOURCE_*) and whether a try at naming it came back empty
        "title_source": str(meta.get("title_source") or ""),
        "title_tried": bool(meta.get("title_tried")),
    }
    if preview:
        entry["preview"] = notes_preview(folder) if has_notes else ""
    return entry


def meeting_status(m, active_dir=None, active_state=None):
    """One list row's status: "recording" / "processing" for the meeting the
    session is busy with (``active_dir`` + its state; "paused" counts as
    recording), else "notes_ready", "notes_failed" (transcript but no notes)
    or "audio_only" (only the recording or live chunks)."""
    if active_dir and active_state in (STATUS_RECORDING, "paused", STATUS_PROCESSING):
        try:
            same = Path(m["dir"]).resolve() == Path(active_dir).resolve()
        except Exception:
            same = str(m.get("dir")) == str(active_dir)
        if same:
            return STATUS_PROCESSING if active_state == STATUS_PROCESSING else STATUS_RECORDING
    if m.get("has_notes"):
        return STATUS_NOTES_READY
    if m.get("has_transcript"):
        return STATUS_NOTES_FAILED
    return STATUS_AUDIO_ONLY


def search(query, meetings=None, transcripts=False):
    """Meetings matching every word of ``query`` (any case) in the title,
    people, date, language or the first line of the notes - the old History
    filter, word by word. ``transcripts`` also looks through the notes, My
    notes and transcript (slower: reads each folder). An empty query returns
    them all. ``meetings`` defaults to list_meetings()."""
    items = list_meetings() if meetings is None else list(meetings)
    words = [w for w in str(query or "").lower().split() if w]
    if not words:
        return items
    out = []
    for m in items:
        notes = load_notes(m["dir"])
        hay = " ".join([
            str(m.get("title", "")), str(m.get("attendees", "")),
            str(m.get("timestamp", "")), str(m.get("started", "")),
            str(m.get("language", "")), summary_preview(notes),
        ]).lower()
        if transcripts and not all(w in hay for w in words):
            hay = " ".join([hay, notes, load_my_notes(m["dir"]),
                            load_transcript(m["dir"])]).lower()
        if all(w in hay for w in words):
            out.append(m)
    return out


def set_title(folder, title):
    """Rename a meeting (the title pen). Blank becomes "Untitled Meeting" - and the app may name it again
    (meeting_titles.wants_title); a title the person typed is theirs for good. True when saved."""
    title = " ".join(str(title or "").split())
    if not Path(folder).is_dir():
        return False
    if not title:
        return update_meta(folder, title=meeting_titles.UNTITLED, title_source=None, title_tried=None) is not None
    return update_meta(folder, title=title, title_source=meeting_titles.SOURCE_USER, title_tried=None) is not None


def set_auto_title(folder, title):
    """Name a meeting from its notes (the AI's title), unless it has been named meanwhile: only a meeting whose
    title is still a placeholder takes it. True when saved."""
    title = meeting_titles.clean_title(title)
    if not title or not Path(folder).is_dir():
        return False
    saved = []

    def change(meta):
        if not meeting_titles.wants_title(meta):
            return {}
        saved.append(title)
        return {"title": title, "title_source": meeting_titles.SOURCE_AUTO, "title_tried": None}
    return edit_meta(folder, change) is not None and bool(saved)


def mark_title_tried(folder):
    """A try at naming this meeting came back empty: do not ask again (a failed call does not count - it is retried)."""
    if not Path(folder).is_dir():
        return False
    return update_meta(folder, title_tried=True) is not None


def mark_seen(folder, seen=True):
    """The user opened the finished notes (or, with seen=False, mark them new
    again). True when saved."""
    if not Path(folder).is_dir():
        return False
    return update_meta(folder, seen=bool(seen)) is not None


def is_live_session(m):
    """A meeting recorded from the Live Assistant: tagged ``source`` since
    2.0; older ones were named "Live session HH:MM" by the card."""
    source = m.get("source") or ""
    if source:
        return source == "live_assist"
    return bool(re.match(r"^Live session \d{1,2}:\d{2}$", str(m.get("title") or "")))


def list_live_sessions(meetings=None):
    """The Live Assistant page's "Past sessions": meetings it recorded, newest
    first."""
    items = list_meetings() if meetings is None else meetings
    return [m for m in items if is_live_session(m)]


def _int(value):
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def _wav_seconds(parts):
    total = 0.0
    for p in parts:
        try:
            with wave.open(str(p), "rb") as w:
                total += w.getnframes() / float(w.getframerate() or 1)
        except Exception:
            continue                # unreadable/partial WAV: skip it
    return int(total)


def delete_meeting(folder):
    """Permanently delete one meeting folder - notes, transcript, recording.
    Refuses anything that isn't a folder inside the meetings library, and a link or junction
    (never followed). Returns True when it's gone. (The lists use meeting_trash.py instead:
    the same rules, plus a few seconds to undo.)"""
    try:
        import meeting_trash
        if meeting_trash.is_link(Path(folder)):
            return False
        root = meetings_dir().resolve()
        target = Path(folder).resolve()
    except Exception:
        return False
    if target == root or root not in target.parents or not target.is_dir():
        return False
    try:
        shutil.rmtree(target)
    except OSError:
        return False
    changed(target)
    return not target.exists()


def delete_all_meetings(keep=None):
    """Delete every meeting folder (listed or aborted leftovers) except
    ``keep`` - a meeting still being recorded or processed - and empty the trash
    where deleted meetings wait for their Undo. Returns how many meeting folders
    were removed."""
    try:
        folders = [p for p in meetings_dir().iterdir() if p.is_dir() and not p.name.startswith(".")]
        keep_path = Path(keep).resolve() if keep else None
    except Exception:
        return 0
    removed = 0
    for folder in folders:
        if keep_path is not None and folder.resolve() == keep_path:
            continue
        if delete_meeting(folder):
            removed += 1
    try:
        import meeting_trash
        meeting_trash.purge_all()
    except Exception:
        pass
    return removed


def _folder_timestamp(name):
    # "_2", "_3"...: a second meeting started within the same second.
    m = re.match(r"^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?:_\d+)?$", name)
    if not m:
        return name
    y, mo, d, h, mi, s = m.groups()
    return f"{y}-{mo}-{d} {h}:{mi}:{s}"


def folder_timestamp(name):
    """"20260929_143000" (a meeting folder's name) -> "2026-09-29 14:30:00",
    the meeting's start. Any other name comes back unchanged."""
    return _folder_timestamp(str(name))


def format_duration(sec):
    sec = int(sec or 0)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} h {m:02d} min"
    if m:
        return f"{m} min {s:02d} s"
    return f"{s} s"
