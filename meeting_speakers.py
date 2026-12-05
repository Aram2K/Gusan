"""Who said what in a recorded meeting - the one place that turns audio into
"You: ..." / "Speaker 1: ..." lines (Gusan 2.0.1).

Used right after Stop, when an interrupted meeting is finished, and by
"Identify speakers" on a saved meeting - the same steps (build_transcript):

  1. the speaker tool must be here (the speaker model is downloaded once; never
     in Privacy mode);
  2. each recording part is read again with timestamps (Whisper, one pass) - except a
     session whose words came from a cloud engine (Live Assistant, Gusan 2.0.1): it hands
     build_transcript(reader=...) its live pieces as the segments, so the cloud's words
     stay (a local Whisper re-read would replace them) and only the labels are worked out;
  3. a mic + system sound meeting (both tracks kept): every segment is labelled
     by SOURCE first - the microphone is "You" - and only what the system sound
     carries is diarized (on the system track alone), into "Speaker 1..N"
     (speaker_labels.py); without the two tracks the mixed audio is diarized
     as before;
  4. the transcript is written with consistent numbering across parts.

Notes first, speaker names after (Gusan 2.0.1): at Stop the slow step 3 is left
for later. build_transcript(diarize=False) does only the fast half - the re-read
and the labels by source - and the transcript says "You" and "Them" (the notes are
written from it at once; the segments are kept in segments.json). Then, in the
background and only while the computer is free, refine_meeting() turns "Them" into
"Speaker 1..N" from those saved segments and the call's own sound (name_the_call):
no second reading of the recording, and transcript.txt is replaced in one atomic
step - a crash at any point keeps the You / Them transcript.

How the call's people are told apart (Gusan 2.0.2): one VOICE PRINT per stretch of the
call's speech, taken from the segments already known (voice_prints.py decides which
stretches and how the prints are grouped into people; diarization.embed_spans makes them in
a child process). The first engine slid a 10 second window along the whole sound, a window
per second, and needed 47 minutes for a 55 minute call on a busy computer, with no progress
for the first five; this one needs about two minutes. Only the stretches that hold real speech
get a print (voice_prints.MIN_SPEECH_SEC, measured on the call's own sound): a piece that is
mostly silence has a noisy print, and a few of them made a second "speaker" out of nothing.
The pass reports real progress (``progress(stage, done, total)``, stages "download" - the speaker
model, the first time only - "reading" and "voices") and keeps the voice prints it finished in
``resume`` (a dict the caller owns) so that a pass stopped by a dictation goes on from where it
was. GUSAN_SPEAKER_ENGINE=windows brings the old engine back for comparing.

The notes are left alone after the pass (decision): they are written text the person may have
edited or sent on (Notion, Word), and "Them" can not be mapped to one person when two or more
voices were found (an action owner "Them" is whoever on the call). Rewrite notes reads the
labelled transcript afterwards.

Speaker ids (Gusan 2.1.11, speaker_map.py): every label is an id ("you", "them", "sN"); the steps
here make their blocks with the canonical labels (``Outcome.canonical``) and the names they know
(``Outcome.auto_names``), and whoever writes transcript.txt puts the meeting's names in - a name the
person set on the People card is never overwritten, and the background pass finds its block by the
ids even after "You" or "Them" were renamed while it waited.

Nothing here raises, and nothing is silent: every way this can end without
labels comes back as an Outcome with a ``reason`` code and a plain ``notice``
sentence for the meeting's notices, and logs one line with the reason (INFO for the
ones that are no problem: a recording too short to label, nobody on the call).
"""
import inspect
import logging
import time
from pathlib import Path

import diarization
import meeting_store
import rich_text
import speaker_labels
import speaker_map
import voice_prints

logger = logging.getLogger("transcribe")

SAMPLE_RATE = 16000
MIN_SEC = 1.0
# The call's speech (seconds, the "Them" segments added up) under which the voices are
# not told apart: too little to cluster, and one other voice at most is likely.
MIN_CALL_SEC = 20.0
# A mic + call part whose call stayed silent (under MIN_CALL_SEC of the call's speech) while the microphone spoke this
# long was a meeting in the room with the call's sound on: everyone is on the microphone (2.1.12, _quiet_call).
ROOM_MIN_SEC = 60.0

# Reason codes of an Outcome that ended without (all) labels.
R_NO_AUDIO = "no_audio"
R_TOO_SHORT = "too_short"
R_NO_COMPONENT = "no_component"
R_PRIVACY = "privacy"
R_DOWNLOAD = "download"
R_NO_SEGMENTS = "no_segments"
R_NO_VOICES = "no_voices"
R_TIMEOUT = "timeout"
R_ERROR = "error"
R_CANCELLED = "cancelled"
R_BRIEF = "brief"          # the call spoke too little to tell voices apart: it stays "Them"
R_NO_CALL = "no_call"      # nobody on the call spoke: nothing to tell apart
# Ends that are no problem: logged as INFO, and the automatic passes (Stop, the
# background one) add no notice for them - a recording too short or silent has
# nothing to label, and saying so would only worry.
BENIGN = (R_NO_AUDIO, R_TOO_SHORT, R_NO_CALL)

TRY_AGAIN = "Try again from ⋯ › Identify speakers."
_WHY = {
    R_NO_AUDIO: "there is no recording to read",
    R_TOO_SHORT: "the recording was too short",
    R_NO_COMPONENT: "the speaker tool isn't part of this copy of Gusan",
    R_PRIVACY: "the speaker model isn't on this computer yet, and Privacy mode keeps Gusan offline",
    R_DOWNLOAD: "the speaker model couldn't be downloaded - check your internet connection",
    R_NO_SEGMENTS: "the recording couldn't be read again",
    R_NO_VOICES: "no separate voices were found",
    R_TIMEOUT: "telling the voices apart took too long on this computer",
    R_ERROR: "something went wrong while reading the recording",
}
CALL_TOGETHER = ("People on the call couldn't be told apart, so they are shown as \"Them\". "
                 + TRY_AGAIN)
CALL_TOO_LONG = ("Telling the people on the call apart took too long, so they are shown as \"Them\". "
                 + TRY_AGAIN)
CALL_BRIEF = ("The other side spoke for only a short time, so it is shown as \"Them\". "
              "One other voice at most is likely.")

# The one line the page says when a pass has ended (result_line): fixed words and integers only.
LINE_ONE = "Only one person spoke on the call."
LINE_BRIEF = "The other side spoke only briefly, so it stays Them."
LINE_NOBODY = "Nobody on the call spoke."
LINE_FAILED = "Couldn't tell the people on the call apart."
LINE_STOPPED = "Stopped."
LINE_CLOUD_ONE = "Found one speaker."
LINE_CLOUD_MANY = "Found %d speakers."
LINE_CLOUD_FAILED = "Gusan Cloud couldn't tell the speakers apart right now. Try Identify speakers again later."
R_CLOUD = "cloud"                     # Gusan Cloud told them apart (cloud_speakers)
R_CLOUD_FAILED = "cloud_failed"       # it could not, and there was nothing for the local pass to do
LINE_INTERRUPTED = "Other work kept interrupting it. You can try again."


def notice_for(reason):
    """The plain sentence for the meeting's notices ("" for a cancel, and for the
    ends that need none)."""
    if reason == R_BRIEF:
        return CALL_BRIEF
    if reason == R_CANCELLED or reason not in _WHY:
        return ""
    return "Speaker labels weren't added: %s. %s" % (_WHY[reason], TRY_AGAIN)


def is_speaker_notice(text):
    """Is this one of the notices a speaker pass writes (so a newer pass can
    replace it)?"""
    t = str(text or "")
    return t.startswith("Speaker labels weren't added") or t in (CALL_TOGETHER, CALL_TOO_LONG, CALL_BRIEF)


def is_benign(reason):
    """An end that is no problem (see BENIGN): INFO in the log, no notice."""
    return reason in BENIGN


class Outcome:
    """What a speaker pass came to."""

    def __init__(self):
        self.texts = []          # one transcript per part; [] when there is nothing to use
        self.reason = ""         # why it ended without (all) labels; "" = fine
        self.notice = ""         # plain sentence for the meeting's notices ("" = none)
        self.mode = ""           # "sources" (mic + system sound), "call" (system sound only) or
        #                          "voices" (mixed audio)
        self.speakers = 0        # people told apart on the call (or voices, in "voices")
        self.segments = 0
        self.timings = {}
        self.parts = []          # per part: its labelled segments (start / end / text / source / speaker)
        self.call_seconds = 0.0  # how long the call spoke (the "Them" segments added up)
        self.units = 0           # voice prints the call's speech was cut into (name_the_call)
        self.shares = []         # each voice's share of the call's speech, biggest first (for the log)
        # Speaker ids (speaker_map.py, 2.1.11): ``canonical`` is ``texts`` with the canonical labels only ("You",
        # "Them", "Speaker N" - every voice its number), ``auto_names`` {id: name} the names this step put in (the
        # one-name rule's); each segment of ``parts`` carries its id as "sid".
        self.canonical = []
        self.auto_names = {}

    @property
    def text(self):
        return self.texts[0] if self.texts else ""

    @property
    def ok(self):
        return bool(self.texts) and not self.reason

    @property
    def cancelled(self):
        return self.reason == R_CANCELLED


class Part:
    """One recording part: its mix (what Whisper reads) and, for a mic + system
    sound meeting, the microphone and system tracks (int16, 16 kHz).
    ``call_only``: the mix IS the call (a meeting recorded from the system sound
    only) - with build_transcript(diarize=False) every segment is "Them"."""

    def __init__(self, audio=None, mic=None, system=None, loader=None, has_tracks=None,
                 call_only=False):
        self._audio, self._mic, self._system, self._loader = audio, mic, system, loader
        self.has_tracks = (mic is not None and system is not None) if has_tracks is None else bool(has_tracks)
        self.call_only = bool(call_only)

    def known_seconds(self):
        """The part's length when it is already in memory, else None."""
        return len(self._audio) / float(SAMPLE_RATE) if self._audio is not None else None

    def load(self):
        """(mix float32, mic int16 | None, system int16 | None)."""
        if self._loader is not None:
            return self._loader()
        return self._audio, self._mic, self._system

    @classmethod
    def from_files(cls, mix_path, mic_path=None, system_path=None):
        """A saved part: audio_partN.wav and, when both exist, its two tracks."""
        both = mic_path is not None and system_path is not None

        def loader():
            import audio_export
            audio, _rate = audio_export.read_wav_float32(mix_path)
            if not both:
                return audio, None, None
            mic, _r1 = audio_export.read_wav_int16(mic_path)
            system, _r2 = audio_export.read_wav_int16(system_path)
            return audio, mic, system
        return cls(loader=loader, has_tracks=both)


def _say(fn):
    def say(text):
        if fn is None:
            return
        try:
            fn(text)
        except Exception:
            logger.debug("status callback failed", exc_info=True)
    return say


def _fail(out, reason, detail=""):
    out.reason = reason
    out.notice = notice_for(reason)
    if reason == R_CANCELLED:
        logger.info("Speaker labels cancelled")
    elif reason in BENIGN:
        # Expected, no problem (a recording too short to label): not a warning.
        logger.info("Speaker labels skipped (%s): %s", reason, detail or _WHY.get(reason, ""))
    else:
        logger.warning("Speaker labels skipped (%s): %s", reason, detail or _WHY.get(reason, ""))
    return out


def _percent_reporter(say, label, step=2):
    last = [-step]

    def report(done, total):
        try:
            frac = float(done) / float(total) if total else 0.0
        except (TypeError, ValueError, ZeroDivisionError):
            return
        pct = max(0, min(100, int(frac * 100)))
        if pct >= last[0] + step:
            last[0] = pct
            say("%s %d%%" % (label, pct))
    return report


def _download_models(d, say, on_bytes, cancelled):
    """d.download_models with what it understands: its status line, a cancel (looked at between two
    chunks of the download) and the bytes for a progress bar - a diarizer that takes less gets less."""
    kwargs = {"on_progress": say}
    try:
        params = inspect.signature(d.download_models).parameters
    except (TypeError, ValueError):
        params = {}
    if cancelled is not None and "should_cancel" in params:
        kwargs["should_cancel"] = cancelled
    if on_bytes is not None and "on_bytes" in params:
        kwargs["on_bytes"] = on_bytes
    return d.download_models(**kwargs)


def _ensure_speaker_tool(d, privacy, say, out, tell=None, cancelled=None):
    """The speaker tool must be here (sherpa-onnx and its model; the model is
    downloaded once, never in Privacy mode). None when it is, else ``out`` already
    failed with the reason. The download reports as stage "download" (``tell``) and ends at once
    when ``cancelled()`` says so (R_CANCELLED)."""
    if not d.sherpa_installed():
        return _fail(out, R_NO_COMPONENT, "sherpa-onnx is not installed")
    if not d.models_downloaded():
        if privacy:
            return _fail(out, R_PRIVACY, "speaker model missing, Privacy mode is on")
        say("Downloading the speaker model…")
        if tell is not None:
            tell("download", 0, 0)
        _download_models(d, say, (lambda done, total: tell("download", done, total)) if tell is not None else None,
                         cancelled)
        if cancelled is not None and cancelled():
            return _fail(out, R_CANCELLED)
        if not d.models_downloaded():
            return _fail(out, R_DOWNLOAD, "the speaker model download did not finish")
    if not d.is_available():
        return _fail(out, R_NO_COMPONENT, "speaker tool not available after the download")
    return None


def _lone_name(call_name):
    """``call_name`` as a speaker label, or "" when it is not one: one clean line that the transcript view reads as a
    label (rich_text.split_speaker) - else the line would show as plain speech."""
    name = str(call_name or "").strip()
    if not name or len(name) > 40 or any(ch.isspace() and ch != " " for ch in name) or "  " in name:
        return ""
    label, body = rich_text.split_speaker(name + ": x")
    return name if label == name and body == "x" else ""


def _render(d, labeled_parts, names, out, call_name=""):
    """Fill ``out`` from the labelled parts: the speakers' numbering (consistent
    across parts) and one transcript per part. False when every text is empty.

    ``call_name``: the one other person the meeting has, read off the call's screen (meeting_session._call_name).
    When the call's sound held exactly ONE voice besides "You" (a mic + system sound meeting, or the call's sound
    alone), that voice is called by it instead of "Speaker 1". With two or more voices nobody is named: which is
    which would be a guess.

    Speaker ids (2.1.11): every voice is numbered first ("Speaker N" = id "sN", speaker_map.py) - ``out.canonical``
    - and the names this step knows (``names``, the one other person's) are ``out.auto_names`` {id: name}; ``texts``
    are the canonical ones with those names put in. Each labelled segment carries its id ("sid")."""
    base = speaker_labels.speaker_names() if out.mode in ("sources", "call") else {}
    flat = [seg for ls in labeled_parts for seg in ls]
    label_map = d.speaker_label_map(flat, names=base)          # every voice told apart: "Speaker N", in spoken order
    found = len(label_map)
    canon = dict(label_map)
    canon.update(base)
    for seg in flat:
        seg["sid"] = speaker_map.id_of_canonical(canon.get(seg.get("speaker"), "Speaker ?")) or speaker_map.UNKNOWN
    auto = {}
    for spk, name in (names or {}).items():                  # (a later step's names: {diarization id: name})
        sid, name = speaker_map.id_of_canonical(canon.get(spk, "")), speaker_map.clean_name(name)
        if sid and name:
            auto[sid] = name
    lone = _lone_name(call_name) if (found == 1 and out.mode in ("sources", "call")) else ""
    if lone:
        auto[speaker_map.id_of_canonical(next(iter(label_map.values())))] = lone   # (one person on the call: its name)
    out.parts = labeled_parts
    out.canonical = [d.build_speaker_transcript(ls, names=canon).strip() for ls in labeled_parts]
    out.auto_names = auto
    labels = {sid: name for sid, name in auto.items()}
    out.texts = [speaker_map.relabel_canonical(t, labels) for t in out.canonical]
    out.speakers = found
    if not any(out.texts):
        out.texts = []
        out.canonical = []
        return False
    return True


def build_transcript(rec, parts, *, language=None, privacy=False, status=None,
                     should_cancel=None, names=None, diarizer=None, diarize=True,
                     reader=None, model=None, call_name=""):
    """Label ``parts`` (a list of Part) and return an Outcome whose ``texts`` are
    the speaker transcripts, one per part.

    ``rec``: the recorder (transcribe_segments); ``language``: what to decode
    ("multi" for mixed languages, a code, or None = detect); ``status(text)``:
    the status line (also first-use download progress); ``should_cancel()``;
    ``names``: {diarization speaker id: name} for a later step that knows who is
    who (names read off a shared screen).

    ``reader(audio, language=, should_cancel=, on_progress=)`` replaces the re-read of each
    part's audio with its own timestamped segments ([{"start", "end", "text"}], or None to
    cancel): a session whose words came from a cloud engine passes its live pieces here
    (AudioRecorder.piece_segments), so labels and names are worked out on those words instead
    of on a local Whisper text that would replace them. ``model``: the Whisper model the
    re-read uses (a Live Assistant session's own pick); None = the recorder's (Dictation's).

    ``diarize=False`` is the fast half, used at Stop: the re-read and the labels by
    SOURCE only - the transcript says "You" (the microphone) and "Them" (everyone on
    the call), no speaker tool is needed and nothing slow runs. For a part with both
    tracks, or a ``call_only`` part (a meeting recorded from the system sound only:
    every segment is "Them"). ``Outcome.parts`` holds the labelled segments to keep
    (segments.json); name_the_call() later turns "Them" into Speaker 1..N from them."""
    d = diarizer or diarization
    say = _say(status)
    out = Outcome()
    cancelled = should_cancel or (lambda: False)
    t_start = time.monotonic()
    try:
        parts = list(parts or [])
        if not parts:
            return _fail(out, R_NO_AUDIO, "no recording parts")

        known = [p.known_seconds() for p in parts]
        if all(k is not None for k in known) and sum(known) < MIN_SEC:
            return _fail(out, R_TOO_SHORT, "%.1f s of audio" % sum(known))

        # 1. the speaker tool (the fast half does not diarize: it needs none)
        if diarize:
            failed = _ensure_speaker_tool(d, privacy, say, out, cancelled=should_cancel)
            if failed is not None:
                return failed
            if cancelled():
                return _fail(out, R_CANCELLED)

        call = (not diarize) and all(p.call_only for p in parts)
        sources = (not call) and all(p.has_tracks for p in parts)
        if not diarize and not (sources or call):
            return _fail(out, R_ERROR, "nothing to label by source: the two tracks are missing")
        out.mode = "call" if call else ("sources" if sources else "voices")

        # 2. every part, read again with timestamps
        data = []                      # per part: dict(segments, mic_rms, sys_rms, audio, system, offset, seconds)
        offset = 0.0
        t_read = time.monotonic()
        for i, part in enumerate(parts):
            if cancelled():
                return _fail(out, R_CANCELLED)
            audio, mic, system = part.load()
            seconds = (len(audio) / float(SAMPLE_RATE)) if audio is not None else 0.0
            row = {"segments": [], "mic_rms": [], "sys_rms": [], "audio": None, "system": None,
                   "offset": offset, "seconds": seconds}
            data.append(row)
            offset += seconds
            if seconds < MIN_SEC:
                continue
            if reader is not None:
                # The words are already there (their own timestamps): nothing is read again.
                segments = reader(audio, language=language, should_cancel=should_cancel,
                                  on_progress=None)
            else:
                label = "Re-reading the recording…" if len(parts) == 1 else \
                    "Re-reading recording %d of %d…" % (i + 1, len(parts))
                say(label)
                extra = {"model_name": model} if model else {}
                segments = rec.transcribe_segments(
                    audio, language=language, should_cancel=should_cancel,
                    on_progress=_percent_reporter(say, label), **extra)
            if segments is None:
                return _fail(out, R_CANCELLED)
            row["segments"] = [dict(s) for s in segments]
            if sources and segments:
                say("Working out who spoke…")
                row["mic_rms"] = speaker_labels.frame_rms(mic)
                row["sys_rms"] = speaker_labels.frame_rms(system)
                if diarize:
                    row["system"] = system     # only the fast half has no use for the call's sound here
            elif not (sources or call):
                row["audio"] = audio
        audio = mic = system = None          # the last part's arrays: the rows keep what is still needed
        out.timings["reread"] = round(time.monotonic() - t_read, 1)
        total_seconds = offset
        if total_seconds < MIN_SEC:
            return _fail(out, R_TOO_SHORT, "%.1f s of audio" % total_seconds)
        out.segments = sum(len(r["segments"]) for r in data)
        if not out.segments:
            return _fail(out, R_NO_SEGMENTS, "the speech model returned nothing")
        if cancelled():
            return _fail(out, R_CANCELLED)

        # 3. who is who
        labels = None
        turns = []
        joined, mapping = None, []
        need_turns = bool(diarize)
        if call:
            # A meeting recorded from the system sound only: everyone is the call.
            labels = [[{"source": speaker_labels.SRC_THEM, "you_share": 0.0, "basis": "call"}
                       for _ in r["segments"]] for r in data]
        elif sources:
            labels = [speaker_labels.label_segments(r["segments"], r["mic_rms"], r["sys_rms"])
                      for r in data]
            need_turns = need_turns and any(lab["source"] == speaker_labels.SRC_THEM
                                            for ls in labels for lab in ls)
            if need_turns:
                # Only the stretches where the call made sound go to the
                # diarizer (it costs time per second of audio it reads).
                joined, mapping = speaker_labels.compact_system(
                    [(r["system"], r["sys_rms"], r["offset"]) for r in data if r["system"] is not None])
            for r in data:
                r["system"] = None           # only the joined stretches are read from here on
        else:
            joined = _concat([r["audio"] if r["audio"] is not None else _zeros(r["seconds"])
                              for r in data])
        if need_turns:
            say("Telling the voices apart…")
            t_dia = time.monotonic()
            ran = joined is not None
            if ran:
                out.timings["diarized_sec"] = round(len(joined) / float(SAMPLE_RATE), 1)
                turns = _diarize(d, joined, say, should_cancel)
                if sources:
                    turns = speaker_labels.expand_turns(turns, mapping)
            out.timings["diarize"] = round(time.monotonic() - t_dia, 1)
            joined = None
            if not turns:
                # (last_error is the LAST run's: only read when this pass ran the diarizer)
                why = (str(getattr(d, "last_error", "") or "") if ran else "") or "no speaker turns"
                if cancelled() or why in ("cancelled", "app quitting"):
                    return _fail(out, R_CANCELLED)
                reason = (R_TIMEOUT if why == "timed out"
                          else R_NO_VOICES if why in ("no speaker turns", "no speech turns")
                          else R_ERROR)
                if not sources:
                    return _fail(out, reason, "diarization returned no turns (%s)" % why)
                out.reason = reason
                out.notice = CALL_TOO_LONG if reason == R_TIMEOUT else CALL_TOGETHER
                logger.warning("Speaker labels: people on the call not told apart (%s) - "
                               "shown as Them", why)
        if cancelled():
            return _fail(out, R_CANCELLED)

        # 4. the transcripts
        labeled_parts = []
        for k, r in enumerate(data):
            if sources or call:
                labeled = speaker_labels.attribute(
                    r["segments"], r["mic_rms"], r["sys_rms"], turns, labels=labels[k],
                    offset=r["offset"])
            else:
                labeled = d.attribute_segments(r["segments"], turns, offset=r["offset"])
            labeled_parts.append(labeled)
        if not _render(d, labeled_parts, names, out, call_name):
            return _fail(out, R_NO_SEGMENTS, "the labelled transcript is empty")
        out.timings["total"] = round(time.monotonic() - t_start, 1)
        flat = [seg for ls in labeled_parts for seg in ls]
        you = sum(1 for seg in flat if seg.get("source") == speaker_labels.SRC_YOU)
        logger.info("Speaker labels done: mode=%s parts=%d segments=%d you=%d call-speakers=%d "
                    "(re-read %ss, voices %ss, total %ss)%s%s",
                    out.mode, len(parts), out.segments, you, out.speakers,
                    out.timings.get("reread"), out.timings.get("diarize", 0), out.timings["total"],
                    "" if not out.reason else " [%s]" % out.reason,
                    "" if diarize else " - the call is not told apart yet: that follows the notes")
        return out
    except Exception as e:                      # never into the recording pipeline
        logger.warning("Speaker labels failed", exc_info=True)
        out.texts = []
        return _fail(out, R_ERROR, "%s: %s" % (type(e).__name__, str(e)[:200]))


def _concat(arrays):
    """The parts' audio joined in order (one float32 array for the diarizer); a
    single part is not copied."""
    import numpy as np
    arrays = [a for a in arrays if a is not None and len(a)]
    if not arrays:
        return None
    if len(arrays) == 1:
        return np.asarray(arrays[0], dtype=np.float32)
    return np.concatenate([np.asarray(a, dtype=np.float32) for a in arrays])


def _zeros(seconds):
    import numpy as np
    return np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)


def _diarize(d, audio, say, should_cancel):
    """d.diarize with progress in the status line; ``should_cancel`` ends the
    diarizer's child process early where the diarizer supports it."""
    progress = _percent_reporter(say, "Telling the voices apart…")
    try:
        return d.diarize(audio, on_progress=progress, should_cancel=should_cancel)
    except TypeError:                          # a diarizer without should_cancel
        return d.diarize(audio, on_progress=progress)


# ── later: "Them" becomes Speaker 1..N, from the segments kept at Stop ───────────

class CallPart:
    """One recording part for name_the_call: the segments the re-read found at Stop
    (dicts with start / end / text and source "you" | "them") and a loader for the
    call's own sound (samples at 16 kHz - int16 or float - or None). ``key`` names the part
    (the recording's file name) for the voice prints a stopped pass keeps (``resume``)."""

    def __init__(self, segments, loader, seconds=0.0, key=""):
        self.segments = [dict(s) for s in (segments or [])]
        self.seconds = float(seconds or 0.0)
        self.key = str(key or "")
        self._loader = loader

    def load(self):
        return self._loader() if self._loader is not None else None


def _is_them(seg):
    return seg.get("source") != speaker_labels.SRC_YOU


def _span(seg):
    try:
        return max(0.0, float(seg.get("end", 0.0)) - float(seg.get("start", 0.0)))
    except (TypeError, ValueError):
        return 0.0


def _tell(fn):
    """``progress(stage, done, total)`` that never raises (a page that went away must not end the pass)."""
    def tell(stage, done, total):
        if fn is None:
            return
        try:
            fn(str(stage), int(done), int(total))
        except Exception:
            logger.debug("progress callback failed", exc_info=True)
    return tell


def _explain_no_turns(out, why, cancelled):
    """The call could not be told apart (``why``: the speaker tool's own short reason). A cancel or a
    quit is a quiet end (the Outcome to return); anything else sets the reason and the notice, and the
    transcript stays You / Them (None)."""
    if cancelled() or why in ("cancelled", "app quitting"):
        return _fail(out, R_CANCELLED)
    reason = (R_TIMEOUT if why in ("timed out", "stalled")
              else R_NO_VOICES if why in ("no speaker turns", "no speech turns")
              else R_ERROR)
    out.reason = reason
    out.notice = CALL_TOO_LONG if reason == R_TIMEOUT else CALL_TOGETHER
    logger.warning("Speaker labels: people on the call not told apart (%s) - shown as Them", why)
    return None


def _turns_by_windows(d, parts, out, say, should_cancel, cancelled):
    """The first engine (GUSAN_SPEAKER_ENGINE=windows): the call's sound, only where it made sound,
    goes to the sliding-window diarizer. Returns (turns, the parts' offsets, an Outcome to return
    right away or None)."""
    # The call's own sound of every part, on one timeline (the parts follow each other).
    rows, offset = [], 0.0
    t_read = time.monotonic()
    for part in parts:
        if cancelled():
            return None, None, _fail(out, R_CANCELLED)
        say("Reading the call's sound…")
        samples = part.load()
        seconds = max(part.seconds, (len(samples) / float(SAMPLE_RATE)) if samples is not None else 0.0)
        rms = speaker_labels.frame_rms(samples) if samples is not None and len(samples) else []
        rows.append({"system": samples if rms else None, "rms": rms, "offset": offset})
        offset += seconds
    samples = None
    out.timings["read"] = round(time.monotonic() - t_read, 1)
    joined, mapping = speaker_labels.compact_system(
        [(r["system"], r["rms"], r["offset"]) for r in rows if r["system"] is not None])
    for r in rows:
        r["system"] = None                   # only the joined stretches are read from here on
    if cancelled():
        return None, None, _fail(out, R_CANCELLED)

    say("Telling the voices apart…")
    t_dia = time.monotonic()
    turns = []
    ran = joined is not None
    if ran:
        out.timings["diarized_sec"] = round(len(joined) / float(SAMPLE_RATE), 1)
        turns = speaker_labels.expand_turns(_diarize(d, joined, say, should_cancel), mapping)
    out.timings["diarize"] = round(time.monotonic() - t_dia, 1)
    joined = None
    if not turns:
        why = (str(getattr(d, "last_error", "") or "") if ran else "") or "no speaker turns"
        early = _explain_no_turns(out, why, cancelled)
        if early is not None:
            return None, None, early
    return turns, [r["offset"] for r in rows], None


def _embed(d, samples, spans, on_progress, should_cancel):
    return d.embed_spans(samples, spans, on_progress=on_progress, should_cancel=should_cancel)


def _plan_part(part):
    """The stretches of one part that get a voice print: (units, the seconds of speech in each, the part's
    length in seconds, the part's sound as it was read - None when there was none). The stretches come
    from the segments (voice_prints.units_for); then the call's own sound is read and only those that
    hold at least voice_prints.MIN_SPEECH_SEC of speech are kept - a piece that is mostly silence has a
    noisy voice print, and a handful of them look like one more person. When the sound cannot be read,
    every stretch is kept and its length stands in for its speech."""
    units = voice_prints.units_for(part.segments)
    seconds = part.seconds
    if not units:
        return [], [], seconds, None
    samples = part.load()
    if samples is None or not len(samples):
        return units, [e - s for s, e in units], seconds, None
    seconds = max(seconds, len(samples) / float(SAMPLE_RATE))
    try:
        levels = speaker_labels.frame_rms(samples)
        speech = voice_prints.speech_seconds(levels, units, speaker_labels.system_threshold(),
                                             speaker_labels.HOP_SEC)
    except Exception:
        logger.debug("the speech in the call's stretches could not be measured", exc_info=True)
        return units, [e - s for s, e in units], seconds, samples
    units, speech = voice_prints.gate_units(units, speech)
    return units, speech, seconds, samples


def _turns_by_voices(d, parts, out, say, tell, should_cancel, cancelled, resume):
    """One voice print per stretch of the call's speech (see the module notes). Returns (turns, the
    parts' offsets, an Outcome to return right away or None). The voice prints already made for a
    part (``resume``, filled even when this ends early) are not made again."""
    # 1. which stretches get a voice print (the sound is read once for this, and let go of)
    tell("reading", 0, 0)
    say("Reading the call's sound…")
    t0 = time.monotonic()
    plans, speeches, lengths = [], [], []
    held = {}                       # a meeting of one part keeps its sound from here to the voice prints
    for k, part in enumerate(parts):
        if cancelled():
            return None, None, _fail(out, R_CANCELLED)
        units, speech, seconds, samples = _plan_part(part)
        plans.append(units)
        speeches.append(speech)
        lengths.append(seconds)
        if len(parts) == 1 and samples is not None:
            held[k] = samples       # (one read, not two; a longer meeting reads each part again when its turn comes)
        samples = None
    t_read = time.monotonic() - t0
    total = sum(len(u) for u in plans)
    out.units = total
    voice_threads = getattr(d, "voice_threads", None)
    logger.info("Speaker pass started: call=%.0fs units=%d threads=%s", out.call_seconds, total,
                voice_threads() if callable(voice_threads) else "?")
    # 2. the voice prints (the ones an earlier try made are not made again)
    per_part, offsets = [], []
    offset, base, error = 0.0, 0, ""
    t_voices = 0.0
    milestone = [0]
    for k, part in enumerate(parts):
        if cancelled():
            return None, None, _fail(out, R_CANCELLED)
        units = plans[k]
        key = (part.key or k, len(units))
        have = list(resume.get(key) or [])[:len(units)] if resume is not None else []
        samples = held.pop(k, None)
        if units and len(have) < len(units):
            tell("reading", base + len(have), total)
            say("Reading the call's sound…")
            t0 = time.monotonic()
            samples = samples if samples is not None else part.load()
            t_read += time.monotonic() - t0
            if cancelled():
                return None, None, _fail(out, R_CANCELLED)
            say("Telling the voices apart…")
            start = base + len(have)

            def on_voices(done, _count, start=start):
                tell("voices", start + done, total)
                pct = int(100.0 * (start + done) / total) if total else 100
                if pct >= milestone[0] + 25 and pct < 100:
                    milestone[0] = pct - pct % 25
                    logger.info("Speaker pass %d%% (%d/%d)", milestone[0], start + done, total)
            t1 = time.monotonic()
            if samples is None:
                vectors, error = [None] * (len(units) - len(have)), ""      # its sound is not there to read
            else:
                vectors, error = _embed(d, samples, units[len(have):], on_voices, should_cancel)
                if resume is not None:
                    resume[key] = have + list(vectors)       # kept for the next try, also after a stop
            samples = None                  # the call's sound is let go before the names are worked out
            t_voices += time.monotonic() - t1
            have += list(vectors)
        samples = None                      # (also when every voice print was already there)
        have += [None] * (len(units) - len(have))
        per_part.append(have)
        offsets.append(offset)
        offset += lengths[k]
        base += len(units)
        if error:
            break
    out.timings["read"] = round(t_read, 1)
    out.timings["voices"] = round(t_voices, 1)
    if error:
        early = _explain_no_turns(out, error, cancelled)
        if early is not None:
            return None, None, early
        return [], [0.0] * len(parts), None
    if cancelled():
        return None, None, _fail(out, R_CANCELLED)

    # 3. the voice prints become people
    t_cluster = time.monotonic()
    flat_units = [u for units in plans for u in units]
    flat_vectors = [v for vectors in per_part for v in vectors]
    flat_speech = [s for speech in speeches for s in speech]
    try:
        ids = voice_prints.cluster(flat_vectors, flat_speech, should_cancel=cancelled)
    except voice_prints.Cancelled:
        return None, None, _fail(out, R_CANCELLED)
    out.timings["cluster"] = round(time.monotonic() - t_cluster, 1)
    out.shares = voice_prints.shares(flat_units, ids)
    turns, at = [], 0
    for units, off in zip(plans, offsets):
        turns += voice_prints.turns_for(units, ids[at:at + len(units)], off)
        at += len(units)
    if not turns:
        early = _explain_no_turns(out, "no speaker turns", cancelled)
        if early is not None:
            return None, None, early
    return turns, offsets, None


def name_the_call(parts, *, privacy=False, status=None, should_cancel=None, names=None,
                  diarizer=None, progress=None, resume=None, call_name="", engine=None):
    """The second half of the speaker pass: tell the people on the call apart.

    ``parts``: a list of CallPart - the segments already read and labelled by source
    at Stop (no second reading of the recording), and each part's call sound. One voice
    print is made for each stretch of the call's speech (voice_prints.units_for) in a child
    process, ended at once by ``should_cancel``, and the prints are grouped into people
    (voice_prints.cluster). Returns an Outcome like build_transcript's: ``texts``
    are the new transcripts, one per part ("You: ..." / "Speaker 1: ..."); when no one
    could be told apart they are the You / Them text again, with ``reason`` and
    ``notice``. A call that spoke too little (MIN_CALL_SEC) is not worth separating:
    nothing runs, ``reason`` is R_BRIEF and the transcript stays as it is. A single
    remote person is "Speaker 1" only when exactly one voice was found (voices that talk for
    only moments are folded into the others: voice_prints.cluster, merge_minor_speakers); no
    names are invented. ``progress(stage, done, total)``: "download" while the speaker model is
    fetched (first use), "reading" while the sound is read (with the voice prints already made, when
    it goes on from an earlier try), "voices" with the voice prints made so far. ``resume``: a dict
    the caller keeps between tries - the voice prints made for a part (key: its name and the number
    of stretches) are stored in it as they come, also when the pass is stopped, and are not made
    again. ``engine``: voice_prints.ENGINE_WINDOWS or ENGINE_VOICES for this pass (None: voice_prints.engine(),
    the setting) - a room is told apart by the diarizer (diarization.diarize), which holds people in one room far
    better than one voice print per stretch. Never raises."""
    d = diarizer or diarization
    say = _say(status)
    tell = _tell(progress)
    out = Outcome()
    out.mode = "call"
    cancelled = should_cancel or (lambda: False)
    t_start = time.monotonic()
    try:
        parts = list(parts or [])
        if not parts:
            return _fail(out, R_NO_AUDIO, "no recording parts")
        out.segments = sum(len(p.segments) for p in parts)
        out.call_seconds = round(sum(_span(s) for p in parts for s in p.segments if _is_them(s)), 1)
        if out.call_seconds <= 0.0:
            out.reason = R_NO_CALL
            logger.info("Speaker labels: nobody on the call spoke, nothing to tell apart")
            return out
        if out.call_seconds < MIN_CALL_SEC:
            out.reason = R_BRIEF
            out.notice = CALL_BRIEF
            logger.info("Speaker labels: the call spoke for %.0f s only, kept as Them", out.call_seconds)
            return out

        failed = _ensure_speaker_tool(d, privacy, say, out, tell=tell, cancelled=cancelled)
        if failed is not None:
            return failed
        if cancelled():
            return _fail(out, R_CANCELLED)

        if (engine or voice_prints.engine()) == voice_prints.ENGINE_WINDOWS:
            turns, offsets, early = _turns_by_windows(d, parts, out, say, should_cancel, cancelled)
        else:
            turns, offsets, early = _turns_by_voices(d, parts, out, say, tell, should_cancel, cancelled, resume)
        if early is not None:
            return early
        if cancelled():
            return _fail(out, R_CANCELLED)

        labeled_parts = []
        for part, offset in zip(parts, offsets):
            segments = [{"start": s.get("start", 0.0), "end": s.get("end", 0.0),
                         "text": s.get("text", "")} for s in part.segments]
            labels = [{"source": speaker_labels.SRC_THEM if _is_them(s) else speaker_labels.SRC_YOU}
                      for s in part.segments]
            labeled_parts.append(speaker_labels.attribute(
                segments, [], [], turns, labels=labels, offset=offset))
        if not _render(d, labeled_parts, names, out, call_name):
            return _fail(out, R_NO_SEGMENTS, "the labelled transcript is empty")
        out.timings["total"] = round(time.monotonic() - t_start, 1)
        logger.info("Speaker names done: parts=%d segments=%d call=%.0fs units=%d call-speakers=%d shares=%s "
                    "(read %ss, voices %ss, cluster %ss, total %ss)%s",
                    len(parts), out.segments, out.call_seconds, out.units, out.speakers,
                    "/".join("%d" % round(x * 100) for x in out.shares) or "-",
                    out.timings.get("read"), out.timings.get("voices", out.timings.get("diarize", 0)),
                    out.timings.get("cluster", 0), out.timings["total"],
                    "" if not out.reason else " [%s]" % out.reason)
        return out
    except Exception as e:                      # never into the app
        logger.warning("Speaker names failed", exc_info=True)
        out.texts = []
        return _fail(out, R_ERROR, "%s: %s" % (type(e).__name__, str(e)[:200]))


class PassResult:
    """What refine_meeting came to for one meeting folder."""

    DONE = "done"              # "Them" became Speaker 1..N: transcript.txt was replaced
    CONCLUDED = "concluded"    # it ran to its end without changing the transcript (a short call,
    #                            nobody told apart): the meeting's notice says so
    NOTHING = "nothing"        # nothing to do for this folder (no segments, already done, folder gone)
    CANCELLED = "cancelled"    # stopped on request; nothing changed
    FAILED = "failed"          # could not label (reason + notice say why); nothing changed

    def __init__(self, state, reason="", notice="", speakers=0):
        self.state = state
        self.reason = reason
        self.notice = notice
        self.speakers = speakers

    def __repr__(self):
        return "PassResult(%s, %r)" % (self.state, self.reason)


def _call_sound_loader(path, kind):
    """A loader for the call's sound saved with a meeting: the system track (int16)
    of a mic + system sound meeting, or the recording itself when it IS the call."""
    def load():
        try:
            import audio_export
            if kind == "sources":
                samples, _rate = audio_export.read_wav_int16(path)
            else:
                samples, _rate = audio_export.read_wav_float32(path)
            return samples
        except Exception:
            logger.warning("Could not read the call's sound of a meeting", exc_info=True)
            return None
    return load


def _call_sound_path(folder, entry):
    """Where the call's sound of a segments.json part is, or None when it isn't there."""
    if not entry.get("audio"):
        return None
    part = Path(folder) / str(entry.get("audio"))
    if entry.get("kind") == "sources":
        return meeting_store.track_file(part, "system")          # (.wav, or .flac once it was compressed)
    try:
        return part if part.is_file() and part.stat().st_size > 44 else None
    except OSError:
        return None


def _saved_transcript(folder):
    return meeting_store.load_transcript(folder) if meeting_store.has_transcript_file(folder) else ""


WRITE_TRIES = 4            # the finished pass cost minutes: a file held for a moment is waited out
WRITE_WAIT_S = 1.0


def _write_transcript_patiently(folder, text):
    """meeting_store.write_transcript, tried again a few times a second apart: on
    Windows a virus scanner or a reader holding transcript.txt makes the replace fail
    for a moment, and the whole pass would be lost for it. True when written."""
    for attempt in range(WRITE_TRIES):
        if meeting_store.write_transcript(folder, text):
            return True
        if attempt + 1 < WRITE_TRIES:
            if not Path(folder).is_dir():
                return False
            time.sleep(WRITE_WAIT_S)
    return False


def _record_notice(folder, notice, concluded, found=0):
    """The meeting's notices after a pass: an older speaker notice is replaced by
    this pass's (if any); ``speakers_at`` says a pass reached its end and ``speakers_found``
    how many people it told apart on the call (0: none)."""
    meta = meeting_store.load_meta(folder)
    old = meta.get("notices") if isinstance(meta.get("notices"), list) else []
    notices = [n for n in old if not (isinstance(n, str) and is_speaker_notice(n))]
    if notice and notice not in notices:
        notices.append(notice)
    fields = {"notices": notices}
    if concluded:
        fields["speakers_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        fields["speakers_found"] = max(0, int(found or 0))
    meeting_store.update_meta(folder, **fields)


def _entry_canon(entry):
    """The block of a segments.json part with the canonical labels ("canon", 2.1.11; before that "text", which was
    the You / Them block as written at Stop - canonical too while it is still to be done)."""
    return str(entry.get("canon") or entry.get("text") or "")


def _finish_pass(folder, data, used, out, quiet=()):
    """After name_the_call: replace the transcript (one atomic write), then
    segments.json and the meeting's notices. Returns a PassResult.

    Under speaker_map.LOCK (a rename on the People card waits): each part's block is found in transcript.txt by its
    ids - the canonical block kept at Stop with the names the meeting has NOW ("Them" the person renamed is found
    under that name) - and the new block gets the names speaker_map.decide gives (a name the person set is never
    overwritten; a name given to "Them" goes to Speaker 1 when the call held exactly that one voice)."""
    if out.cancelled or not Path(folder).is_dir():       # (a deleted meeting is nothing to finish)
        return PassResult(PassResult.CANCELLED, R_CANCELLED)
    with speaker_map.LOCK:
        return _finish_pass_locked(folder, data, used, out, quiet)


def _finish_pass_locked(folder, data, used, out, quiet=()):
    if not _saved_transcript(folder).strip():
        # The transcript went while the names were worked out (a delete that could not finish
        # because a file was held open): nothing to name, and nothing of the meeting's text may
        # be written back into what is left of the folder.
        return PassResult(PassResult.CANCELLED, R_CANCELLED)
    if out.reason not in ("", R_NO_VOICES, R_BRIEF, R_NO_CALL, R_TIMEOUT):
        _record_notice(folder, out.notice, concluded=False)        # why, and how to try again
        return PassResult(PassResult.FAILED, out.reason, out.notice)
    changed = False
    names = None
    if out.texts:
        # Read again just before writing: nothing else may have changed it meanwhile.
        now = _saved_transcript(folder)
        meta = meeting_store.load_meta(folder)
        canon = list(out.canonical) if len(out.canonical) == len(out.texts) else list(out.texts)
        names = speaker_map.decide(meta, speaker_map.ids_in(canon), out.auto_names,
                                   one_voice=out.speakers == 1)
        was = speaker_map.current_labels(meta)
        labels = {sid: name for sid, (name, _by) in names.items()}
        wrote = False
        for k, (entry, block) in enumerate(zip(used, canon)):
            block = (block or "").strip()
            if not block or block == _entry_canon(entry).strip():
                continue                                  # nobody told apart in this part: it stays as it is
            if entry.get("kind") == "room" and out.speakers < 1:
                continue                                  # (a room's plain text never turns into "Them")
            if k in quiet and out.speakers < 2:
                continue                                  # one voice in the room with a silent call: "You" stays
            old = speaker_map.relabel_canonical(_entry_canon(entry), was)
            new = speaker_map.relabel_canonical(block, labels)
            if now.count(old) != 1:
                continue
            if new != old:                                # (the same words when "Them", named, is that one voice)
                now = now.replace(old, new, 1)
                wrote = True
            entry["text"], entry["canon"] = new, block
            _keep_ids(entry, out.parts[k] if k < len(out.parts) else None)
            if k in quiet:
                for seg in entry.get("segments") or []:
                    if isinstance(seg, dict):
                        seg["src"] = speaker_labels.SRC_THEM  # (nobody on the microphone is "You" now)
            changed = True
        if wrote and not _write_transcript_patiently(folder, now):
            logger.warning("Speaker names: transcript.txt of %s could not be replaced; it stays "
                           "You / Them", Path(folder).name)
            return PassResult(PassResult.FAILED, R_ERROR)
        if changed and names != speaker_map.stored(meta):
            if meeting_store.edit_meta(folder, lambda _m: speaker_map._names_fields(names)) is None:
                logger.warning("Speaker names: the names of %s could not be kept", Path(folder).name)
    if out.texts and out.speakers > 0 and not changed:
        # People were told apart but the transcript is no longer what the pass worked from (it was
        # rewritten while the minutes went by): nothing was replaced, so nothing is said to have
        # been done - the meeting is not marked, and a stale "Found 2 speakers" never shows.
        logger.info("Speaker names: the transcript of %s changed while the pass ran; its result was not used",
                    Path(folder).name)
        return PassResult(PassResult.NOTHING)
    concluded = out.reason != R_TIMEOUT
    if concluded:
        for entry in used:
            entry["done"] = True
        meeting_store.write_segments(folder, data)       # best effort: the transcript is already right
    _record_notice(folder, out.notice, concluded=concluded, found=out.speakers)
    return PassResult(PassResult.DONE if changed else PassResult.CONCLUDED,
                      out.reason, out.notice, out.speakers)


def _keep_ids(entry, labelled):
    """Each segment of a segments.json part gets the id of the voice the pass put it on ("spk"), when the pass's
    labelled segments are the part's own, one for one."""
    segs = [s for s in (entry.get("segments") or []) if isinstance(s, dict)]
    if not labelled or len(segs) != len(labelled):
        return
    for seg, got in zip(segs, labelled):
        sid = got.get("sid") if isinstance(got, dict) else None
        if speaker_map.is_sid(sid):
            seg["spk"] = sid


def _pending_parts(data, current, labels=None):
    """The segments.json parts a pass still has to do: not done, with their segments, and whose block is
    still in the transcript exactly once (a rewrite or another run may have changed it since: never
    replace what is not exactly this). ``labels``: {id: label} of the names the meeting has (a "Them" the
    person renamed is looked for under its name)."""
    entries = [e for e in ((data or {}).get("parts") or [])
               if isinstance(e, dict) and not e.get("done") and e.get("text")
               and isinstance(e.get("segments"), list) and e.get("kind") in ("sources", "call", "room")]
    return [e for e in entries
            if current.count(speaker_map.relabel_canonical(_entry_canon(e), labels or {})) == 1]


def _quiet_call(folder, entry):
    """The microphone track of a mic + call part whose call stayed silent while the microphone spoke for
    ROOM_MIN_SEC or more (people in one room with the call's sound on - the hackathon of 2026-12-04): at Stop
    everyone there became "You", and the call has nobody to tell apart. The pass tells the room apart instead
    (Gusan Cloud does the same: cloud_speakers.ids_for gives no "You" without a call). None otherwise."""
    if entry.get("kind") != "sources" or not entry.get("audio"):
        return None
    you = them = 0.0
    for seg in entry.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        try:
            span = max(0.0, float(seg.get("e", 0.0)) - float(seg.get("s", 0.0)))
        except (TypeError, ValueError):
            continue
        if seg.get("src") == speaker_labels.SRC_YOU:
            you += span
        else:
            them += span
    if them >= MIN_CALL_SEC or you < ROOM_MIN_SEC:
        return None
    return meeting_store.track_file(Path(folder) / str(entry.get("audio")), "mic")


def refinable(folder):
    """The parts of a saved meeting the speaker pass can still turn from "Them" into "Speaker N":
    [segments.json entries] that are not done, whose block is still in transcript.txt exactly once and
    whose call sound is saved. [] when there is nothing to do (refine_meeting would find nothing). Reads
    two small files; never raises."""
    try:
        folder = Path(folder)
        if not folder.is_dir():
            return []
        entries = _pending_parts(meeting_store.load_segments(folder), _saved_transcript(folder),
                                 speaker_map.current_labels(meeting_store.load_meta(folder)))
        return [e for e in entries if _call_sound_path(folder, e) is not None]
    except Exception:
        logger.debug("refinable failed", exc_info=True)
        return []


def result_line(result, how=""):
    """What the page says when a pass has ended: (text, tone) - tone "ok" or "amber" - or None when
    there is nothing to say. ``result``: the PassResult (None when the pass never ran: it was
    cancelled while it waited). ``how``: "done", "cancelled" (the person stopped it) or "gave_up"
    (other work interrupted it too often). Fixed words and integers only."""
    if how == "cancelled":
        return LINE_STOPPED, "ok"
    if how == "gave_up":
        return LINE_INTERRUPTED, "amber"
    if result is None:
        return None
    state, reason = getattr(result, "state", ""), getattr(result, "reason", "")
    if state == PassResult.FAILED:
        return (LINE_CLOUD_FAILED if reason == R_CLOUD_FAILED else LINE_FAILED), "amber"
    if state == PassResult.CANCELLED:
        return LINE_STOPPED, "ok"
    if state not in (PassResult.DONE, PassResult.CONCLUDED):
        return None
    if reason == R_CLOUD:
        try:
            n = int(getattr(result, "speakers", 0) or 0)
        except (TypeError, ValueError):
            n = 0
        return (LINE_CLOUD_ONE if n == 1 else LINE_CLOUD_MANY % n), "ok"
    if reason == R_NO_CALL:
        return LINE_NOBODY, "ok"
    if reason == R_BRIEF:
        return LINE_BRIEF, "ok"
    if reason in (R_NO_VOICES, R_TIMEOUT):
        return LINE_FAILED, "amber"
    try:
        found = int(getattr(result, "speakers", 0) or 0)
    except (TypeError, ValueError):
        found = 0
    if found == 1:
        return LINE_ONE, "ok"
    if found >= 2:
        return "Found %d speakers on the call." % found, "ok"
    return None


def refine_meeting(folder, *, privacy=False, status=None, should_cancel=None, names=None,
                   diarizer=None, progress=None, resume=None, call_name=""):
    """The background speaker pass for one saved meeting: "Them" -> "Speaker 1..N".

    Reads segments.json (written at Stop) and the call's saved sound, runs
    name_the_call, and replaces each part's block in transcript.txt in ONE atomic
    step; the old text is kept as transcript.before_speakers.txt until the pass ends
    (and stays if it dies with an error). The meeting's notices and ``speakers_at``
    follow. The folder is never left half written: a crash, a cancel or an error at
    any point leaves the You / Them transcript exactly as it was. ``progress`` and
    ``resume``: see name_the_call. Returns a PassResult; never raises."""
    folder = Path(folder)
    try:
        if not folder.is_dir():
            return PassResult(PassResult.NOTHING, R_NO_AUDIO)
        ask = should_cancel

        def should_cancel():
            # A meeting deleted while its names are worked out is not worth the rest of
            # the minutes (and its files would only be recreated by the writes).
            return bool((ask() if ask is not None else False) or not folder.is_dir())
        data = meeting_store.load_segments(folder)
        current = _saved_transcript(folder)
        entries = _pending_parts(data, current, speaker_map.current_labels(meeting_store.load_meta(folder)))
        if not entries:
            return PassResult(PassResult.NOTHING)
        used, parts, quiet, rooms = [], [], set(), 0
        for e in entries:
            mic = _quiet_call(folder, e)
            path = mic or _call_sound_path(folder, e)
            if path is None:
                logger.info("Speaker names: the call's sound of %s is not saved, skipped", e.get("audio"))
                continue
            room = mic is not None or e.get("kind") == "room"
            if mic is not None:
                quiet.add(len(used))
                logger.info("Speaker names: the call of %s stayed silent - the room on the microphone is told "
                            "apart", e.get("audio"))
            rooms += int(room)
            used.append(e)
            parts.append(CallPart(
                [{"start": s.get("s", 0.0), "end": s.get("e", 0.0), "text": s.get("t", ""),
                  "source": speaker_labels.SRC_THEM if room else s.get("src")}
                 for s in e["segments"] if isinstance(s, dict)],
                _call_sound_loader(path, e.get("kind")), e.get("seconds") or 0.0, key=e.get("audio")))
        if not parts:
            return PassResult(PassResult.NOTHING, R_NO_AUDIO)

        kept = meeting_store.keep_before_speakers(folder, current)
        out = name_the_call(parts, privacy=privacy, status=status, should_cancel=should_cancel,
                            names=names, diarizer=diarizer, progress=progress, resume=resume,
                            call_name=call_name, engine=voice_prints.ENGINE_WINDOWS if rooms else None)
        try:
            result = _finish_pass(folder, data, used, out, quiet)
        except Exception as e:
            # The backup stays (the run did not end); the transcript is only ever replaced whole.
            logger.warning("Finishing the speaker pass of %s failed: %s", folder.name, e, exc_info=True)
            return PassResult(PassResult.FAILED, R_ERROR, notice_for(R_ERROR))
        if kept:
            meeting_store.drop_before_speakers(folder)
        return result
    except Exception as e:
        logger.warning("The speaker pass of %s failed: %s", folder.name, e, exc_info=True)
        return PassResult(PassResult.FAILED, R_ERROR, notice_for(R_ERROR))
