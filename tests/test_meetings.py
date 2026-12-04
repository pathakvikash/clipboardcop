"""
Unit tests for the meeting transcription subsystem.

These cover the pure, deterministic logic only (name sanitising, filename
format, detection heuristic, session state machine, and transcript writing).
They use only the standard library and do not touch PyObjC/macOS, so they run
on any platform, e.g.:

    python3 -m unittest discover -s tests -p 'test_*.py'
"""

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from clipboardcop import meetings
from clipboardcop.meetings import (
    MeetingMonitor,
    MeetingSession,
    detect_meeting,
    sanitize_meeting_name,
    save_transcript,
    transcript_filename,
)


APPS = {
    "us.zoom.xos": "Zoom",
    "com.tinyspeck.slackmacgap": "Slack",
    "com.apple.FaceTime": "FaceTime",
}
STRICT = {"us.zoom.xos", "com.apple.FaceTime"}


class FakeEngine(meetings.TranscriptionEngine):
    name = "fake"

    def __init__(self, transcript="hello world"):
        self._transcript = transcript
        self.started = False
        self.stopped = False

    def start(self, session):
        self.started = True

    def stop(self):
        self.stopped = True
        return self._transcript


class TestNameHelpers(unittest.TestCase):
    def test_sanitize_removes_illegal_chars(self):
        self.assertEqual(sanitize_meeting_name("Eng/Standup: Q3"), "Eng Standup Q3")

    def test_sanitize_collapses_whitespace_and_trims(self):
        self.assertEqual(sanitize_meeting_name("  Team   Sync \n"), "Team Sync")

    def test_sanitize_empty_falls_back(self):
        self.assertEqual(sanitize_meeting_name(""), "Meeting")
        self.assertEqual(sanitize_meeting_name(None), "Meeting")
        self.assertEqual(sanitize_meeting_name("   ...  "), "Meeting")

    def test_sanitize_length_cap(self):
        self.assertLessEqual(len(sanitize_meeting_name("x" * 500)), 120)

    def test_filename_exact_format(self):
        # This is the exact format the user asked for.
        name = transcript_filename(datetime(2026, 7, 15, 9, 30), "Engineering Standup")
        self.assertEqual(name, "2026-07-15 09-30 Engineering Standup.txt")


class TestDetection(unittest.TestCase):
    def test_mic_off_never_meeting(self):
        in_m, name = detect_meeting(["us.zoom.xos"], False, APPS, STRICT)
        self.assertFalse(in_m)
        self.assertIsNone(name)

    def test_mic_on_with_known_app(self):
        in_m, name = detect_meeting(["us.zoom.xos", "com.apple.Finder"], True, APPS, STRICT)
        self.assertTrue(in_m)
        self.assertEqual(name, "Zoom")

    def test_mic_on_without_known_app(self):
        in_m, name = detect_meeting(["com.apple.Finder"], True, APPS, STRICT)
        self.assertFalse(in_m)
        self.assertIsNone(name)

    def test_mic_unknown_strict_app_counts(self):
        in_m, name = detect_meeting(["us.zoom.xos"], None, APPS, STRICT)
        self.assertTrue(in_m)
        self.assertEqual(name, "Zoom")

    def test_mic_unknown_nonstrict_app_ignored(self):
        # Slack is recognised but not strict -> without a mic signal we don't
        # want to fire on it (it sits open all day).
        in_m, name = detect_meeting(["com.tinyspeck.slackmacgap"], None, APPS, STRICT)
        self.assertFalse(in_m)

    def test_deterministic_name_when_multiple_apps(self):
        # Name follows the order of the apps dict, not the running list.
        in_m, name = detect_meeting(
            ["com.apple.FaceTime", "us.zoom.xos"], True, APPS, STRICT
        )
        self.assertTrue(in_m)
        self.assertEqual(name, "Zoom")  # first key in APPS that is running


class TestStateMachine(unittest.TestCase):
    def _monitor(self, engine=None, saver=None):
        self.saved = []

        def default_saver(session, text):
            path = Path(f"/tmp/{transcript_filename(session.started_at, session.meeting_name)}")
            self.saved.append((session, text, path))
            return path

        return MeetingMonitor(
            engine or FakeEngine(),
            saver or default_saver,
            start_debounce=3.0,
            end_grace=12.0,
            min_duration=20.0,
        )

    def test_start_requires_debounce(self):
        m = self._monitor()
        self.assertIsNone(m.tick(0.0, True, "Zoom"))   # streak begins
        self.assertIsNone(m.tick(2.0, True, "Zoom"))   # still < 3s
        ev = m.tick(3.0, True, "Zoom")                 # >= 3s -> start
        self.assertIsNotNone(ev)
        self.assertEqual(ev.kind, "started")
        self.assertTrue(m.in_meeting)

    def test_brief_blip_does_not_start(self):
        m = self._monitor()
        self.assertIsNone(m.tick(0.0, True, "Zoom"))
        self.assertIsNone(m.tick(1.0, False, None))    # gone before debounce
        self.assertFalse(m.in_meeting)
        # A later real meeting still starts cleanly.
        m.tick(10.0, True, "Zoom")
        ev = m.tick(13.0, True, "Zoom")
        self.assertEqual(ev.kind, "started")

    def test_end_grace_then_save(self):
        engine = FakeEngine("transcript body")
        m = self._monitor(engine=engine)
        m.tick(0.0, True, "Zoom")
        m.tick(3.0, True, "Zoom")                      # started
        self.assertTrue(m.in_meeting)
        m.tick(30.0, True, "Zoom")                     # still going (>min duration)
        self.assertIsNone(m.tick(31.0, False, None))   # absence begins
        self.assertIsNone(m.tick(40.0, False, None))   # < grace
        ev = m.tick(43.0, False, None)                 # >= 12s grace -> stop
        self.assertEqual(ev.kind, "saved")
        self.assertTrue(engine.stopped)
        self.assertFalse(m.in_meeting)
        self.assertEqual(len(self.saved), 1)
        self.assertEqual(self.saved[0][1], "transcript body")

    def test_short_meeting_discarded(self):
        m = self._monitor()
        m.tick(0.0, True, "Zoom")
        m.tick(3.0, True, "Zoom")                      # started at t=3
        # Ends quickly: total active time < min_duration (20s)
        m.tick(4.0, False, None)                       # absence begins
        ev = m.tick(16.0, False, None)                 # grace elapsed, stop at t=16
        self.assertEqual(ev.kind, "discarded")         # 16-3 = 13s < 20s
        self.assertEqual(len(self.saved), 0)

    def test_absence_reset_keeps_session(self):
        m = self._monitor()
        m.tick(0.0, True, "Zoom")
        m.tick(3.0, True, "Zoom")                      # started
        m.tick(10.0, False, None)                      # absence begins at 10
        m.tick(15.0, True, "Zoom")                     # back -> reset absence
        self.assertIsNone(m.tick(24.0, False, None))   # new absence begins at 24
        self.assertTrue(m.in_meeting)                  # still recording

    def test_force_stop_saves_regardless_of_duration(self):
        m = self._monitor()
        m.tick(0.0, True, "Zoom")
        m.tick(3.0, True, "Zoom")                      # started
        ev = m.force_stop(now=5.0)                     # only 2s, but explicit stop
        self.assertEqual(ev.kind, "saved")
        self.assertFalse(m.in_meeting)
        self.assertEqual(len(self.saved), 1)

    def test_force_stop_when_idle_returns_none(self):
        m = self._monitor()
        self.assertIsNone(m.force_stop(now=1.0))


class TestStorage(unittest.TestCase):
    def test_save_transcript_writes_expected_file(self):
        session = MeetingSession(
            app_name="Zoom",
            meeting_name="Engineering Standup",
            started_at=datetime(2026, 7, 15, 9, 30),
            engine_name="fake",
            ended_at=datetime(2026, 7, 15, 10, 5),
        )
        with tempfile.TemporaryDirectory() as d:
            path = save_transcript(session, "Alice: hi\nBob: hello", Path(d))
            self.assertEqual(path.name, "2026-07-15 09-30 Engineering Standup.txt")
            body = path.read_text(encoding="utf-8")
            self.assertIn("Engineering Standup", body)
            self.assertIn("Alice: hi", body)
            self.assertIn("Duration: ~35 min", body)

    def test_save_transcript_noop_body(self):
        session = MeetingSession(
            app_name="Zoom",
            meeting_name="Sync",
            started_at=datetime(2026, 7, 15, 9, 30),
            ended_at=datetime(2026, 7, 15, 9, 45),
        )
        with tempfile.TemporaryDirectory() as d:
            path = save_transcript(session, "", Path(d))
            body = path.read_text(encoding="utf-8")
            self.assertIn("No transcription engine was enabled", body)

    def test_save_transcript_no_collision(self):
        session = MeetingSession(
            app_name="Zoom",
            meeting_name="Sync",
            started_at=datetime(2026, 7, 15, 9, 30),
            ended_at=datetime(2026, 7, 15, 9, 45),
        )
        with tempfile.TemporaryDirectory() as d:
            p1 = save_transcript(session, "one", Path(d))
            p2 = save_transcript(session, "two", Path(d))
            self.assertNotEqual(p1, p2)
            self.assertTrue(p2.name.endswith("(2).txt"))


class _FakeEngine(meetings.TranscriptionEngine):
    name = "fake"

    def __init__(self, text=""):
        self._text = text
        self.started = False
        self.stopped = False

    def start(self, session):
        self.started = True

    def stop(self):
        self.stopped = True
        return self._text


class TestManualRecording(unittest.TestCase):
    def setUp(self):
        self.events = []
        # Pin to the NoOp engine so these tests exercise the service logic
        # without starting the whisper engine's background threads.
        self._old_engine = os.environ.get("CLIPBOARDCOP_MEETING_ENGINE")
        os.environ["CLIPBOARDCOP_MEETING_ENGINE"] = "none"

    def tearDown(self):
        if self._old_engine is None:
            os.environ.pop("CLIPBOARDCOP_MEETING_ENGINE", None)
        else:
            os.environ["CLIPBOARDCOP_MEETING_ENGINE"] = self._old_engine

    def _svc(self):
        return meetings.MeetingService(on_event=lambda e: self.events.append(e))

    def test_manual_start_sets_status(self):
        svc = self._svc()
        result = svc.manual_start("My Call")
        self.assertTrue(result.get("recording"))
        st = svc.status()
        self.assertTrue(st["in_meeting"])
        self.assertTrue(st["manual_recording"])
        self.assertEqual(st["current_meeting"], "My Call")
        self.assertEqual(self.events[-1].kind, "started")

    def test_manual_start_twice_is_idempotent(self):
        svc = self._svc()
        svc.manual_start("A")
        again = svc.manual_start("B")
        self.assertTrue(again.get("already"))

    def test_finalize_manual_saves_and_clears_processing(self):
        svc = self._svc()
        saved = {}

        def fake_saver(session, text):
            saved["text"] = text
            saved["name"] = session.meeting_name
            return Path("/tmp/manual.txt")

        session = MeetingSession(
            app_name="A", meeting_name="A",
            started_at=datetime.now(), engine_name="fake",
        )
        event = svc._finalize_manual(session, _FakeEngine("the transcript"), fake_saver)
        self.assertEqual(event.kind, "saved")
        self.assertEqual(saved["text"], "the transcript")
        self.assertFalse(svc.status()["processing"])
        self.assertEqual(self.events[-1].kind, "saved")

    def test_manual_stop_when_idle(self):
        svc = self._svc()
        self.assertEqual(svc.manual_stop(), {"recording": False})


class TestTranscriptMessages(unittest.TestCase):
    def _session(self, engine_name):
        return MeetingSession(
            app_name="A", meeting_name="A",
            started_at=datetime(2026, 7, 15, 9, 30),
            engine_name=engine_name,
            ended_at=datetime(2026, 7, 15, 9, 40),
        )

    def test_none_engine_message(self):
        body = meetings.render_transcript(self._session("none"), "")
        self.assertIn("No transcription engine was enabled", body)

    def test_whisper_empty_message(self):
        body = meetings.render_transcript(self._session("whisper"), "")
        self.assertIn("No text was produced", body)

    def test_with_text(self):
        body = meetings.render_transcript(self._session("whisper"), "hello world")
        self.assertIn("hello world", body)
        self.assertNotIn("No text was produced", body)


if __name__ == "__main__":
    unittest.main()
