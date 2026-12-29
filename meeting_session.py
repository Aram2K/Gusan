"""The meeting recorder without widgets (Gusan 2.0).

One MeetingSession records one meeting at a time through the app's shared
AudioRecorder: start -> (pause / resume) -> stop -> save the recording ->
transcript -> speaker labels -> notes. It was moved out of the 1.x
MeetingsWindow method by method (that window is retired); the Meetings page,
Live Assistant and the calendar reminder all drive this one object, so a
recording keeps going whatever window is open or closed.

Integration notes for Wave 4
============================
Status: DONE - AppController builds app.meeting_session in __init__ (before
every window); _is_meeting_busy / _idle_sweep / _calendar_busy read
session.is_busy (a pause counts as busy, so dictation stays locked out and
Whisper is never swept); toggle_live_assist / show_live_assist feed the card
from sig_chunk / sig_summary (the replay-on-open reads state,
_meeting_title, _meeting_attendees, _live_text, _live_summary_text);
ui/live_assist.py Start/Stop call session.start(source="live_assist") /
stop() and read session.meeting_dir; Settings › Privacy keeps the active
meeting through history_actions.active_meeting_dir; meeting_language /
meeting_notes_model (not user-scoped; "managed" is reset to "" when Pro
lapses) / meeting_consent_reminder are in main.DEFAULT; show_meeting / the
tray / IPC "show_meeting" open the Meetings page.

Owning the session
  * ``get_session(app)`` returns ``app.meeting_session``, creating it on
    first use when an app without one (a test double) asks. AppController
    builds it in __init__ right after the recorder, on the GUI thread. It
    needs from the app: ``recorder``, ``cfg``, ``save_config`` (or
    ``set_setting``), ``track``, ``is_pro``, ``_resolve_action_engine``,
    ``release_models_after_session``, ``prewarm_speech_model``,
    ``force_stop_dictation``, ``is_rec``, ``_file_job_running``,
    ``live_assist``, ``show_tray_hint`` - all read with getattr.
Pages call
  * Start card / calendar: Pro gate (``app._pro_upsell("Meeting recording")``)
    -> ``ui.recording_prompts.ensure_recording_consent(parent, app)`` ->
    ``ok, code, msg =
    session.start(title, attendees, audio_mode, language, notes_engine,
    source="page"|"calendar", calendar_event_id=...)``. Codes:
    consent_needed, busy, no_recorder, file_job, folder, device (show ``msg``).
    Defaults: title "Meeting · Tue 14:30" (``default_title()``), audio mode
    from cfg ``meeting_audio_mode``, language from cfg ``meeting_language``
    (else the recorder's global ``language``), notes engine from cfg
    ``meeting_notes_model`` (in main.DEFAULT as ""; then ``action_model``,
    and a Pro/local default when that is rule-based).
  * Live view: ``state_changed(phase)`` (idle / recording / paused /
    processing / done / failed), ``elapsed_sec()`` for the timer (pauses
    excluded), ``levels(mic, call)`` 0..1 for the two meters (call is 0 in
    microphone-only mode), ``chunk_text(piece)`` + ``live_sentences()`` for
    the live transcript, or ``live_line(piece, who)`` with who "You" / "Them"
    / "" (a loudness hint, only in mic + system sound mode), ``recap(md)`` for
    "So far", ``status(text)`` while processing ("Writing notes…"),
    ``pause()`` / ``resume()``, ``stop(user_notes)``, ``abort()``.
    My notes: ``my_notes`` (prefill - a continued meeting has earlier ones),
    ``update_my_notes(text)`` while typing (saved to my_notes.md, debounced),
    ``stop(text)`` saves the final text.
  * Notes view: ``finished(folder, notes, error)``; error "" = notes ready.
    With an error and a transcript the phase is "failed" and
    ``retry_notes(engine)`` rewrites them; ``retry_notes(engine,
    folder=...)`` rewrites any saved meeting (the "⋯ Rewrite notes"), never
    while recording/processing. ``continue_meeting(folder)`` (Pro) records
    more into it. ``notices()`` / meta "notices" go above the notes; meta
    "notes_engine_label" is the "Written by …" line.
  * ``error(code, message)`` is emitted for every refused start (also returned)
    and when processing fails (code "notes" with the transcript kept,
    "empty" when nothing was captured) - for a toast on whatever page is open.
    After "empty" the phase stays "failed" (``last_error`` set, not busy)
    until the page calls ``reset()`` or the next ``start()``.
Telemetry: unchanged event names (meeting_recording_started/_failed,
meeting_notes_completed/_failed). Pause/resume send nothing - a new event
needs telemetry.ALLOWED_EVENTS + the server allow-list (founder deploy).
Config: start() may write ``meeting_audio_mode`` (only to heal a mode this
system can't capture, as 1.9 did); retry_notes(persist=True) writes
``action_model`` (nothing calls it that way since the 1.x window retired).
Nothing else is written. ``meeting_language`` and ``meeting_notes_model`` are
in main.DEFAULT (default "" = the global ``language`` / ``action_model``) as
plain set_setting keys.
Recorder (main.py AudioRecorder, already done in Wave 2 - nothing else in
main.py changed): ``set_paused(bool)`` / ``paused`` (the record thread keeps
draining the streams, keeps nothing, cuts the pending speech as one chunk at
Pause; still ONE segment, so one transcribe() + one speaker pass and the
2-hour cap work), ``on_source_levels(mic_rms, call_rms)`` (meetings only,
measured before the mix, nothing while paused, one 0, 0 when a system-sound-
only loopback goes silent; None for dictation) and ``chunk_source_energy(idx)``
(mic + system sound only). start_recording() clears ``paused``.
Library side effects to know about:
  * meta.json is now written at Start (title, people, ``started``,
    ``source``), so a meeting the app never finished stays listed.
  * The "engine isn't set up" banner is no longer written into notes.md; it
    is meta ``notices`` / ``notes_notice``, shown above the notes by the
    Meetings page's notes view.
  * meeting_store.update_meta is the only meta writer (read-merge-atomic);
    pages use set_title / mark_seen / meeting_status / search /
    list_live_sessions / save_my_notes.
Quitting mid-meeting (Wave 5 review)
  * ``save_for_quit()`` (AppController quit_app after the user said Quit, and
    a Windows log-off / shutdown without asking): a recording stops and is
    saved the way Stop saves first - My notes, the WAV, the transcript so far
    (the live pieces; QUIT_NOTICE says the last seconds may be missing) - and
    meta ``notes_pending`` marks the notes as not written yet; notes being
    written get the mark too once the recording is on disk.
  * The next launch writes them: AppController._write_pending_notes (+20 s)
    -> ``pending_notes_folders()`` -> ``write_pending_notes(folder)`` - the
    meeting's first notes (history entry, unseen, "Notes ready"). The notes
    view says "Notes not written yet · Write notes" until then. Any finished
    processing run removes the mark.
  * ``holds_recorder``: recording, or transcribing a recording. Notes written
    from a saved transcript (Retry, Rewrite, pending) don't use the recorder,
    so dictation stays available meanwhile (main.py _on_hotkey).
Ask about this meeting
  * ``transcript_saved(folder)`` is emitted by the Stop's worker once the FINAL transcript.txt (the
    You / Them labels in it) and segments.json are on disk, a little before the notes are written (and by the
    finishing of an interrupted meeting after its transcript.txt). The Meetings page reads the open meeting
    again on it, and the meeting's chat (meeting_chat.py, ui/pages/meeting_chat_ui.py) can answer from then
    on. ``transcript_final(folder)`` is False until that moment for the meeting a run is writing (the plain
    transcript.txt that lands earlier has no labels). The chat uses the notes' engine:
    ``effective_notes_engine`` / ``notes_engine`` are the one rule for it.
Who said what (Gusan 2.0.1)
  * A mic + system sound meeting keeps the two sources as separate tracks
    (recorder.get_full_audio_tracks()); Stop saves them next to the recording as
    audio_partN_mic.wav / audio_partN_system.wav. The speaker pass
    (meeting_speakers.build_transcript) labels each segment by source - the
    microphone is "You" - and diarizes only the call's sound into Speaker 1..N.
    It never ends silently: a failure leaves the plain transcript, one log line
    and a notice (meta ``notices``) with the way to try again.
  * Notes first, speaker names after. Telling the call's people apart is the slow
    part (minutes on a slow computer), so at Stop a mic + system sound meeting - and
    one recorded from the system sound only - does just the fast half: the recording
    is read again with timestamps and each segment is labelled by source ("You" /
    "Them", energy based). transcript.txt gets those lines, segments.json keeps the
    segments (meeting_store.load_segments), the notes are written from it AT ONCE and
    ``finished`` is emitted: the session is idle, another one can start. Then
    ``_followup`` (speaker_followup.SpeakerFollowUp) runs meeting_speakers.
    refine_meeting in the background: "Them" -> "Speaker 1..N" from the saved segments
    and the call's saved sound, no second reading, transcript.txt replaced in one
    atomic step (the old one kept as transcript.before_speakers.txt until then). The people
    are told apart by ONE VOICE PRINT PER STRETCH of the call's speech (voice_prints.py,
    diarization.embed_spans): about two minutes for a 55 minute call where the sliding-window
    diarizer needed three quarters of an hour. It runs only while the session is idle (no
    recording, no Stop, no Rewrite notes, no Identify speakers) and no dictation / Audio to text
    job is active (``_speaker_pass_blocker`` names what it waits for: "recording", "notes",
    "dictation", "file"; looked at every 2 s), stops at once when one starts and goes on from
    the voice prints it had when free (an interruption that got nowhere counts, at most 5 times
    per queued job - one after a try that made progress does not - then the page keeps offering
    Identify speakers, and the next one goes on from the prints kept), is ended by Cancel
    (cancel_speaker_followup), by quitting
    (shutdown_speaker_followup) and by the meeting being deleted (stop_speaker_pass waits until
    it has let go of the folder; refine_meeting also stops by itself when the folder is gone), and
    never starts by itself at launch - only a meeting that just finished queues itself (a launch
    that finds one still on You / Them offers Identify speakers on the page).
    Progress is read by polling: ``speakers_state(folder)`` ("" / "waiting" / "running"),
    ``speakers_progress(folder)`` (what it waits for, the stage, a real percentage, the time
    left, "stopping" after Cancel) and, once it ended, ``speakers_result(folder)`` (the one line
    for the page: "Found 2 speakers on the call." ...); the ``speakers_changed(folder)`` signal
    says that something started or ended. The notes are NOT written again afterwards
    (Rewrite notes does that). A microphone-only meeting (default_mic) and a mic +
    system sound meeting without its tracks keep the one slow pass at Stop.
  * ``identify_speakers(folder)`` adds the labels to any saved meeting that has a
    recording (progress in ``status``, ``cancel_identify()``, ``identifying`` /
    ``busy_label`` for the banner; transcript.txt is replaced atomically, the old
    text kept as transcript.before_speakers.txt until it is). It ends through
    ``finished(folder, its notes, "")`` and ``last_run_speakers`` (so the app says
    nothing about notes); a run that could not label also emits
    ``error("speakers", why)``. A recording that ends before the transcript does
    (past the ~2-hour cap, or a part's sound not saved - meta
    ``recording_cut_short``, written at Stop) is refused: the new transcript would
    stop where the recording does. A meeting the background pass can still work on from its
    saved segments (meeting_speakers.refinable) is not read again at all: Identify speakers
    queues that same pass in front of the others (no refusal while a dictation runs - it
    waits and says so).
  * An interrupted meeting (recording saved, no transcript.txt - only live pieces)
    is finished by retry_notes(folder=...) / write_pending_notes: the recording is
    read again, labelled and saved as transcript.txt, then the notes are written
    from it. While a dictation or a file job holds the speech model the notes
    come from the live pieces, as before.
  * A long stretch without any sound from either source is a notice (meta
    ``notices``) and, while recording, one tray hint (``_watch_sound``).
What transcribes a session (Gusan 2.0.1)
  * A session started from the Live Assistant (source "live_assist") transcribes with ITS OWN
    pick - cfg ``live_assist_speech_model``, engine_choice.live_speech_session: Automatic (=
    Dictation's, but Gusan Cloud for a call in Armenian when allowed), a Whisper model, Gusan
    Cloud (Flash / "Best accuracy" = Gemini 2.5 Pro) or your own Google key - handed to the
    recorder as start_recording(speech=...). Meetings and the calendar keep Dictation's.
  * DECISION - the final re-read. AudioRecorder.transcribe_segments is ALWAYS local Whisper,
    whatever engine made the live pieces, and the labelled transcript it produces REPLACES the
    plain one. So a cloud session (any live_assist session whose recorder backend is a cloud
    one) is NOT read again: its live pieces carry their own start/end on the retained
    recording (AudioRecorder.piece_segments) and become the segments - the cloud's words
    stay, the You / Them labels and later the speaker names are worked out on them (a piece
    is the finest grain: no word times are asked of Gemini). A piece that failed stays missing
    (the transcript says so); a model on this computer is read again as before, with the
    session's own Whisper model. Meetings with a cloud Dictation backend are NOT changed by
    this - EXCEPT in a language local Whisper is poor at (Armenian): there the re-read would replace
    good words (the cloud's, or the Armenian model's) with Whisper's much worse text, so a Meetings or
    calendar session in such a language keeps its words exactly like a Live Assistant one. For any
    other language its re-read still replaces them - see _reread_plan.
  * LATER STEPS. A session whose words came from a cloud engine (the recorder's backend, or any
    piece the cloud answered) carries meta ``transcribed_with: "cloud"`` - written when it
    starts, so a session the app never finishes has it too. Nothing afterwards may read its
    recording again with local Whisper (that replaces the words): Identify speakers only tells
    the people on the call apart from the segments kept at Stop (meeting_speakers.refine_meeting)
    and otherwise says the words were left as they are; finishing an interrupted session keeps
    its live pieces as the transcript; the Transcript tab doesn't suggest a re-read for one.
Richer notes
  * The notes scale with the meeting (notes_prompt.plan_for, from the words of what the engine is
    given): a few sentences for a short one; a longer one gets a two-paragraph Summary and a
    "## Discussion" LAST (### Topic headings, a few bullets each); Key decisions, Action items and
    Open questions keep their places. They are always streamed (actions._notes_from_stream), so a long
    meeting's notes never meet a whole-answer wait; an answer the engine cut off at its limit is
    trimmed to its last whole line, kept, and said above the notes (``NOTES_CUT_NOTICE`` in meta
    ``notes_notice``, never inside notes.md) - or, cut inside the Summary, is an error with "Write notes
    again". _summarize_and_finish saves rich_text.clean_notes(notes): every action item in one shape
    ('Owner: Them' / 'Owner: , Due: ' never survive, "You" becomes the profile first name), no empty
    section. _notes_input tells an AI engine who "You" is (the profile name, never an email's front).
People from the screen (people_from_screen.py)
  * The Live Assistant card reads the names of the people on the call off its own screenshot (Screen on) and hands
    them to ``add_screen_people(names)`` (GUI thread): they join the meeting's people - the invite's names first,
    nobody twice by first name, never the user, never a name the user took off - and are written to meta at once
    (attendees, attendees_list, attendees_screen), so the notes header, the live answers, "Ask about this meeting"
    and a meeting finished after a crash all have them. ``people_changed`` says so; the card is told too
    (``set_attendees``). ``forget_person(name)`` is the People card's remove: it also keeps the name in meta
    ``attendees_removed`` (a continued meeting reads it back, and so does a rewrite).
  * The speaker pass names the one voice it finds on the call after the one other person the meeting has, when the
    screen is where that name came from (``_call_name``, people_from_screen.lone_other): "Speaker 1" becomes that
    name; with two or more other names, or a name only typed in or on an invite, nothing is guessed and the labels
    stay as they were.
Speaker ids and names (Gusan 2.1.11, speaker_map.py)
  * Every label of transcript.txt stands for an id ("you", "them", "s1".."sN"); meta keeps the names
    (``speaker_names``, ``speaker_name_by``: "user" / "screen" / "calendar" / "auto"). Every speaker step writes its
    blocks from the ids and the names (``_named_texts`` -> speaker_map.settle: Stop, an interrupted meeting, Identify
    speakers; the background pass in meeting_speakers._finish_pass) and never overwrites a name the person set; the
    segments in segments.json carry their id ("spk") and each part its block with the canonical labels ("canon").
  * ``rename_speaker(folder, id, name)`` is the People card's rename (refused while this very meeting is recorded or
    written); the notes are not rewritten by it - the page offers "Update notes with these names" (meta
    ``speaker_names_changed``, cleared by the next notes written).
"""
import importlib.util
import json
import logging
import math
import os
import re
import sys
import threading
import time
import types
from pathlib import Path

import actions
import diarization
import invite_context
import meeting_speakers
import meeting_store
import meeting_titles
import people_from_screen
import rich_text
import speaker_followup
import speaker_map
import speech_langs
import storage
import telemetry
from app_info import APP_VERSION

logger = logging.getLogger("transcribe")

STATE_IDLE = "idle"
STATE_RECORDING = "recording"
STATE_PROCESSING = "processing"
STATE_DONE = "done"
PHASE_PAUSED = "paused"
PHASE_FAILED = "failed"

AUDIO_MODES = ("smart_meeting", "default_mic", "system_only")
SOURCES = ("page", "live_assist", "calendar", "classic")

# _reread_plan's answer for a cloud session that can't be labelled: keep its plain transcript.
_KEEP_PLAIN = object()
# The recorder backends that are a cloud engine (a take on one has the cloud's words).
_CLOUD_BACKENDS = ("managed", "google", "mistral")
# meta.json "transcribed_with": a Live Assistant session whose words came from a cloud engine.
TRANSCRIBED_CLOUD = "cloud"
# What the live transcript shows for a stretch the cloud could not transcribe in a language local
# Whisper is poor at (Armenian): never stored as words - the final transcript has nothing there.
GAP_MARK = "[...]"

# Refusal codes of start() / continue_meeting() (also emitted as error(code, msg)).
ERR_CONSENT = "consent_needed"
ERR_BUSY = "busy"
ERR_NO_RECORDER = "no_recorder"
ERR_FILE_JOB = "file_job"
ERR_FOLDER = "folder"
ERR_DEVICE = "device"
# Processing failures (error signal only; finished carries the message too).
ERR_NOTES = "notes"
ERR_EMPTY = "empty"
# identify_speakers(): refused (no recording to read; a recording that ends before
# the transcript does) / ended without labels.
ERR_NO_AUDIO = "no_audio"
ERR_CUT_SHORT = "recording_cut_short"
ERR_SPEAKERS = "speakers"

RECAP_INTERVAL = 20.0      # seconds between "So far" updates...
RECAP_MIN_GROWTH = 160     # ...once this much NEW text arrived
RECAP_PART_CHARS = 6000    # a long talk is noted down in parts of this size (about 7 minutes), each part once;
RECAP_LATEST_CHARS = 8000  # the recap is written from those notes and the latest talk, never longer than this
SPEAKER_SHARE = 0.8        # one side's share of a chunk's energy to label it

# meta.json: the app quit (or Windows logged off) before this meeting's notes
# were written. The recording and transcript are saved; the next launch writes
# the notes (AppController._write_pending_notes), and until then the notes view
# says "Notes not written yet · Write notes". Any processing run removes it.
META_NOTES_PENDING = "notes_pending"
QUIT_NOTICE = ("Gusan was closed during this meeting, so the transcript may miss its last "
               "few seconds. The recording has everything.")
QUIT_CHUNK_WAIT = 3.0      # s: pieces being transcribed at Quit may still land
# An interrupted meeting finished from its saved recording (see _recover_then_notes).
RECOVERED_NOTICE = ("Gusan was closed before this meeting was finished, so the transcript was "
                    "rebuilt from the saved recording.")
# The AI stopped writing at its limit: the notes are kept up to their last whole line (actions.CutShort).
# How long the notes wait for the meeting's new name (one short call); a slower engine still saves it, a moment later.
TITLE_WAIT_S = 8.0

NOTES_CUT_NOTICE = ("The notes stopped early, so the last topic may be missing. "
                    "Write them again from \u22ef \u203a Rewrite notes.")
# ...and when it stopped before the Discussion, so that the rest of the notes (not one topic) is what is missing.
NOTES_CUT_EARLY_NOTICE = ("The notes stopped early, so the end of them is missing. "
                          "Write them again from ⋯ › Rewrite notes.")
# The same for a Live Assistant session whose words came from a cloud engine: the recording is NOT
# read again (that would replace them with this computer's much worse text, see _reread_plan).
RECOVERED_CLOUD_NOTICE = ("Gusan was closed before this meeting was finished, so the transcript is "
                          "what was heard live. The recording wasn't read again, so it has no "
                          "speaker labels.")
# Identify speakers on a meeting whose words came from a cloud engine, with nothing left to name.
CLOUD_WORDS_KEPT = ("This meeting was transcribed in the cloud. Reading the recording again on this "
                    "computer would replace those words, so they were left as they are.")
# A device that stopped delivering sound: a tray hint from this long on (seconds).
QUIET_HINT_SEC = 180.0
# Only the call silent (the microphone hears someone): a hint from this long on, once a meeting.
CALL_QUIET_HINT_SEC = 180.0
# Every full hour of recording: "Still recording · 1 h" (main.AppController.show_still_recording).
HOUR_S = 3600.0
# What the meeting says when its devices change (audio_follow, AudioRecorder.device_events):
# kind -> (title with {name}, line, icon).
DEVICE_NOTICES = {
    "mic": ("Switched to {name}", "Your microphone for this meeting", "mic"),
    "call": ("Switched to {name}", "The call's sound for this meeting", "speaker"),
    "mic_lost": ("Microphone disconnected", "Recording goes on. Connect a microphone to be heard again.", "mic"),
    "call_lost": ("The call's sound stopped", "Recording goes on. Gusan follows your next speakers or headphones.",
                  "speaker"),
}
CALL_QUIET_NOTICE = ("No sound from the call",
                     "It may be playing on another device. Make it the default output in sound settings.",
                     "speaker")

_SIGNALS = (
    # name, Qt argument types
    ("state_changed", (str,)),
    ("chunk_text", (str,)),
    ("live_line", (str, str)),
    ("recap", (str,)),
    ("status", (str,)),
    ("levels", (float, float)),
    ("finished", (str, str, str)),
    ("error", (str, str)),
    # The background speaker pass of a meeting folder queued / started / ended (any thread).
    ("speakers_changed", (str,)),
    # A Stop's final transcript.txt (the You / Them labels in it) is on disk, before the notes: the
    # meeting open on the Meetings page reads it again, and its chat can answer (any thread).
    ("transcript_saved", (str,)),
    # The meeting's people changed while it is recorded: names read off the call's screen joined them, or the user
    # took one off (GUI thread).
    ("people_changed", ()),
    # 1.9 names, read by main.py / Live Assistant: emitted from worker threads.
    ("sig_chunk", (str,)),
    ("sig_summary", (str,)),
    ("sig_status", (str,)),
    # The sentence being said so far + who (the live stream's partial words; GUI thread) - live captions
    # (captions.py) show it word by word; the live view keeps showing finished sentences only.
    ("live_partial", (str, str)),
    # Every finished piece (text, who, language; GUI thread), shown or not on the live view: live captions on Best
    # accuracy / a model on this computer take these (captions_realtime False).
    ("caption_piece", (str, str, str)),
    # Every sentence the live stream finished (text, who, its language; GUI thread) - live captions on Fast.
    ("caption_line", (str, str, str)),
    # The conversation in the caption language (meeting_translation.py): a line of the live transcript got its
    # translation (its index in live_lines(), the text; GUI thread); a meeting folder's saved transcript did
    # (translation.json was written; any thread).
    ("line_translated", (int, str)),
    ("translation_saved", (str,)),
    # internal: a translated live line (index, language, text), worker -> GUI thread.
    ("_line_tr", (int, str, str)),
    # internal: a transcribed piece + speaker hint, worker -> GUI thread.
    ("_piece", (str, str)),
    # internal: the live stream's partial words + speaker hint, stream thread -> GUI thread.
    ("_partial", (str, str)),
    # internal: a finished piece for the captions, worker -> GUI thread.
    ("_cap_piece", (str, str, str)),
    # internal: a live sentence for the captions, stream thread -> GUI thread.
    ("_cap_line", (str, str, str)),
)


# ── pure helpers ─────────────────────────────────────────────────────────────

def _main_attr(name, default=None):
    """An attribute of the already-loaded main.py, never importing it (the app
    runs it as __main__; ``import main`` would build a second copy)."""
    for key in ("main", "__main__"):
        mod = sys.modules.get(key)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return default


def has_loopback():
    """True when this system can capture system sound (WASAPI loopback via
    pyaudiowpatch, Windows)."""
    flag = _main_attr("HAS_LOOPBACK")
    if flag is not None:
        return bool(flag)
    try:
        return importlib.util.find_spec("pyaudiowpatch") is not None
    except (ImportError, ValueError):
        return False


def available_audio_modes(loopback=None):
    """The "Record from" choices this system can capture, best first."""
    loopback = has_loopback() if loopback is None else loopback
    return AUDIO_MODES if loopback else ("default_mic",)


def resolve_audio_mode(saved, requested=None, loopback=None):
    """(mode for this session, healed saved mode). A saved mode this system
    can't capture heals to the best one it can; ``requested`` (Live Assistant
    asks for both sides) wins when capturable, without changing the saved one."""
    valid = available_audio_modes(loopback)
    healed = saved if saved in valid else valid[0]
    mode = requested if requested in valid else healed
    return mode, healed


def _file_job_message():
    """Why a meeting can't start during a file job - Audio to text's own copy
    (file_jobs.BUSY_FOR_MEETING), so both say the same."""
    try:
        from file_jobs import BUSY_FOR_MEETING
        return BUSY_FOR_MEETING
    except Exception:
        return ("A file is being converted right now. Wait for it to finish, or cancel "
                "it on the Audio to text page. Meetings use the same speech model.")


def default_title(now=None):
    """The start card's title when the user typed none: "Meeting · Tue 14:30"."""
    t = time.localtime(now if now is not None else time.time())
    return "Meeting · " + time.strftime("%a %H:%M", t)


def meter_level(rms):
    """A mic/call RMS (0..1 float audio) as a 0..1 meter value on a dB scale:
    -60 dB and below is empty, -10 dB and above is full."""
    try:
        rms = float(rms)
    except (TypeError, ValueError):
        return 0.0
    if not rms > 0.0:
        return 0.0
    db = 20.0 * math.log10(rms)
    return max(0.0, min(1.0, (db + 60.0) / 50.0))


def speaker_hint(energies, share=SPEAKER_SHARE):
    """"You" when the mic carried at least ``share`` of a chunk's energy,
    "Them" when the call did, else "" (both talked, or too quiet). A loudness
    hint only - the real speaker labels come from diarization after Stop."""
    if not energies:
        return ""
    try:
        mic, call = (float(x) for x in energies)
    except (TypeError, ValueError):
        return ""
    total = mic + call
    if not total > 1e-6:
        return ""
    if mic / total >= share:
        return "You"
    if call / total >= share:
        return "Them"
    return ""


def split_sentences(text):
    """The live transcript as one sentence per line (Whisper pieces split
    mid-sentence; re-flowing them reads better)."""
    return [s for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s]


def engine_label(engine, cfg=None):
    """Plain "who wrote the notes" text for an engine id (meta
    notes_engine_label; the page prefixes "Written by"). ``cfg`` (the notes pass it): Gusan Cloud is named
    by the model that writes NOTES for the AI writer picked in Settings (engine_choice.cloud_notes_model)."""
    local = {"qwen_tiny": "Qwen 1.5B", "qwen_3b": "Qwen 3B", "qwen_7b": "Qwen 7B",
             "gemma_2b": "Gemma 2 2B"}
    if engine == actions.API_MANAGED_ID:
        try:
            if cfg is not None:
                import engine_choice
                model = engine_choice.cloud_notes_model(cfg)
            else:
                import hardware
                model = hardware.CLOUD_WRITER_MODEL
        except Exception:
            model = "Mistral Small"
        return "Gusan Cloud · " + model
    if engine == actions.RULE_BASED_ID:
        return "Built-in formatter"
    if engine in local:
        return "This computer · " + local[engine]
    info = actions.ACTION_MODELS.get(engine) or {}
    if info.get("kind") == "local_llm":
        return "This computer · " + str(info.get("label") or engine)
    if info.get("kind") == "cloud":
        return str(info.get("label") or engine) + " · your key"
    return str(engine or "")


def pending_notes_folders():
    """Meetings whose notes a Quit left for later (meta notes_pending), newest
    first. Disk work: call it on a worker."""
    out = []
    try:
        folders = [p for p in meeting_store.meetings_dir().iterdir() if p.is_dir()]
    except Exception:
        return out
    for folder in sorted(folders, key=lambda p: p.name, reverse=True):
        if meeting_store.load_meta(folder).get(META_NOTES_PENDING):
            out.append(str(folder))
    return out


def recover_interrupted(skip=()):
    """Startup, on a worker: a meeting part the app never finished (closed by force, a crash, a restart
    mid-call) is still on disk as it was written while recorded (meeting_spool). It becomes the
    meeting's recording (audio_partN.wav and its two tracks), and the meeting's notes are queued like
    the ones a Quit leaves (meta notes_pending -> AppController._write_pending_notes ->
    write_pending_notes): a NEW meeting has no transcript.txt, so its recording is read again, labelled
    and its notes written (_recover_then_notes); a continued one gets the lost part's live words after
    its transcript. ``skip``: folders in use. Returns the folders recovered."""
    import meeting_spool
    skip = {os.path.normcase(os.path.abspath(str(s))) for s in skip if s}
    out = []
    try:
        folders = [p for p in meeting_store.meetings_dir().iterdir() if p.is_dir()]
    except Exception:
        return out
    for folder in sorted(folders):
        if os.path.normcase(os.path.abspath(str(folder))) in skip or meeting_spool.is_active(folder):
            continue
        parts = meeting_spool.leftover_parts(folder)
        if not parts:
            continue
        discarded = (folder / meeting_store.DISCARDED_CHUNKS).exists()
        recovered = []
        for part in parts:
            info = meeting_spool.load_info(part)
            before = meeting_spool.wav_frames(part) if part.is_file() else -1
            path = meeting_spool.recover_part(part, keep_existing=True)
            if path is None:
                continue
            if discarded:
                logger.info("A discarded meeting's part was left on disk: removed (%s)", folder.name)
                try:
                    if before < 0:
                        path.unlink()
                        for kind in meeting_store.TRACK_KINDS:
                            meeting_store.track_path(path, kind).unlink(missing_ok=True)
                except OSError:
                    pass
                continue
            if before < 0 or meeting_spool.wav_frames(path) > before:
                recovered.append((path, info))
        if recovered:
            try:
                _mark_recovered(folder, recovered)
                out.append(str(folder))
            except Exception:
                logger.warning("Recovering the meeting in %s failed", folder.name, exc_info=True)
    return out


def _mark_recovered(folder, recovered):
    """Meta (and, for a continued meeting, its transcript) of a meeting whose lost part was recovered."""
    import meeting_spool
    meta = meeting_store.load_meta(folder)
    seconds = sum(s or 0 for s in meeting_store.part_seconds([p for p, _info in recovered]))
    prior = max(int((info or {}).get("prior_sec") or 0) for _p, info in recovered)
    fields = {META_NOTES_PENDING: True, "seen": False, "duration_sec": prior + int(round(seconds))}
    if meeting_store.has_transcript_file(folder):
        # A continued meeting: its transcript, then what was said live in the part that was lost.
        live = " ".join(str(r.get("t") or "").strip() for p, _info in recovered
                        for r in meeting_spool.load_pieces(p)).strip()
        if live:
            old = meeting_store.load_transcript(folder).strip()
            try:
                stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(recovered[0][0].stat().st_mtime))
            except OSError:
                stamp = time.strftime("%Y-%m-%d %H:%M")
            meeting_store.write_transcript(folder, "%s\n\n— Resumed %s —\n\n%s" % (old, stamp, live))
        notices = [str(n) for n in (meta.get("notices") or []) if n] if isinstance(meta.get("notices"), list) else []
        if QUIT_NOTICE not in notices:
            notices.append(QUIT_NOTICE)
        fields["notices"] = notices
    meeting_store.update_meta(folder, **fields)
    logger.info("Recovered an interrupted meeting (%s, %.0f s); its notes are written next", folder.name, seconds)


def default_engine(pro, downloaded=None):
    """Notes engine to use when none is chosen (the saved one is rule-based):
    Gusan Cloud for Pro, else a local model that is actually downloaded, else
    Gusan Cloud (which then degrades with a notice) - never a default that
    would go straight to the built-in formatter. ``downloaded``: model id -> bool
    (default: what is on disk)."""
    try:
        if pro:
            return actions.API_MANAGED_ID
        import local_llm
        check = downloaded or local_llm.model_downloaded
        for mid in local_llm.MODEL_CATALOG:
            if check(mid):
                return mid
    except Exception:
        pass
    return actions.API_MANAGED_ID


def default_engine_id(app):
    """default_engine for an app (its plan is asked: Pro runs on Gusan Cloud)."""
    try:
        pro = app is not None and bool(app.is_pro())
    except Exception:
        return actions.API_MANAGED_ID
    return default_engine(pro)


def notes_engine(cfg, pro, override=None, downloaded=None):
    """The engine id the notes are written with, before the Pro routing: this meeting's ``override`` (the start
    card's pick), else None = the saved ``action_model`` - except the built-in formatter, which is never picked
    for meeting notes (default_engine then). The one rule the notes and "Ask about this meeting" share."""
    if override:
        return override
    saved = actions.normalize_action_model((cfg or {}).get("action_model"))
    if saved == actions.RULE_BASED_ID:
        return default_engine(pro, downloaded)
    return None


def effective_notes_engine(app, override=None):
    """notes_engine for an app (its settings and plan)."""
    if override:
        return override
    saved = actions.normalize_action_model((getattr(app, "cfg", None) or {}).get("action_model"))
    if saved == actions.RULE_BASED_ID:
        return default_engine_id(app)
    return None


class _PySignal:
    """A Qt-like signal for the Qt-free engine: connect/disconnect/emit, slots
    run synchronously on the emitting thread."""

    def __init__(self):
        self._slots = []

    def connect(self, slot):
        self._slots.append(slot)

    def disconnect(self, slot=None):
        if slot is None:
            self._slots.clear()
        else:
            self._slots = [s for s in self._slots if s != slot]

    def emit(self, *args):
        for slot in list(self._slots):
            slot(*args)


# ── the engine ───────────────────────────────────────────────────────────────

class MeetingCore:
    """Everything the session does, without Qt. Subclasses provide the signals
    (``_make_signals``) and timers. No ``__init__`` on purpose: PySide6 calls
    a mixin's __init__ from QObject.__init__; ``_setup(app)`` runs instead."""

    STATE_IDLE = STATE_IDLE
    STATE_RECORDING = STATE_RECORDING
    STATE_PROCESSING = STATE_PROCESSING
    STATE_DONE = STATE_DONE

    # ── construction ──
    def _setup(self, app=None):
        self.app = app
        self.state = STATE_IDLE
        self.paused = False
        self._failed = False
        self.last_error = ""
        self._last_phase = STATE_IDLE
        self._chunks = []
        self._chunks_lock = threading.Lock()
        self._record_started_at = None
        self._record_stopped_at = None
        self._pause_started_at = None
        self._paused_total = 0.0
        self._meeting_dir = None
        # Resume-session state (set by start(resume_dir=...), cleared when the
        # notes land).
        self._resume_dir = None
        self._resume_prior = ""
        self._resume_prior_duration = 0
        self._chunks_path = None
        self._final_notes = ""
        # Were these notes the meeting's FIRST? True after a first run, notes a
        # Quit left for later and a Retry after a failure; False after a rewrite
        # of notes it had. Read by main's automatic Notion send, right after
        # `finished`. _had_notes: the meeting had notes before the current run.
        self.last_notes_new = False
        self._had_notes = False
        self._final_transcript = ""
        self._final_lang = ""
        self._meeting_title = ""
        self._meeting_attendees = ""
        # The people read off the call's screen (a part of the attendees: people_from_screen.py) and the names the
        # user took off the People card (never added again); both live in meta.json (attendees_screen /
        # attendees_removed) and are read back when a meeting is continued or its notes written again.
        self._screen_people = []
        self._people_removed = []
        self._summary_downgraded = False
        # Caveats about the transcript/recording itself (a part that couldn't
        # be transcribed, the recording cap) - kept across Retry.
        self._transcript_notices = []
        # The notes engine wasn't set up (built-in formatter used instead).
        self._notes_notice = ""
        self._live_text = ""
        self._live_lines = []
        # The conversation in the caption language (meeting_translation.py): the live lines' translations by
        # their index, the language they are in, the worker pool, and the folders whose saved transcript is
        # being translated.
        self._tr_lines = {}
        self._tr_language = ""
        self._translator = None
        self._tr_folders = set()
        self._live_summary_text = ""
        self._last_summary_at = 0.0
        self._summary_running = False
        self._summary_len_at_last = 0
        self._recap_parts = []                # [(where the part ends in the talk, its notes)], see _recap_text
        self._user_notes = ""
        self._my_notes_draft = ""
        self._my_notes_at_start = ""
        self._notes_engine = None
        self._session_audio_mode = ""
        self._session_language = None
        # A Live Assistant session's own speech engine - the recorder's ``speech=`` tuple
        # (None = like Dictation) - and whether the final labels were worked out on its live
        # pieces (a cloud session keeps its words) instead of a local re-read.
        self._session_speech = None
        self._labels_from_pieces = False
        self._source = "page"
        self._calendar_event_id = ""
        # The calendar invite's agenda (plain text, what the user saw and edited):
        # goes in front of the transcript when the AI notes are written, and to
        # the Live Assistant card. start() sets it for every new meeting.
        self._meeting_agenda = ""
        self._meeting_minutes = None
        self._rewrite_only = False
        # Processing that only writes notes from a saved transcript (Retry,
        # Rewrite, pending notes): the recorder isn't used (holds_recorder).
        self._notes_only = False
        # Worker milestones save_for_quit waits on / reads (any thread).
        self._segment_saved = threading.Event()
        self._transcript_saved = threading.Event()     # this run's transcript.txt
        # The folder whose FINAL transcript.txt (the one with the You / Them labels) this run still has to
        # write; "" when none. The plain one lands a little earlier (_save_plain_transcript_early), so the
        # file's mere existence says nothing: "Ask about this meeting" waits on transcript_final().
        self._transcript_pending = ""
        self._notes_saved = threading.Event()
        # Runs that work from a SAVED recording (nothing live to keep at Quit):
        # "Identify speakers" (_identify_only: labels, no notes) and finishing
        # an interrupted meeting (_recover_audio: transcript + labels, then
        # notes). last_run_speakers: the run that just finished was Identify
        # speakers (AppController then says nothing about notes).
        self._saved_audio_run = False
        self._identify_only = False
        self._recover_audio = False
        self._identify_error = ""
        self._cancel_run = threading.Event()
        self.last_run_speakers = False
        self._quiet_hinted = False
        self._speaker_names = None        # {diarization id: name} - a later step (screen names)
        self._saved_callbacks = None
        # Notes first, speaker names after: what Stop hands to the background pass.
        # _segment_part_path / _tracks_saved: this run's recording on disk (worker);
        # _sources_part: the part's segments.json entry (set by the fast speaker step);
        # _followup_folder: the meeting to queue once its notes are out (GUI thread).
        self._segment_part_path = None
        self._tracks_saved = False
        self._sources_part = None
        self._followup_folder = ""
        self._followup = speaker_followup.SpeakerFollowUp(
            is_busy=self._speaker_pass_blocker, run=self._run_speaker_pass,
            on_change=self._speakers_changed, spawn=lambda fn: self._spawn(fn))
        self._make_signals()
        self._piece.connect(self._on_piece)
        self._line_tr.connect(self._on_line_translated)
        self._partial.connect(self._on_partial_gui)
        self._cap_piece.connect(self._on_cap_piece_gui)
        self._cap_line.connect(self._on_cap_line_gui)
        self.sig_summary.connect(self._set_live_summary)
        self.sig_status.connect(self._forward_status)
        self.proc_signals.finished.connect(self._on_processing_finished)
        self.speakers_changed.connect(self._resync_after_speakers)

    def _make_signals(self):
        raise NotImplementedError

    # Hooks the Qt session implements with QTimers; the plain engine has none.
    def _start_timers(self):
        pass

    def _stop_timers(self):
        pass

    def _schedule_my_notes_save(self):
        self._flush_my_notes()

    def _spawn(self, target, *args):
        threading.Thread(target=target, args=args, daemon=True).start()

    # ── read-only views ──
    @property
    def meeting_dir(self):
        return self._meeting_dir

    @property
    def source(self):
        """Where this session was started from: page / live_assist / calendar / classic."""
        return self._source

    @property
    def phase(self):
        """idle / recording / paused / processing / done / failed."""
        if self.state == STATE_RECORDING:
            return PHASE_PAUSED if self.paused else STATE_RECORDING
        if self.state == STATE_PROCESSING:
            return STATE_PROCESSING
        if self._failed:
            return PHASE_FAILED
        return self.state

    @property
    def is_busy(self):
        """Recording (paused included) or processing: the session owns the
        shared recorder / speech model."""
        return self.state in (STATE_RECORDING, STATE_PROCESSING)

    @property
    def holds_recorder(self):
        """The shared recorder is this session's: recording (paused included)
        or turning a recording into its transcript. Writing notes from a saved
        transcript (Retry, Rewrite, notes left by a Quit) uses neither the
        microphone nor the speech model, so a dictation may run meanwhile."""
        if self.state == STATE_RECORDING:
            return True
        return self.state == STATE_PROCESSING and not self._notes_only

    def active_dir(self):
        """The folder being recorded or processed (never delete it), or None."""
        return self._meeting_dir if self.is_busy else None

    def transcript_final(self, folder):
        """False while a Stop (or the finishing of an interrupted meeting) has still to write ``folder``'s final
        transcript.txt - until then the file, if it is there, is the plain one without the speaker labels.
        True for every other meeting and once the run has written it (transcript_saved)."""
        pending = self._transcript_pending
        if not pending:
            return True
        try:
            return os.path.normcase(os.path.abspath(pending)) != os.path.normcase(os.path.abspath(str(folder)))
        except Exception:
            return str(pending) != str(folder)

    def _transcript_written(self):
        """Worker: this run's final transcript.txt (and the segments the names that come later need) is on disk."""
        folder = str(self._meeting_dir or "")
        self._transcript_pending = ""
        if folder:
            try:
                self.transcript_saved.emit(folder)
            except RuntimeError:
                pass                             # session already destroyed
            language = self.translation_language()
            if language:                         # captions were on in a language: the saved conversation too
                self.translate_meeting(folder, language)

    @property
    def identifying(self):
        """An Identify speakers run is working (cancel_identify stops it)."""
        return bool(self._identify_only and self.state == STATE_PROCESSING)

    @property
    def busy_label(self):
        """What the processing run is doing, for the notes view's banner."""
        if self._identify_only:
            return "Identifying speakers…"
        if self._saved_audio_run:
            return "Rebuilding the transcript and notes…"
        return "Writing notes…"

    @property
    def title(self):
        return self._meeting_title

    @property
    def attendees(self):
        return self._meeting_attendees

    @property
    def my_notes(self):
        return self._my_notes_draft

    @property
    def notes(self):
        return self._final_notes

    @property
    def transcript(self):
        return self._final_transcript

    def notices(self):
        """Caveats to show above the notes (never part of the notes text)."""
        out = list(self._transcript_notices or [])
        if self._notes_notice:
            out.append(self._notes_notice)
        return out

    def live_sentences(self):
        return split_sentences(self._live_text)

    def live_lines(self):
        """[(who, piece)] in arrival order; who is "You" / "Them" / ""."""
        return list(self._live_lines)

    def elapsed_sec(self, now=None):
        """Recorded time of this segment, pauses excluded."""
        start = self._record_started_at
        if not start:
            return 0.0
        now = time.time() if now is None else now
        end = self._record_stopped_at or (self._pause_started_at if self.paused else None) or now
        return max(0.0, end - start - self._paused_total)

    def snapshot(self):
        return {
            "phase": self.phase, "folder": str(self._meeting_dir or ""),
            "title": self._meeting_title, "attendees": self._meeting_attendees,
            "attendees_list": meeting_store.split_attendees(self._meeting_attendees),
            "audio_mode": self._session_audio_mode, "language": self._session_language or "",
            "source": self._source, "calendar_event_id": self._calendar_event_id,
            "elapsed_sec": self.elapsed_sec(), "resumed": self._resume_dir is not None,
            "error": self.last_error,
        }

    # ── helpers ──
    def _cfg(self):
        return getattr(self.app, "cfg", None) or {}

    def _set_cfg(self, key, value):
        app = self.app
        if app is None or app.cfg.get(key) == value:
            return
        setter = getattr(app, "set_setting", None)
        if callable(setter):
            try:
                setter(key, value)
                return
            except Exception:
                logger.debug("set_setting(%s) failed, saving directly", key, exc_info=True)
        app.cfg[key] = value
        try:
            app.save_config()
        except Exception:
            pass

    def _track(self, event, props=None):
        try:
            if self.app is not None and hasattr(self.app, "track"):
                self.app.track(event, props or {})
        except Exception:
            pass

    def _emit_state(self):
        phase = self.phase
        if phase != self._last_phase:
            self._last_phase = phase
            self.state_changed.emit(phase)

    def _refuse(self, code, message):
        self.error.emit(code, message)
        return False, code, message

    def _emit_status(self, text):
        try:
            self.sig_status.emit(text)
        except RuntimeError:
            pass  # session already destroyed

    def _forward_status(self, text):
        self.status.emit(text)

    def _clear_resume_state(self):
        self._resume_dir = None
        self._resume_prior = ""
        self._resume_prior_duration = 0

    def _load_resume(self, folder):
        meta = meeting_store.load_meta(folder)
        self._resume_dir = Path(folder)
        self._resume_prior = meeting_store.load_transcript(folder).strip()
        self._resume_prior_duration = int(meta.get("duration_sec") or 0)
        return meta

    def _effective_notes_engine(self):
        """The engine override for the notes, or None (= the saved
        action_model). The saved one is used unless it is the built-in
        formatter, which is never picked for meeting notes."""
        return effective_notes_engine(self.app, self._notes_engine)

    # ── start ──
    def start(self, title="", attendees="", audio_mode=None, language=None,
              notes_engine=None, resume_dir=None, source=None, calendar_event_id=None,
              agenda=""):
        """Start recording. Returns (ok, code, message); on refusal also emits
        error(code, message). ``audio_mode``/``language``/``notes_engine`` are
        this meeting's (never saved); None = the saved meeting settings.
        ``resume_dir`` continues a saved meeting in its folder. ``source``:
        page / live_assist / calendar (or "classic", the 1.x window's; None:
        live_assist when Live Assistant switched the recorder to fast pieces,
        else page). ``agenda``: the calendar invite's agenda as the user left it
        (a continued meeting keeps its own); saved in meta.json and sent with the
        title and people when the AI notes are written.
        Consent is the caller's (ensure_recording_consent); without the saved
        acknowledgement this refuses with "consent_needed"."""
        app = self.app
        rec = getattr(app, "recorder", None) if app is not None else None
        if rec is None:
            return self._refuse(ERR_NO_RECORDER, "The recorder isn't ready yet.")
        # An in-app update has handed over to the installer: Gusan closes in a moment.
        if getattr(app, "_update_closing", False) is True:
            import updater
            return self._refuse(ERR_BUSY, "%s. %s" % (updater.UPDATING_TITLE, updater.UPDATING_TEXT))
        # The previous meeting may still be saving/transcribing on its worker:
        # restarting the shared recorder now would hand it this session's audio
        # (the old recording is lost) and leave the new one unstoppable.
        if self.is_busy:
            return self._refuse(ERR_BUSY, "A meeting is already being recorded or saved.")

        # Every Start is a NEW meeting unless it continues a saved one: a
        # finished (or failed resumed) meeting's folder and transcript are
        # never inherited.
        self._clear_resume_state()
        meta = {}
        if resume_dir is not None:
            meta = self._load_resume(resume_dir)

        cfg = app.cfg
        if not cfg.get("meeting_consent_ack"):
            self._clear_resume_state()
            return self._refuse(ERR_CONSENT, "Confirm the recording notice first.")

        # Same exclusion as dictation: a running file transcription owns the
        # shared Whisper model, and a meeting would block on it for its length.
        if getattr(app, "_file_job_running", False):
            self._clear_resume_state()
            return self._refuse(ERR_FILE_JOB, _file_job_message())

        # A plain Alt-R dictation shares this same AudioRecorder + audio device.
        # If one is running, stop it first (and tell the user) so the two don't
        # fight over the device - which crashes - or leak dictation audio into
        # the meeting recording.
        dictation_was_running = False
        try:
            if getattr(app, "is_rec", False) and hasattr(app, "force_stop_dictation"):
                dictation_was_running = bool(app.force_stop_dictation())
        except Exception:
            pass

        title = (title or "").strip() or (meta.get("title") if resume_dir is not None else "")
        if resume_dir is not None and not (attendees or "").strip():
            attendees = meta.get("attendees") or ""
        self._meeting_title = (title or "").strip() or "Untitled Meeting"
        self._meeting_attendees = (attendees or "").strip()
        # A continued meeting keeps what the screen told and what the user took off; a new one starts clean.
        self._screen_people = list(meeting_store.screen_people(meta)) if resume_dir is not None else []
        self._people_removed = (meeting_store.meta_names(meta, "attendees_removed")
                                if resume_dir is not None else [])

        # Capture mode: this meeting's, else the saved one - healed (and the
        # heal saved, as 1.9 did) when this system can't capture it.
        meeting_mode, healed = resolve_audio_mode(cfg.get("meeting_audio_mode"), audio_mode)
        self._set_cfg("meeting_audio_mode", healed)
        self._session_audio_mode = meeting_mode
        if language is None:
            language = cfg.get("meeting_language") or None
        self._session_language = language
        self._notes_engine = notes_engine or cfg.get("meeting_notes_model") or None
        if source not in SOURCES:
            source = ("live_assist" if getattr(rec, "fast_live_chunks", False) else "page")
        self._source = source
        self._calendar_event_id = str(calendar_event_id or "")
        # Always set: a previous meeting's agenda never carries over.
        self._meeting_agenda = invite_context.clip_agenda(
            agenda or (meta.get("agenda") if resume_dir is not None else ""))

        # Local timestamp folder for auto-save recovery (a resumed meeting
        # keeps writing into its original folder).
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        try:
            if self._resume_dir is not None:
                self._meeting_dir = self._resume_dir
            else:
                # A new meeting never shares a folder - not even with one
                # started (or aborted) within the same second.
                base = Path(storage.path_for("meetings")) / timestamp
                self._meeting_dir, n = base, 2
                while self._meeting_dir.exists():
                    self._meeting_dir = base.with_name(f"{timestamp}_{n}")
                    n += 1
            self._meeting_dir.mkdir(parents=True, exist_ok=True)
            self._chunks_path = self._meeting_dir / "chunks.jsonl"
        except OSError as e:
            self._track("meeting_recording_failed", {"reason": "folder"})
            self._clear_resume_state()
            return self._refuse(ERR_FOLDER, f"Could not create the meeting folder:\n{e}")

        # Save the recorder's existing (dictation/overlay) callbacks so they can
        # be restored when the meeting ends - otherwise dictation's live level
        # meter and partials stay broken after a meeting. While the meeting owns
        # the recorder, silence the overlay callbacks so the dictation overlay
        # never pops up mid-meeting.
        self._saved_callbacks = {
            "on_chunk_complete": getattr(rec, "on_chunk_complete", None),
            "on_levels": getattr(rec, "on_levels", None),
            "on_partial": getattr(rec, "on_partial", None),
            "on_lang_detected": getattr(rec, "on_lang_detected", None),
            "on_source_levels": getattr(rec, "on_source_levels", None),
            "on_chunk_gap": getattr(rec, "on_chunk_gap", None),
            "on_live_final": getattr(rec, "on_live_final", None),
            "on_live_partial": getattr(rec, "on_live_partial", None),
        }
        self._gap_marked = False
        # Live speaker labels (live_speakers.py): built off the GUI thread at the first live sentence.
        self._live_speakers, self._live_speakers_tried = None, False
        rec.on_chunk_gap = self._on_chunk_gap
        rec.on_chunk_complete = self._on_chunk_transcribed
        rec.on_live_final = self._on_live_final
        rec.on_live_partial = self._on_live_partial
        rec.on_levels = self._on_audio_levels
        rec.on_partial = lambda *a, **k: None
        rec.on_lang_detected = lambda *a, **k: None
        rec.on_source_levels = self._on_source_levels

        # Commit to the recording state before starting so early chunks aren't
        # dropped by the state guard.
        self.state = STATE_RECORDING
        self.paused = False
        self._failed = False
        self.last_error = ""
        self._chunks = []
        self._final_transcript = ""
        self._final_notes = ""
        self._had_notes = False        # a new recording's notes (continued too) are first ones
        self._final_lang = ""
        self._summary_downgraded = False
        self._transcript_notices = []
        self._notes_notice = ""
        self._record_stopped_at = None
        self._pause_started_at = None
        self._paused_total = 0.0
        self._live_text = ""
        self._live_lines = []
        self._drop_translator()
        self._live_summary_text = ""
        self._last_summary_at = time.time()
        self._summary_len_at_last = 0
        self._recap_parts = []                # [(where the part ends in the talk, its notes)], see _recap_text
        self._summary_running = False
        self._user_notes = ""
        self._rewrite_only = False
        self._saved_audio_run = self._identify_only = self._recover_audio = False
        self.last_run_speakers = False
        self._quiet_hinted = False
        self._sources_part = None
        self._followup_folder = ""
        self._my_notes_draft = (meeting_store.load_my_notes(self._meeting_dir)
                                if self._resume_dir is not None else "")
        # What a continued meeting's my_notes.md held: Abort puts it back.
        self._my_notes_at_start = self._my_notes_draft
        self._record_started_at = time.time()
        # The hourly "Still recording" reminder and the hints about the devices start over.
        self._hours_told = 0
        self._call_quiet_hinted = False

        # The devices the computer uses now, when PortAudio's list is from before they came (a headset
        # connected after Gusan started: the call plays there) - AppController.rescan_audio_devices.
        rescan = getattr(app, "rescan_audio_devices", None)
        if callable(rescan):
            try:
                rescan()
            except Exception:
                logger.debug("Listing the audio devices again failed", exc_info=True)
        # This part is written to disk while it is recorded (meeting_spool): a meeting the app never
        # finishes keeps its sound.
        self._spool = self._new_spool(rec)

        # Start recording - guard against device-open failures (busy mic, no
        # loopback device, driver errors) so a failure never crashes the app or
        # leaves a fake "recording" state.
        try:
            # A Live Assistant session transcribes with ITS OWN pick (Transcribes with on the
            # Live Assistant page: engine_choice.live_speech_session); every other source with the
            # Meetings card's (engine_choice.meeting_speech_session: Automatic = Dictation's, except
            # in a language local Whisper is poor at - Armenian - where Gusan Cloud or the Armenian model
            # transcribes; founder 2026-11-11).
            speech = (self._live_speech(app, rec, language) if source == "live_assist"
                      else self._meeting_speech(app, rec, language))
            self._session_speech = speech
            if speech:
                rec.start_recording(capture_mode=meeting_mode, language=language, speech=speech)
            else:
                rec.start_recording(capture_mode=meeting_mode, language=language)
            # Load the speech model while the first seconds are recorded (the
            # idle sweep may have freed it), not when the first piece is due.
            if hasattr(app, "prewarm_speech_model"):
                try:
                    if speech:
                        app.prewarm_speech_model(speech=speech)
                    else:
                        app.prewarm_speech_model()
                except Exception:
                    pass                       # never a recording failure
        except Exception as e:
            self._restore_recorder_callbacks()
            self._drop_spool()
            self.state = STATE_IDLE
            self._record_started_at = None
            self._clear_resume_state()
            self._track("meeting_recording_failed", {"reason": "device"})
            self._emit_state()
            return self._refuse(
                ERR_DEVICE,
                f"Could not start the meeting recording:\n\n{e}\n\n"
                "Close any other app that may be using the microphone or audio "
                "device and try again.")

        # Title, people and the real start time now: a meeting the app never
        # finishes (closed mid-meeting) is still listed under its own name.
        first = {}
        if self._resume_dir is None:
            first["started"] = time.strftime("%Y-%m-%d %H:%M:%S",
                                             time.localtime(self._record_started_at))
            first["source"] = self._source
        elif not meeting_store.load_meta(self._meeting_dir).get("started"):
            # Continuing a meeting from before 2.0: its folder name is its start.
            started = meeting_store.folder_timestamp(self._meeting_dir.name)
            if started != self._meeting_dir.name:
                first["started"] = started
        if self._calendar_event_id:
            first["calendar_event_id"] = self._calendar_event_id
        if self._meeting_agenda:
            first["agenda"] = self._meeting_agenda
        if language and language != "auto":
            first["language"] = language
        if self._keeps_cloud_words(rec):
            # Written now, not only at Stop: a session the app never finishes keeps the mark,
            # so its recovery doesn't replace the cloud's words with a local re-read.
            first["transcribed_with"] = TRANSCRIBED_CLOUD
        own_model = self._local_session_model(rec)
        if own_model:
            # The words are a model of the session's own (the Armenian model, or a model picked on the
            # Meetings card): a later Identify speakers or recovery reads the recording with it again -
            # never with Dictation's Whisper.
            first["speech_model"] = own_model
        self._write_meta(**first)

        # Only now that the device is open does the overlay go live (a failed
        # start used to leave it showing a running timer and a dead Stop).
        la = getattr(app, "live_assist", None)
        if la is not None:
            try:
                if self._meeting_agenda:
                    la.set_meeting_active(True, self._meeting_title, self._meeting_attendees,
                                          agenda=self._meeting_agenda)
                else:
                    la.set_meeting_active(True, self._meeting_title, self._meeting_attendees)
                if self._resume_prior:
                    la.feed_transcript(self._resume_prior[-1500:], answer=False)  # context only
            except Exception:
                logger.debug("Live Assistance didn't take the meeting start", exc_info=True)

        if dictation_was_running and hasattr(app, "show_tray_hint"):
            try:
                import hotkeys
                key = hotkeys.display(cfg.get("hotkey") or hotkeys.DICTATION_DEFAULT)
                app.show_tray_hint(
                    "Dictation Stopped",
                    "Your %s dictation was stopped so it isn't mixed into this "
                    "meeting recording." % key)
            except Exception:
                pass

        telemetry.track("meeting_recording_started", {}, cfg, APP_VERSION)
        self._start_timers()
        self._emit_state()
        return True, "", ""

    def _live_speech(self, app, rec, language):
        """The ``speech=`` of a Live Assistant session (engine_choice.live_speech_session), or
        None = like Dictation. Never raises: a problem here is a session on Dictation's
        model, not a refused start."""
        try:
            import engine_choice
            pro = bool(app.is_pro()) if callable(getattr(app, "is_pro", None)) else False
            signed_in = bool(getattr(getattr(app, "auth", None), "is_authenticated", pro))
            speech = engine_choice.live_speech_session(app.cfg, pro, language, signed_in)
        except Exception:
            logger.debug("Live Assistant speech choice ignored", exc_info=True)
            return None
        return speech if speech and speech[0] else None

    def _meeting_speech(self, app, rec, language):
        """The ``speech=`` of a Meetings or calendar session (engine_choice.meeting_speech_session), or
        None = like Dictation. Never raises, like _live_speech."""
        try:
            import engine_choice
            pro = bool(app.is_pro()) if callable(getattr(app, "is_pro", None)) else False
            signed_in = bool(getattr(getattr(app, "auth", None), "is_authenticated", pro))
            speech = engine_choice.meeting_speech_session(app.cfg, pro, language, signed_in)
        except Exception:
            logger.debug("Meetings speech choice ignored", exc_info=True)
            return None
        return speech if speech and speech[0] else None

    def continue_meeting(self, folder, audio_mode=None, language=None,
                         notes_engine=None, source=None):
        """Record more into a saved meeting (same folder, next audio part; the
        transcript continues after a "Resumed" marker and the notes are
        rewritten from everything). Returns start()'s (ok, code, message)."""
        if self.is_busy:
            return self._refuse(ERR_BUSY, "Stop the current meeting and let its notes finish "
                                          "before continuing another.")
        meta = meeting_store.load_meta(folder)
        return self.start(title=meta.get("title") or "Untitled Meeting",
                          attendees=meta.get("attendees") or "", audio_mode=audio_mode,
                          language=language, notes_engine=notes_engine,
                          resume_dir=folder, source=source)

    def set_agenda(self, text):
        """The invite's agenda changed on the Live Assistant card (an edit, or its
        Clear): keep it for the notes and in the meeting's folder. An empty text
        clears it. Never calls the card back - the card is the caller."""
        self._meeting_agenda = invite_context.clip_agenda(text)
        self._write_meta(agenda=self._meeting_agenda)      # best effort: never an error

    # ── people from the screen (people_from_screen.py) ──
    @property
    def screen_people(self):
        """The names of this meeting's people that were read off the call's screen (a part of ``attendees``)."""
        return list(self._screen_people)

    def add_screen_people(self, names, me=""):
        """The Live Assistant read these names off the call's screen: they join the meeting's people while it is
        recorded. Merged by people_from_screen.merge - the meeting's own (invite) names first and keeping their spelling,
        nobody twice (one first name is one person), never the user (``me``, else the signed-in profile), never a name
        the user took off, at most MAX_PEOPLE from the screen in all - and written to meta.json at once, so a crash
        keeps them. Returns the names that were new ([] = nothing changed). GUI thread."""
        if self.state != STATE_RECORDING or self._meeting_dir is None:
            return []
        room = people_from_screen.MAX_PEOPLE - len(self._screen_people)
        if room <= 0:
            return []
        me = me or people_from_screen.my_name(self.app)
        people, added = people_from_screen.merge(self._meeting_attendees, names, me=me,
                                                 removed=self._people_removed, limit=room)
        if not added:
            return []
        self._meeting_attendees = ", ".join(people)
        self._screen_people = self._screen_people + added
        meeting_store.update_meta(self._meeting_dir, attendees=self._meeting_attendees, attendees_list=people,
                                  attendees_screen=list(self._screen_people))
        self._people_changed()
        return added

    def forget_person(self, name, folder=None):
        """The user took ``name`` off a meeting's People card (a name read off the screen that was wrong). It goes from the
        meeting's meta and from the people every prompt is built from, and is never added again - by the screen, a
        continued meeting or a rewrite of the notes. ``folder``: the meeting (default: the one this session holds).
        True when it was written."""
        target = folder if folder is not None else self._meeting_dir
        if target is None:
            return False
        meta = meeting_store.forget_person(target, name)
        if meta is None:
            return False
        if self._meeting_dir is not None and self._same_dir(target, self._meeting_dir):
            self._meeting_attendees = str(meta.get("attendees") or "")
            self._screen_people = meeting_store.screen_people(meta)
            self._people_removed = meeting_store.meta_names(meta, "attendees_removed")
            self._people_changed()
        return True

    @staticmethod
    def _same_dir(a, b):
        try:
            return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))
        except Exception:
            return str(a) == str(b)

    def _people_changed(self):
        """Tell the pages and the Live Assistant card that the people changed."""
        try:
            self.people_changed.emit()
        except RuntimeError:
            pass                                  # session already destroyed
        card = getattr(self.app, "live_assist", None) if self.app is not None else None
        setter = getattr(card, "set_attendees", None)
        if callable(setter):
            try:
                setter(self._meeting_attendees, list(self._screen_people))
            except Exception:
                logger.debug("The Live Assistant card didn't take the people", exc_info=True)

    def _call_kw(self, folder=None):
        """{"call_name": the one other person's name} for a speaker-pass call, or {} (nothing to add: the call keeps
        its Speaker N labels)."""
        name = self._call_name(folder)
        return {"call_name": name} if name else {}

    def _call_name(self, folder=None):
        """The one other person on the call by name, when the meeting has exactly one besides the user AND the screen is
        where that name came from (it is in attendees_screen); else "". What the speaker pass calls the one voice it
        finds on the call (people_from_screen.lone_other). A name that was only typed in or on an invite is not
        enough: nobody saw that person on the call, and a meeting that never had its people read off the screen keeps
        its "Speaker 1". Never raises."""
        try:
            if folder is not None:
                meta = meeting_store.load_meta(folder)
                people, screen = meeting_store.meta_people(meta), meeting_store.screen_people(meta)
            else:
                people, screen = meeting_store.split_attendees(self._meeting_attendees), self._screen_people
            name = people_from_screen.lone_other(people, people_from_screen.my_name(self.app))
            seen = {people_from_screen.first_key(n) for n in screen}
            return name if name and people_from_screen.first_key(name) in seen else ""
        except Exception:
            logger.debug("The call's name could not be worked out", exc_info=True)
            return ""

    # ── pause ──
    def pause(self):
        """Pause the recording: nothing is kept until resume(); the timer stops.
        True when paused."""
        if self.state != STATE_RECORDING or self.paused:
            return False
        self._set_recorder_paused(True)
        self.paused = True
        self._pause_started_at = time.time()
        try:
            self.levels.emit(0.0, 0.0)
        except RuntimeError:
            pass
        self._emit_state()
        return True

    def resume(self):
        """Resume a paused recording. True when recording again."""
        if self.state != STATE_RECORDING or not self.paused:
            return False
        self._fold_pause()
        self._set_recorder_paused(False)
        self._emit_state()
        return True

    def _fold_pause(self, now=None):
        if self.paused:
            now = time.time() if now is None else now
            if self._pause_started_at:
                self._paused_total += max(0.0, now - self._pause_started_at)
            self._pause_started_at = None
            self.paused = False

    def _set_recorder_paused(self, on):
        rec = getattr(self.app, "recorder", None) if self.app else None
        if rec is None:
            return
        setter = getattr(rec, "set_paused", None)
        if callable(setter):
            setter(on)
        else:
            rec.paused = bool(on)

    # ── my notes ──
    def update_my_notes(self, text):
        """The My notes box changed: kept, and saved to my_notes.md shortly
        (a crash mid-meeting keeps them)."""
        self._my_notes_draft = text or ""
        if self._meeting_dir is not None and self.state == STATE_RECORDING:
            self._schedule_my_notes_save()

    def _flush_my_notes(self):
        folder = self._meeting_dir
        if folder is None:
            return
        text = self._my_notes_draft or ""
        if text.strip() or (Path(folder) / meeting_store.MY_NOTES_FILE).is_file():
            meeting_store.save_my_notes(folder, text)

    # ── stop ──
    def stop(self, user_notes=None, notes_engine=None):
        """Stop and write the notes (on a worker: save the recording,
        transcript, speakers, notes). ``user_notes``: the My notes text
        (None = the last update_my_notes text). True when stopping."""
        if not self.app or self.state != STATE_RECORDING:
            return False
        # Stop time, not "whenever the notes land": the saved duration must not
        # include processing (or time spent on the Done page before a Retry).
        now = time.time()
        self._fold_pause(now)
        self._record_stopped_at = now
        started = self._record_started_at
        self._meeting_minutes = (round(self.elapsed_sec(now) / 60, 1) if started else None)
        la = getattr(self.app, "live_assist", None)
        if la is not None:
            try:
                la.set_meeting_active(False)
            except Exception:
                logger.debug("Live Assistance didn't take the meeting stop", exc_info=True)

        self.state = STATE_PROCESSING
        self._notes_only = False
        self._segment_saved.clear()
        self._transcript_saved.clear()
        self._notes_saved.clear()
        self._stop_timers()
        if user_notes is not None:
            self._my_notes_draft = user_notes
        self._user_notes = (self._my_notes_draft or "").strip()
        self._flush_my_notes()
        if notes_engine:
            self._notes_engine = notes_engine
        self._emit_state()

        # Everything heavy - stopping the recorder (which joins the recording
        # thread for up to 5s), transcription, diarization and summary - runs on
        # a worker thread so the window never goes "Not Responding".
        self._spawn(self._finalize_meeting)
        return True

    def _finalize_meeting(self):
        # Worker thread: stop the recorder, restore dictation callbacks, then
        # transcribe -> diarize -> summarize.
        try:
            self.app.recorder.stop_recording()
            self._restore_recorder_callbacks()
        except Exception as e:
            logger.warning("Error stopping recorder for meeting finalize: %s", e)
        self._process_meeting_notes()

    # ── abort / reset ──
    def abort(self):
        """Discard the meeting being recorded (a NEW meeting's folder is hidden
        from the list; a continued one keeps everything it had). From a
        finished or failed meeting this just returns to idle. Never while the
        notes are being written. True when done."""
        if self.state == STATE_PROCESSING:
            return False
        recording = self.state == STATE_RECORDING
        # Tell the overlay the session is over (it resets its fast pieces and
        # live state) - but a discarded session has no recording to offer.
        la = getattr(self.app, "live_assist", None) if self.app else None
        if la is not None and recording:
            try:
                la.set_meeting_active(False)
                la.discard_session_audio()
            except Exception:
                logger.debug("Live Assistance didn't take the discard", exc_info=True)
        # A NEW meeting's folder holds only this session's live chunks - keep
        # them out of History (it lists chunk-only folders so a crashed
        # meeting stays recoverable). A resumed meeting's folder is untouched.
        discarded = self._meeting_dir if recording and self._resume_dir is None else None
        continued = self._meeting_dir if recording and self._resume_dir is not None else None
        if recording and self.app and getattr(self.app, "recorder", None):
            rec = self.app.recorder
            # Nothing is kept, so no post-roll: the record thread ends at its
            # next read and the join in stop_recording (GUI thread) is short.
            # (start_recording clears the flag again.)
            req = getattr(rec, "request_abort", None)
            if callable(req):
                try:
                    req()
                except Exception:
                    pass
            rec.stop_recording()
            self._restore_recorder_callbacks()
            self._drop_spool()                  # nothing of a discarded part stays on disk
        self._reset()
        if discarded:
            meeting_store.mark_discarded(discarded)
        elif continued is not None:
            # My notes were autosaved while typing: a discarded continuation
            # leaves the saved meeting's notes as they were.
            meeting_store.save_my_notes(continued, self._my_notes_at_start)
        return True

    def reset(self):
        """Back to idle (a finished meeting stays in the library). Refused
        while recording or processing."""
        if self.is_busy:
            return False
        self._reset()
        return True

    def _reset(self):
        self.state = STATE_IDLE
        self.paused = False
        self._failed = False
        self.last_error = ""
        self._stop_timers()
        # Reset/Abort must drop any pending resume, or the NEXT new meeting
        # would write into the resumed folder and inherit its transcript.
        self._clear_resume_state()
        self._emit_state()

    # ── recorder callbacks (worker / record threads) ──
    def _restore_recorder_callbacks(self):
        """Restore the recorder callbacks that were active before the meeting
        took over (the dictation/overlay handlers). Falls back to safe no-ops so
        a missing saved handler can never leave a dangling reference."""
        self._drop_translator()             # the recording is over: no live line is translated any more
        if not (self.app and getattr(self.app, "recorder", None)):
            return
        rec = self.app.recorder
        saved = self._saved_callbacks or {}
        rec.on_chunk_complete = saved.get("on_chunk_complete") or (lambda idx, text, lang: None)
        rec.on_levels = saved.get("on_levels") or (lambda lvls: None)
        rec.on_partial = saved.get("on_partial") or (lambda text: None)
        rec.on_lang_detected = saved.get("on_lang_detected") or (lambda code, name: None)
        rec.on_source_levels = saved.get("on_source_levels")
        rec.on_chunk_gap = saved.get("on_chunk_gap")
        rec.on_live_final = saved.get("on_live_final")
        rec.on_live_partial = saved.get("on_live_partial")

    def _on_audio_levels(self, levels):
        pass  # the dictation bar's 20 bands - unused by meetings

    def _on_source_levels(self, mic_rms, call_rms):
        # Record thread: only emit.
        if self.state != STATE_RECORDING or self.paused:
            return
        try:
            self.levels.emit(meter_level(mic_rms), meter_level(call_rms))
        except RuntimeError:
            pass

    def _speaker_for(self, idx):
        if self._session_audio_mode != "smart_meeting":
            return ""
        rec = getattr(self.app, "recorder", None) if self.app else None
        getter = getattr(rec, "chunk_source_energy", None)
        if not callable(getter):
            return ""
        try:
            return speaker_hint(getter(idx))
        except Exception:
            return ""

    def _on_chunk_transcribed(self, idx, text, lang):
        # NOTE: this runs on a background transcription worker thread. A chunk
        # cut at Pause still arrives while paused (state stays "recording").
        if self.state != STATE_RECORDING:
            return
        chunk = {
            "index": idx,
            "text": text,
            "language": lang,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        with self._chunks_lock:
            self._chunks.append(chunk)
        if text:
            self._gap_marked = False          # words again: the next gap is a new "[...]"
        # Recoverable write to JSONL log
        try:
            with open(self._chunks_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(chunk, ensure_ascii=False) + "\n")
        except (OSError, TypeError):
            pass
        # Hand the text to the GUI thread via signals - never touch widgets
        # from this thread (that crashed the meeting recorder on Windows). While the live stream carries the
        # live view (real time, _on_live_final) a piece is only kept for the transcript and the notes.
        if text and not self._live_showing():
            try:
                self.sig_chunk.emit(text)
                self._piece.emit(text, self._speaker_for(idx))
            except RuntimeError:
                pass  # session already destroyed
        if text and self._cfg().get("captions_on"):
            try:
                self._cap_piece.emit(text, self._speaker_for(idx), str(lang or ""))
            except RuntimeError:
                pass  # session already destroyed

    def _live_showing(self):
        rec = getattr(self.app, "recorder", None) if self.app else None
        showing = getattr(rec, "live_showing", None)
        try:
            return bool(callable(showing) and showing())
        except Exception:
            return False

    def _live_speakers_for(self, two_sources):
        """This meeting's live speaker labeler (live_speakers.py), or None while it is being built / when the speaker
        model is not installed (the "You" / "Them" hint stays). The first call builds it on its own thread."""
        speakers = getattr(self, "_live_speakers", None)
        if speakers is not None or getattr(self, "_live_speakers_tried", False):
            return speakers
        self._live_speakers_tried = True

        def build():
            try:
                import live_speakers
                self._live_speakers = live_speakers.labeler(two_sources=two_sources)
            except Exception:
                logger.debug("Live speakers unavailable", exc_info=True)
        threading.Thread(target=build, daemon=True, name="gusan-live-speakers").start()
        return None

    def _on_live_final(self, text, lang, start, end):
        """A sentence the live stream finished (real time, live_stt.py) - about 0.3 s after it was said: the live
        view and the Live Assistant get it at once, with the "You" / "Them" hint of who was loud meanwhile. The
        pieces still make the saved transcript and the notes. Runs on the live stream's thread."""
        text = (text or "").strip()
        if self.state != STATE_RECORDING or not text:
            return
        who = ""
        rec = getattr(self.app, "recorder", None) if self.app else None
        two = self._session_audio_mode == "smart_meeting"
        if two:
            getter = getattr(rec, "live_source_energy", None)
            try:
                who = speaker_hint(getter(start, end)) if callable(getter) else ""
            except Exception:
                who = ""
        # Who is speaking (several people on one mic, many on the call): the voice of this sentence.
        speakers = self._live_speakers_for(two)
        audio = getattr(rec, "live_audio", None)
        if speakers is not None and callable(audio):
            try:
                side = {"You": "mic", "Them": "call"}.get(who, "")
                who = speakers.label(audio(start, end), side) or who
            except Exception:
                logger.debug("Live speaker label failed", exc_info=True)
        self._gap_marked = False
        try:
            self.sig_chunk.emit(text)
            self._piece.emit(text, who)
            self._cap_line.emit(text, who or "", str(lang or ""))
        except RuntimeError:
            pass  # session already destroyed

    def _on_live_partial(self, text):
        """The sentence being said so far (the live stream's partial words, about 0.2 s behind the voice): for live
        captions only. Who: the side that was loud over the last moment (mic = "You", the call = "Them"). Runs on the
        live stream's thread."""
        text = (text or "").strip()
        if self.state != STATE_RECORDING or not text:
            return
        who = ""
        if self._session_audio_mode == "smart_meeting":
            rec = getattr(self.app, "recorder", None) if self.app else None
            getter = getattr(rec, "live_source_energy", None)
            try:
                now = float(getattr(rec, "_live_fed_s", 0.0) or 0.0)
                who = speaker_hint(getter(max(0.0, now - 1.5), now)) if callable(getter) and now > 0 else ""
            except Exception:
                who = ""
        try:
            self._partial.emit(text, who)
        except RuntimeError:
            pass  # session already destroyed

    def _on_partial_gui(self, text, who):
        if self.state == STATE_RECORDING:
            self.live_partial.emit(text, who or "")

    def _on_cap_piece_gui(self, text, who, lang):
        if self.state == STATE_RECORDING:
            self.caption_piece.emit(text, who or "", lang or "")

    def _on_cap_line_gui(self, text, who, lang):
        if self.state == STATE_RECORDING:
            self.caption_line.emit(text, who or "", lang or "")

    def captions_from_pieces(self):
        """Do live captions take the finished pieces now - not real time (Best accuracy, a model on this computer),
        or the live stream gave up?"""
        return not self.captions_realtime() or not self._live_showing()

    def captions_realtime(self):
        """Do this meeting's live captions take the live stream (Gusan Cloud Fast) - else its finished pieces
        (Best accuracy, a model on this computer, your own key: engine_choice.realtime_speech)?"""
        try:
            import engine_choice
            return engine_choice.realtime_speech(self._session_speech, self._cfg())
        except Exception:
            return False

    def _on_chunk_gap(self, idx, kind=""):
        """A piece the cloud could not transcribe in a language local Whisper is poor at
        (the recorder keeps its audio): "[...]" on the live transcript, once for a run of them,
        never stored as words. Runs on a transcription worker thread."""
        if self.state != STATE_RECORDING or getattr(self, "_gap_marked", False) or self._live_showing():
            return
        self._gap_marked = True
        try:
            self.sig_chunk.emit(GAP_MARK)
            self._piece.emit(GAP_MARK, "")
        except RuntimeError:
            pass  # session already destroyed

    def _unread_language(self, rec):
        """The name of the language ("Armenian") when parts of this take were never read by the
        cloud (the recorder kept their audio), else ""."""
        report = self._speech_report(rec)
        try:
            if int(report.get("gap_total") or 0) <= 0:
                return ""
        except (TypeError, ValueError):
            return ""
        return (str(report.get("gap_language") or "")
                or speech_langs.language_name(report.get("language")) or "this language")

    def _note_unread_pieces(self, rec):
        """After the last piece: parts of the call the cloud never read in a language local
        Whisper is poor at are left out of the transcript - say so (the recording has them)."""
        report = self._speech_report(rec)
        try:
            count = int(report.get("gap_pieces") or 0)
        except (TypeError, ValueError):
            return
        if count <= 0:
            return
        try:
            import engine_choice
            language = (str(report.get("gap_language") or "")
                        or speech_langs.language_name(report.get("language")) or "this language")
            self._add_notice(engine_choice.gap_summary(language, count))
        except Exception:
            logger.debug("gap summary skipped", exc_info=True)

    def _on_piece(self, text, who):
        # GUI thread: the running live text, re-flowed into sentences by readers.
        if self.state != STATE_RECORDING:
            return
        piece = (text or "").strip()
        if not piece:
            return
        self._live_text = (self._live_text + " " + piece).strip()
        self._live_lines.append((who or "", piece))
        self.chunk_text.emit(piece)
        self.live_line.emit(piece, who or "")
        self._translate_line(len(self._live_lines) - 1, piece)

    # ── the conversation in the caption language (meeting_translation.py) ──
    def translation_language(self):
        """The language the conversation is also kept in right now ("" = none): the caption language while live
        captions are on (Pro, never in Privacy mode)."""
        try:
            import meeting_translation
            app = self.app
            pro = bool(app.is_pro()) if callable(getattr(app, "is_pro", None)) else False
            return meeting_translation.target(self._cfg(), pro)
        except Exception:
            return ""

    def live_translation(self):
        """(language, {index in live_lines(): translation}) of the meeting being recorded."""
        return self._tr_language, dict(self._tr_lines)

    def _translate_text(self, text, source, target, context):
        import action_api
        rec = getattr(self.app, "recorder", None) if self.app else None
        getter = getattr(rec, "get_auth_token", None)
        token = getter() if callable(getter) else None
        return action_api.interpret_phrase(text, target, token, source or "auto", context, timeout=(5, 10))

    def _drop_translator(self):
        tr, self._translator = self._translator, None
        self._tr_lines, self._tr_language = {}, ""
        if tr is not None:
            tr.close()

    def _translate_line(self, index, text):
        """GUI thread: a new line of the live transcript - translated too while a caption language is on. When the
        language is picked (or changed) in the middle of a meeting, the lines said before follow."""
        language = self.translation_language()
        tr = self._translator
        if tr is not None and tr.language != language:
            self._drop_translator()
            tr = None
        if not language:
            return
        try:
            if tr is None:
                import meeting_translation
                tr = self._translator = meeting_translation.Translator(
                    self._translate_text, language,
                    lambda key, _text, got, lang=language: self._line_tr.emit(int(key), lang, got or ""))
                self._tr_language = language
                for i, (_who, earlier) in enumerate(self._live_lines[:index]):
                    tr.submit(i, earlier)
            tr.submit(index, text)
        except Exception:
            logger.debug("live line not translated", exc_info=True)

    def _on_line_translated(self, index, language, text):
        # GUI thread
        if not text or language != self._tr_language or not (0 <= index < len(self._live_lines)):
            return
        self._tr_lines[index] = text
        self.line_translated.emit(index, text)

    def translate_meeting(self, folder, language=None):
        """Translate a saved meeting's transcript into ``language`` (default: the one its translation.json is in,
        else the caption language) in the background; ``translation_saved(folder)`` when it is there. What is
        already translated is kept, so asking again only fills what is missing (a transcript rewritten with the
        speakers' names). Returns False when there is nothing to do (no language, or it is already running)."""
        folder = str(folder or "")
        if not folder:
            return False
        try:
            import meeting_translation
            old = meeting_translation.load(folder)
            language = language or (old["language"] if old else "") or self.translation_language()
            if not language or folder in self._tr_folders:
                return False
            self._tr_folders.add(folder)
            if old is None or old["language"] != language:
                meeting_translation.save(folder, language, {})      # the pages offer the language at once
        except Exception:
            logger.debug("meeting not translated", exc_info=True)
            return False

        def work():
            try:
                n = meeting_translation.translate_saved(folder, language, self._translate_text)
                logger.info("Transcript translated (%s): %d paragraphs", language, n)
            except Exception:
                logger.warning("Translating the transcript failed", exc_info=True)
            finally:
                self._tr_folders.discard(folder)
                try:
                    self.translation_saved.emit(folder)
                except RuntimeError:
                    pass                         # session already destroyed
        self._spawn(work)
        return True

    # ── rolling recap ("So far") ──
    def _maybe_recap(self, now=None):
        """Called about once a second while recording (the Qt session's timer):
        regenerate the recap off the GUI thread every RECAP_INTERVAL seconds
        once enough NEW speech arrived - a call per tick would burn quota
        re-summarising the same text. True when a recap started."""
        if self.state != STATE_RECORDING or not self._record_started_at or self.paused:
            return False
        self._watch_sound()
        self._watch_devices()
        self._watch_hours(now)
        now = time.time() if now is None else now
        grown = len(self._live_text) - self._summary_len_at_last
        # Not during a Live Assistance session: nothing shows the recap there,
        # and every recap call would compete with the answers for the engine.
        rec = getattr(self.app, "recorder", None) if self.app else None
        live_prompter = bool(getattr(rec, "fast_live_chunks", False))
        if (self._summary_running or live_prompter or not self._live_text.strip()
                or grown < RECAP_MIN_GROWTH or now - self._last_summary_at < RECAP_INTERVAL):
            return False
        self._last_summary_at = now
        self._summary_len_at_last = len(self._live_text)
        self._summary_running = True
        self._spawn(self._compute_live_summary, self._live_text.replace(GAP_MARK, " "), self._recap_parts)
        return True

    def _recap_text(self, talk, parts, ask):
        """What the recap is written from: the whole talk while it is short; then the notes of the earlier parts and
        the latest talk. The whole talk every 20 s of a long meeting would be 22,000 tokens a call at 100 minutes.
        A part is noted down once, from its own words, and never rewritten (a recap made from the last recap forgets
        how the meeting began). ``parts`` belongs to one meeting: a part that fails is tried again by the next recap."""
        at = parts[-1][0] if parts else 0
        while len(talk) - at > RECAP_LATEST_CHARS:
            end = talk.rfind(" ", at + 1, at + RECAP_PART_CHARS)
            end = end if end > at else at + RECAP_PART_CHARS
            notes = (ask(talk[at:end]) or "").strip()
            if not notes:
                raise ValueError("no notes for a part of the talk")
            parts.append((end, notes))
            at = end
        latest = talk[at:]
        return actions.recap_of_parts([n for _, n in parts], latest) if parts else latest

    def _watch_sound(self):
        """Recording, about once a second: when neither the microphone nor the
        call has made any sound for QUIET_HINT_SEC - a headset switched, a
        device that stopped delivering - say so ONCE with a tray hint (it
        resets when sound returns). The recorder logs the same fact as a
        warning. Never raises."""
        try:
            rec = getattr(self.app, "recorder", None) if self.app else None
            getter = getattr(rec, "quiet_seconds", None)
            if not callable(getter):
                return
            quiet = float(getter() or 0.0)
            if quiet >= QUIET_HINT_SEC:
                if not self._quiet_hinted:
                    self._quiet_hinted = True
                    hint = getattr(self.app, "show_tray_hint", None)
                    if callable(hint):
                        hint("Gusan can't hear anything",
                             "No sound from your microphone or the call for %d minutes. Check "
                             "them in Windows sound settings." % int(quiet // 60))
            elif quiet == 0.0:
                self._quiet_hinted = False
        except Exception:
            logger.debug("sound watch failed", exc_info=True)

    def _watch_devices(self):
        """Recording, about once a second: what the meeting's devices did (main.AudioRecorder.device_events,
        audio_follow) - a short notice in the Gusan window ("Switched to ..."), and once a meeting a hint
        when only the call went quiet while the microphone kept hearing someone (it may play on a
        device that isn't the default). Never raises."""
        try:
            rec = getattr(self.app, "recorder", None) if self.app else None
            events = rec.device_events() if callable(getattr(rec, "device_events", None)) else []
            for kind, name in events or ():
                notice = DEVICE_NOTICES.get(kind)
                if notice is None:
                    continue
                title, text, icon = notice
                logger.info("Meeting: %s (%s)", title.format(name=name or "?"), kind)
                if kind in ("mic", "call"):
                    self._call_quiet_hinted = False          # a new device: the call may be heard now
                self._notice(title.format(name=name or "another device"), text, icon)
            quiet = rec.call_quiet_seconds() if callable(getattr(rec, "call_quiet_seconds", None)) else 0.0
            if float(quiet or 0.0) >= CALL_QUIET_HINT_SEC and not getattr(self, "_call_quiet_hinted", False):
                self._call_quiet_hinted = True
                logger.info("Meeting: no sound from the call for %.0f s while the microphone hears someone", quiet)
                if not self._notice(*CALL_QUIET_NOTICE):
                    hint = getattr(self.app, "show_tray_hint", None)
                    if callable(hint):
                        hint(CALL_QUIET_NOTICE[0], CALL_QUIET_NOTICE[1])
        except Exception:
            logger.debug("device watch failed", exc_info=True)

    def _notice(self, title, text, icon="info"):
        """A short notice about the recording in the Gusan window (AppController.show_meeting_notice).
        True when it showed."""
        show = getattr(self.app, "show_meeting_notice", None) if self.app else None
        if not callable(show):
            return False
        try:
            return bool(show(title, text, icon))
        except Exception:
            logger.debug("meeting notice failed", exc_info=True)
            return False

    def _watch_hours(self, now=None):
        """Recording, about once a second: every full hour of recording (pauses not counted) the app
        says "Still recording · 1 h" (2 h ...) with Stop and Keep recording - a card and a system
        notification (AppController.show_still_recording). Keep recording = nothing until the next full
        hour. True when it asked."""
        if self.state != STATE_RECORDING or self.paused:
            return False
        hours = int(self.elapsed_sec(now) // HOUR_S)
        if hours < 1 or hours <= getattr(self, "_hours_told", 0):
            return False
        self._hours_told = hours
        logger.info("Meeting: still recording after %d h", hours)
        show = getattr(self.app, "show_still_recording", None) if self.app else None
        if callable(show):
            try:
                show(hours, self._meeting_title)
            except Exception:
                logger.warning("The still-recording reminder failed", exc_info=True)
        return True

    # ── the part on disk while it is recorded (meeting_spool) ──
    def _new_spool(self, rec):
        """This part's copy on disk, handed to the recorder for the take (None when it can't be made:
        the meeting is then saved at Stop only, as before)."""
        try:
            import meeting_spool
            part = meeting_store.next_audio_part_path(self._meeting_dir)
            spool = meeting_spool.MeetingSpool(self._meeting_dir, part,
                                               prior_sec=int(self._resume_prior_duration or 0))
            rec.meeting_spool = spool
            self._spool_part = None
            return spool
        except Exception:
            logger.warning("The meeting can't be saved while it is recorded", exc_info=True)
            return None

    def _drop_spool(self):
        """The part is saved (or thrown away): the copy written while recording goes."""
        spool, self._spool = getattr(self, "_spool", None), None
        rec = getattr(self.app, "recorder", None) if self.app else None
        if rec is not None and spool is not None and getattr(rec, "meeting_spool", None) is spool:
            rec.meeting_spool = None
        if spool is not None:
            try:
                spool.discard()
            except Exception:
                logger.debug("removing the meeting's copy on disk failed", exc_info=True)

    def _spool_as_part(self):
        """Saving the part from memory failed: the copy written while recording becomes the part (with its
        two tracks). Its path, or None."""
        spool, self._spool = getattr(self, "_spool", None), None
        if spool is None:
            return None
        try:
            path = spool.finalize()
        except Exception:
            logger.warning("The meeting's copy on disk could not be kept", exc_info=True)
            return None
        if path is not None:
            self._spool_part = str(path)
            logger.info("Meeting: the part was kept from its copy on disk")
        return path

    def _live_engine(self):
        """A REAL engine for live features (no rule-based): the configured
        notes engine with Pro routing, else a downloaded local model, else
        (None, cfg)."""
        engine, cfg = self.app._resolve_action_engine()
        info = actions.ACTION_MODELS.get(engine, {})
        kind = info.get("kind")
        has_key = actions.engine_has_key(engine, self.app.cfg)
        has_token = bool((cfg or {}).get("_managed_token"))
        if engine == actions.RULE_BASED_ID or (kind == "cloud" and not has_key) \
                or (kind == "managed" and not has_token):
            local = actions._first_downloaded_local_model()
            return (local, cfg) if local else (None, cfg)
        return engine, cfg

    def _compute_live_summary(self, talk, parts):
        # Worker thread: the rolling "so far" panel is written by a real LLM
        # (live_recap mode - short bullets). No rule-based fallback: if no
        # engine can run, the panel says how to connect one instead of
        # showing keyword extraction dressed up as a summary.
        summary = ""
        try:
            engine, cfg = self._live_engine()
            if engine is None:
                summary = ("_Connect an AI engine for a live summary: sign in to "
                           "Gusan Pro, or add a key in Settings._")
            else:
                ask = lambda text: actions.process(text, actions.ACTION_LIVE_RECAP, model=engine, config=cfg)
                summary = ask(self._recap_text(talk, parts, ask))
        except Exception as e:
            logger.debug("Live summary failed: %s", e)
        finally:
            self._summary_running = False
        if summary and self.state == STATE_RECORDING:
            try:
                self.sig_summary.emit(summary)
            except RuntimeError:
                pass  # session gone

    def _set_live_summary(self, text):
        # GUI thread (connected to sig_summary).
        if self.state != STATE_RECORDING:
            return
        self._live_summary_text = text
        self.recap.emit(text)

    # ── processing pipeline (worker thread) ──
    def _save_recording_segment(self):
        """Write the raw audio of this segment to the meeting folder. Called
        FIRST in post-processing so a transcription or summary failure can
        never lose the recording itself."""
        try:
            import audio_export
            audio = self.app.recorder.get_full_audio()
            if audio is not None and len(audio) > 1600 and self._meeting_dir:
                self._emit_status("Saving the recording…")
                path = meeting_store.next_audio_part_path(self._meeting_dir)
                audio_export.write_wav(path, audio)
                return path
        except Exception as e:
            logger.warning("Could not save meeting audio: %s", e)
            # The copy written while recording (meeting_spool) becomes the part instead.
            return self._spool_as_part()
        return None

    def _save_recording_tracks(self, part_path):
        """Next to a mic + system sound meeting's recording (``part_path``, the
        file _save_recording_segment wrote): the two sources apart as lossless
        16-bit WAVs, so speaker labels can be added again later (Identify
        speakers). Best effort - the recording itself is already safe - and
        never half: a failed second file removes the first. True when saved."""
        if part_path is None:
            return False
        if getattr(self, "_spool_part", None) == str(part_path):
            # the part came from the copy on disk (_spool_as_part): its tracks with it
            return all(meeting_store.track_file(part_path, k) is not None for k in meeting_store.TRACK_KINDS)
        rec = getattr(self.app, "recorder", None) if self.app else None
        getter = getattr(rec, "get_full_audio_tracks", None)
        if not callable(getter):
            return False
        paths = []
        try:
            tracks = getter()
            if not tracks:
                return False
            import audio_export
            for kind, samples in zip(meeting_store.TRACK_KINDS, tracks):
                target = meeting_store.track_path(part_path, kind)
                paths.append(target)
                audio_export.write_wav_int16(target, samples)
            return True
        except Exception as e:
            logger.warning("Could not save the meeting's mic and system sound tracks: %s", e)
            for p in paths:
                try:
                    Path(p).unlink()
                except OSError:
                    pass
            return False

    def _duration_sec(self):
        started = self._record_started_at
        if not started:
            return 0
        stopped = self._record_stopped_at or time.time()
        return max(int(self.elapsed_sec(stopped)), 0)

    def _write_meta(self, **extra):
        """meta.json - title, people, recorded duration (all segments, pauses
        excluded) plus ``extra`` keys - merged into what is there.
        Best-effort: never turns a meeting into an error."""
        try:
            if not self._meeting_dir:
                return
            fields = {
                "title": self._meeting_title,
                "attendees": self._meeting_attendees,
                "attendees_list": meeting_store.split_attendees(self._meeting_attendees),
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            if self._screen_people:
                fields["attendees_screen"] = list(self._screen_people)
            if self._people_removed:
                fields["attendees_removed"] = list(self._people_removed)
            if self._record_started_at:
                fields["duration_sec"] = (self._duration_sec()
                                          + int(self._resume_prior_duration or 0))
            fields.update(extra)

            def change(meta):
                # A name the notes page saved meanwhile (a rename, or the AI's title from these notes) is not undone
                # by the session's older copy of it.
                if (meta.get("title_source") in (meeting_titles.SOURCE_USER, meeting_titles.SOURCE_AUTO)
                        and not meeting_titles.is_placeholder(meta.get("title"))):
                    return {k: v for k, v in fields.items() if k != "title"}
                return fields
            if meeting_store.edit_meta(self._meeting_dir, change) is None:
                logger.warning("Could not save meeting details")
        except Exception:
            logger.warning("Could not save meeting details", exc_info=True)

    def _chunks_transcript(self):
        """This segment's live chunks in spoken order, and their most common
        language - the fallback when the recorder's final pass reports an
        error (it then hands back no text at all)."""
        with self._chunks_lock:
            chunks = sorted(self._chunks, key=lambda c: c.get("index") or 0)
        texts = [(c.get("text") or "").strip() for c in chunks]
        langs = [c.get("language") for c in chunks if c.get("language")]
        lang = max(set(langs), key=langs.count) if langs else ""
        # The recorder's own record is complete - it includes chunks that
        # finished after Stop (dropped by the live chunk callback) and the
        # final tail; the live chunk list is only the fallback.
        rec = getattr(self.app, "recorder", None) if self.app else None
        partial = (getattr(rec, "partial_text", "") or "").strip()
        if partial:
            return partial, lang
        return " ".join(t for t in texts if t), lang

    def _recording_cap_notice(self):
        cap = getattr(self.app.recorder, "_full_audio_max", None) if self.app else None
        secs = (cap / diarization.SAMPLE_RATE
                if isinstance(cap, (int, float)) and cap > 0 else 2 * 3600)
        # (meeting_store.recording_cut_short knows a 2.0 meeting past the cap by this start)
        return (f"{meeting_store.CAP_NOTICE_START} {meeting_store.format_duration(secs)} "
                "- the most one session keeps. The transcript and notes still cover the "
                "whole meeting (without speaker labels).")

    def _recording_ends_early(self, part_path, has_text):
        """Does this segment's saved recording end before its transcript does? The
        recorder stopped keeping sound at its ~2-hour cap, or the sound could not be
        saved at all (``part_path`` None) while there is text."""
        rec = getattr(self.app, "recorder", None) if self.app else None
        return bool(getattr(rec, "_full_audio_truncated", False) is True
                    or (part_path is None and has_text))

    def _process_meeting_notes(self):
        try:
            self._transcript_pending = str(self._meeting_dir or "")
            self._transcript_notices = []
            self._sources_part = None
            self._followup_folder = ""
            part_path = self._save_recording_segment()
            self._segment_part_path = part_path
            # Title/attendees/duration now, not only once notes succeed: a
            # meeting whose transcription or summary fails must still show up
            # in History under its own name.
            self._write_meta()
            self._segment_saved.set()               # a Quit from here on keeps it
            # The two sources apart (mic + system sound meetings), after the
            # recording itself is safe - the speaker step below reads them from
            # memory, these files are for the names that come after the notes
            # (the call's own sound) and for labelling the meeting again later.
            self._tracks_saved = self._save_recording_tracks(part_path)
            self._drop_spool()                      # saved: the copy written while recording goes
            self._emit_status("Finalizing transcript…")
            rec = self.app.recorder
            prior = self._resume_prior
            # 1. Drain the chunk threads and transcribe the tail. ``text`` is
            # every chunk's result in spoken order, tail included - the ONE
            # source of this segment's transcript (self._chunks is in completion
            # order and misses the tail; adding both doubled the transcript).
            text, detected_lang = rec.transcribe()
            text = (text or "").strip()

            # A "!"-prefixed lang is the recorder reporting a real failure
            # (device error, cloud error, transcription exception) - and it then
            # returns no text at all, even if only one chunk failed. Rebuild from
            # the chunks that DID transcribe and say what's missing; only a
            # session with nothing to show reports the error on its own.
            failure = ""
            capture_failed = False
            if str(detected_lang).startswith("!"):
                failure = str(detected_lang).split(":", 1)[-1].strip() or "Audio capture failed."
                capture_failed = str(detected_lang).startswith("!audio")
                text, detected_lang = self._chunks_transcript()
                if not text and not prior:
                    self._final_lang = ""
                    self.proc_signals.finished.emit("", failure)
                    return
                logger.warning("Meeting transcription incomplete (%s); keeping %d chars "
                               "from the live chunks", failure, len(text))
                self._emit_status("Part of the audio couldn't be transcribed - "
                                  "keeping everything that was…")
            elif not text:
                # Nothing joined yet chunks arrived (shouldn't happen - every
                # live chunk is in transcribe()'s result): never call it empty.
                text = self._chunks_transcript()[0]
            self._final_lang = detected_lang or ""
            self._final_transcript = text

            # A resumed session with no NEW speech still has its earlier
            # transcript - regenerate the notes from that instead of calling
            # the meeting empty (which would also reset the resume state).
            if not self._final_transcript and not prior:
                msg = "No transcription recorded. The meeting is empty."
                unread = self._unread_language(rec)
                if unread:
                    # Every part stayed unread (a language local Whisper is poor at, and the cloud
                    # never answered): say that, not "empty" - the recording has everything.
                    import engine_choice
                    msg = engine_choice.gap_nothing(unread)
                # In a system-audio mode, a dead-silent loopback means the
                # sound the user heard was playing on a DIFFERENT output
                # device than the Windows default - tell them exactly that.
                mode = (self._session_audio_mode
                        or self._cfg().get("meeting_audio_mode", ""))
                loop_peak = float(getattr(self.app.recorder, "_loopback_peak", 0.0) or 0.0)
                if mode in ("smart_meeting", "system_only") and loop_peak < 0.01:
                    msg = ("No system audio reached the recorder - the sound you "
                           "played is going to a different output device than the "
                           "Windows default one (for example headphones).\n\n"
                           "Make the device you actually listen on the default "
                           "output in Windows sound settings, then start the "
                           "meeting again.")
                self.proc_signals.finished.emit("", msg)
                return

            # A recording that ends before this transcript does (the ~2-hour cap, or
            # this part's sound was not saved) is marked in meta before the transcript
            # is written: Identify speakers must never rebuild the transcript from it
            # (it would replace the whole meeting with the part the recording has).
            if self._recording_ends_early(part_path, bool(text)):
                self._write_meta(**{meeting_store.META_RECORDING_CUT_SHORT: True})

            # The plain transcript is safe on disk BEFORE the speaker pass: that
            # pass is the longest step (minutes to half an hour for a long
            # meeting) and an app that is closed, crashes or is killed during it
            # used to take the whole transcript with it (transcript.txt was only
            # written after it). The final write below replaces it.
            self._save_plain_transcript_early(prior)
            self._note_cloud_words(rec)             # where the words came from (before any re-read)
            self._note_unread_pieces(rec)           # parts the cloud never read (Armenian): a notice

            if getattr(rec, "_full_audio_truncated", False) is True:
                # The recorder stops keeping full audio at its memory cap
                # (~2 h). Speaker labels come from that audio, so they would
                # REPLACE the complete live transcript with one that ends at the
                # cap - keep the complete one (and skip the long diarization).
                self._transcript_notices.append(self._recording_cap_notice())
                self._emit_status("Long meeting - keeping the full transcript "
                                  "(the saved recording ends at the 2-hour cap)…")
            else:
                # Upgrade to a speaker-labelled transcript: re-transcribe the
                # full audio with timestamps and label each segment by SOURCE (the
                # microphone is "You"). A mic + system sound meeting stops there
                # ("You" / "Them"): the notes come next and the people on the call
                # are told apart afterwards, in the background (segments.json +
                # SpeakerFollowUp). Any other meeting still gets the whole pass
                # here ("Speaker 1/2/3: ..."). When it cannot be done the plain
                # transcript stays - and the notices say why, with a way to retry.
                attributed = ""
                self._labels_from_pieces = False
                try:
                    attributed = self._build_attributed_transcript()
                    if attributed:
                        self._final_transcript = attributed
                        # That pass re-transcribed ALL the retained audio, so
                        # chunks that failed live are covered now; audio a dead
                        # device never captured still isn't. (A cloud session's
                        # labels come from its live pieces: nothing was re-read,
                        # so a piece that failed stays missing.)
                        if not capture_failed and not self._labels_from_pieces:
                            failure = ""
                except Exception as e:
                    logger.warning("Speaker attribution failed, using plain transcript: %s", e)
                    self._add_notice(meeting_speakers.notice_for(meeting_speakers.R_ERROR))
                if not attributed or self._labels_from_pieces:
                    self._note_live_gaps()
            self._note_quiet_stretches()

            if failure:
                reason = failure.rstrip(". ")
                marker, notice = (
                    ("The recording stopped here",
                     f"The recording stopped early: {reason}. The transcript and "
                     "notes cover what was captured.")
                    if capture_failed else
                    ("Part of the audio couldn't be transcribed",
                     f"Part of the audio couldn't be transcribed: {reason}. The "
                     "transcript and notes cover the rest."))
                self._final_transcript = f"{self._final_transcript}\n\n— {marker} —".strip()
                self._transcript_notices.insert(0, notice)

            # A resumed meeting continues its earlier transcript.
            if prior:
                new_part = self._final_transcript.strip()
                self._final_transcript = (
                    f"{prior}\n\n— Resumed {time.strftime('%Y-%m-%d %H:%M')} —\n\n{new_part}"
                    if new_part else prior)

            # Persist the transcript to disk IMMEDIATELY - before the summary -
            # so a summary failure (missing key, network, server error) can never
            # lose the recording. This is the durable copy alongside chunks.jsonl.
            try:
                if self._meeting_dir:
                    # Atomic: the file is the old one or this one, whatever happens.
                    if not meeting_store.write_transcript(self._meeting_dir, self._final_transcript):
                        raise OSError("could not write transcript.txt")
                    self._transcript_saved.set()        # a Quit from here on keeps it
                    self._keep_segments()               # what the names that come after the notes need
                    self._transcript_written()          # the open meeting reads it; its chat can answer
            except Exception:
                logger.warning("Could not save the meeting transcript", exc_info=True)

            # 2. Summarize as a separate step so Retry can re-run just this
            # part on the saved transcript (no re-record).
            self._summarize_and_finish()
        except Exception as e:
            self._segment_saved.set()
            self.proc_signals.finished.emit("", str(e))

    # ── speaker labels ──
    def _add_notice(self, text):
        """A caveat about the transcript (shown above the notes, saved in meta),
        once."""
        if text and text not in self._transcript_notices:
            self._transcript_notices.append(text)

    def _drop_speaker_notices(self):
        """A new speaker pass supersedes the old one's "labels weren't added"."""
        self._transcript_notices = [n for n in self._transcript_notices
                                    if not meeting_speakers.is_speaker_notice(n)]

    def _decode_language(self):
        """The language to decode a recording again in: "multi" stays mixed (the
        recorder decodes mixed languages per window), otherwise the language the
        meeting's live pieces found."""
        setting = speech_langs.normalize(
            self._session_language or self._cfg().get("meeting_language")
            or self._cfg().get("language") or "", default="")
        if setting == "multi":
            return "multi"
        if setting and setting != "auto":
            return setting              # the language that was SET: never a guess from the live pieces
        return self._final_lang or None

    def _build_attributed_transcript(self):
        """Re-transcribe the meeting's full audio and label who spoke. A mic +
        system sound meeting (both tracks kept and saved) and one recorded from the
        system sound only get the fast half: "You:" for the microphone, "Them:" for
        everyone on the call - the notes are written from that at once, and
        segments.json keeps the segments so the background pass can turn "Them"
        into "Speaker N" later (see the module notes). Any other meeting (the mixed
        audio only: a microphone-only one, or the tracks could not be kept) gets the
        whole pass here, as before: the mixed audio is diarized into "Speaker N:".
        Returns "" when no labels could be made - the caller then keeps the plain
        transcript - and then says why (one log line and a notice for the meeting
        with the way to try again) unless the recording was simply too short or
        silent to label. Runs on the processing thread after the live pieces drained."""
        rec = self.app.recorder if self.app else None
        if rec is None:
            return ""
        self._drop_speaker_notices()
        self._sources_part = None
        audio = rec.get_full_audio()
        if audio is None or len(audio) < diarization.SAMPLE_RATE:  # < 1s
            # Nothing to label - no problem, no notice (and not a warning).
            logger.info("Speaker labels skipped (%s): %s s retained", meeting_speakers.R_TOO_SHORT,
                        0 if audio is None else round(len(audio) / 16000.0, 2))
            return ""
        mic = system = None
        mode = self._session_audio_mode
        getter = getattr(rec, "get_full_audio_tracks", None)
        if mode == "smart_meeting" and callable(getter):
            try:
                tracks = getter()
                if tracks:
                    mic, system = tracks
            except Exception:
                logger.warning("The mic and system sound tracks could not be read", exc_info=True)
        # Notes first needs the recording's files (the names are found from them later).
        part_path = self._segment_part_path
        call_only = bool(mode == "system_only" and mic is None and part_path is not None)
        notes_first = bool(part_path is not None and (
            (mic is not None and system is not None and self._tracks_saved) or call_only))
        # A Gusan Cloud meeting with the mixed recording only (microphone only: one room - or its two tracks could
        # not be kept): nothing slow runs here. The notes come from the transcript as it is, and the speakers follow
        # them like a call's do - Gusan Cloud (cloud_speakers), or when the cloud can't, the voice prints on this
        # computer (meeting_speakers.refine_meeting, kind "room"). The founder, 2026-12-05: "do it all".
        room = bool(part_path is not None and mic is None and system is None and not call_only
                    and self._meeting_dir and self._wants_cloud_speakers(self._meeting_dir))
        plan = self._reread_plan(rec)
        if room:
            self._sources_part = self._room_entry(part_path, None if plan is _KEEP_PLAIN else plan[0], audio)
            if self._sources_part is not None:
                logger.info("Speaker labels: a one-room Gusan Cloud meeting - the speakers follow the notes")
                return ""
        if plan is _KEEP_PLAIN:
            return ""
        reader, model = plan
        out = meeting_speakers.build_transcript(
            rec, [meeting_speakers.Part(audio=audio, mic=mic, system=system, call_only=call_only)],
            language=self._decode_language(), privacy=bool(self._cfg().get("privacy_mode")),
            status=self._emit_status, names=self._speaker_names, **self._call_kw(),
            diarize=not notes_first,
            reader=reader, model=model)
        self._labels_from_pieces = bool(reader is not None and out.texts)
        if out.notice and not meeting_speakers.is_benign(out.reason):
            self._add_notice(out.notice)
        text = (self._named_texts(out) or [""])[0]           # a continued meeting keeps its speakers' names
        if notes_first and out.texts and out.parts:
            self._sources_part = self._segments_entry(part_path, out, len(audio) / float(diarization.SAMPLE_RATE),
                                                      text=text)
        return text

    def _named_texts(self, out, folder=None):
        """The texts of a speaker step (an Outcome) as they are written: their canonical labels with the names the
        meeting has (speaker_map.settle - a name the person set stays on its speaker; the one-name rule's name is
        kept in meta). The step's own texts when it has no canonical ones or something fails."""
        texts = list(getattr(out, "texts", None) or [])
        canon = list(getattr(out, "canonical", None) or [])
        if not texts or len(canon) != len(texts):
            return texts
        one = getattr(out, "speakers", 0) == 1 and getattr(out, "mode", "") in ("sources", "call")
        try:
            return speaker_map.settle(folder or self._meeting_dir, canon, getattr(out, "auto_names", None) or {},
                                      one_voice=one)
        except Exception:
            logger.warning("The speakers' names could not be put in the transcript", exc_info=True)
            return texts

    @staticmethod
    def _speech_report(rec):
        """The recorder's speech_report() as a dict ({} for a recorder that has none)."""
        getter = getattr(rec, "speech_report", None)
        if not callable(getter):
            return {}
        try:
            report = getter()
        except Exception:
            return {}
        return report if isinstance(report, dict) else {}

    def _live_cloud_words(self, rec):
        """Did a cloud engine make words of this take? True for a take on a cloud backend, and
        also when a piece was answered by the cloud and Privacy mode then moved the rest of the
        take onto this computer (the backend reads local by Stop, the words are still the
        cloud's). Those words must not be replaced by a local re-read, now or later."""
        report = self._speech_report(rec)
        if report.get("backend") in _CLOUD_BACKENDS:
            return True
        try:
            return int(report.get("cloud_pieces") or 0) > 0
        except (TypeError, ValueError):
            return False

    def _poor_language(self, rec=None):
        """The name ("Armenian") of the language local Whisper is poor at in THIS session
        (speech_langs.LOCAL_WHISPER_POOR), else "": the language the session was started with, else
        the Meetings / Dictation setting, else - for "auto" - the one the recorder reports or the live
        pieces found. "multi" counts when a language the user mixes is one."""
        try:
            cfg = self._cfg()
            setting = speech_langs.normalize(
                self._session_language or cfg.get("meeting_language") or cfg.get("language") or "",
                default="")
            if setting in ("", "auto"):
                setting = (speech_langs.normalize(self._speech_report(rec).get("language"), default="")
                           or speech_langs.normalize(self._final_lang, default=""))
            return speech_langs.local_whisper_poor(setting, cfg)
        except Exception:
            return ""

    def _keeps_cloud_words(self, rec):
        """Must the words of this take stay as they are - never be replaced by reading the recording
        again with local Whisper? True for a take whose words came from the cloud (_live_cloud_words)
        when it is a Live Assistant session (always) or a session in a language local Whisper is
        poor at (Armenian: Whisper's text there is far worse than the cloud's), or a meeting whose own
        "Transcribes with" pick is a cloud one (meeting_speech_model: chosen for its words)."""
        if not self._live_cloud_words(rec):
            return False
        speech = self._session_speech
        picked_cloud = bool(speech and speech[0] in ("managed", "google"))
        return self._source == "live_assist" or picked_cloud or bool(self._poor_language(rec))

    def _local_session_model(self, rec):
        """The model on this computer that reads THIS session when it is not simply Dictation's: the Armenian model
        (_local_armenian_model), or the one picked for the session (Meetings' / the Live Assistant's Transcribes
        with). "" otherwise. Kept in meta.json (``speech_model``) for later re-reads."""
        armenian = self._local_armenian_model(rec)
        if armenian:
            return armenian
        speech = self._session_speech
        if speech and speech[0] == "local" and speech[1]:
            report = self._speech_report(rec)
            if report.get("backend") in (None, "", "local"):
                return str(speech[1])
        return ""

    def _local_armenian_model(self, rec):
        """The Armenian speech model's id when THIS take's words are read by it on this computer (the
        recorder says: a local take whose model, in the take's language, is that one), else "". It is
        kept in meta.json (``speech_model``): the recording is read again later (Identify speakers, an
        interrupted meeting) and Whisper would replace its words with a far worse Armenian text."""
        try:
            import speech_hy
            report = self._speech_report(rec)
            model = str(report.get("whisper_model") or "")
            return model if report.get("backend") == "local" and speech_hy.is_hy_model(model) else ""
        except Exception:
            return ""

    @staticmethod
    def _saved_speech_kwargs(folder):
        """{"model": <id>} for meeting_speakers.build_transcript when a saved session's words were a model of
        its own (meta ``speech_model``: the Armenian model, or a model picked on the Meetings card): the
        recording is read with it again. {} otherwise (Dictation's model, as always)."""
        try:
            import hardware
            import speech_hy
            value = str(meeting_store.load_meta(folder).get("speech_model") or "")
            return {"model": value} if (speech_hy.is_hy_model(value) or hardware.is_speech_id(value)) else {}
        except Exception:
            return {}

    def _note_cloud_words(self, rec):
        """A session says in meta.json where its words came from (transcribed_with "cloud"): a
        later Identify speakers or recovery must not read the recording again with local Whisper and
        replace them. That is every Live Assistant session whose words are the cloud's, and a Meetings
        or calendar session in a language local Whisper is poor at. A meeting of its own whose words
        are the computer's carries no such mark; a continued one keeps the mark it has."""
        if self._keeps_cloud_words(rec):
            self._write_meta(transcribed_with=TRANSCRIBED_CLOUD)
        elif self._source == "live_assist" and self._resume_dir is None:
            self._write_meta(transcribed_with=None)

    def _reread_plan(self, rec):
        """How the final labels get their segments: (reader, model) for
        meeting_speakers.build_transcript, or _KEEP_PLAIN. DECISION (Gusan 2.0.1): the re-read of
        the recording (AudioRecorder.transcribe_segments) is ALWAYS local Whisper, and what it
        finds REPLACES the live transcript. So a Live Assistant session whose words came from
        a cloud engine (a Gusan Cloud or own-key pick, or Dictation's cloud backend under
        Automatic) is not read again: its live pieces, with their own timestamps
        (AudioRecorder.piece_segments), are the segments - the cloud's words stay and only
        the You / Them labels (and later the speaker names) are worked out on them. No word
        times are asked of a cloud model: a piece is the finest grain. A session on a model on
        this computer is read again as always - with ITS model (a Whisper model, or the Armenian
        model, whose own segments they are), not Dictation's. A Meetings or calendar session is
        unchanged - the re-read, Dictation's model - EXCEPT in a language local Whisper is poor at
        (Armenian): when its words came from the cloud it is kept exactly like a Live Assistant one
        (the re-read would replace them with Whisper's much worse text). In any other language the
        re-read replaces them as before.
        _KEEP_PLAIN: a cloud session whose pieces can't be placed in the recording keeps its
        plain transcript (it is never put through local Whisper)."""
        if self._source != "live_assist" and not self._keeps_cloud_words(rec):
            # (a meeting on a model of its own - the Armenian model, or a Whisper model picked on the
            # Meetings card - is read again with that model, never Dictation's)
            speech = self._session_speech
            return None, (speech[1] if speech and speech[0] == "local" and speech[1] else None)
        if self._keeps_cloud_words(rec):
            segments = None
            placer = getattr(rec, "piece_segments", None)
            if callable(placer):
                try:
                    segments = placer()
                except Exception:
                    logger.warning("The live pieces could not be placed", exc_info=True)
            if not segments:
                logger.info("Speaker labels skipped: the live pieces of this cloud session have "
                            "no place in the recording (the plain transcript is kept)")
                return _KEEP_PLAIN
            kept = [dict(s) for s in segments]
            return (lambda audio, **_kw: [dict(s) for s in kept]), None
        speech = self._session_speech
        model = speech[1] if speech and speech[0] == "local" and speech[1] else None
        return None, model

    @staticmethod
    def _segments_entry(part_path, out, seconds, text=None):
        """The segments.json entry of the part the fast speaker step just labelled:
        compact start / end / text / source / speaker id per segment, and the part's block of
        transcript.txt (what the background pass replaces): ``text`` as written, "canon" with the
        canonical labels (the pass finds the block by its ids, speaker_map.py)."""
        segments = []
        for seg in (out.parts[0] if out.parts else []):
            words = str(seg.get("text") or "").strip()
            if not words:
                continue
            try:
                start, end = round(float(seg.get("start", 0.0)), 2), round(float(seg.get("end", 0.0)), 2)
            except (TypeError, ValueError):
                continue
            src = "you" if seg.get("source") == "you" else "them"
            sid = seg.get("sid")
            segments.append({"s": start, "e": end, "t": words, "src": src,
                             "spk": sid if speaker_map.is_sid(sid) else src})
        canon = list(getattr(out, "canonical", None) or [])
        entry = {"audio": Path(part_path).name, "kind": out.mode, "seconds": round(float(seconds), 2),
                 "text": (out.text if text is None else text).strip(), "done": False, "segments": segments}
        if canon:
            entry["canon"] = canon[0].strip()
        return entry

    def _room_entry(self, part_path, reader, audio):
        """The segments.json entry of a one-room Gusan Cloud part (kind "room"): its block is the transcript as it
        stands (nobody labelled yet), its segments the live pieces placed in the recording - every one "them" until
        a pass tells the voices apart. None when there is no transcript to stand for the part."""
        text = (self._final_transcript or "").strip()
        if not text:
            return None
        segments = []
        if reader is not None:
            try:
                got = reader(audio, language=None, should_cancel=None, on_progress=None) or []
            except Exception:
                logger.warning("The live pieces of a one-room meeting could not be placed", exc_info=True)
                got = []
            for seg in got:
                words = str((seg or {}).get("text") or "").strip()
                if not words:
                    continue
                try:
                    start, end = round(float(seg.get("start", 0.0)), 2), round(float(seg.get("end", 0.0)), 2)
                except (TypeError, ValueError):
                    continue
                segments.append({"s": start, "e": end, "t": words, "src": "them", "spk": speaker_map.THEM})
        seconds = len(audio) / float(diarization.SAMPLE_RATE) if audio is not None else 0.0
        return {"audio": Path(part_path).name, "kind": "room", "seconds": round(seconds, 2), "text": text,
                "done": False, "segments": segments}

    def _keep_segments(self):
        """Worker, right after transcript.txt: save this part's segments (added to
        the meeting's earlier parts, if it is a continued one). Only a meeting whose
        segments are on disk is queued for the names that come after the notes."""
        part, folder = self._sources_part, self._meeting_dir
        if not part or folder is None:
            return
        data = meeting_store.load_segments(folder) or {}
        parts = [p for p in (data.get("parts") or []) if isinstance(p, dict) and p.get("audio") != part["audio"]]
        parts.append(part)
        if meeting_store.write_segments(folder, {"version": 1, "parts": parts}):
            self._followup_folder = str(folder)
        else:
            logger.warning("Could not save the meeting's segments; its speakers stay You / Them")

    def _note_live_gaps(self):
        """The live pieces skipped audio because the computer could not keep up,
        and no re-read of the recording replaced them: say so."""
        rec = getattr(self.app, "recorder", None) if self.app else None
        try:
            health = rec.chunk_health() if callable(getattr(rec, "chunk_health", None)) else {}
            lost = float(health.get("dropped_sec", 0.0) or 0.0)
        except Exception:
            return
        if lost >= 30.0:
            self._add_notice("The live transcript skipped about %d min of the meeting because the "
                             "computer couldn't keep up. The recording has everything."
                             % max(1, round(lost / 60.0)))

    def _note_quiet_stretches(self):
        """A long stretch in which neither the microphone nor the call made any
        sound is almost always a device that stopped delivering - say when, so a
        transcript that "ends early" is understood."""
        rec = getattr(self.app, "recorder", None) if self.app else None
        try:
            stretches = rec.quiet_stretches() if callable(getattr(rec, "quiet_stretches", None)) else []
        except Exception:
            return
        if not stretches:
            return
        total = self._duration_sec()
        start, end = max(stretches, key=lambda s: s[1] - s[0])
        at_end = total and end >= total - 90          # it runs to the end of the recording
        span = ("from %s to the end" % meeting_store.format_duration(start)) if at_end else \
            ("from %s to %s" % (meeting_store.format_duration(start), meeting_store.format_duration(end)))
        self._add_notice(
            "No sound reached Gusan %s of the recording, neither from the microphone nor from the "
            "call. If the meeting was still going, check the microphone and the speaker output in "
            "Windows sound settings." % span)

    def _recorder_name(self):
        """The signed-in person's first name from their profile ('' for a guest or without one): who "You" is in the
        transcript. Never made up from an email address."""
        try:
            import account_actions
            return account_actions.first_name(self.app, email_fallback=False)
        except Exception:
            return ""

    def _notes_input(self, with_invite=True):
        """What the notes engine is given: the calendar invite's title, people and
        agenda (invite_context.notes_header - framed as data, empty for a generic
        title, nobody and no agenda) in front of the transcript, then the user's
        own notes. For an AI engine, a transcript with "You:" lines also gets one
        line saying who You is (the profile name). The bare transcript when there
        is nothing to put in front of it."""
        transcript = self._final_transcript or ""
        header = (invite_context.notes_header(self._meeting_title, self._meeting_attendees,
                                              self._meeting_agenda) if with_invite else "")
        if with_invite and re.search(r"(?m)^You:", transcript):
            who = invite_context.recorder_line(self._recorder_name())
            if who:
                header = (header + "\n" + who) if header else who
        note_context = (header + "\n\nTranscript:\n" + transcript) if header else transcript
        if self._user_notes:
            note_context += ("\n\nAdditional visual meeting notes provided by "
                             f"attendee:\n{self._user_notes}")
        return note_context

    def _summarize_and_finish(self):
        """Generate the AI notes for the already-finalized transcript and emit
        the result. Idempotent and safe to call again (Retry / Rewrite notes)
        without re-recording or re-transcribing."""
        try:
            transcript = self._final_transcript or ""
            if not transcript.strip():
                self.proc_signals.finished.emit("", "No transcript to summarize.")
                return

            # Resolve the engine with Pro routing - a signed-in Pro user runs
            # through the managed cloud (no BYO key). For a non-Pro user whose
            # configured engine is cloud-without-a-key, degrade to the local
            # rule-based summary so notes always generate instead of erroring
            # (which used to strand the whole recording).
            engine, engine_config = self.app._resolve_action_engine(
                action_model=self._effective_notes_engine())
            # Signed-in Free can spend their one cloud meeting note. The server
            # counts it (note_ref is this meeting, so a retry does not take another).
            if engine == actions.API_MANAGED_ID and not (engine_config or {}).get("_managed_token"):
                token = None
                auth = getattr(self.app, "auth", None)
                if auth is not None and getattr(auth, "is_authenticated", False):
                    try:
                        token = auth.get_access_token()
                    except Exception:
                        token = None
                if token:
                    engine_config = dict(engine_config or {})
                    engine_config["_managed_token"] = token
            if engine == actions.API_MANAGED_ID and engine_config is not None:
                engine_config = dict(engine_config)
                engine_config["_note_ref"] = str(getattr(self, "_meeting_dir", "") or "")
            info = actions.ACTION_MODELS.get(engine, {})
            kind = info.get("kind")
            # Key check is PROVIDER-aware: a Google key only counts for the
            # Gemini engine (matching actions.process's own fallback).
            has_key = actions.engine_has_key(engine, self.app.cfg)
            has_token = bool((engine_config or {}).get("_managed_token"))
            downgraded_from = ""
            if (kind == "cloud" and not has_key) or (kind == "managed" and not has_token):
                # Degrading keeps the notes alive - but NEVER silently: the
                # notice says what happened, and Retry stays offered.
                downgraded_from = engine_label(engine, self._cfg()) if kind == "managed" \
                    else info.get("label", engine)
                engine = actions.RULE_BASED_ID
            used = engine
            if (engine_config or {}).get("privacy_mode") and kind in ("cloud", "managed"):
                used = actions.RULE_BASED_ID       # actions.process does the same

            # The built-in formatter reads every line as speech, so the invite's
            # header (and its agenda bullets) goes only to an AI engine.
            note_context = self._notes_input(with_invite=used != actions.RULE_BASED_ID)
            self._emit_status("Writing notes…")
            self._allowance_used = False
            try:
                notes = actions.process(
                    note_context,
                    actions.ACTION_MEETING_NOTES,
                    source_lang=self._final_lang or "auto",
                    target_lang="en",
                    model=engine,
                    config=engine_config,
                )
            except actions.ActionError as e:
                if getattr(e, "code", "") != "allowance_used":
                    raise
                # The month's cloud note is spent. Say so, and still write notes
                # with the built-in formatter so the recording isn't left blank.
                self._allowance_used = True
                downgraded_from = downgraded_from or "Gusan Cloud"
                notes = actions.process(
                    self._notes_input(with_invite=False),
                    actions.ACTION_MEETING_NOTES,
                    source_lang=self._final_lang or "auto",
                    target_lang="en",
                    model=actions.RULE_BASED_ID,
                    config=engine_config,
                )
                used = actions.RULE_BASED_ID
            # One clean shape for every action item and no empty section, whatever the engine wrote ('Owner: Them',
            # 'Owner: , Due: ', 'None.'): notes.md, the history entry and every export start from this text. "You"
            # becomes the person's own name, because notes are shared. A cut-off answer (CutShort) is said above them.
            cut = bool(getattr(notes, "cut", False))
            cleaned = rich_text.clean_notes(notes, me=self._recorder_name())
            notes = cleaned if cleaned.strip() else notes          # never turn whatever the engine wrote into nothing
            self._summary_downgraded = bool(downgraded_from)
            self._notes_notice = ""
            if cut:
                in_discussion = re.search(r"^#{2,3}\s*Discussion\b", notes, re.M | re.I)
                self._notes_notice = NOTES_CUT_NOTICE if in_discussion else NOTES_CUT_EARLY_NOTICE
            if getattr(self, "_allowance_used", False):
                self._notes_notice = ("You've used this month's free cloud meeting note. "
                                      "These notes come from the built-in formatter. "
                                      "Gusan Pro includes unlimited cloud notes.")
                downgraded_from = ""
            elif downgraded_from:
                reason = ("sign in with a Pro account to use it" if kind == "managed"
                          else "add its API key to use it")
                # Shown above the notes and kept in meta - never written into
                # notes.md, so Copy, Word and Notion exports stay clean.
                self._notes_notice = (f"{downgraded_from} isn't set up - {reason}. These "
                                      "notes come from the built-in formatter; pick another "
                                      "engine and try again for AI notes.")

            # Save finalized artifacts. Best-effort: a failure to WRITE the
            # sidecar files must never turn a finished summary into an error.
            try:
                if self._meeting_dir:
                    with open(self._meeting_dir / "notes.md", "w", encoding="utf-8") as f:
                        f.write(notes)
            except Exception:
                logger.warning("Could not save meeting artifacts", exc_info=True)
            self._write_meta(**self._result_meta(
                notes_engine=used, notes_engine_label=engine_label(used, self._cfg()), notes_error=None,
                **{speaker_map.CHANGED_KEY: None}))          # (the notes have the speakers' names now)
            self._notes_saved.set()
            self._name_meeting(notes, engine, engine_config, used)
            self._save_history_entry(notes)

            self.proc_signals.finished.emit(notes, "")
        except Exception as e:
            self.proc_signals.finished.emit("", str(e))

    def _name_meeting(self, notes, engine, engine_config, used):
        """Worker thread: a meeting that still has the app's placeholder name ("Meeting · Tue 14:30") gets one from the
        notes just written - one short call to the engine that wrote them (a Free person's cloud note covers it: same
        note_ref). Waits up to TITLE_WAIT_S so the name is in the History entry and the notes page; a slower engine
        still saves it, a moment later. A title the person typed or the calendar gave is never touched. Never raises."""
        try:
            folder = self._meeting_dir
            if not folder or used == actions.RULE_BASED_ID or not (notes or "").strip():
                return                                       # no AI wrote these notes: no AI names them
            if not meeting_titles.wants_title(meeting_store.load_meta(folder)):
                return
            lang, found, done = self._final_lang or "auto", [], threading.Event()

            def work():
                try:
                    raw = actions.process(meeting_titles.title_input(notes), actions.ACTION_MEETING_TITLE,
                                          source_lang=lang, target_lang="en", model=engine, config=engine_config)
                    title = meeting_titles.clean_title(raw)
                    if not title:
                        meeting_store.mark_title_tried(folder)          # it answered, and not with a title: not again
                    elif meeting_store.set_auto_title(folder, title):
                        found.append(title)
                except Exception:
                    logger.info("Could not name the meeting from its notes", exc_info=True)   # tried again later
                finally:
                    done.set()
            threading.Thread(target=work, daemon=True).start()
            if done.wait(TITLE_WAIT_S) and found and self._meeting_dir == folder:
                self._meeting_title = found[0]
        except Exception:
            logger.warning("Could not name the meeting", exc_info=True)

    def _save_plain_transcript_early(self, prior=""):
        """Worker thread: this run's transcript as it is now (a resumed meeting's
        earlier part first), written atomically to transcript.txt before the
        speaker pass starts. Best-effort: never raises, never blocks the run."""
        folder = self._meeting_dir
        text = (self._final_transcript or "").strip()
        if not folder or not text:
            return
        if prior:
            text = f"{prior}\n\n\u2014 Resumed {time.strftime('%Y-%m-%d %H:%M')} \u2014\n\n{text}"
        try:
            import os
            import tempfile
            path = Path(folder) / "transcript.txt"
            fd, tmp = tempfile.mkstemp(prefix=".transcript.", suffix=".tmp", dir=str(folder))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(text)
                os.replace(tmp, path)
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
            self._transcript_saved.set()        # a Quit from here on keeps this complete one
        except Exception:
            logger.warning("Could not save the plain transcript before the speaker pass", exc_info=True)

    def _save_history_entry(self, notes):
        """Worker thread, right before ``finished``: persist the notes + full
        transcript to the app history (like dictations) so they are findable in
        the History tab later - unless the user disabled history or is in
        Privacy Mode. A rewrite of a saved meeting is already there. Never
        raises."""
        try:
            cfg = self._cfg()
            if not self._rewrite_only and cfg.get("save_history", True) and not cfg.get("privacy_mode", False):
                import history as hist
                entry = (f"{self._meeting_title} - Meeting Notes\n\n{notes}"
                         f"\n\n--- Full Transcript ---\n\n{self._final_transcript}")
                hist.save_entry(entry, self._final_lang or "", "meeting",
                                audio_dir=self._meeting_dir)
        except Exception:
            pass

    def _result_meta(self, **extra):
        """Meta after a processing run. New notes are unseen - except a rewrite
        the user asked for from the notes they are looking at."""
        fields = {"notices": self.notices(), "notes_notice": self._notes_notice or None,
                  META_NOTES_PENDING: None}       # this run wrote them (or said why not)
        if not self._rewrite_only:
            fields["seen"] = False
        if self._final_lang:
            fields["language"] = self._final_lang
        fields.update(extra)
        return fields

    # ── outcome (GUI thread) ──
    def _on_processing_finished(self, notes, error_msg):
        self._transcript_pending = ""           # whatever the run did, nothing is waiting for a transcript now
        # The session's AI work is over (notes or not): free the local model
        # now rather than idling with it for minutes.
        if self.app and hasattr(self.app, "release_models_after_session"):
            try:
                self.app.release_models_after_session()
            except Exception:
                pass
        if self._identify_only:
            self._finish_identify(notes)
            return
        self.last_run_speakers = False
        self._saved_audio_run = False
        self._recover_audio = False
        transcript = self._final_transcript or ""
        folder = str(self._meeting_dir or "")
        self._rewrite_only = False

        if error_msg:
            self._track("meeting_notes_failed", {
                "minutes": self._meeting_minutes,
                "transcript_kept": bool(transcript.strip()),
            })
            self._failed = True
            self.last_error = error_msg
            self._final_notes = ""
            self.last_notes_new = False
            if transcript.strip():
                # The recording is NOT lost: the transcript is kept and the
                # notes can be retried (resume state kept for that).
                self.state = STATE_DONE
                self._write_meta(**self._result_meta(notes_error=error_msg))
                code = ERR_NOTES
            else:
                # A true capture failure (nothing transcribed).
                self.state = STATE_IDLE
                self._clear_resume_state()
                if self._meeting_dir and Path(self._meeting_dir).is_dir():
                    self._write_meta(notes_error=error_msg, seen=False, **{META_NOTES_PENDING: None})
                code = ERR_EMPTY
            self._emit_state()
            self.finished.emit(folder, "", error_msg)
            self.error.emit(code, error_msg)
            self._queue_speaker_pass()          # the transcript is kept: its names can follow
            return

        self.state = STATE_DONE
        self._failed = False
        self.last_error = ""
        self._final_notes = notes
        # First notes of this meeting - not a rewrite (also: not the retry of a
        # rewrite that failed, which still had its old notes).
        self.last_notes_new = not self._had_notes
        self._had_notes = self._had_notes or bool((notes or "").strip())
        self._clear_resume_state()

        # (The app history entry was saved by the worker, before this slot: see
        # _save_history_entry - the whole history file is rewritten, ~0.5 s once
        # it holds a few long meetings, which must never be the window's wait.)

        telemetry.track("meeting_notes_completed", {"minutes": self._meeting_minutes},
                        self._cfg(), APP_VERSION)
        if getattr(self, "_allowance_used", False) and self.app is not None:
            self._allowance_used = False
            upsell = getattr(self.app, "_pro_upsell", None)
            if callable(upsell):
                try:
                    upsell("Meeting notes")
                except Exception:
                    logger.debug("upgrade prompt failed", exc_info=True)
        self._emit_state()
        self.finished.emit(folder, notes, "")
        self._queue_speaker_pass()              # notes first, the people on the call after

    # ── the names, after the notes ──
    def _queue_speaker_pass(self):
        """GUI thread, after ``finished``: a meeting this run labelled by source only
        (segments.json is on disk) is queued for the background speaker pass. It
        starts at once when nothing else needs the computer, else when that is over."""
        folder, self._followup_folder = self._followup_folder, ""
        if folder:
            self._followup.enqueue(folder)

    def _speaker_pass_blocker(self):
        """Any thread: what needs the computer more than the speaker pass - and so what the
        pass is waiting for ("" when nothing does). "recording": a meeting or Live Assistant
        session being recorded (paused too). "notes": the Stop of one (its recording is being read
        again, its notes written), notes being rewritten (the local model uses the processor, and
        the transcript the notes come from must not change under them), an Identify speakers run.
        "dictation": a dictation, or one still being written. "file": an Audio to text job. A check
        that fails counts as busy ("busy")."""
        try:
            if self.state == STATE_RECORDING:
                return "recording"
            if self.state == STATE_PROCESSING:
                return "notes"
            app = self.app
            if app is None:
                return ""
            if getattr(app, "is_rec", False) is True or getattr(app, "_busy", False) is True:
                return "dictation"
            if getattr(app, "_file_job_running", False) is True:
                return "file"
            return ""
        except Exception:
            return "busy"

    def _speaker_pass_blocked(self):
        """Any thread: does something need the computer more than the speaker pass?"""
        return bool(self._speaker_pass_blocker())

    def _run_speaker_pass(self, folder, should_cancel, status):
        """The follow-up's worker: one meeting's pass (meeting_speakers.refine_meeting).
        Uses nothing of the session's own meeting (a new one may be starting): the
        folder, and Privacy mode as it is NOW. ``status`` is the follow-up's PassStatus: its
        progress and its dict of finished voice prints (kept between the tries of one job)
        go on to the pass.

        A Gusan Cloud meeting of a Pro account is told apart in the cloud first (cloud_speakers, 2.1.12: the speech
        model's own speaker labels, the whole recording at once); when the cloud can't now, the local pass runs as
        before - or, when that has nothing to do, the meeting says the cloud couldn't."""
        cloud = self._cloud_speaker_pass(folder, should_cancel, status)
        if cloud is not None:
            return cloud
        return meeting_speakers.refine_meeting(
            folder, privacy=bool(self._cfg().get("privacy_mode")), status=status,
            should_cancel=should_cancel, names=self._speaker_names, **self._call_kw(folder),
            progress=getattr(status, "progress", None), resume=getattr(status, "resume", None))

    def _cloud_speaker_pass(self, folder, should_cancel, status):
        """Gusan Cloud's speaker pass for ``folder`` (cloud_speakers.refine), or None: the meeting doesn't want it, or
        the cloud can't now and the local pass has something to do. Never raises."""
        try:
            import cloud_speakers
        except Exception:
            return None
        try:
            app = self.app
            auth = getattr(app, "auth", None) if app is not None else None
            cfg = self._cfg()
            meta = meeting_store.load_meta(folder)
            if not (cloud_speakers.wanted(meta, cfg, auth) and cloud_speakers.pending(meta)):
                return None
            api = cloud_speakers.Api(lambda: auth.get_access_token() if auth is not None else None)
            return cloud_speakers.refine(folder, api=api, language=cloud_speakers.language_of(meta), status=status,
                                         should_cancel=should_cancel)
        except cloud_speakers.Unavailable as e:
            logger.info("Speakers in Gusan Cloud: not now (%s)", e.code)
        except Exception:
            logger.warning("Speakers in Gusan Cloud failed", exc_info=True)
        if meeting_speakers.refinable(folder):
            return None                                   # the local pass tells the call apart, as before
        return meeting_speakers.PassResult(meeting_speakers.PassResult.FAILED, meeting_speakers.R_CLOUD_FAILED)

    def _speakers_changed(self, folder):
        try:
            self.speakers_changed.emit(str(folder))
        except RuntimeError:
            pass                                 # session already destroyed

    def _resync_after_speakers(self, folder):
        """GUI thread: a meeting's pass changed. When it has ended and that meeting
        is the one this session still holds (its notes just came out), take the
        transcript and notices as the pass left them - a Retry on the open meeting
        must not write its notes from the You / Them text, nor lose the notice."""
        try:
            if self.state not in (STATE_DONE, STATE_IDLE) or self._meeting_dir is None:
                return
            if self._followup.state(folder):
                return
            if Path(folder).resolve() != Path(self._meeting_dir).resolve():
                return
            if not (self._final_transcript or "").strip():
                return
            self._final_transcript = meeting_store.load_transcript(folder).strip() or self._final_transcript
            meta = meeting_store.load_meta(folder)
            notices = meta.get("notices") if isinstance(meta.get("notices"), list) else []
            old_notice = meta.get("notes_notice") or ""
            self._transcript_notices = [str(n) for n in notices if n and n != old_notice]
        except Exception:
            logger.debug("could not refresh the meeting after its speaker pass", exc_info=True)

    def speakers_state(self, folder=None):
        """"" / "waiting" / "running": whether the background speaker pass of
        ``folder`` (or of any meeting) is queued behind other work, or working now."""
        return self._followup.state(folder)

    def speakers_progress(self, folder):
        """What the page says about ``folder``'s speaker pass, as one dict (speaker_followup.snapshot):
        the state, what it is waiting for, the stage and the real progress, the time left, and whether it
        is stopping. Cheap: the page asks every second while its banner is up."""
        try:
            return self._followup.snapshot(folder)
        except Exception:
            logger.debug("speakers_progress failed", exc_info=True)
            return {}

    def speakers_result(self, folder):
        """The one line to say now that ``folder``'s pass has ended - (text, tone) - or None. Given once."""
        try:
            return meeting_speakers.result_line(*self._followup.take_result(folder))
        except Exception:
            logger.debug("speakers_result failed", exc_info=True)
            return None

    def cancel_speaker_followup(self, folder=None):
        """Stop the background speaker pass of ``folder`` (any, with none): the
        meeting stays as it is, "You" and "Them". True when there was one."""
        return self._followup.cancel(folder)

    def stop_speaker_pass(self, folder, timeout=8.0):
        """Cancel ``folder``'s background speaker pass and wait until it has really let
        go of the meeting's files (a delete needs them free). Off the window's thread
        only. True when nothing of it is left."""
        self._followup.cancel(folder)
        return self._followup.wait_idle(folder, timeout)

    def shutdown_speaker_followup(self):
        """The app is quitting: the running pass ends now, the queue is dropped
        (the meetings keep their You / Them transcript)."""
        self._followup.shutdown()

    def rename_speaker(self, folder, sid, name):
        """The People card renames one speaker of a saved meeting (speaker_map.rename): every line of that voice in
        transcript.txt gets the new label in one atomic write and the name is kept in meta.json ("" = back to
        "Speaker N"). Refused while this very meeting is recorded or its transcript or notes are being written (the
        run would write its own text over it); a background speaker pass may be waiting or working - it finds its
        block by the ids. The meeting this session still holds takes the new transcript (Rewrite notes, a Retry and
        the chat read it). Any thread: disk work. Returns speaker_map.Rename."""
        if self.is_busy and self._meeting_dir is not None and self._same_dir(folder, self._meeting_dir):
            return speaker_map.Rename.refused(speaker_map.R_BUSY)
        result = speaker_map.rename(folder, sid, name)
        try:
            if (result.ok and self._meeting_dir is not None and self._same_dir(folder, self._meeting_dir)
                    and self.state in (STATE_DONE, STATE_IDLE) and (self._final_transcript or "").strip()):
                self._final_transcript = (result.text or "").strip() or self._final_transcript
        except Exception:
            logger.debug("the session's copy of the transcript was not refreshed", exc_info=True)
        return result

    # ── retry / rewrite ──
    def retry_notes(self, engine=None, folder=None, persist=False):
        """Rewrite only the notes from the saved transcript (no re-record) with
        ``engine`` (None = the meeting's engine). ``folder``: a saved meeting
        other than the one just finished. ``persist`` saves the engine as the
        app's action_model (the 1.x window's Retry did). True when started."""
        if self.is_busy or not self.app:
            return False
        if folder is not None and (self._meeting_dir is None
                                   or Path(folder).resolve() != Path(self._meeting_dir).resolve()
                                   or not self._final_transcript.strip()):
            if not self._load_for_rewrite(folder):
                return False
        # A meeting the app never finished (closed or killed mid-meeting: no
        # transcript.txt, only live pieces and the saved recording) is finished
        # properly: the recording is read again, labelled, saved as
        # transcript.txt - and then the notes are written from THAT. Needs the
        # speech model, so not while a dictation or a file job holds it; then
        # the notes come from the live pieces, as before.
        recover = bool(self._recover_audio) and self._recorder_free()
        if not recover:
            self._recover_audio = False
        if not (self._final_transcript or "").strip() and not recover:
            return False
        # Apply the pick: a retry that can't change the engine would fail
        # identically (same model, same transcript, same context limit).
        if engine:
            self._notes_engine = engine
            if persist:
                self._set_cfg("action_model", engine)
        self.state = STATE_PROCESSING
        self._notes_only = not recover          # the saved transcript: no recorder
        self._saved_audio_run = recover
        self.last_run_speakers = False
        self._cancel_run.clear()
        self._notes_saved.clear()
        self._failed = False
        self.last_error = ""
        self._emit_state()
        try:
            import local_llm
            local_llm.forget_load_failures()           # Retry = really try the model again
        except Exception:
            pass
        self._spawn(self._recover_then_notes if recover else self._summarize_and_finish)
        return True

    def _recorder_free(self):
        """Can a run that reads a saved recording (the speech model) start now?"""
        app = self.app
        if app is None or getattr(app, "recorder", None) is None:
            return False
        if getattr(app, "is_rec", False) is True or getattr(app, "_file_job_running", False) is True:
            return False
        return True

    def _load_for_rewrite(self, folder):
        """Point the session at a saved meeting so its notes can be rewritten."""
        transcript = meeting_store.load_transcript(folder).strip()
        # An interrupted meeting: its recording was saved, its transcript never
        # was (only the live pieces) - retry_notes finishes it from the audio.
        recover = bool(meeting_store.audio_parts(folder)) and not meeting_store.has_transcript_file(folder)
        if not transcript and not recover:
            return False
        meta = meeting_store.load_meta(folder)
        self._recover_audio = recover
        # This meeting's own details, not the last recorded one's.
        self._session_language = None
        self._session_audio_mode = ""
        self._meeting_dir = Path(folder)
        self._chunks_path = self._meeting_dir / "chunks.jsonl"
        self._meeting_title = str(meta.get("title") or "Untitled Meeting")
        self._meeting_attendees = str(meta.get("attendees") or "")
        self._screen_people = meeting_store.screen_people(meta)
        self._people_removed = meeting_store.meta_names(meta, "attendees_removed")
        # Rewrite and Retry build the same header again from what the meeting kept.
        self._meeting_agenda = invite_context.clip_agenda(str(meta.get("agenda") or ""))
        self._final_transcript = transcript
        self._final_notes = meeting_store.load_notes(folder)
        # Notes a Quit left for later are due now, whatever an earlier part of a
        # continued meeting wrote: first notes. Otherwise a rewrite (or the
        # first notes of a meeting whose first attempt failed: nothing on disk).
        self._had_notes = (bool(self._final_notes.strip())
                           and not meta.get(META_NOTES_PENDING))
        self._final_lang = str(meta.get("language") or "")
        self._user_notes = meeting_store.load_my_notes(folder).strip()
        self._my_notes_draft = self._user_notes
        # This meeting's own details, not the last recorded one's: its notes
        # engine is the saved meeting setting (unless retry_notes picks one).
        self._notes_engine = self._cfg().get("meeting_notes_model") or None
        self._source = str(meta.get("source") or "")
        self._calendar_event_id = str(meta.get("calendar_event_id") or "")
        self._summary_downgraded = False
        notices = meta.get("notices") if isinstance(meta.get("notices"), list) else []
        old_notice = meta.get("notes_notice") or ""
        self._transcript_notices = [str(n) for n in notices if n and n != old_notice]
        self._notes_notice = ""
        self._record_started_at = self._record_stopped_at = None   # keep its duration
        self._paused_total = 0.0
        self._clear_resume_state()
        self._meeting_minutes = round(int(meta.get("duration_sec") or 0) / 60, 1)
        # Notes a Quit left for later are the meeting's FIRST notes: a history
        # entry and "unseen", like any finished meeting. Otherwise a rewrite.
        self._rewrite_only = not meta.get(META_NOTES_PENDING)
        return True

    def write_pending_notes(self, folder):
        """Write the notes a Quit (or a Windows log-off) left for later - meta
        notes_pending - from the saved transcript, as that meeting's first
        notes (history entry, unseen, the "Notes ready" notice). True when
        started. A folder with nothing to write them from loses the mark (its
        notes view then shows what there is)."""
        if self.is_busy or not self.app:
            return False
        if not self._load_for_rewrite(folder):
            meeting_store.update_meta(folder, **{META_NOTES_PENDING: None})
            return False
        return self.retry_notes(None)

    # ── a saved recording: finish an interrupted meeting, Identify speakers ──
    def _saved_parts(self, folder):
        """The saved recording's parts for the speaker pass: each part's mix and,
        when the meeting kept them, its microphone and system sound tracks."""
        return [meeting_speakers.Part.from_files(part, mic, system)
                for part, mic, system in meeting_store.audio_tracks(folder)]

    @staticmethod
    def _join_parts(texts, old=""):
        """One transcript from the parts' texts: a "— Resumed —" line between
        parts (the old transcript's own marker lines are reused, in order, when
        there are as many). Parts without speech are left out."""
        import rich_text
        texts = [t for t in texts]
        if len(texts) == 1:
            return texts[0]
        markers = [ln.strip() for ln in (old or "").splitlines() if rich_text.is_marker(ln)]
        out = []
        for i, t in enumerate(texts):
            if not (t or "").strip():
                continue
            if out:
                out.append(markers[i - 1] if len(markers) == len(texts) - 1 else "— Resumed —")
            out.append(t.strip())
        return "\n\n".join(out)

    def _recover_then_notes(self):
        """Worker: finish an interrupted meeting. Its recording was saved but its
        transcript never was (only the live pieces): read the recording again,
        label who spoke, save transcript.txt - then write the notes from that.
        When the recording can't be read the live pieces are saved as
        transcript.txt instead, with a notice saying why there are no labels."""
        folder = self._meeting_dir
        text = live_text = self._final_transcript or ""
        self._transcript_pending = str(folder or "")
        try:
            self._drop_speaker_notices()
            cloud = meeting_store.load_meta(folder).get("transcribed_with") == TRANSCRIBED_CLOUD
            # A cloud session the app never finished kept its live pieces with the recording
            # (meeting_spool): they are the segments, so its words stay and still get their labels.
            reader = self._saved_pieces_reader(folder) if cloud else None
            if cloud and reader is None:
                # A Live Assistant session whose words came from a cloud engine: they are all
                # there is of a good text (for Armenian, local Whisper gives a much worse one).
                self._add_notice(RECOVERED_CLOUD_NOTICE)
            else:
                self._add_notice(RECOVERED_NOTICE)
                self._emit_status("Reading the saved recording…")
                out = meeting_speakers.build_transcript(
                    self.app.recorder, self._saved_parts(folder), language=self._decode_language(),
                    privacy=bool(self._cfg().get("privacy_mode")), status=self._emit_status,
                    names=self._speaker_names, **self._call_kw(),
                    **dict(self._saved_speech_kwargs(folder), **({"reader": reader} if reader else {})))
                self._add_notice(out.notice)
                if out.texts:
                    text = self._join_parts(self._named_texts(out, folder))
        except Exception as e:
            logger.warning("Finishing the interrupted meeting from its recording failed: %s", e,
                           exc_info=True)
            self._add_notice(meeting_speakers.notice_for(meeting_speakers.R_ERROR))
            text = live_text
        if text.strip() and folder is not None:
            self._final_transcript = text
            if meeting_store.write_transcript(folder, text):
                self._transcript_written()
            else:
                logger.warning("Could not save the recovered transcript of %s", folder)
        self._summarize_and_finish()

    @staticmethod
    def _saved_pieces_reader(folder):
        """The live pieces saved with a meeting's one part while it was recorded (meeting_spool), as a
        build_transcript reader - or None (more than one part, none saved, or one without a place)."""
        try:
            import meeting_spool
            parts = meeting_store.audio_parts(folder)
            segments = meeting_spool.piece_segments(parts[0]) if len(parts) == 1 else None
        except Exception:
            return None
        if not segments:
            return None
        kept = [dict(seg) for seg in segments]
        return lambda audio, **_kw: [dict(seg) for seg in kept]

    def identify_speakers(self, folder):
        """Add speaker labels to a saved meeting: its recording is read again (the
        two tracks when it kept them - the microphone is "You" - else the mix),
        who spoke is worked out and transcript.txt is replaced. The old text is
        kept as transcript.before_speakers.txt while this runs. Works for any
        meeting with a recording, also one without a transcript yet - but never
        for one whose recording ends before its transcript does (a meeting past
        the ~2-hour cap: ERR_CUT_SHORT, the transcript would lose the rest). Progress
        comes through ``status``; cancel_identify() stops it. Returns
        (ok, code, message); a refusal also emits error(code, message).

        A meeting whose names the speaker pass can still work out from what it kept (its segments
        and the call's saved sound: meeting_speakers.refinable) is not read again: the same
        background pass as after its notes is queued, in front of the others
        (speaker_followup.enqueue(first=True)) - one banner, one progress, one Cancel, nothing
        locked and no refusal: while a recording or a dictation needs the computer it waits and
        says so. The re-read below is for the meetings that have to be read again."""
        folder_path = Path(folder)
        if folder_path.is_dir() and self._wants_cloud_speakers(folder_path):
            # A Gusan Cloud meeting of a Pro account: told apart in the cloud again (cloud_speakers), the same
            # background pass with its banner - its words are Scribe's then, never a local re-read.
            import cloud_speakers
            cloud_speakers.ask_again(folder_path)
            self._followup.enqueue(str(folder_path), first=True)
            return True, "", ""
        if folder_path.is_dir() and meeting_speakers.refinable(folder_path):
            self._followup.enqueue(str(folder_path), first=True)       # (already queued or running: fine)
            return True, "", ""
        app = self.app
        rec = getattr(app, "recorder", None) if app is not None else None
        if rec is None:
            return self._refuse(ERR_NO_RECORDER, "The recorder isn't ready yet.")
        if self.is_busy:
            return self._refuse(ERR_BUSY, "Wait for the meeting being recorded or saved to finish first.")
        if getattr(app, "_file_job_running", False) is True:
            return self._refuse(ERR_FILE_JOB, _file_job_message())
        if not self._recorder_free():
            return self._refuse(ERR_BUSY, "Finish your dictation first, then try again.")
        folder = Path(folder)
        if not folder.is_dir() or not meeting_store.audio_parts(folder):
            return self._refuse(ERR_NO_AUDIO, "This meeting has no recording to read.")
        cut = self._cut_short_message(folder)
        if cut:
            return self._refuse(ERR_CUT_SHORT, cut)
        if not self._load_for_rewrite(folder):         # no transcript is fine: audio is here
            return self._refuse(ERR_NO_AUDIO, "This meeting has no recording to read.")
        meta = meeting_store.load_meta(folder)
        self._notes_notice = str(meta.get("notes_notice") or "")      # stays with the notes
        self._recover_audio = False
        self._identify_only = True
        self._saved_audio_run = True
        self._notes_only = False                         # uses the speech model
        self._rewrite_only = True
        self._identify_error = ""
        self.last_run_speakers = False
        self._cancel_run.clear()
        self._failed = False
        self.last_error = ""
        # The same meeting's background pass (queued after its notes) would do this very
        # work: the user asked for it now, so that one stands down (and says nothing about it).
        self._followup.cancel(folder)
        self._followup.take_result(folder)
        self.state = STATE_PROCESSING
        self._emit_state()
        self._spawn(self._run_identify)
        return True, "", ""

    @staticmethod
    def _cut_short_message(folder):
        """Why ``folder``'s recording can't give it speaker labels: the recording ends
        before the meeting's transcript (or its live pieces) does, so a transcript
        built from it would lose the rest (meeting_store.recording_cut_short). ""
        when it covers it - or when there is no text yet: then the recording is all
        there is to read."""
        if not meeting_store.load_transcript(folder).strip():
            return ""
        seconds = meeting_store.part_seconds(meeting_store.audio_parts(folder))
        if not meeting_store.recording_cut_short(meeting_store.load_meta(folder), seconds):
            return ""
        if len(seconds) == 1 and seconds[0]:
            where = (f"The saved recording ends at about {meeting_store.format_duration(seconds[0])}, "
                     "before the meeting did")
        else:
            where = "The saved recording doesn't cover the whole meeting"
        return (f"{where}, so adding speaker labels from it would cut the transcript short. "
                "The transcript stays as it is.")

    def cancel_identify(self):
        """Stop an Identify speakers run (the saved transcript stays as it was).
        True when one was running."""
        if not (self._identify_only and self.state == STATE_PROCESSING):
            return False
        self._cancel_run.set()
        return True

    def _run_identify(self):
        """Worker: the Identify speakers run (see identify_speakers). Whatever happens inside, the run
        ends through ``finished``: a failure before anything was touched must not leave the session
        "processing" for ever with an Identifying banner nobody can clear."""
        try:
            self._identify_work()
        except Exception:
            logger.warning("Identify speakers failed", exc_info=True)
            self._identify_error = self._identify_error or meeting_speakers.notice_for(meeting_speakers.R_ERROR)
        self.proc_signals.finished.emit(self._final_notes or "", "")

    def _identify_work(self):
        """The Identify speakers run (see identify_speakers). The old
        transcript is copied to transcript.before_speakers.txt first; the new one
        replaces transcript.txt in one atomic step and only then is the copy
        removed (a cancelled run removes it too - nothing changed). A run that
        fails leaves it, with the old transcript untouched."""
        folder = self._meeting_dir
        backup = None
        # The same meeting's background pass was cancelled by identify_speakers, but it may
        # still be ending (a child process to stop, a file to let go): it shares this run's
        # backup file and could write the transcript. Start only once it is really gone.
        if not self._followup.wait_idle(folder, 30.0):
            logger.warning("The background speaker pass of %s did not stop in time", Path(folder).name)
        self._followup.take_result(folder)
        # identify_speakers refused a recording that ends before the transcript does;
        # once more right before anything is touched: the transcript (and its old
        # copy) must never be replaced by one that stops where the recording does.
        cut = self._cut_short_message(folder)
        if cut:
            logger.warning("Identify speakers stopped: the recording of %s ends before its transcript",
                           Path(folder).name)
            self._identify_error = cut
            return
        try:
            if meeting_store.load_meta(folder).get("transcribed_with") == TRANSCRIBED_CLOUD:
                self._identify_cloud_words(folder)
                return
            old_text = meeting_store.load_transcript(folder) if meeting_store.has_transcript_file(folder) else ""
            if old_text.strip():
                backup = self._backup_transcript(folder)
            self._drop_speaker_notices()
            out = meeting_speakers.build_transcript(
                self.app.recorder, self._saved_parts(folder), language=self._decode_language(),
                privacy=bool(self._cfg().get("privacy_mode")), status=self._emit_status,
                should_cancel=self._cancel_run.is_set, names=self._speaker_names, **self._call_kw(),
                **self._saved_speech_kwargs(folder))
            if out.cancelled:
                logger.info("Identify speakers cancelled; %s is unchanged", folder)
                self._remove_backup(backup)
            elif out.texts:
                text = self._join_parts(self._named_texts(out, folder), old_text)
                if not meeting_store.write_transcript(folder, text):
                    raise OSError("could not write transcript.txt")
                self._remove_backup(backup)
                self._final_transcript = text
                self._add_notice(out.notice)
                self._write_meta(notices=self.notices(),
                                 speakers_at=time.strftime("%Y-%m-%d %H:%M:%S"))
            else:
                self._add_notice(out.notice)
                self._write_meta(notices=self.notices())
                self._identify_error = out.notice or meeting_speakers.notice_for(meeting_speakers.R_ERROR)
        except Exception as e:
            logger.warning("Identify speakers failed: %s", e, exc_info=True)
            self._add_notice(meeting_speakers.notice_for(meeting_speakers.R_ERROR))
            self._identify_error = meeting_speakers.notice_for(meeting_speakers.R_ERROR)
            try:
                self._write_meta(notices=self.notices())
            except Exception:
                pass

    def _wants_cloud_speakers(self, folder):
        """Is ``folder`` a meeting Gusan Cloud tells the speakers of apart (cloud_speakers.wanted)? Never raises."""
        try:
            import cloud_speakers
            app = self.app
            return cloud_speakers.wanted(meeting_store.load_meta(folder), self._cfg(),
                                         getattr(app, "auth", None) if app is not None else None)
        except Exception:
            return False

    def _identify_cloud_words(self, folder):
        """Identify speakers on a meeting whose words came from a cloud engine (a Live Assistant
        session). Its recording is NEVER read again - that is local Whisper, and what it finds
        would replace the cloud's words. What can still be done is the second half of the speaker
        pass, which needs no re-read: tell the people on the call apart from the segments kept at
        Stop (segments.json) and the call's saved sound. A meeting with nothing of that left
        says so and stays as it is."""
        result = meeting_speakers.refine_meeting(
            folder, privacy=bool(self._cfg().get("privacy_mode")), status=self._emit_status,
            should_cancel=self._cancel_run.is_set, names=self._speaker_names, **self._call_kw(folder))
        state = result.state
        if state in (meeting_speakers.PassResult.DONE, meeting_speakers.PassResult.CONCLUDED,
                     meeting_speakers.PassResult.FAILED):
            # (the pass wrote the transcript and its notices itself: take them as it left them)
            text = meeting_store.load_transcript(folder).strip()
            if text:
                self._final_transcript = text
            meta = meeting_store.load_meta(folder)
            notices = meta.get("notices") if isinstance(meta.get("notices"), list) else []
            old_notice = meta.get("notes_notice") or ""
            self._transcript_notices = [str(n) for n in notices if n and n != old_notice]
        if state == meeting_speakers.PassResult.FAILED:
            self._identify_error = result.notice or meeting_speakers.notice_for(meeting_speakers.R_ERROR)
        elif state == meeting_speakers.PassResult.NOTHING:
            # Said where the person looks (the notice above the notes), not only as an error
            # signal nothing on the Meetings page shows.
            self._identify_error = CLOUD_WORDS_KEPT
            self._add_notice(CLOUD_WORDS_KEPT)
            self._write_meta(notices=self.notices())
        # CANCELLED: nothing changed

    @staticmethod
    def _backup_transcript(folder):
        """Copy transcript.txt to transcript.before_speakers.txt; the copy's path,
        or None when it could not be made (the run goes on: transcript.txt is only
        ever replaced whole)."""
        import shutil
        src = Path(folder) / "transcript.txt"
        dst = Path(folder) / meeting_store.BEFORE_SPEAKERS
        try:
            shutil.copyfile(src, dst)
            return dst
        except OSError:
            logger.warning("Could not keep the old transcript before Identify speakers", exc_info=True)
            return None

    @staticmethod
    def _remove_backup(path):
        if path is None:
            return
        try:
            Path(path).unlink()
        except OSError:
            pass

    def _finish_identify(self, notes):
        """GUI thread: the Identify speakers run is over (labels added, nothing
        found, or cancelled): the page reloads the meeting through ``finished``
        and the notes are the ones it had."""
        folder = str(self._meeting_dir or "")
        msg = self._identify_error
        self._identify_error = ""
        self._identify_only = False
        self._saved_audio_run = False
        self._rewrite_only = False
        self.last_run_speakers = True
        self.last_notes_new = False
        self._failed = False
        self.last_error = ""
        self.state = STATE_DONE
        self._clear_resume_state()
        self._emit_state()
        self.finished.emit(folder, notes or "", "")
        if msg:
            self.error.emit(ERR_SPEAKERS, msg)

    # ── quitting ──
    def save_for_quit(self, wait=8.0):
        """The app is quitting (Quit, after the user said so) or Windows is
        logging off / shutting down: keep everything without writing notes.
        A meeting being recorded stops; its recording and the transcript so far
        are saved the way Stop saves them first, and meta marks the notes as
        not written yet (notes_pending) - the next launch writes them. A
        meeting whose notes are being written gets the same mark once its
        recording is on disk (at most ``wait`` s). GUI thread, never a dialog.
        Returns the meeting folder (str), or "" when there was nothing to keep."""
        folder = self._meeting_dir
        if not self.app or folder is None or self.state not in (STATE_RECORDING, STATE_PROCESSING):
            return ""
        if self._saved_audio_run:
            # Identify speakers / finishing an interrupted meeting read the SAVED
            # recording: nothing live is lost by quitting (transcript.txt is only
            # ever replaced whole, at the very end) - never write the stale live
            # pieces of an earlier session over it.
            return ""
        if self.state == STATE_RECORDING:
            self._save_recording_for_quit()
            return str(folder)
        # Notes being written (a Stop's full run, or notes from a transcript).
        if not self._notes_only:
            self._segment_saved.wait(max(0.0, float(wait)))   # the worker saves the WAV first
            # Not "is there a transcript.txt": a continued meeting already has
            # its earlier one, which lacks everything said in this part.
            if not self._transcript_saved.is_set():
                self._write_quit_transcript()
        if self._notes_saved.is_set():
            return str(folder)                                 # they made it
        if self._notes_only and self._rewrite_only and (Path(folder) / "notes.md").is_file():
            return str(folder)        # a rewrite of notes it has: those stay as they were
        self._write_meta(seen=False, **{META_NOTES_PENDING: True})
        return str(folder)

    def _save_recording_for_quit(self):
        now = time.time()
        self._fold_pause(now)
        self._record_stopped_at = now
        started = self._record_started_at
        self._meeting_minutes = (round(self.elapsed_sec(now) / 60, 1) if started else None)
        self._stop_timers()                         # also saves a pending My notes edit
        self._user_notes = (self._my_notes_draft or "").strip()
        try:
            self._flush_my_notes()
        except Exception:
            logger.debug("saving My notes at quit failed", exc_info=True)
        la = getattr(self.app, "live_assist", None)
        if la is not None:
            try:
                la.set_meeting_active(False)
            except Exception:
                logger.debug("Live Assistance didn't take the quit", exc_info=True)
        rec = getattr(self.app, "recorder", None)
        if rec is not None:
            # No post-roll: the record thread ends at its next read and closes
            # its own streams (stop_recording joins it) - never from here.
            req = getattr(rec, "request_abort", None)
            if callable(req):
                try:
                    req()
                except Exception:
                    pass
            try:
                rec.stop_recording()
            except Exception:
                logger.warning("Stopping the recorder at quit failed", exc_info=True)
            # Pieces being transcribed right now still count (a few seconds).
            deadline = time.time() + QUIT_CHUNK_WAIT
            for t in list(getattr(rec, "_chunk_threads", None) or []):
                left = deadline - time.time()
                if left <= 0:
                    break
                try:
                    t.join(timeout=left)
                except Exception:
                    pass
        part_path = self._save_recording_segment()
        self._write_quit_transcript()
        notices = list(self._transcript_notices or [])
        if QUIT_NOTICE not in notices:
            notices.append(QUIT_NOTICE)
        extra = {}
        with self._chunks_lock:
            langs = [c.get("language") for c in self._chunks if c.get("language")]
            has_text = any((c.get("text") or "").strip() for c in self._chunks)
        if langs:
            extra["language"] = max(set(langs), key=langs.count)
        if self._recording_ends_early(part_path, has_text):
            extra[meeting_store.META_RECORDING_CUT_SHORT] = True      # as at Stop
        self._write_meta(seen=False, notices=notices, notes_error=None,
                         **extra, **{META_NOTES_PENDING: True})
        # Last, so a slow disk never costs the recording or the transcript: the
        # two sources apart (the next launch's speaker labels can use them).
        self._save_recording_tracks(part_path)
        self._drop_spool()                          # saved: the copy written while recording goes
        self._restore_recorder_callbacks()
        self.state = STATE_IDLE
        self.paused = False
        self._failed = False
        self._clear_resume_state()
        self._emit_state()

    def _quit_transcript(self):
        """This segment's live pieces in spoken order (the tail Stop would
        transcribe is in the saved recording), after a continued meeting's
        earlier transcript."""
        with self._chunks_lock:
            chunks = sorted(self._chunks, key=lambda c: c.get("index") or 0)
        text = " ".join(t for t in ((c.get("text") or "").strip() for c in chunks) if t)
        prior = (self._resume_prior or "").strip()
        if prior and text:
            return f"{prior}\n\n— Resumed {time.strftime('%Y-%m-%d %H:%M')} —\n\n{text}"
        return prior or text

    def _write_quit_transcript(self):
        text = self._quit_transcript()
        if not text.strip() or not self._meeting_dir:
            return
        try:
            with open(Path(self._meeting_dir) / "transcript.txt", "w", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            logger.warning("Could not save the meeting transcript at quit", exc_info=True)


class MeetingEngine(MeetingCore):
    """The session without Qt: plain callback signals that run on the emitting
    thread. For tests and tools; the app uses MeetingSession."""

    def __init__(self, app=None):
        self._setup(app)

    def _make_signals(self):
        for name, _types in _SIGNALS:
            setattr(self, name, _PySignal())
        self.proc_signals = types.SimpleNamespace(finished=_PySignal())


def get_session(app):
    """The app's one MeetingSession (created on first use and kept as
    ``app.meeting_session``). A None app gets a private session."""
    if app is None:
        return MeetingSession(None)
    session = getattr(app, "meeting_session", None)
    if session is None:
        session = MeetingSession(app)
        try:
            app.meeting_session = session
        except Exception:
            pass
    return session


# ── the Qt session ───────────────────────────────────────────────────────────
try:
    from PySide6.QtCore import QObject as _QObject, QTimer as _QTimer, Signal as _QtSignal
except Exception:          # no Qt (tools): MeetingSession falls back to the plain engine
    _QObject = None

if _QObject is not None:
    class MeetingProcessingSignal(_QObject):
        finished = _QtSignal(str, str)  # notes, error_msg

    class MeetingSession(_QObject, MeetingCore):
        """The app's meeting recorder. Lives on the GUI thread; worker threads
        only emit, and every slot that touches state runs on the GUI thread."""

        state_changed = _QtSignal(str)
        chunk_text = _QtSignal(str)
        live_line = _QtSignal(str, str)
        recap = _QtSignal(str)
        status = _QtSignal(str)
        levels = _QtSignal(float, float)
        finished = _QtSignal(str, str, str)
        error = _QtSignal(str, str)
        speakers_changed = _QtSignal(str)
        transcript_saved = _QtSignal(str)
        people_changed = _QtSignal()
        sig_chunk = _QtSignal(str)
        sig_summary = _QtSignal(str)
        sig_status = _QtSignal(str)
        _piece = _QtSignal(str, str)
        line_translated = _QtSignal(int, str)
        translation_saved = _QtSignal(str)
        _line_tr = _QtSignal(int, str, str)
        live_partial = _QtSignal(str, str)
        _partial = _QtSignal(str, str)
        caption_piece = _QtSignal(str, str, str)
        _cap_piece = _QtSignal(str, str, str)
        caption_line = _QtSignal(str, str, str)
        _cap_line = _QtSignal(str, str, str)

        MY_NOTES_SAVE_MS = 1500
        RECAP_TICK_MS = 1000

        def __init__(self, app=None, parent=None):
            _QObject.__init__(self, parent)
            self._recap_timer = _QTimer(self)
            self._recap_timer.setInterval(self.RECAP_TICK_MS)
            self._recap_timer.timeout.connect(self._maybe_recap)
            self._notes_timer = _QTimer(self)
            self._notes_timer.setSingleShot(True)
            self._notes_timer.setInterval(self.MY_NOTES_SAVE_MS)
            self._notes_timer.timeout.connect(self._flush_my_notes)
            self._setup(app)

        def _make_signals(self):
            # Class-level Qt signals; the processing result crosses threads
            # through its own object, as in 1.9.
            self.proc_signals = MeetingProcessingSignal()

        def _start_timers(self):
            self._recap_timer.start()

        def _stop_timers(self):
            self._recap_timer.stop()
            if self._notes_timer.isActive():
                self._notes_timer.stop()
                self._flush_my_notes()

        def _schedule_my_notes_save(self):
            self._notes_timer.start()
else:
    MeetingProcessingSignal = None
    MeetingSession = MeetingEngine
