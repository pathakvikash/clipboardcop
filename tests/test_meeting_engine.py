"""
Unit tests for the library-based transcription engine.

Covers the platform-independent parts: timestamp formatting, the both-sides
time-merge, WAV writing, environment reporting, and the engine's orchestration
(with fake recorders + a fake Whisper backend, so no audio or ML is needed).

    python3 -m unittest discover -s tests -p 'test_*.py'
"""

import os
import tempfile
import unittest
import wave
from datetime import datetime
from pathlib import Path
from unittest import mock

from clipboardcop import meeting_engine as me
from clipboardcop.meeting_engine import Segment, format_timestamp, merge_segments


class TestHelpers(unittest.TestCase):
    def test_format_timestamp(self):
        self.assertEqual(format_timestamp(0), "00:00")
        self.assertEqual(format_timestamp(65), "01:05")
        self.assertEqual(format_timestamp(3725), "1:02:05")
        self.assertEqual(format_timestamp(-3), "00:00")

    def test_merge_orders_by_time_and_labels(self):
        segs = [
            Segment(1.0, 2.0, "hi there", "Me"),
            Segment(0.5, 1.5, "hello everyone", "Others"),
        ]
        out = merge_segments(segs)
        self.assertEqual(
            out,
            "[00:00] Others: hello everyone\n[00:01] Me: hi there",
        )

    def test_merge_drops_empty_and_strips(self):
        segs = [
            Segment(0.0, 1.0, "   ", "Me"),
            Segment(2.0, 3.0, "  real line  ", "Others"),
        ]
        self.assertEqual(merge_segments(segs), "[00:02] Others: real line")

    def test_merge_tiebreak_me_before_others(self):
        segs = [
            Segment(5.0, 6.0, "b", "Others"),
            Segment(5.0, 6.0, "a", "Me"),
        ]
        out = merge_segments(segs)
        self.assertTrue(out.startswith("[00:05] Me: a"))

    def test_write_wav_roundtrip(self):
        pcm = (b"\x01\x00" * 16000)  # 1 second of int16 mono at 16 kHz
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            path = f.name
        me.write_wav_pcm16(path, pcm, 16000, 1)
        with wave.open(path, "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertEqual(wf.getframerate(), 16000)
            self.assertEqual(wf.getsampwidth(), 2)
            self.assertEqual(wf.getnframes(), 16000)

    def test_check_environment_shape(self):
        env = me.check_environment()
        for key in ("audiotee", "sounddevice", "numpy", "whisper_backends", "ready"):
            self.assertIn(key, env)
        self.assertIsInstance(env["whisper_backends"], list)
        self.assertIsInstance(env["ready"], bool)


class _FakeBackend:
    name = "fake"

    def transcribe(self, wav_path, speaker):
        if speaker == "Me":
            return [Segment(1.0, 2.0, "hi there", "Me")]
        return [Segment(0.5, 1.5, "hello everyone", "Others")]


def _fake_recorder(pcm_path, channels):
    """A stand-in recorder backed by a real PCM file (no real audio device)."""
    class _FR:
        def __init__(self):
            self.pcm_path = str(pcm_path)
            self.rate = 16000
            self.channels = channels
        def start(self): return True
        def stop(self): pass
        def alive(self): return True
        def restart(self): return True
    return _FR()


class TestEngineOrchestration(unittest.TestCase):
    def _session(self):
        from clipboardcop.meetings import MeetingSession
        return MeetingSession(app_name="A", meeting_name="Test Mtg",
                              started_at=datetime(2026, 7, 15, 9, 30), engine_name="whisper")

    def test_transcribes_from_pcm_and_writes_own_file(self):
        import numpy as np
        from clipboardcop.config import Config
        with tempfile.TemporaryDirectory() as d:
            mic = os.path.join(d, "mic.pcm")
            far = os.path.join(d, "far.pcm")
            with open(mic, "wb") as f:
                f.write(np.zeros(16000, dtype=np.int16).tobytes())      # 1s mono @16k
            with open(far, "wb") as f:
                f.write(np.zeros(32000, dtype=np.int16).tobytes())      # 1s stereo @16k
            outdir = Path(d) / "out"

            eng = me.WhisperMeetingEngine()
            eng._session = self._session()
            eng._tmpdir = os.path.join(d, "tmp")
            os.makedirs(eng._tmpdir, exist_ok=True)
            eng._mic = _fake_recorder(mic, 1)
            eng._far = _fake_recorder(far, 2)
            eng._backend = _FakeBackend()

            with mock.patch.object(Config, "MEETINGS_DIR", outdir):
                eng.stop()

            self.assertTrue(eng.produces_own_file)
            self.assertIsNotNone(eng.last_path)
            files = list(outdir.glob("*.txt"))
            self.assertEqual(len(files), 1)
            body = files[0].read_text()
            self.assertIn("Test Mtg", body)
            self.assertIn("Me: hi there", body)
            self.assertIn("Others: hello everyone", body)
            self.assertIn("ended", body)

    def test_discard_removes_partial_file(self):
        from clipboardcop.config import Config
        with tempfile.TemporaryDirectory() as d:
            outdir = Path(d) / "out"
            eng = me.WhisperMeetingEngine()
            eng._session = self._session()
            eng._tmpdir = os.path.join(d, "tmp")
            os.makedirs(eng._tmpdir, exist_ok=True)
            with mock.patch.object(Config, "MEETINGS_DIR", outdir):
                eng._ensure_writer()          # simulate a progressively-written file
                path = eng.last_path
                self.assertTrue(os.path.exists(path))
                eng.discard()
            self.assertFalse(os.path.exists(path))


class TestProgressiveTranscript(unittest.TestCase):
    def test_writes_header_lines_and_footer(self):
        from clipboardcop.meetings import MeetingSession
        session = MeetingSession(app_name="Zoom", meeting_name="Standup",
                                 started_at=datetime(2026, 7, 15, 9, 30), engine_name="whisper")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.txt")
            w = me._ProgressiveTranscript(p, session)
            w.append([Segment(0.0, 1.0, "hello", "Me")])
            w.append([Segment(2.0, 3.0, "world", "Others")])
            w.finalize(datetime(2026, 7, 15, 10, 0, 0), True)
            body = open(p, encoding="utf-8").read()
        self.assertIn("Standup", body)
        self.assertIn("Me: hello", body)
        self.assertIn("Others: world", body)
        self.assertIn("ended 10:00:00", body)

    def test_no_speech_note(self):
        from clipboardcop.meetings import MeetingSession
        session = MeetingSession(app_name="Zoom", meeting_name="Quiet",
                                 started_at=datetime(2026, 7, 15, 9, 30), engine_name="whisper")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.txt")
            w = me._ProgressiveTranscript(p, session)
            w.finalize(datetime(2026, 7, 15, 9, 31, 0), False)
            body = open(p, encoding="utf-8").read()
        self.assertIn("No speech was transcribed", body)


class TestAudioConversion(unittest.TestCase):
    def test_mono_passthrough(self):
        import numpy as np
        pcm = np.full(16000, 1000, dtype=np.int16).tobytes()
        arr = me._to_mono16k_array(pcm, 16000, 1)
        self.assertEqual(arr.dtype, np.float32)
        self.assertEqual(arr.shape[0], 16000)
        self.assertLessEqual(float(arr.max()), 1.0)
        self.assertGreaterEqual(float(arr.min()), -1.0)

    def test_stereo_downmix_and_resample(self):
        import numpy as np
        frames = 3200  # 2 channels @ 32 kHz
        stereo = np.zeros(frames * 2, dtype=np.int16).tobytes()
        arr = me._to_mono16k_array(stereo, 32000, 2)
        self.assertEqual(arr.dtype, np.float32)
        # 3200 frames @ 32 kHz -> ~1600 samples @ 16 kHz
        self.assertTrue(1590 <= arr.shape[0] <= 1610)


class TestDiagnosticBundle(unittest.TestCase):
    def _session(self):
        from clipboardcop.meetings import MeetingSession
        return MeetingSession(app_name="A", meeting_name="Debug Mtg",
                              started_at=datetime(2026, 7, 15, 9, 30), engine_name="whisper")

    def test_dump_capture_wavs_writes_both_and_reports_info(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as d:
            pcm = os.path.join(d, "system.pcm")
            with open(pcm, "wb") as f:                                  # 1s stereo @16k
                f.write(np.zeros(32000, dtype=np.int16).tobytes())
            info = me.dump_capture_wavs(d, "system", pcm, 16000, 2)
            self.assertEqual(info["channels"], 2)
            self.assertEqual(info["seconds"], 1.0)
            captured = os.path.join(d, "system.captured.wav")
            model_in = os.path.join(d, "system.model-input.wav")
            self.assertTrue(os.path.exists(captured))
            self.assertTrue(os.path.exists(model_in))
            with wave.open(captured, "rb") as wf:      # kept native channels/rate
                self.assertEqual(wf.getnchannels(), 2)
                self.assertEqual(wf.getframerate(), 16000)
            with wave.open(model_in, "rb") as wf:      # downmixed to what Whisper got
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getframerate(), 16000)

    def test_dump_capture_wavs_missing_file_reports_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            info = me.dump_capture_wavs(d, "mic", os.path.join(d, "absent.pcm"), 16000, 1)
            self.assertEqual(info["bytes"], 0)
            self.assertEqual(info["seconds"], 0.0)
            self.assertFalse(os.path.exists(os.path.join(d, "mic.captured.wav")))

    def test_render_raw_transcript_includes_every_segment(self):
        segs = [Segment(1.0, 2.0, "hello", "Me"), Segment(0.5, 1.5, "   ", "Others")]
        out = me.render_raw_transcript(segs)
        self.assertIn("Me: hello", out)
        self.assertIn("(empty / no speech)", out)  # whitespace-only kept, not dropped

    def test_engine_writes_bundle_when_debug_on(self):
        import numpy as np
        from clipboardcop.config import Config
        with tempfile.TemporaryDirectory() as d:
            mic = os.path.join(d, "mic.pcm")
            far = os.path.join(d, "far.pcm")
            with open(mic, "wb") as f:
                f.write(np.zeros(16000, dtype=np.int16).tobytes())
            with open(far, "wb") as f:
                f.write(np.zeros(32000, dtype=np.int16).tobytes())
            outdir = Path(d) / "out"
            debugdir = outdir / "debug"

            eng = me.WhisperMeetingEngine()
            eng._session = self._session()
            eng._tmpdir = os.path.join(d, "tmp")
            os.makedirs(eng._tmpdir, exist_ok=True)
            eng._mic = _fake_recorder(mic, 1)
            eng._far = _fake_recorder(far, 2)
            eng._backend = _FakeBackend()
            eng._debug = True

            with mock.patch.object(Config, "MEETINGS_DIR", outdir), \
                 mock.patch.object(Config, "MEETINGS_DEBUG_DIR", debugdir):
                eng.stop()

            bundles = [p for p in debugdir.iterdir() if p.is_dir()]
            self.assertEqual(len(bundles), 1)
            names = {p.name for p in bundles[0].iterdir()}
            self.assertIn("mic.captured.wav", names)
            self.assertIn("mic.model-input.wav", names)
            self.assertIn("system.captured.wav", names)
            self.assertIn("raw-transcript.txt", names)
            self.assertIn("README.txt", names)
            readme = (bundles[0] / "README.txt").read_text()
            self.assertIn("AUDIO CAPTURE", readme)


class TestModelManagement(unittest.TestCase):
    def _make_cached(self, hf_home, model_id):
        snap = Path(hf_home) / "hub" / ("models--" + model_id.replace("/", "--")) / "snapshots" / "abc"
        snap.mkdir(parents=True, exist_ok=True)
        (snap / "config.json").write_text("{}")

    def test_is_model_cached(self):
        with tempfile.TemporaryDirectory() as d:
            old = os.environ.get("HF_HOME")
            os.environ["HF_HOME"] = d
            try:
                self._make_cached(d, "mlx-community/whisper-small")
                self.assertTrue(me.is_model_cached("mlx-community/whisper-small"))
                self.assertFalse(me.is_model_cached("mlx-community/whisper-base"))
            finally:
                os.environ.pop("HF_HOME", None)
                if old is not None:
                    os.environ["HF_HOME"] = old

    def test_default_prefers_cached_large(self):
        with tempfile.TemporaryDirectory() as d:
            old_home = os.environ.get("HF_HOME")
            old_model = os.environ.pop("CLIPBOARDCOP_WHISPER_MODEL", None)
            os.environ["HF_HOME"] = d
            try:
                # Nothing cached -> small default.
                self.assertEqual(me.default_whisper_model(), "mlx-community/whisper-small")
                # Once the large model is cached, prefer it.
                self._make_cached(d, "mlx-community/whisper-large-v3-turbo")
                self.assertEqual(me.default_whisper_model(), "mlx-community/whisper-large-v3-turbo")
            finally:
                os.environ.pop("HF_HOME", None)
                if old_home is not None:
                    os.environ["HF_HOME"] = old_home
                if old_model is not None:
                    os.environ["CLIPBOARDCOP_WHISPER_MODEL"] = old_model

    def test_resolve_prefers_explicit(self):
        self.assertEqual(me.resolve_whisper_model("some/model"), "some/model")

    def test_models_status_shape(self):
        status = me.whisper_models_status()
        self.assertTrue(status)
        for m in status:
            self.assertIn("id", m)
            self.assertIn("cached", m)
            self.assertIn("size", m)


if __name__ == "__main__":
    unittest.main()
