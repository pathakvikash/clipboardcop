"""
Library-based meeting transcription engine (both sides, no virtual driver).

How it captures both sides of a call WITHOUT BlackHole/Loopback:

  * Other participants (far end) -> the AudioTee CLI, a tiny native binary that
    uses Core Audio process taps (macOS 14.2+) to capture system output audio
    and stream raw PCM to stdout. We spawn it as a subprocess and read it.
        https://github.com/makeusabrew/audiotee
  * Your own voice               -> the default microphone via `sounddevice`.
  * Speech-to-text               -> an offline Whisper backend, auto-detected
    from whatever is installed: mlx-whisper (Apple Silicon, fastest),
    pywhispercpp (Metal + Python), or faster-whisper (CPU fallback).

Strategy: record each side to its own 16 kHz mono WAV while the meeting runs,
then transcribe both when the meeting ends and merge the segments by time,
labelling each line "Me" or "Others". Recording-then-transcribing is simpler
and more robust than live streaming and matches the "transcript saved at the
end" requirement; a streaming mode can be added later behind the same seam.

Everything heavy or macOS-specific is imported lazily and guarded. If a
dependency or the AudioTee binary is missing, the engine degrades to whatever
side it can capture (or records nothing) and logs why -- it must never crash
the daemon.

NOTE: the AudioTee subprocess wiring and the mic stream are macOS-only and are
verified on a real Mac (see the Mac test plan). The time-merge, WAV writing,
and environment checks below are platform-independent and unit-tested.
"""

import logging
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from .config import Config

logger = logging.getLogger(__name__)

# Whisper models offered in the UI picker (mlx-community ids + rough sizes).
WHISPER_MODELS = [
    {"id": "mlx-community/whisper-base-mlx-q4", "label": "base (q4)", "size": "~75 MB"},
    {"id": "mlx-community/whisper-small-mlx-q4", "label": "small (q4)", "size": "~200 MB"},
    {"id": "mlx-community/whisper-large-v3-turbo", "label": "large-v3-turbo", "size": "~1.6 GB"},
]
_DEFAULT_SMALL = "mlx-community/whisper-small-mlx-q4"
_PREFERRED_LARGE = "mlx-community/whisper-large-v3-turbo"

TARGET_RATE = 16000     # Whisper wants 16 kHz
TARGET_CHANNELS = 1     # mono
SAMPLE_WIDTH = 2        # int16 = 2 bytes

# AudioTee emits signed 16-bit PCM to stdout.  We always pass --sample-rate
# TARGET_RATE (16 kHz) so Whisper receives audio without resampling.
AUDIOTEE_DEFAULT_RATE = TARGET_RATE

# During a meeting, transcribe accumulated audio every SEGMENT_SECONDS so the
# transcript is written progressively (crash-safe) and memory stays bounded.
try:
    SEGMENT_SECONDS = max(20, int(os.environ.get("CLIPBOARDCOP_SEGMENT_SECONDS", "120")))
except ValueError:
    SEGMENT_SECONDS = 120


# ======================================================================
# Pure, testable helpers
# ======================================================================

@dataclass
class Segment:
    start: float          # seconds from meeting start
    end: float
    text: str
    speaker: str          # "Me" | "Others"


def format_timestamp(seconds: float) -> str:
    """Format seconds as MM:SS (or HH:MM:SS past an hour)."""
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def merge_segments(segments: List[Segment]) -> str:
    """Merge labelled segments from both sides into a readable transcript.

    Segments are ordered by start time; empty text is dropped. Consecutive lines
    from the same speaker are kept separate (simplest, and easiest to read).
    """
    usable = [s for s in segments if s.text and s.text.strip()]
    usable.sort(key=lambda s: (s.start, 0 if s.speaker == "Me" else 1))
    lines = []
    for seg in usable:
        lines.append(f"[{format_timestamp(seg.start)}] {seg.speaker}: {seg.text.strip()}")
    return "\n".join(lines)


def write_wav_pcm16(path: str, pcm_bytes: bytes, rate: int, channels: int = 1) -> str:
    """Write signed-16-bit little-endian PCM to a WAV file. Returns the path."""
    with wave.open(path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(SAMPLE_WIDTH)
        wf.setframerate(rate)
        wf.writeframes(pcm_bytes)
    return path


def _unique_dir(base: Path, name: str) -> Path:
    """Return a non-colliding directory path inside ``base`` for ``name``."""
    candidate = base / name
    if not candidate.exists():
        return candidate
    n = 2
    while True:
        alt = base / f"{name} ({n})"
        if not alt.exists():
            return alt
        n += 1


def dump_capture_wavs(bundle_dir: str, label: str, pcm_path: str,
                      rate: int, channels: int) -> dict:
    """Write two WAVs for one captured side, for after-the-fact diagnosis.

    * ``<label>.captured.wav``    — exactly what the device gave us, at its
      native rate/channels. Listen to this to judge whether capture worked.
    * ``<label>.model-input.wav`` — exactly what Whisper received (downmixed to
      16 kHz mono). If this is garbled but ``captured`` sounds fine, the
      conversion/resample is the culprit; if both sound fine but the transcript
      is nonsense, the model is hallucinating.

    Returns a small info dict (seconds/rate/channels/bytes) for the README.
    """
    info = {"label": label, "seconds": 0.0, "rate": rate,
            "channels": channels, "bytes": 0}
    try:
        raw = Path(pcm_path).read_bytes()
    except OSError:
        return info
    frame = SAMPLE_WIDTH * max(1, channels)
    usable = (len(raw) // frame) * frame  # whole frames only
    if usable <= 0:
        return info
    raw = raw[:usable]
    info["bytes"] = usable
    info["seconds"] = round(usable / float(rate * frame), 1)
    write_wav_pcm16(os.path.join(bundle_dir, f"{label}.captured.wav"), raw, rate, channels)
    model_pcm = _to_mono16k(raw, rate, SAMPLE_WIDTH, channels)
    write_wav_pcm16(os.path.join(bundle_dir, f"{label}.model-input.wav"),
                    model_pcm, TARGET_RATE, 1)
    return info


def probe_far_end_capture(seconds: float = 3.0) -> dict:
    """Run AudioTee briefly and measure whether the system-audio tap yields sound.

    The most common far-end failure is that AudioTee runs fine but its Core Audio
    tap returns *pure silence* because the system-audio-recording permission was
    never granted to the process that launched it (macOS grants the permission to
    the "responsible" process — your terminal or launchd — and silently returns
    zeros otherwise). This probe surfaces that: play some audio, run it, and if
    ``peak`` is 0 the tap is not permitted (or nothing is playing).

    Returns {ran, bytes, peak, silent, error, stderr}. ``silent`` is None when we
    couldn't measure (no numpy / no bytes).
    """
    import time as _time

    result = {"ran": False, "bytes": 0, "peak": 0, "silent": None,
              "error": None, "stderr": ""}
    path = shutil.which("audiotee")
    if not path:
        result["error"] = "audiotee not installed"
        return result
    extra = os.environ.get("CLIPBOARDCOP_AUDIOTEE_ARGS", "").split()
    cmd = [path, "--sample-rate", str(TARGET_RATE)] + extra
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except Exception as e:
        result["error"] = str(e)
        return result
    result["ran"] = True

    chunks = bytearray()
    deadline = _time.monotonic() + max(1.0, seconds)
    try:
        import select
        while _time.monotonic() < deadline and proc.poll() is None:
            r, _, _ = select.select([proc.stdout], [], [], 0.2)
            if r:
                data = proc.stdout.read1(65536) if hasattr(proc.stdout, "read1") \
                    else proc.stdout.read(65536)
                if data:
                    chunks.extend(data)
    except Exception as e:
        result["error"] = str(e)
    finally:
        try:
            proc.terminate()
            _, err = proc.communicate(timeout=2)
        except Exception:
            err = b""
            try:
                proc.kill()
            except Exception:
                pass
        if err:
            result["stderr"] = err.decode(errors="replace")[-800:]

    result["bytes"] = len(chunks)
    if chunks:
        try:
            import numpy as np
            arr = np.frombuffer(bytes(chunks[: (len(chunks) // 2) * 2]), dtype=np.int16)
            if arr.size:
                result["peak"] = int(np.abs(arr).max())
                result["silent"] = result["peak"] == 0
        except Exception:
            pass
    return result


def render_raw_transcript(raw_segments: List["Segment"]) -> str:
    """Render every segment the model returned (pre-merge) for the debug bundle."""
    lines = [
        "Raw model output — every segment Whisper returned, before merge/cleanup.",
        "",
        "Compare this against the .wav files in this folder:",
        "  • audio clear but text wrong/looping  -> model problem (try a bigger model)",
        "  • audio garbled/silent                -> capture problem (see README.txt)",
        "-" * 60,
        "",
    ]
    segs = sorted(raw_segments, key=lambda s: (s.start, 0 if s.speaker == "Me" else 1))
    if not segs:
        lines.append("(No segments were produced.)")
    else:
        for s in segs:
            text = (s.text or "").strip() or "(empty / no speech)"
            lines.append(
                f"[{format_timestamp(s.start)}-{format_timestamp(s.end)}] "
                f"{s.speaker}: {text}"
            )
    return "\n".join(lines) + "\n"


def render_debug_readme(session, infos: List[dict]) -> str:
    """Explain the bundle's files and flag obvious capture failures."""
    lines = [
        f"Diagnostic bundle for: {getattr(session, 'meeting_name', 'meeting')}",
        "",
        "WHY THIS EXISTS",
        "  A bad transcript has two possible causes, and this bundle lets you tell",
        "  them apart:",
        "    1. AUDIO CAPTURE — we recorded silence, noise, or the wrong sample",
        "       rate, so the model had nothing real to transcribe.",
        "    2. THE MODEL — the audio is clear, but Whisper hallucinated (e.g. it",
        "       emits \"you\" on silence, or loops one word).",
        "",
        "FILES",
        "  <side>.captured.wav      what the device actually gave us (native rate).",
        "                           OPEN THIS FIRST and listen.",
        "  <side>.model-input.wav   what Whisper actually received (16 kHz mono).",
        "  raw-transcript.txt       every segment the model returned, pre-merge.",
        "  ('mic' = your voice; 'system' = the far end / other participants.)",
        "",
        "HOW TO READ IT",
        "  • captured.wav is silent/garbled  -> capture problem. For the far end,",
        "    the usual cause is an AudioTee sample-rate mismatch; see MEETINGS.md",
        "    (CLIPBOARDCOP_AUDIOTEE_RATE / CLIPBOARDCOP_AUDIOTEE_ARGS).",
        "  • captured.wav clear, model-input.wav garbled -> resample problem.",
        "  • both clear, transcript nonsense -> model problem; try a larger",
        "    Whisper model (CLIPBOARDCOP_WHISPER_MODEL=mlx-community/whisper-large-v3-turbo).",
        "",
        "WHAT WAS CAPTURED",
    ]
    for info in infos:
        if info.get("bytes"):
            lines.append(
                f"  {info['label']:<7} {info['seconds']}s  "
                f"@ {info['rate']} Hz, {info['channels']} ch"
            )
        else:
            lines.append(f"  {info['label']:<7} NOTHING captured (0 bytes) — this side was silent/off")
    lines.append("")
    return "\n".join(lines)


def check_environment() -> dict:
    """Report which optional dependencies / tools are available.

    Used by `clipboardcop meetings doctor`. Import checks are cheap and safe.
    """
    def _importable(mod: str) -> bool:
        import importlib.util
        return importlib.util.find_spec(mod) is not None

    backends = [m for m in ("mlx_whisper", "pywhispercpp", "faster_whisper") if _importable(m)]
    return {
        "audiotee": shutil.which("audiotee") is not None,
        "sounddevice": _importable("sounddevice"),
        "numpy": _importable("numpy"),
        "whisper_backends": backends,
        "ready": bool(backends) and (shutil.which("audiotee") is not None or _importable("sounddevice")),
    }


def test_mic_access() -> bool:
    """Quickly test if the microphone can be opened (permission check).

    Returns True if the default input device is accessible, False otherwise.
    """
    try:
        import sounddevice as sd
        try:
            info = sd.query_devices(kind="input")
            if info is None:
                return False
            sd.check_input_settings(device=info["index"])
        except Exception:
            return False
        stream = sd.RawInputStream(
            samplerate=16000, channels=1, dtype="int16",
            blocksize=1024
        )
        try:
            stream.start()
            stream.stop()
            return True
        except Exception:
            return False
        finally:
            try:
                stream.close()
            except Exception:
                pass
    except ImportError:
        return False


# ======================================================================
# Whisper backends (lazy; pick whatever is installed)
# ======================================================================

class WhisperBackend:
    """Backends take audio as a 16 kHz mono float32 numpy array (NOT a file path).

    Passing samples directly means none of the backends need the external
    `ffmpeg` binary to decode audio — a dependency we deliberately avoid.
    """

    name = "base"

    def transcribe(self, audio, speaker: str) -> List[Segment]:  # pragma: no cover
        raise NotImplementedError


class _MlxWhisper(WhisperBackend):
    name = "mlx-whisper"

    def __init__(self, model: str):
        import mlx_whisper  # noqa: F401  (verify import now, fail early)
        self._model = model

    def transcribe(self, audio, speaker: str) -> List[Segment]:
        import mlx_whisper
        # Passing a numpy array (not a path) skips mlx-whisper's ffmpeg load step.
        result = mlx_whisper.transcribe(audio, path_or_hf_repo=self._model)
        out = []
        for s in result.get("segments", []):
            out.append(Segment(float(s.get("start", 0.0)), float(s.get("end", 0.0)),
                               s.get("text", ""), speaker))
        return out


class _PyWhisperCpp(WhisperBackend):
    name = "pywhispercpp"

    def __init__(self, model: str):
        from pywhispercpp.model import Model
        self._m = Model(model)

    def transcribe(self, audio, speaker: str) -> List[Segment]:
        out = []
        for seg in self._m.transcribe(audio):
            # pywhispercpp reports t0/t1 in centiseconds (1/100 s).
            t0 = getattr(seg, "t0", 0) / 100.0
            t1 = getattr(seg, "t1", 0) / 100.0
            out.append(Segment(float(t0), float(t1), getattr(seg, "text", ""), speaker))
        return out


class _FasterWhisper(WhisperBackend):
    name = "faster-whisper"

    def __init__(self, model: str):
        from faster_whisper import WhisperModel
        self._m = WhisperModel(model, device="cpu", compute_type="int8")

    def transcribe(self, audio, speaker: str) -> List[Segment]:
        segments, _ = self._m.transcribe(audio)
        return [Segment(float(s.start), float(s.end), s.text, speaker) for s in segments]


def _hf_hub_dir() -> Path:
    """Location of the Hugging Face model cache."""
    home = os.environ.get("HF_HOME")
    base = Path(home) if home else Path.home() / ".cache" / "huggingface"
    return base / "hub"


def is_model_cached(model_id: str) -> bool:
    """True if a Hugging Face model already appears downloaded locally."""
    try:
        folder = "models--" + model_id.replace("/", "--")
        snapshots = _hf_hub_dir() / folder / "snapshots"
        if not snapshots.is_dir():
            return False
        for snap in snapshots.iterdir():
            if snap.is_dir() and any(snap.iterdir()):
                return True
        return False
    except OSError:
        return False


def whisper_models_status() -> List[dict]:
    """The known models plus whether each is already downloaded (for the UI)."""
    return [
        {"id": m["id"], "label": m["label"], "size": m["size"],
         "cached": is_model_cached(m["id"])}
        for m in WHISPER_MODELS
    ]


def download_model(model_id: str) -> bool:
    """Download a Whisper model via huggingface_hub so it's cached locally.

    Returns True on success, False on failure.
    """
    try:
        from huggingface_hub import snapshot_download
        logger.info("Downloading model %s …", model_id)
        snapshot_download(repo_id=model_id, local_files_only=False)
        logger.info("Model %s downloaded successfully", model_id)
        return True
    except Exception as e:
        logger.error("Failed to download model %s: %s", model_id, e)
        return False


def delete_model(model_id: str) -> bool:
    """Remove a cached Whisper model from the local HF cache.

    Returns True on success, False on failure.
    """
    try:
        import shutil
        folder = "models--" + model_id.replace("/", "--")
        cache_dir = _hf_hub_dir() / folder
        if cache_dir.is_dir():
            shutil.rmtree(cache_dir)
            logger.info("Deleted model cache for %s", model_id)
            return True
        logger.warning("No cached model found for %s", model_id)
        return False
    except Exception as e:
        logger.error("Failed to delete model %s: %s", model_id, e)
        return False


def default_whisper_model() -> str:
    """Pick a model when the user hasn't chosen one.

    Prefers an already-downloaded large model (no new download); otherwise a
    small, fast default that downloads quickly.
    """
    if is_model_cached(_PREFERRED_LARGE):
        return _PREFERRED_LARGE
    return _DEFAULT_SMALL


_VALID_MODEL_IDS = {m["id"] for m in WHISPER_MODELS}

_OLD_MODEL_MAP = {
    "mlx-community/whisper-base": "mlx-community/whisper-base-mlx-q4",
    "mlx-community/whisper-small": "mlx-community/whisper-small-mlx-q4",
    "mlx-community/whisper-large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
}


def resolve_whisper_model(model: Optional[str] = None) -> str:
    """The concrete model id to use: explicit > persisted/env > auto-select.

    Falls back to default if the configured model is no longer valid
    (e.g. old model IDs from before an update).
    """
    candidate = model or Config.meeting_model() or ""
    # Migrate old model IDs
    candidate = _OLD_MODEL_MAP.get(candidate, candidate)
    if candidate in _VALID_MODEL_IDS:
        return candidate
    return default_whisper_model()


def load_backend(model: Optional[str] = None) -> Optional[WhisperBackend]:
    """Load the first available Whisper backend, or None if none are installed.

    Model selection: explicit arg > CLIPBOARDCOP_WHISPER_MODEL / saved choice >
    auto (an already-downloaded large model if present, else a small default).
    The model downloads once on first use and is cached locally; every run
    afterwards is fully offline.
    """
    chosen = resolve_whisper_model(model)
    # Non-mlx backends take a bare size keyword, not an mlx repo id.
    size = chosen.split("/")[-1].replace("whisper-", "") if "/" in chosen else chosen
    candidates = [
        ("mlx_whisper", _MlxWhisper, chosen),
        ("pywhispercpp", _PyWhisperCpp, size),
        ("faster_whisper", _FasterWhisper, size),
    ]
    import importlib.util
    for mod, cls, model_id in candidates:
        if importlib.util.find_spec(mod) is None:
            continue
        try:
            if not is_model_cached(chosen):
                logger.info(
                    "Whisper model %s not cached yet — downloading it once now "
                    "(this can take a few minutes); it's reused offline afterwards.",
                    chosen,
                )
            logger.info("Loading Whisper backend %s (model %s)...", mod, model_id)
            backend = cls(model_id)
            logger.info("Whisper backend ready: %s (%s)", backend.name, model_id)
            return backend
        except Exception as e:
            logger.warning("Backend %s present but failed to init: %s", mod, e)
    logger.error(
        "No Whisper backend available. Install one, e.g. `pip install mlx-whisper` "
        "(Apple Silicon) or `pip install faster-whisper`."
    )
    return None


# ======================================================================
# Recorders (macOS-specific; lazy imports; verified on a real Mac)
# ======================================================================

class _AudioTeeRecorder:
    """Captures far-end/system audio via AudioTee, streaming raw PCM to a file.

    Streaming to disk keeps memory constant regardless of meeting length. If
    AudioTee dies mid-meeting (e.g. the output device changed), the drain thread
    restarts it so capture doesn't silently stop.
    """

    def __init__(self, pcm_path: str, device_rate: int = AUDIOTEE_DEFAULT_RATE):
        self.pcm_path = pcm_path
        # Rate / extra CLI flags are env-overridable so the integration can be
        # tuned on a Mac without code changes.
        try:
            self.rate = int(os.environ.get("CLIPBOARDCOP_AUDIOTEE_RATE", device_rate))
        except ValueError:
            self.rate = device_rate
        self._extra = os.environ.get("CLIPBOARDCOP_AUDIOTEE_ARGS", "").split()
        # AudioTee emits MONO by default and only records stereo with --stereo.
        # (Passing --sample-rate, as we do, also forces 16-bit output.) Getting
        # this wrong makes captured audio play at the wrong speed / distorted,
        # so derive it from the actual args rather than assuming.
        self.channels = 2 if "--stereo" in self._extra else 1
        self._proc: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None
        self._fh = None
        self._errfh = None
        self._ok = False
        self._stopping = threading.Event()

    def start(self) -> bool:
        if not shutil.which("audiotee"):
            logger.warning("AudioTee not installed; far-end audio will not be captured.")
            return False
        try:
            self._fh = open(self.pcm_path, "wb")
            self._open_errlog()
            self._spawn()
            self._thread = threading.Thread(target=self._drain, daemon=True)
            self._thread.start()
            self._ok = True
            return True
        except Exception as e:
            logger.error("Could not start AudioTee: %s", e)
            return False

    def _open_errlog(self):
        """Capture AudioTee's stderr (its logs / permission diagnostics).

        Previously discarded to /dev/null, which hid the single most useful
        signal when the far-end track comes out silent (a missing system-audio
        recording permission). We keep it in the app log dir for inspection.
        """
        try:
            Config.LOG_DIR.mkdir(parents=True, exist_ok=True)
            self._errfh = open(Config.LOG_DIR / "audiotee.log", "ab")
        except Exception:
            self._errfh = None

    def _spawn(self):
        path = shutil.which("audiotee")
        cmd = [path, "--sample-rate", str(TARGET_RATE)] + self._extra
        self._proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE,
            stderr=(self._errfh or subprocess.DEVNULL))

    def _drain(self):
        while not self._stopping.is_set():
            proc = self._proc
            if proc is None or proc.stdout is None:
                break
            try:
                chunk = proc.stdout.read(8192)
            except Exception:
                chunk = b""
            if chunk:
                try:
                    self._fh.write(chunk)
                except Exception:
                    pass
                continue
            if self._stopping.is_set():
                break
            # EOF: if the process died (not our stop), restart once and continue.
            if proc.poll() is not None:
                logger.warning("AudioTee stopped unexpectedly; restarting far-end capture.")
                try:
                    self._spawn()
                    continue
                except Exception as e:
                    logger.error("AudioTee restart failed: %s", e)
                    break
            break

    def alive(self) -> bool:
        return not self._ok or (self._proc is not None and self._proc.poll() is None)

    def stop(self):
        self._stopping.set()
        try:
            if self._proc:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=3)
                except Exception:
                    self._proc.kill()
            if self._thread:
                self._thread.join(timeout=3)
        except Exception as e:
            logger.error("Error stopping AudioTee: %s", e)
        try:
            if self._fh:
                self._fh.flush()
                self._fh.close()
        except Exception:
            pass
        try:
            if self._errfh:
                self._errfh.close()
        except Exception:
            pass


class _MicRecorder:
    """Captures the microphone via sounddevice, streaming raw PCM to a file.

    The audio callback only enqueues bytes (kept light); a writer thread drains
    the queue to disk. Restartable if the input device drops mid-meeting.
    """

    channels = 1

    def __init__(self, pcm_path: str):
        self.pcm_path = pcm_path
        self.rate = TARGET_RATE
        self._stream = None
        self._fh = None
        self._q: "queue.Queue" = queue.Queue()
        self._writer = None
        self._ok = False
        self._stopping = threading.Event()

    def _callback(self, indata, frames, time_info, status):  # noqa: ARG002
        self._q.put(bytes(indata))

    def start(self) -> bool:
        try:
            import sounddevice as sd
            self.rate = int(sd.query_devices(kind="input")["default_samplerate"]) or TARGET_RATE
        except Exception as e:
            logger.warning("Microphone capture unavailable (sounddevice): %s", e)
            return False
        try:
            import sounddevice as sd
            self._fh = open(self.pcm_path, "wb")
            self._stream = sd.RawInputStream(
                samplerate=self.rate, channels=1, dtype="int16", callback=self._callback
            )
            self._stream.start()
            self._writer = threading.Thread(target=self._drain, daemon=True)
            self._writer.start()
            self._ok = True
            return True
        except Exception as e:
            logger.error("Could not start microphone stream: %s", e)
            return False

    def _drain(self):
        while not self._stopping.is_set() or not self._q.empty():
            try:
                data = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._fh.write(data)
            except Exception:
                pass

    def alive(self) -> bool:
        if not self._ok:
            return True  # never started successfully; nothing to heal
        try:
            return bool(self._stream and self._stream.active)
        except Exception:
            return True

    def restart(self) -> bool:
        try:
            import sounddevice as sd
            try:
                if self._stream:
                    self._stream.close()
            except Exception:
                pass
            self._stream = sd.RawInputStream(
                samplerate=self.rate, channels=1, dtype="int16", callback=self._callback
            )
            self._stream.start()
            return True
        except Exception as e:
            logger.error("Mic restart failed: %s", e)
            return False

    def stop(self):
        self._stopping.set()
        try:
            if self._stream:
                self._stream.stop()
                self._stream.close()
        except Exception as e:
            logger.error("Error stopping mic stream: %s", e)
        try:
            if self._writer:
                self._writer.join(timeout=2)
            if self._fh:
                self._fh.flush()
                self._fh.close()
        except Exception:
            pass


def _to_mono16k(pcm: bytes, src_rate: int, src_width: int, src_channels: int) -> bytes:
    """Convert raw int16 PCM to 16 kHz mono int16 using numpy (lazy import)."""
    import numpy as np

    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if src_channels > 1:
        audio = audio.reshape(-1, src_channels).mean(axis=1)
    if src_rate != TARGET_RATE and audio.size:
        # Simple linear resample -- adequate for speech before ASR.
        duration = audio.size / float(src_rate)
        n_out = int(duration * TARGET_RATE)
        if n_out > 0:
            xp = np.linspace(0.0, duration, num=audio.size, endpoint=False)
            x = np.linspace(0.0, duration, num=n_out, endpoint=False)
            audio = np.interp(x, xp, audio)
    return np.clip(audio, -32768, 32767).astype(np.int16).tobytes()


def _to_mono16k_array(pcm: bytes, src_rate: int, src_channels: int):
    """Convert raw int16 PCM to a 16 kHz mono float32 array in [-1, 1].

    Whisper backends accept this array directly, which avoids any ffmpeg decode.
    """
    import numpy as np

    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if src_channels > 1:
        usable = (audio.size // src_channels) * src_channels  # whole frames only
        audio = audio[:usable].reshape(-1, src_channels).mean(axis=1)
    if src_rate != TARGET_RATE and audio.size:
        duration = audio.size / float(src_rate)
        n_out = int(duration * TARGET_RATE)
        if n_out > 0:
            xp = np.linspace(0.0, duration, num=audio.size, endpoint=False)
            x = np.linspace(0.0, duration, num=n_out, endpoint=False)
            audio = np.interp(x, xp, audio)
    return (audio / 32768.0).astype(np.float32)


# ======================================================================
# The engine that plugs into meetings.TranscriptionEngine
# ======================================================================

# Imported here (not at module top) to avoid a hard import cycle; meetings.py
# only imports this module lazily inside build_engine().
from .meetings import TranscriptionEngine  # noqa: E402


class _ProgressiveTranscript:
    """Writes a transcript incrementally so a long/interrupted meeting isn't lost.

    The header is written immediately; transcribed lines are appended and flushed
    (with fsync) as each segment completes, so a crash mid-meeting still leaves a
    usable file on disk.
    """

    def __init__(self, path: str, session):
        self._fh = open(path, "w", encoding="utf-8")
        self._closed = False
        s = session
        self._fh.write(
            f"Meeting:  {s.meeting_name}\n"
            f"App:      {s.app_name}\n"
            f"Started:  {s.started_at.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"Engine:   {s.engine_name}\n"
            + ("-" * 60) + "\n\n"
        )
        self._fh.flush()

    def append(self, segments: List[Segment]) -> None:
        if self._closed:
            return
        text = merge_segments(segments)
        if not text:
            return
        try:
            self._fh.write(text + "\n")
            self._fh.flush()
            os.fsync(self._fh.fileno())
        except Exception:
            pass

    def finalize(self, ended_at, had_any: bool) -> None:
        if self._closed:
            return
        try:
            if not had_any:
                self._fh.write("(No speech was transcribed. Check Setup readiness and "
                               "`clipboardcop logs`.)\n")
            self._fh.write(f"\n--- ended {ended_at.strftime('%H:%M:%S')} ---\n")
        except Exception:
            pass
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._fh.close()
        except Exception:
            pass


class WhisperMeetingEngine(TranscriptionEngine):
    """Streams both sides to disk and transcribes progressively in the background.

    Memory stays bounded regardless of meeting length; the transcript is written
    as the meeting goes (crash-safe). This engine owns its output file, so the
    caller uses ``last_path`` instead of saving again.
    """

    name = "whisper"
    produces_own_file = True
    HEALTH_INTERVAL = 5.0  # seconds between recorder health checks

    def __init__(self, model: Optional[str] = None):
        self._model = model
        self._tmpdir: Optional[str] = None
        self._mic: Optional[_MicRecorder] = None
        self._far: Optional[_AudioTeeRecorder] = None
        self._backend = None
        self._writer: Optional[_ProgressiveTranscript] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_evt = threading.Event()
        self._session = None
        self._off_mic = 0
        self._off_far = 0
        self._any = False
        self._path = None
        self._mic_restarts = 0
        self._debug = False
        self._raw_segments: List[Segment] = []

    @property
    def last_path(self):
        return str(self._path) if self._path else None

    def start(self, session) -> None:
        self._session = session
        self._writer = None
        self._path = None
        self._any = False
        self._backend = None
        self._off_mic = 0
        self._off_far = 0
        self._mic_restarts = 0
        self._raw_segments = []
        self._debug = Config.meeting_debug()
        self._stop_evt.clear()
        self._tmpdir = tempfile.mkdtemp(prefix="clipboardcop-meeting-")
        self._mic = _MicRecorder(os.path.join(self._tmpdir, "mic.pcm"))
        self._far = _AudioTeeRecorder(os.path.join(self._tmpdir, "system.pcm"))
        mic_ok = self._mic.start()
        far_ok = self._far.start()
        logger.info(
            "Whisper engine streaming to disk (mic=%s, far-end=%s), segment=%ss",
            "on" if mic_ok else "off", "on" if far_ok else "off", SEGMENT_SECONDS,
        )
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    # -- background segment + health loop -----------------------------------
    def _loop(self):
        last_segment = time.monotonic()
        while not self._stop_evt.wait(self.HEALTH_INTERVAL):
            try:
                self._check_health()
                if time.monotonic() - last_segment >= SEGMENT_SECONDS:
                    self._transcribe_new()
                    last_segment = time.monotonic()
            except Exception as e:
                logger.error("Meeting segment loop error: %s", e)

    def _check_health(self):
        # AudioTee self-heals in its drain thread; restart the mic if its stream
        # went inactive (e.g. AirPods disconnected), capped to avoid loops.
        try:
            if self._mic and not self._mic.alive() and self._mic_restarts < 3:
                self._mic_restarts += 1
                logger.warning("Mic stream inactive; restarting (attempt %d).", self._mic_restarts)
                self._mic.restart()
        except Exception as e:
            logger.error("Mic health check failed: %s", e)

    def _ensure_writer(self):
        if self._writer is None:
            from .meetings import transcript_filename, _unique_path
            directory = Config.MEETINGS_DIR
            directory.mkdir(parents=True, exist_ok=True)
            self._path = _unique_path(
                directory, transcript_filename(self._session.started_at, self._session.meeting_name)
            )
            self._writer = _ProgressiveTranscript(str(self._path), self._session)

    def _read_new(self, recorder, offset):
        """Read newly-written PCM from a recorder's file since ``offset``.

        Returns (float32_array_or_None, new_offset, window_start_seconds).
        """
        if recorder is None:
            return None, offset, 0.0
        rate, channels = recorder.rate, recorder.channels
        frame = SAMPLE_WIDTH * channels
        window_start = offset / float(rate * frame)
        try:
            size = os.path.getsize(recorder.pcm_path)
        except OSError:
            return None, offset, window_start
        if size <= offset:
            return None, offset, window_start
        try:
            with open(recorder.pcm_path, "rb") as f:
                f.seek(offset)
                raw = f.read(size - offset)
        except OSError:
            return None, offset, window_start
        usable = (len(raw) // frame) * frame  # whole frames only
        if usable <= 0:
            return None, offset, window_start
        arr = _to_mono16k_array(raw[:usable], rate, channels)
        return arr, offset + usable, window_start

    def _transcribe_new(self):
        if self._backend is None:
            self._backend = load_backend(self._model)
        backend = self._backend
        if backend is None:
            return
        mic_arr, self._off_mic, mic_start = self._read_new(self._mic, self._off_mic)
        far_arr, self._off_far, far_start = self._read_new(self._far, self._off_far)
        segments: List[Segment] = []
        if mic_arr is not None and mic_arr.size:
            for s in backend.transcribe(mic_arr, "Me"):
                segments.append(Segment(s.start + mic_start, s.end + mic_start, s.text, "Me"))
        if far_arr is not None and far_arr.size:
            for s in backend.transcribe(far_arr, "Others"):
                segments.append(Segment(s.start + far_start, s.end + far_start, s.text, "Others"))
        if self._debug and segments:
            self._raw_segments.extend(segments)
        if segments:
            self._ensure_writer()
            self._writer.append(segments)
            self._any = True

    def stop(self) -> str:
        self._stop_evt.set()
        if self._thread:
            self._thread.join(timeout=self.HEALTH_INTERVAL + 10)
        if self._mic:
            self._mic.stop()
        if self._far:
            self._far.stop()
        try:
            self._transcribe_new()  # final pass over remaining audio
        except Exception as e:
            logger.error("Final transcription failed: %s", e)
        try:
            self._ensure_writer()  # guarantee a file exists even with no speech
            self._writer.finalize(datetime.now(), self._any)
        except Exception as e:
            logger.error("Failed to finalize transcript: %s", e)
        self._write_debug_bundle()  # keep captured audio + raw output if debug is on
        self._cleanup_tmp()
        return ""  # file already written; caller reads last_path

    def discard(self) -> None:
        """Stop capture and remove any progressively-written file (short meetings)."""
        try:
            self._stop_evt.set()
            if self._thread:
                self._thread.join(timeout=3)
            if self._mic:
                self._mic.stop()
            if self._far:
                self._far.stop()
            if self._writer:
                self._writer.close()
            # Keep the diagnostic bundle even for discarded (too-short) meetings —
            # a quick test recording is a common way to debug capture.
            self._write_debug_bundle()
            if self._path and os.path.exists(self._path):
                os.remove(self._path)
        except Exception as e:
            logger.error("Error discarding meeting: %s", e)
        finally:
            self._cleanup_tmp()

    def _write_debug_bundle(self) -> None:
        """When diagnostic mode is on, save the captured audio (playable WAVs) and
        the model's raw output next to the transcript, so a bad transcript can be
        traced to either audio capture or the model. Never raises."""
        if not self._debug:
            return
        try:
            from .meetings import transcript_filename
            base = Config.MEETINGS_DEBUG_DIR
            base.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(base, 0o700)
            except OSError:
                pass
            if self._path:
                stem = Path(self._path).stem
            else:
                stem = Path(transcript_filename(
                    self._session.started_at, self._session.meeting_name)).stem
            bundle = _unique_dir(base, stem)
            bundle.mkdir(parents=True, exist_ok=True)
            infos = []
            for label, rec in (("mic", self._mic), ("system", self._far)):
                if rec is not None:
                    infos.append(dump_capture_wavs(
                        str(bundle), label, rec.pcm_path, rec.rate, rec.channels))
            (bundle / "raw-transcript.txt").write_text(
                render_raw_transcript(self._raw_segments), encoding="utf-8")
            (bundle / "README.txt").write_text(
                render_debug_readme(self._session, infos), encoding="utf-8")
            logger.info("Diagnostic bundle written: %s", bundle)
        except Exception as e:
            logger.error("Could not write diagnostic bundle: %s", e)

    def _cleanup_tmp(self):
        if self._tmpdir and os.path.isdir(self._tmpdir):
            shutil.rmtree(self._tmpdir, ignore_errors=True)
        self._tmpdir = None
