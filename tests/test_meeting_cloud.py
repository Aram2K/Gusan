"""meeting_cloud: the cloud copy of meetings that AI assistants read (docs/mcp/gusan-connector-spec.md).

Real meeting folders in a temp dir and a fake Gusan Cloud (FakeApi): what one meeting's copy holds, the per-account
switch, a pass that uploads what changed (newest first), skips what didn't, removes what went and never touches the
meeting being recorded; Privacy mode and signing out stop it; turning it off removes everything and disconnects the
assistants, and keeps trying while offline."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

try:
    from tests import test_core  # noqa: F401  (importing installs the stubs)
except ImportError:
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import test_core  # noqa: F401

import meeting_cloud as mc
import meeting_store as ms
import usage_counts


class FakeApi:
    def __init__(self, server=None, grants=None):
        self.server = dict(server or {})          # local_id -> row
        self.calls = []
        self.down = False
        self._grants = list(grants or [])

    def _net(self):
        if self.down:
            raise mc.Unavailable("offline")

    def copies(self, device):
        self._net()
        self.calls.append(("copies", device))
        return {k: v["content_hash"] for k, v in self.server.items()}

    def upload(self, uid, device, r):
        self._net()
        self.calls.append(("upload", r["local_id"]))
        self.server[r["local_id"]] = dict(r, user_id=uid, device_id=device)

    def remove(self, device, local_id):
        self._net()
        self.calls.append(("remove", local_id))
        self.server.pop(local_id, None)

    def remove_all(self, uid):
        self._net()
        self.calls.append(("remove_all", uid))
        self.server.clear()

    def put_stats(self, uid, device, stats):
        self._net()
        self.calls.append(("stats", stats["meetings"]))

    def grants(self):
        self._net()
        return [mc.grant_row(g) for g in self._grants]

    def revoke(self, client_id):
        self._net()
        self.calls.append(("revoke", client_id))
        self._grants = [g for g in self._grants if g.get("client_id") != client_id]


class _Library(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.root = self.base / "meetings"
        self.root.mkdir()
        real = ms.storage.path_for
        for target in (patch.object(ms.storage, "path_for",
                                    side_effect=lambda name: self.root if name == "meetings" else real(name)),
                       patch.object(mc, "STATE_PATH", self.base / "cloud_copy.json"),
                       patch.object(usage_counts, "PATH", self.base / "usage_counts.json"),
                       patch.object(mc, "device_id", lambda: "dev1")):
            target.start()
            self.addCleanup(target.stop)
        self.cfg = {"ai_share": {"u1": True}}
        self.auth = SimpleNamespace(user_id="u1", is_authenticated=True, user_name="Aram Adamyan",
                                    get_access_token=lambda: "tok")
        self.active = None
        self.api = FakeApi()
        self.copy = mc.CloudCopy(lambda: self.cfg, self.auth, active_fn=lambda: self.active,
                                 me_fn=lambda: "Aram", api=self.api)

    def meeting(self, name, title="Q4 roadmap", notes="## Summary\nWe ship Friday.",
                transcript="You: Hello team.\nThem: Fine, thanks.", **meta):
        d = self.root / name
        d.mkdir()
        data = {"title": title, "duration_sec": 1800, "language": "en", "attendees_list": ["Anna"]}
        data.update(meta)
        (d / "meta.json").write_text(json.dumps(data), encoding="utf-8")
        if notes:
            (d / "notes.md").write_text(notes, encoding="utf-8")
        if transcript:
            (d / "transcript.txt").write_text(transcript, encoding="utf-8")
        (d / "audio_part1.wav").write_bytes(b"RIFF" + b"\0" * 64)
        return d

    def uploads(self):
        return [c[1] for c in self.api.calls if c[0] == "upload"]


class TestTheCopyOfOneMeeting(_Library):
    def test_it_holds_the_notes_the_transcript_with_names_and_never_audio(self):
        d = self.meeting("20261128_141500", my="")
        (d / "my_notes.md").write_text("Call Anna back.", encoding="utf-8")
        entry = ms.list_meetings()[0]
        r = mc.row(entry, me="Aram")
        self.assertEqual(r["local_id"], "20261128_141500")
        self.assertEqual(r["title"], "Q4 roadmap")
        self.assertEqual(r["started_local"], "2026-11-28 14:15")
        self.assertTrue(r["started_at"].endswith("Z"))
        self.assertEqual(r["duration_sec"], 1800)
        self.assertEqual(r["language"], "en")
        self.assertEqual(r["notes_md"], "## Summary\nWe ship Friday.")
        self.assertEqual(r["my_notes"], "Call Anna back.")
        self.assertEqual(r["transcript"], "Aram (You): Hello team.\n\nThem: Fine, thanks.")
        self.assertIn("Anna", r["people"])
        self.assertEqual(r["content_hash"], mc.content_hash(r))
        self.assertNotIn("audio", json.dumps(r).lower().replace("audio stays", ""))
        self.assertEqual(set(r), {"local_id", "title", "started_at", "started_local", "duration_sec", "language",
                                  "people", "notes_md", "my_notes", "transcript", "content_hash"})

    def test_a_meeting_with_only_its_recording_is_not_copied(self):
        self.meeting("20261128_141500", notes="", transcript="")
        self.assertEqual(ms.list_meetings()[0]["id"], "20261128_141500")
        self.assertIsNone(mc.row(ms.list_meetings()[0]))

    def test_a_long_transcript_is_cut_to_fit(self):
        self.meeting("20261128_141500", transcript="Them: " + "é" * 2_000_000)
        r = mc.row(ms.list_meetings()[0])
        self.assertLessEqual(len(r["transcript"].encode("utf-8")), 3_000_000)


class TestTheSwitch(_Library):
    def test_it_is_per_account_and_off_for_guests(self):
        self.assertTrue(mc.enabled(self.cfg, self.auth))
        other = SimpleNamespace(user_id="u2", is_authenticated=True)
        self.assertFalse(mc.enabled(self.cfg, other))
        self.assertFalse(mc.enabled(self.cfg, SimpleNamespace(user_id=None, is_authenticated=False)))
        self.assertFalse(mc.enabled({}, self.auth))
        self.assertEqual(mc.setting_value(self.cfg, other, True), {"u1": True, "u2": True})
        self.assertEqual(mc.setting_value(self.cfg, self.auth, False), {})
        self.assertEqual(self.cfg, {"ai_share": {"u1": True}})          # (a new dict, the config is not changed)


class TestAPass(_Library):
    def test_it_uploads_newest_first_then_only_what_changed(self):
        self.meeting("20261127_100000", title="Older")
        newer = self.meeting("20261128_100000", title="Newer")
        self.copy.sync()
        self.assertEqual(self.uploads(), ["20261128_100000", "20261127_100000"])
        self.assertEqual(self.copy.status["state"], "ready")
        self.assertEqual(self.copy.status["shared"], 2)
        self.api.calls.clear()
        self.copy.sync()
        self.assertEqual(self.uploads(), [])                       # nothing changed
        time.sleep(0.02)
        ms.update_meta(newer, title="Newer, renamed")
        self.copy.sync()
        self.assertEqual(self.uploads(), ["20261128_100000"])
        self.assertEqual(self.api.server["20261128_100000"]["title"], "Newer, renamed")
        self.api.calls.clear()
        ms.update_meta(newer, seen=True)                           # the files changed, the copy did not
        self.copy.sync()
        self.assertEqual(self.uploads(), [])

    def test_a_meeting_that_went_is_removed_and_the_one_recording_is_left_alone(self):
        gone = self.meeting("20261127_100000")
        rec = self.meeting("20261128_100000")
        self.active = str(rec)
        self.copy.sync()
        self.assertEqual(self.uploads(), ["20261127_100000"])     # not the meeting being recorded
        import meeting_trash
        meeting_trash.move_to_trash(gone)
        self.copy.sync()
        self.assertIn(("remove", "20261127_100000"), self.api.calls)
        self.assertNotIn("20261127_100000", self.api.server)

    def test_the_servers_list_is_the_truth_once_a_run(self):
        self.meeting("20261128_100000")
        self.copy.sync()
        self.api.server.clear()                                    # removed elsewhere
        fresh = mc.CloudCopy(lambda: self.cfg, self.auth, api=self.api)      # the next run of the app
        fresh.sync()
        self.assertIn("20261128_100000", self.api.server)
        self.api.calls.clear()
        again = mc.CloudCopy(lambda: self.cfg, self.auth, api=self.api)
        again.sync()
        self.assertEqual(self.uploads(), [])                       # the server has it: not sent again

    def test_off_paused_or_signed_out_it_copies_nothing(self):
        self.meeting("20261128_100000")
        self.cfg = {}
        self.copy.sync()
        self.cfg = {"ai_share": {"u1": True}, "privacy_mode": True}
        self.copy.sync()
        self.assertEqual(self.copy.status["state"], "paused")
        self.cfg = {"ai_share": {"u1": True}}
        self.auth.is_authenticated = False
        self.copy.sync()
        self.assertEqual(self.api.calls, [])

    def test_offline_it_waits_and_the_next_pass_catches_up(self):
        self.meeting("20261128_100000")
        self.api.down = True
        self.copy.sync()
        self.assertEqual(self.copy.status["state"], "offline")
        self.api.down = False
        self.copy.sync()
        self.assertEqual(self.uploads(), ["20261128_100000"])

    def test_the_usage_numbers_go_up_with_it(self):
        self.meeting("20261128_100000")
        usage_counts.add_dictation("one two three")
        usage_counts.add_dictation("")                              # nothing said: not counted
        self.copy.sync()
        self.assertIn(("stats", 1), self.api.calls)
        stats = mc.usage_stats()
        self.assertEqual((stats["meetings"], stats["meeting_minutes"]), (1, 30.0))
        self.assertEqual((stats["dictations"], stats["dictation_words"]), (1, 3))
        self.api.calls.clear()
        self.copy.sync()
        self.assertNotIn("stats", [c[0] for c in self.api.calls])  # unchanged: not sent again

    def test_a_meeting_write_asks_for_a_pass(self):
        seen = []
        ms.on_change(seen.append)
        self.addCleanup(lambda: ms._CHANGE_LISTENERS.remove(seen.append))
        d = self.meeting("20261128_100000")
        ms.update_meta(d, title="x")
        ms.save_my_notes(d, "typed")
        self.assertEqual({Path(f).name for f in seen}, {"20261128_100000"})


class TestTurningItOff(_Library):
    def test_it_removes_every_copy_and_disconnects_every_assistant(self):
        self.api._grants = [{"client_id": "c1", "client_name": "claude.ai", "created_at": "2026-11-28T10:00:00Z"},
                            {"client": {"client_id": "c2", "client_name": "ChatGPT"}}]
        self.meeting("20261128_100000")
        self.copy.sync()
        self.cfg = {}
        self.assertTrue(self.copy.turn_off())
        self.assertEqual(self.api.server, {})
        self.assertIn(("remove_all", "u1"), self.api.calls)
        self.assertEqual([c for c in self.api.calls if c[0] == "revoke"], [("revoke", "c1"), ("revoke", "c2")])

    def test_offline_the_removal_is_kept_and_finished_later(self):
        self.meeting("20261128_100000")
        self.copy.sync()
        self.cfg = {}
        self.api.down = True
        self.assertFalse(self.copy.turn_off())
        self.assertTrue(json.loads(mc.STATE_PATH.read_text(encoding="utf-8"))["u1"]["wipe"])
        self.copy.sync()                                           # still offline: still waiting
        self.api.down = False
        self.copy.sync()
        self.assertEqual(self.api.server, {})
        self.assertNotIn("wipe", json.loads(mc.STATE_PATH.read_text(encoding="utf-8"))["u1"])


class TestAssistantsConnected(unittest.TestCase):
    def test_both_grant_shapes_and_plain_names(self):
        self.assertEqual(mc.grant_row({"client_id": "a", "client_name": "claude.ai", "created_at": "x"}),
                         {"client_id": "a", "name": "Claude", "since": "x"})
        self.assertEqual(mc.grant_row({"client": {"id": "b", "name": "ChatGPT connector"}})["name"], "ChatGPT")
        self.assertIsNone(mc.grant_row({"client_name": "no id"}))
        self.assertEqual(mc.assistant_name("Visual Studio Code"), "VS Code")
        self.assertEqual(mc.assistant_name("Some Agent"), "Some Agent")
        self.assertEqual(mc.assistant_name(""), "An assistant")


if __name__ == "__main__":
    unittest.main()
