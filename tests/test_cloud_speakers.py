"""cloud_speakers: who said what in a Gusan Cloud meeting, told apart in the cloud (2.1.12).

The pure steps (words -> pieces, who is You, the names moved to the new voices, the transcript blocks) and whole
passes on real meeting folders in a temp dir with a fake Gusan Cloud (FakeApi): the transcript is replaced with the
cloud's words and speakers, the names it proves go on, a stopped pass is collected later without sending the sound
again, and anything that goes wrong leaves the meeting as it was."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:
    from tests import test_core  # noqa: F401  (importing installs the stubs)
except ImportError:
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import test_core  # noqa: F401

import cloud_speakers as cs
import meeting_speakers
import meeting_store
import speaker_map
import voice_prints

RATE = 16000


def _real_numpy():
    try:
        import numpy as np
        return np.__name__ == "numpy" and tuple(np.zeros(2).shape) == (2,)
    except Exception:
        return False


def _wav(path, samples=None, seconds=60):
    """A 16 kHz mono WAV: ``samples`` (a numpy int16 array), or ``seconds`` of silence."""
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"\x00\x00" * int(seconds * RATE) if samples is None else samples.astype("<i2").tobytes())


def _tone(seconds, spans, level=6000, seed=0):
    """``seconds`` of quiet noise with a tone in each (start, end) span (real numpy only)."""
    import numpy as np
    rng = np.random.default_rng(seed)
    a = rng.normal(0, 30, int(seconds * RATE))
    t = np.arange(len(a)) / RATE
    for s, e in spans:
        m = (t >= s) & (t < e)
        a[m] += level * np.sin(2 * np.pi * 220 * t[m])
    return np.clip(a, -32767, 32767).astype(np.int16)


def fake_encoder(folder, entries, should_cancel=None, on_progress=None):
    if on_progress is not None:
        on_progress(60.0, 60.0)
    return b"OggS fake", [0.0] * len(entries), [60.0] * len(entries)


def fake_measure(call):
    # voice 0 at the microphone; voice 1 on the call (or in the room too)
    return lambda folder, entries, per_part: (({0: [20.0, 0.0], 1: [0.0, 25.0]}, 25.0) if call
                                              else ({0: [20.0, 0.0], 1: [25.0, 0.0]}, 0.0))


class FakeApi:
    def __init__(self, words=None, speakers=None, names=None, polls=0, fail=None):
        self.words = words or []
        self.speakers = speakers or []
        self._names = names or []
        self.polls = polls
        self.fail = fail
        self.calls = []
        self.uploaded = b""

    def start(self, seconds, size):
        self.calls.append(("start", round(seconds), size))
        return "job-1", "https://upload"

    def upload(self, url, blob):
        self.calls.append(("upload", url))
        self.uploaded = blob

    def run(self, job, language=""):
        self.calls.append(("run", job, language))
        return {"status": "running"}

    def result(self, job):
        self.calls.append(("result", job))
        if self.fail:
            return {"status": "failed", "error": self.fail}
        if self.polls > 0:
            self.polls -= 1
            return {"status": "running"}
        return {"status": "done", "speakers": self.speakers, "words": self.words}

    def names(self, transcript):
        self.calls.append(("names", transcript))
        return list(self._names)


def W(s, e, k, t):
    return [s, e, k, t]


class PureSteps(unittest.TestCase):
    def test_wanted_needs_cloud_words_pro_and_no_privacy(self):
        pro = SimpleNamespace(is_authenticated=True, is_pro=True)
        free = SimpleNamespace(is_authenticated=True, is_pro=False)
        self.assertTrue(cs.wanted({"transcribed_with": "cloud"}, {}, pro))
        self.assertFalse(cs.wanted({"transcribed_with": "local"}, {}, pro))
        self.assertFalse(cs.wanted({"transcribed_with": "cloud"}, {"privacy_mode": True}, pro))
        self.assertFalse(cs.wanted({"transcribed_with": "cloud"}, {}, free))
        self.assertFalse(cs.wanted({"transcribed_with": "cloud"}, {}, None))

    def test_pending_and_language(self):
        self.assertTrue(cs.pending({}))
        self.assertFalse(cs.pending({cs.META_ENGINE: cs.ENGINE_CLOUD}))
        self.assertTrue(cs.pending({cs.META_ENGINE: cs.ENGINE_CLOUD, cs.META_AGAIN: True}))
        self.assertEqual(cs.language_of({"language": "fr"}), "fr")
        self.assertEqual(cs.language_of({"language": "multi"}), "")
        self.assertEqual(cs.language_of({"language": "auto"}), "")
        self.assertEqual(cs.language_of({}), "")

    def test_pieces_follow_voices_pauses_and_parts(self):
        words = [W(0.0, 0.4, 0, "Bonjour"), W(0.4, 0.5, 0, ","), W(0.6, 1.0, 0, " ça va"), W(1.0, 1.1, 0, " ?"),
                 W(1.5, 1.9, 1, " Yes"), W(2.0, 2.2, -1, " uh"), W(2.3, 2.8, 1, " fine."),
                 W(6.0, 6.5, 1, " Later"),                        # a pause of 3.2 s: a new piece, same voice
                 W(10.5, 11.0, 0, " Part"), W(11.0, 11.4, 0, " two")]  # the second part starts at 10 s
        per = cs.pieces(words, [0.0, 10.0], [10.0, 5.0])
        self.assertEqual([(p["k"], p["t"]) for p in per[0]],
                         [(0, "Bonjour, ça va ?"), (1, "Yes uh fine."), (1, "Later")])
        self.assertEqual([(p["k"], p["t"], p["s"]) for p in per[1]], [(0, "Part two", 0.5)])
        self.assertEqual(cs.order_of(per), [0, 1])

    def test_pieces_join_words_without_spaces_from_an_older_answer(self):
        per = cs.pieces([W(0, 1, 0, "hello"), W(1, 2, 0, "there")], [0.0], [5.0])
        self.assertEqual(per[0][0]["t"], "hello there")

    def test_a_long_piece_ends_at_a_sentence_end(self):
        words = [W(i * 1.0, i * 1.0 + 0.9, 0, " w%d%s" % (i, "." if i == 35 else "")) for i in range(50)]
        per = cs.pieces(words, [0.0], [60.0])
        self.assertEqual(len(per[0]), 2)
        self.assertTrue(per[0][0]["t"].endswith("w35."))

    def test_you_only_with_a_call_and_one_voice_on_the_microphone(self):
        order = [0, 1, 2, -1]
        call = {0: [120.0, 3.0], 1: [1.0, 200.0], 2: [0.0, 90.0]}
        self.assertEqual(cs.ids_for(order, call, 290.0), {0: "you", 1: "s1", 2: "s2", -1: "s?"})
        # two voices at the microphone (two people in the room on a call): nobody is guessed
        two = {0: [120.0, 3.0], 1: [80.0, 2.0], 2: [0.0, 90.0]}
        self.assertEqual(cs.ids_for(order, two, 90.0), {0: "s1", 1: "s2", 2: "s3", -1: "s?"})
        # one room, no call: nobody is You
        self.assertEqual(cs.ids_for([0, 1], {0: [300.0, 0.0], 1: [200.0, 0.0]}, 0.0), {0: "s1", 1: "s2"})
        # a voice with a few seconds on the microphone (echo) doesn't stop the main one being You
        echo = {0: [300.0, 1.0], 1: [4.0, 2.0], 2: [0.0, 90.0]}
        self.assertEqual(cs.ids_for([0, 1, 2], echo, 90.0)[0], "you")

    def test_render_makes_canonical_blocks(self):
        per = [[{"s": 0, "e": 1, "k": 1, "t": "Hi."}, {"s": 1, "e": 2, "k": 0, "t": "Hello."},
                {"s": 2, "e": 3, "k": 0, "t": "Again."}]]
        blocks = cs.render(per, {1: "s1", 0: "you"})
        self.assertEqual(blocks, ["Speaker 1: Hi.\nYou: Hello. Again."])
        self.assertEqual([p["spk"] for p in per[0]], ["s1", "you", "you"])

    def test_typed_names_move_to_the_voice_that_spoke_that_time(self):
        stored = {"s1": ("Anna", "user"), "s2": ("Bob", "screen"), "you": ("Aram", "user")}
        entries = [{"segments": [{"s": 0, "e": 10, "spk": "s1"}, {"s": 10, "e": 20, "spk": "s2"}]}]
        per = [[{"s": 0, "e": 9, "spk": "s2"}, {"s": 9, "e": 20, "spk": "s1"}]]
        moved = cs.carry_names(stored, entries, per)
        self.assertEqual(moved, {"you": ("Aram", "user"), "s2": ("Anna", "user")})   # Bob (automatic) is dropped

    def test_result_line_says_how_many(self):
        done = meeting_speakers.PassResult(meeting_speakers.PassResult.DONE, meeting_speakers.R_CLOUD, "", 3)
        self.assertEqual(meeting_speakers.result_line(done), ("Found 3 speakers.", "ok"))
        one = meeting_speakers.PassResult(meeting_speakers.PassResult.DONE, meeting_speakers.R_CLOUD, "", 1)
        self.assertEqual(meeting_speakers.result_line(one)[0], "Found one speaker.")
        failed = meeting_speakers.PassResult(meeting_speakers.PassResult.FAILED, meeting_speakers.R_CLOUD_FAILED)
        self.assertEqual(meeting_speakers.result_line(failed), (meeting_speakers.LINE_CLOUD_FAILED, "amber"))


class _Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "20261128_120000"
        self.folder.mkdir()
        self.status = SimpleNamespace(progress=lambda stage, done, total: self.stages.append(stage))
        self.stages = []

    def tearDown(self):
        self.tmp.cleanup()

    def _meeting(self, real=False, call=True, old="You: bonjour tout le monde moi c'est Thomas et voici Léa"):
        # 60 s: the microphone speaks 1-25 s, the call 31-59 s (or never, in a room)
        if real:
            _wav(self.folder / "audio_part1.wav", _tone(60, [(1, 25), (31, 59)]))
            _wav(self.folder / "audio_part1_mic.wav", _tone(60, [(1, 25)] if call else [(1, 25), (31, 59)], seed=1))
            _wav(self.folder / "audio_part1_system.wav", _tone(60, [(31, 59)] if call else [], seed=2))
        else:
            for name in ("audio_part1.wav", "audio_part1_mic.wav", "audio_part1_system.wav"):
                _wav(self.folder / name)
        meeting_store.write_transcript(self.folder, old)
        meeting_store.write_segments(self.folder, {"version": 1, "parts": [{
            "audio": "audio_part1.wav", "kind": "sources", "seconds": 60.0, "text": old, "canon": old,
            "done": True, "segments": [{"s": 1.0, "e": 25.0, "t": old[5:], "src": "you", "spk": "you"}]}]})
        meeting_store.update_meta(self.folder, transcribed_with="cloud", language="multi")

    def _refine(self, api, call=True, **kw):
        kw.setdefault("encoder", fake_encoder)
        kw.setdefault("measure", fake_measure(call))
        return cs.refine(self.folder, api=api, status=self.status, sleep=lambda s: None, **kw)

    WORDS = [W(1.0, 1.5, 0, "Bonjour"), W(1.6, 2.0, 0, " tout"), W(2.0, 2.4, 0, " le"), W(2.4, 3.0, 0, " monde."),
             W(10.0, 10.5, 0, " Moi"), W(10.5, 11.0, 0, " c'est"), W(11.0, 11.6, 0, " Thomas."),
             W(32.0, 32.6, 1, " Et"), W(32.6, 33.0, 1, " voici"), W(33.0, 33.6, 1, " Léa.")]


class Passes(_Folder):
    def test_a_call_meeting_gets_you_the_call_and_the_names_heard(self):
        self._meeting(call=True)
        api = FakeApi(words=self.WORDS, speakers=["speaker_0", "speaker_1"], polls=2,
                      names=[{"speaker": "Speaker 1", "name": "Léa", "quote": "voici Léa"}])
        result = self._refine(api)
        self.assertEqual((result.state, result.reason, result.speakers), ("done", meeting_speakers.R_CLOUD, 2))
        text = meeting_store.load_transcript(self.folder)
        self.assertEqual(text, "You: Bonjour tout le monde. Moi c'est Thomas.\nLéa: Et voici Léa.")
        meta = meeting_store.load_meta(self.folder)
        self.assertEqual(meta[cs.META_ENGINE], cs.ENGINE_CLOUD)
        self.assertNotIn(cs.META_JOB, meta)
        self.assertEqual(meta["speakers_found"], 2)
        self.assertEqual(speaker_map.stored(meta), {"s1": ("Léa", speaker_map.BY_HEARD)})
        part = meeting_store.load_segments(self.folder)["parts"][0]
        self.assertEqual(part["canon"], "You: Bonjour tout le monde. Moi c'est Thomas.\nSpeaker 1: Et voici Léa.")
        self.assertEqual([(s["spk"], s["src"]) for s in part["segments"]], [("you", "you"), ("you", "you"), ("s1", "them")])
        self.assertFalse((self.folder / "transcript.before_speakers.txt").exists())
        self.assertEqual([c[0] for c in api.calls], ["start", "upload", "run", "result", "result", "result", "names"])
        self.assertEqual(api.uploaded, b"OggS fake")
        self.assertEqual(self.stages[0], cs.STAGE_SENDING)
        self.assertIn(cs.STAGE_CLOUD, self.stages)
        self.assertEqual(self.stages[-1], cs.STAGE_NAMES)

    def test_a_room_meeting_has_no_you(self):
        self._meeting(call=False)
        api = FakeApi(words=self.WORDS, speakers=["speaker_0", "speaker_1"])
        self._refine(api, call=False)
        self.assertEqual(meeting_store.load_transcript(self.folder),
                         "Speaker 1: Bonjour tout le monde. Moi c'est Thomas.\nSpeaker 2: Et voici Léa.")

    def test_a_stopped_pass_is_collected_later_without_sending_again(self):
        self._meeting()
        api = FakeApi(words=self.WORDS, polls=5)
        stop = {"n": 0}

        def cancel_after_two_looks():
            stop["n"] += 1
            return stop["n"] > 2
        result = self._refine(api, should_cancel=cancel_after_two_looks)
        self.assertEqual(result.state, "cancelled")
        self.assertEqual(meeting_store.load_meta(self.folder)[cs.META_JOB]["job"], "job-1")
        api.calls.clear()
        result = self._refine(api)
        self.assertEqual(result.state, "done")
        self.assertNotIn("start", [c[0] for c in api.calls])
        self.assertNotIn("upload", [c[0] for c in api.calls])

    def test_a_failed_job_leaves_the_meeting_as_it_was(self):
        self._meeting()
        before = meeting_store.load_transcript(self.folder)
        with self.assertRaises(cs.Unavailable) as e:
            self._refine(FakeApi(fail="provider_credits"))
        self.assertEqual(e.exception.code, "provider_credits")
        self.assertEqual(meeting_store.load_transcript(self.folder), before)
        self.assertNotIn(cs.META_JOB, meeting_store.load_meta(self.folder))

    def test_a_transcript_changed_meanwhile_is_not_overwritten(self):
        self._meeting()
        api = FakeApi(words=self.WORDS)
        real_result = api.result

        def edited_meanwhile(job):
            meeting_store.write_transcript(self.folder, "You: something the person typed")
            return real_result(job)
        api.result = edited_meanwhile
        with self.assertRaises(cs.Unavailable) as e:
            self._refine(api)
        self.assertEqual(e.exception.code, "transcript_changed")
        self.assertEqual(meeting_store.load_transcript(self.folder), "You: something the person typed")

    def test_a_name_the_person_typed_stays(self):
        self._meeting()
        meeting_store.update_meta(self.folder, speaker_names={"you": "Aram"}, speaker_name_by={"you": "user"})
        meeting_store.write_transcript(self.folder, "Aram: bonjour tout le monde moi c'est Thomas et voici Léa")
        api = FakeApi(words=self.WORDS, names=[{"speaker": "Speaker 1", "name": "Léa", "quote": "voici Léa"}])
        self._refine(api)
        self.assertEqual(meeting_store.load_transcript(self.folder),
                         "Aram: Bonjour tout le monde. Moi c'est Thomas.\nLéa: Et voici Léa.")

    def test_a_meeting_without_saved_parts_is_nothing_to_do(self):
        meeting_store.update_meta(self.folder, transcribed_with="cloud")
        result = cs.refine(self.folder, api=FakeApi(), status=self.status)
        self.assertEqual(result.state, "nothing")

    def test_a_meeting_that_kept_no_segments_is_sent_whole(self):
        # a microphone-only meeting from before 2.1.12 (no segments.json): its recording goes whole, and the cloud's
        # words with the speakers become the transcript
        _wav(self.folder / "audio_part1.wav")
        meeting_store.write_transcript(self.folder, "bonjour tout le monde moi c'est Thomas et voici Léa")
        meeting_store.update_meta(self.folder, transcribed_with="cloud")
        result = self._refine(FakeApi(words=self.WORDS), call=False)
        self.assertEqual((result.state, result.speakers), ("done", 2))
        self.assertEqual(meeting_store.load_transcript(self.folder),
                         "Speaker 1: Bonjour tout le monde. Moi c'est Thomas.\nSpeaker 2: Et voici Léa.")
        part = meeting_store.load_segments(self.folder)["parts"][0]
        self.assertEqual((part["audio"], part["kind"], part["done"], part["seconds"]),
                         ("audio_part1.wav", "room", True, 60.0))
        self.assertNotIn("whole", part)
        self.assertFalse((self.folder / "transcript.before_speakers.txt").exists())

    def test_a_meeting_with_both_tracks_but_no_segments_is_sent_whole_with_its_sides(self):
        for name in ("audio_part1.wav", "audio_part1_mic.wav", "audio_part1_system.wav", "audio_part2.wav"):
            _wav(self.folder / name)
        _data, entries = cs._entries(self.folder)
        self.assertEqual([(e["audio"], e["kind"], e["whole"]) for e in entries],
                         [("audio_part1.wav", "sources", True), ("audio_part2.wav", "room", True)])

    def test_a_one_room_meeting_of_2_1_12_gets_its_speakers_after_the_notes(self):
        _wav(self.folder / "audio_part1.wav")
        plain = "bonjour tout le monde moi c'est Thomas et voici Léa"
        meeting_store.write_transcript(self.folder, plain + "\n\n— The recording stopped here —")
        meeting_store.write_segments(self.folder, {"version": 1, "parts": [{
            "audio": "audio_part1.wav", "kind": "room", "seconds": 60.0, "text": plain, "done": False,
            "segments": [{"s": 1.0, "e": 34.0, "t": plain, "src": "them", "spk": "them"}]}]})
        meeting_store.update_meta(self.folder, transcribed_with="cloud")
        self._refine(FakeApi(words=self.WORDS), call=False)
        self.assertEqual(meeting_store.load_transcript(self.folder),
                         "Speaker 1: Bonjour tout le monde. Moi c'est Thomas.\nSpeaker 2: Et voici Léa."
                         "\n\n— The recording stopped here —")


@unittest.skipUnless(_real_numpy(), "real numpy not importable (stubbed)")
class RealSound(_Folder):
    """The two steps that read the sound, on real audio: Ogg Opus goes up, and the microphone / call sides come from
    the two tracks."""

    def test_the_sound_is_sent_as_ogg_opus_and_the_sides_come_from_the_tracks(self):
        self._meeting(real=True, call=True)
        api = FakeApi(words=self.WORDS)
        result = cs.refine(self.folder, api=api, status=self.status, sleep=lambda s: None)
        self.assertEqual(result.state, "done")
        self.assertTrue(api.uploaded.startswith(b"OggS"))
        self.assertLess(len(api.uploaded), 400_000)                 # a minute at 24 kbit/s
        self.assertEqual(api.calls[0], ("start", 60, len(api.uploaded)))
        self.assertTrue(meeting_store.load_transcript(self.folder).startswith("You: Bonjour"))

    def test_a_room_recording_has_no_you(self):
        self._meeting(real=True, call=False)
        cs.refine(self.folder, api=FakeApi(words=self.WORDS), status=self.status, sleep=lambda s: None)
        self.assertTrue(meeting_store.load_transcript(self.folder).startswith("Speaker 1: Bonjour"))


class SessionRouting(unittest.TestCase):
    """meeting_session._cloud_speaker_pass: the cloud first, the local pass when it can't."""

    def _session(self, cfg=None):
        import meeting_session
        s = meeting_session.MeetingSession.__new__(meeting_session.MeetingSession)
        s.app = SimpleNamespace(auth=SimpleNamespace(is_authenticated=True, is_pro=True,
                                                     get_access_token=lambda: "t"))
        s._cfg = lambda: dict(cfg or {})
        return s

    def test_unavailable_falls_back_to_a_failure_line_when_nothing_is_left_to_do(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        meeting_store.update_meta(folder, transcribed_with="cloud")
        s = self._session()
        with patch.object(cs, "refine", side_effect=cs.Unavailable("network")):
            result = s._cloud_speaker_pass(folder, lambda: False, None)
        self.assertEqual((result.state, result.reason),
                         (meeting_speakers.PassResult.FAILED, meeting_speakers.R_CLOUD_FAILED))
        with patch.object(cs, "refine", side_effect=cs.Unavailable("network")), \
                patch.object(meeting_speakers, "refinable", return_value=[{"audio": "a"}]):
            self.assertIsNone(s._cloud_speaker_pass(folder, lambda: False, None))

    def test_privacy_mode_or_local_words_never_go_to_the_cloud(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        meeting_store.update_meta(folder, transcribed_with="cloud")
        with patch.object(cs, "refine") as refine:
            self.assertIsNone(self._session({"privacy_mode": True})._cloud_speaker_pass(folder, lambda: False, None))
            meeting_store.update_meta(folder, transcribed_with="local")
            self.assertIsNone(self._session()._cloud_speaker_pass(folder, lambda: False, None))
        refine.assert_not_called()


class RoomMeetings(unittest.TestCase):
    """A Gusan Cloud meeting recorded from the microphone only (one room): nothing slow at Stop - the notes come from
    the plain transcript, and its segments wait for the speaker pass (kind "room")."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def _session(self, transcribed_with="cloud", mode="mic_only"):
        import meeting_session
        s = meeting_session.MeetingSession.__new__(meeting_session.MeetingSession)
        rec = SimpleNamespace(get_full_audio=lambda: [0.0] * (RATE * 8))
        s.app = SimpleNamespace(recorder=rec, auth=SimpleNamespace(is_authenticated=True, is_pro=True,
                                                                     get_access_token=lambda: "t"))
        s._cfg = lambda: {}
        s._session_audio_mode = mode
        s._segment_part_path = self.folder / "audio_part1.wav"
        s._tracks_saved = False
        s._meeting_dir = self.folder
        s._transcript_notices = []
        s._sources_part = None
        s._final_transcript = "bonjour tout le monde"
        pieces = [{"start": 1.0, "end": 3.0, "text": "bonjour"}, {"start": 3.5, "end": 5.0, "text": " tout le monde "},
                  {"start": 6.0, "end": 7.0, "text": "  "}]
        s._reread_plan = lambda rec: ((lambda audio, **kw: [dict(p) for p in pieces]), None)
        meeting_store.update_meta(self.folder, transcribed_with=transcribed_with)
        return s

    def test_a_cloud_room_meeting_is_not_told_apart_at_stop(self):
        s = self._session()
        with patch.object(meeting_speakers, "build_transcript") as build:
            self.assertEqual(s._build_attributed_transcript(), "")
        build.assert_not_called()
        part = s._sources_part
        self.assertEqual((part["audio"], part["kind"], part["seconds"], part["text"], part["done"]),
                         ("audio_part1.wav", "room", 8.0, "bonjour tout le monde", False))
        self.assertEqual([(x["s"], x["e"], x["t"], x["src"], x["spk"]) for x in part["segments"]],
                         [(1.0, 3.0, "bonjour", "them", "them"), (3.5, 5.0, "tout le monde", "them", "them")])

    def test_a_local_room_meeting_is_still_told_apart_at_stop(self):
        s = self._session(transcribed_with="local")
        out = meeting_speakers.Outcome()
        out.texts = ["Speaker 1: bonjour"]
        with patch.object(meeting_speakers, "build_transcript", return_value=out) as build:
            s._named_texts = lambda o, folder=None: list(o.texts)
            self.assertEqual(s._build_attributed_transcript(), "Speaker 1: bonjour")
        self.assertTrue(build.call_args.kwargs["diarize"])
        self.assertIsNone(s._sources_part)

    def test_the_local_pass_never_turns_a_room_into_them(self):
        plain = "bonjour tout le monde"
        meeting_store.write_transcript(self.folder, plain)
        entry = {"audio": "audio_part1.wav", "kind": "room", "seconds": 8.0, "text": plain, "done": False,
                 "segments": [{"s": 1.0, "e": 5.0, "t": plain, "src": "them", "spk": "them"}]}
        data = {"version": 1, "parts": [entry]}
        self.assertEqual(meeting_speakers._pending_parts(data, plain), [entry])
        out = meeting_speakers.Outcome()
        out.texts = out.canonical = ["Them: " + plain]
        out.reason = meeting_speakers.R_NO_VOICES
        meeting_speakers._finish_pass(self.folder, data, [entry], out)
        self.assertEqual(meeting_store.load_transcript(self.folder), plain)
        told = meeting_speakers.Outcome()
        told.texts = told.canonical = ["Speaker 1: bonjour\nSpeaker 2: tout le monde"]
        told.speakers = 2
        entry["done"] = False
        meeting_speakers._finish_pass(self.folder, data, [entry], told)
        self.assertEqual(meeting_store.load_transcript(self.folder), "Speaker 1: bonjour\nSpeaker 2: tout le monde")


class LocalRoomPass(unittest.TestCase):
    """The pass on this computer (meeting_speakers.refine_meeting, also when Gusan Cloud can't): a room is told apart by
    the diarizer, and a mic + call meeting whose call stayed silent is a room - nobody there is "You" any more."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        part = self.folder / "audio_part1.wav"
        for path in (part, meeting_store.track_path(part, "mic"), meeting_store.track_path(part, "system")):
            _wav(path, seconds=2)
        self.part = part

    def _sources(self, you_s=90.0, them_s=0.0):
        segs = [{"s": 0.0, "e": you_s / 2, "t": "bonjour", "src": "you", "spk": "you"},
                {"s": you_s / 2, "e": you_s, "t": "salut", "src": "you", "spk": "you"}]
        if them_s:
            segs.append({"s": you_s, "e": you_s + them_s, "t": "allo", "src": "them", "spk": "them"})
        canon = "\n".join(("You: " if s["src"] == "you" else "Them: ") + s["t"] for s in segs)
        meeting_store.write_transcript(self.folder, canon)
        entry = {"audio": "audio_part1.wav", "kind": "sources", "seconds": you_s + them_s, "text": canon,
                 "canon": canon, "done": False, "segments": segs}
        meeting_store.write_segments(self.folder, {"version": 1, "parts": [entry]})
        return entry

    def _run(self, speakers, text):
        seen = {}

        def fake(parts, **kw):
            seen["parts"], seen["engine"] = parts, kw.get("engine")
            out = meeting_speakers.Outcome()
            out.texts = out.canonical = [text]
            out.speakers = speakers
            return out
        with patch.object(meeting_speakers, "name_the_call", side_effect=fake):
            result = meeting_speakers.refine_meeting(self.folder)
        return result, seen

    def test_a_silent_call_is_a_room_on_the_microphone(self):
        entry = self._sources()
        self.assertEqual(meeting_speakers._quiet_call(self.folder, entry), meeting_store.track_file(self.part, "mic"))
        result, seen = self._run(2, "Speaker 1: bonjour\nSpeaker 2: salut")
        self.assertEqual(seen["engine"], voice_prints.ENGINE_WINDOWS)
        self.assertEqual({s["source"] for s in seen["parts"][0].segments}, {"them"})
        self.assertEqual(result.state, meeting_speakers.PassResult.DONE)
        self.assertEqual(meeting_store.load_transcript(self.folder), "Speaker 1: bonjour\nSpeaker 2: salut")
        kept = meeting_store.load_segments(self.folder)["parts"][0]
        self.assertEqual({s["src"] for s in kept["segments"]}, {"them"})

    def test_one_voice_in_the_room_stays_you(self):
        self._sources()
        self._run(1, "Speaker 1: bonjour\nSpeaker 1: salut")
        self.assertEqual(meeting_store.load_transcript(self.folder), "You: bonjour\nYou: salut")

    def test_a_call_that_spoke_or_a_short_microphone_is_not_a_room(self):
        self.assertIsNone(meeting_speakers._quiet_call(self.folder, self._sources(them_s=30.0)))
        self.assertIsNone(meeting_speakers._quiet_call(self.folder, self._sources(you_s=40.0)))
        self._sources(them_s=30.0)
        _result, seen = self._run(2, "You: bonjour\nYou: salut\nSpeaker 1: allo")
        self.assertIsNone(seen["engine"])                           # a call keeps the voice prints (the setting)
        self.assertEqual([s["source"] for s in seen["parts"][0].segments], ["you", "you", "them"])

    def test_a_room_part_is_told_apart_by_the_diarizer(self):
        plain = "bonjour tout le monde"
        meeting_store.write_transcript(self.folder, plain)
        meeting_store.write_segments(self.folder, {"version": 1, "parts": [
            {"audio": "audio_part1.wav", "kind": "room", "seconds": 2.0, "text": plain, "done": False,
             "segments": [{"s": 0.0, "e": 2.0, "t": plain, "src": "them", "spk": "them"}]}]})
        _result, seen = self._run(2, "Speaker 1: bonjour\nSpeaker 2: tout le monde")
        self.assertEqual(seen["engine"], voice_prints.ENGINE_WINDOWS)
        self.assertEqual(meeting_store.load_transcript(self.folder), "Speaker 1: bonjour\nSpeaker 2: tout le monde")


class ServerFunction(unittest.TestCase):
    """The meeting-speakers function's own tests (Node): Scribe first, Voxtral when Scribe can't, ElevenLabs asked
    directly when its webhook doesn't come, the signature, the names check."""

    @unittest.skipUnless(shutil.which("node"), "Node is not installed")
    def test_node_suite(self):
        here = Path(__file__).resolve().parents[1] / "supabase" / "functions" / "meeting-speakers"
        out = subprocess.run(["node", "--test", "index.test.ts", "logic.test.ts"], cwd=str(here), capture_output=True,
                             text=True, encoding="utf-8", errors="replace", timeout=180)
        self.assertEqual(out.returncode, 0, out.stdout[-3000:] + out.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
