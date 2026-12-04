"""
Meeting transcription subsystem (opt-in).

This module auto-detects when a call/huddle is running (Zoom, Slack, Meet,
Teams, Discord, ...) and produces a plain-text transcript per meeting, named:

    YYYY-MM-DD HH-MM Meeting Name.txt   e.g. "2026-07-15 09-30 Engineering Standup.txt"

Design notes (why the file is structured this way)
---------------------------------------------------
* The feature is OFF by default. When disabled, the daemon behaves exactly as
  before -- see MeetingService.run(), which no-ops until Config.meetings_enabled().
* Pure, deterministic logic (name sanitising, filename building, the detection
  *decision*, and the session state machine) is kept separate from anything
  macOS-specific so it can be unit-tested on any platform.
* macOS signal gathering (running apps, microphone-active) uses PyObjC and is
  imported lazily inside the functions -- mirroring utils.py -- so importing
  this module never requires PyObjC.
* Actual audio capture + speech-to-text is a pluggable TranscriptionEngine.
  The default NoOpEngine records session metadata only (no audio). Real engines
  plug in without touching the detector, state machine, or storage code.

IMPORTANT platform limitation: capturing the *far-end* audio (other
participants) without a virtual audio driver requires a native (Swift/ObjC)
helper using Core Audio process taps. That is intentionally NOT attempted in
pure Python; the engine seam below is where such a helper is integrated.
"""

import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .config import Config

logger = logging.getLogger(__name__)


# ======================================================================
# Pure, testable helpers (no macOS dependencies)
# ======================================================================

# Characters that are illegal or unsafe in a macOS/HFS+/APFS filename.
_ILLEGAL_FILENAME_CHARS = re.compile(r'[/\\:*?"<>|\x00-\x1f]')
_WHITESPACE_RUN = re.compile(r"\s+")
_MAX_NAME_LEN = 120  # keep well under the 255-byte filename limit


def sanitize_meeting_name(name: Optional[str], default: str = "Meeting") -> str:
    """Turn an arbitrary meeting/app/window title into a safe filename fragment.

    Strips illegal characters, collapses whitespace, trims stray dots/spaces,
    caps the length, and falls back to ``default`` if nothing usable remains.
    """
    if not name:
        return default
    cleaned = _ILLEGAL_FILENAME_CHARS.sub(" ", name)
    cleaned = _WHITESPACE_RUN.sub(" ", cleaned).strip()
    # Leading/trailing dots and spaces are problematic on macOS.
    cleaned = cleaned.strip(" .")
    if len(cleaned) > _MAX_NAME_LEN:
        cleaned = cleaned[:_MAX_NAME_LEN].strip(" .")
    return cleaned or default


def transcript_filename(started_at: datetime, meeting_name: str) -> str:
    """Build the transcript filename in the required format.

    >>> transcript_filename(datetime(2026, 7, 15, 9, 30), "Engineering Standup")
    '2026-07-15 09-30 Engineering Standup.txt'
    """
    stamp = started_at.strftime("%Y-%m-%d %H-%M")
    return f"{stamp} {sanitize_meeting_name(meeting_name)}.txt"


def detect_meeting(
    running_bundle_ids,
    mic_active: Optional[bool],
    apps: Dict[str, str],
    strict_apps,
) -> Tuple[bool, Optional[str]]:
    """Decide whether a meeting is currently happening.

    This is the core detection heuristic, expressed as a pure function so it can
    be reasoned about and tested exhaustively.

    Args:
        running_bundle_ids: bundle IDs of currently-running apps.
        mic_active: True/False if the microphone-activity signal is known,
            or None if that signal is unavailable on this system.
        apps: bundle_id -> friendly name for all recognised meeting apps.
        strict_apps: subset whose mere presence implies a call even without
            the mic signal.

    Returns:
        (in_meeting, meeting_name). meeting_name is None when not in a meeting.

    Rules (favouring correctness / few false positives):
        * mic clearly OFF  -> never in a meeting.
        * mic clearly ON   -> in a meeting iff a recognised app is running.
        * mic UNKNOWN      -> in a meeting only if a *strict* app is running.
    """
    running = set(running_bundle_ids or [])

    # Preserve dict order so the friendly name is deterministic when several
    # recognised apps are open at once.
    matched_id = next((bid for bid in apps if bid in running), None)
    matched_name = apps.get(matched_id) if matched_id else None

    if mic_active is False:
        return False, None

    if mic_active is True:
        return (matched_id is not None), matched_name

    # mic_active is None (signal unavailable): only trust strict apps.
    if matched_id is not None and matched_id in set(strict_apps or ()):
        return True, matched_name
    return False, None


# ======================================================================
# Transcript storage (real IO, but platform-independent -> testable)
# ======================================================================

def _unique_path(directory: Path, filename: str) -> Path:
    """Return a non-colliding path inside ``directory`` for ``filename``."""
    candidate = directory / filename
    if not candidate.exists():
        return candidate
    stem = candidate.stem
    suffix = candidate.suffix
    n = 2
    while True:
        alt = directory / f"{stem} ({n}){suffix}"
        if not alt.exists():
            return alt
        n += 1


def render_transcript(session: "MeetingSession", transcript_text: str) -> str:
    """Build the full text body written to disk for a finished session."""
    ended = session.ended_at or datetime.now()
    duration_min = max(0, int((ended - session.started_at).total_seconds() // 60))
    lines = [
        f"Meeting:  {session.meeting_name}",
        f"App:      {session.app_name}",
        f"Started:  {session.started_at.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Ended:    {ended.strftime('%Y-%m-%d %H:%M:%S')}",
        f"Duration: ~{duration_min} min",
        f"Engine:   {session.engine_name}",
        "-" * 60,
        "",
    ]
    body = (transcript_text or "").strip()
    if body:
        lines.append(body)
    elif (session.engine_name or "none") in ("none", ""):
        lines.append(
            "(No transcription engine was enabled — this file only records that "
            "the meeting happened. Set the engine to 'whisper' to capture speech.)"
        )
    else:
        lines.append(
            "(No text was produced. Likely causes: the speech model was still "
            "downloading, no audio was captured, or the audio was silent. "
            "Check `clipboardcop logs` for model/engine messages, make sure the "
            "model has finished downloading, then record again.)"
        )
    lines.append("")  # trailing newline
    return "\n".join(lines)


def save_transcript(
    session: "MeetingSession",
    transcript_text: str,
    meetings_dir: Path,
) -> Path:
    """Write the transcript atomically and return the final path."""
    meetings_dir = Path(meetings_dir)
    meetings_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(meetings_dir, 0o700)
    except OSError:
        pass

    filename = transcript_filename(session.started_at, session.meeting_name)
    final_path = _unique_path(meetings_dir, filename)

    tmp_path = final_path.with_suffix(final_path.suffix + ".tmp")
    tmp_path.write_text(render_transcript(session, transcript_text), encoding="utf-8")
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    os.replace(tmp_path, final_path)  # atomic on the same filesystem
    return final_path


# ======================================================================
# Transcription engine seam
# ======================================================================

class TranscriptionEngine:
    """Interface for a speech-to-text backend.

    ``start`` begins capturing/transcribing for a session; ``stop`` ends it and
    returns the transcript text collected so far ("" if none). Implementations
    must never raise out of these methods in a way that could crash the daemon;
    the caller also guards them, but engines should fail soft.
    """

    name = "base"
    # If True, the engine writes its own transcript file (see `last_path`) and
    # the caller must NOT save again. NoOp/default engines leave this False.
    produces_own_file = False
    last_path = None

    def start(self, session: "MeetingSession") -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def stop(self) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def discard(self) -> None:
        """Abandon the current session without saving (e.g. too-short meeting)."""
        pass


class NoOpEngine(TranscriptionEngine):
    """Default engine: records that a meeting happened but captures no audio.

    Produces a valid, correctly-named transcript file (with session metadata),
    which lets the whole detect -> session -> file -> notify pipeline run and be
    verified without any audio permissions or native code.
    """

    name = "none"

    def start(self, session: "MeetingSession") -> None:
        logger.info("NoOpEngine: session started (no audio capture)")

    def stop(self) -> str:
        return ""


def build_engine(kind: Optional[str]) -> TranscriptionEngine:
    """Construct the configured engine, falling back to NoOp on anything unknown.

    Real engines are wired in here. They are imported lazily so their (native /
    PyObjC) dependencies are only touched when actually selected.
    """
    kind = (kind or "none").lower()
    if kind in ("", "none", "off"):
        return NoOpEngine()

    if kind in ("whisper", "lib", "auto"):
        # Library-based both-sides engine (AudioTee + mic + offline Whisper).
        # Imported lazily so its optional deps are only touched when selected.
        try:
            from .meeting_engine import WhisperMeetingEngine
            return WhisperMeetingEngine()
        except Exception as e:
            logger.error("Whisper engine unavailable (%s); using 'none'.", e)
            return NoOpEngine()

    logger.warning(
        "Meeting engine %r is not recognised; using 'none' (detect + log only).",
        kind,
    )
    return NoOpEngine()


# ======================================================================
# Session + state machine (pure, deterministic -> testable)
# ======================================================================

@dataclass
class MeetingSession:
    app_name: str
    meeting_name: str
    started_at: datetime
    engine_name: str = "none"
    ended_at: Optional[datetime] = None


@dataclass
class MeetingEvent:
    """Something the state machine wants the world to know about."""
    kind: str  # "started" | "saved" | "discarded"
    session: MeetingSession
    path: Optional[Path] = None


class MeetingMonitor:
    """Debounced detect -> record -> finalise state machine.

    Deterministic and side-effect-light: it is driven by repeated ``tick``
    calls with the current time and system signals, so tests can feed a fake
    clock and fake signals. All disk IO goes through the injected ``saver`` and
    engine, both of which are trivially faked in tests.

    Timeline of a session:
        detection True held for >= start_debounce  -> start (engine.start, event "started")
        detection False held for >= end_grace      -> stop  (engine.stop, save/discard)
        a session shorter than min_duration on stop is discarded (event "discarded")
    """

    def __init__(
        self,
        engine: TranscriptionEngine,
        saver: Callable[[MeetingSession, str], Path],
        *,
        start_debounce: float = Config.MEETING_START_DEBOUNCE,
        end_grace: float = Config.MEETING_END_GRACE,
        min_duration: float = Config.MEETING_MIN_DURATION,
    ):
        self.engine = engine
        self.saver = saver
        self.start_debounce = start_debounce
        self.end_grace = end_grace
        self.min_duration = min_duration

        self.session: Optional[MeetingSession] = None
        # Timestamps of the first sample in the current "candidate" streak.
        self._candidate_since: Optional[float] = None
        self._candidate_name: Optional[str] = None
        self._absent_since: Optional[float] = None
        # Monotonic start time; used for the duration gate so it does not depend
        # on wall-clock and stays deterministic under test.
        self._started_monotonic: Optional[float] = None

    # -- the one entry point -------------------------------------------------
    def tick(
        self,
        now: float,
        in_meeting: bool,
        meeting_name: Optional[str],
    ) -> Optional[MeetingEvent]:
        """Advance the state machine one step. Returns an event, if any."""
        if self.session is None:
            return self._tick_idle(now, in_meeting, meeting_name)
        return self._tick_active(now, in_meeting)

    def _tick_idle(self, now, in_meeting, meeting_name) -> Optional[MeetingEvent]:
        if not in_meeting:
            self._candidate_since = None
            self._candidate_name = None
            return None

        # We're seeing "in meeting". Start (or continue) the debounce streak.
        if self._candidate_since is None:
            self._candidate_since = now
            self._candidate_name = meeting_name
        else:
            # Keep the most recent non-empty name we saw during the streak.
            self._candidate_name = meeting_name or self._candidate_name

        if now - self._candidate_since >= self.start_debounce:
            return self._start_session(now)
        return None

    def _tick_active(self, now, in_meeting) -> Optional[MeetingEvent]:
        if in_meeting:
            self._absent_since = None
            return None

        # No longer in a meeting -- run the end-grace timer.
        if self._absent_since is None:
            self._absent_since = now
            return None

        if now - self._absent_since >= self.end_grace:
            return self._stop_session(now)
        return None

    def _start_session(self, now) -> MeetingEvent:
        name = self._candidate_name or "Meeting"
        session = MeetingSession(
            app_name=name,
            meeting_name=name,
            started_at=datetime.now(),
            engine_name=self.engine.name,
        )
        self.session = session
        self._started_monotonic = now
        self._candidate_since = None
        self._candidate_name = None
        self._absent_since = None
        try:
            self.engine.start(session)
        except Exception as e:  # fail soft; still record the session
            logger.error("Engine start failed: %s", e)
        logger.info("Meeting started: %s", name)
        return MeetingEvent(kind="started", session=session)

    def _stop_session(self, now) -> MeetingEvent:
        session = self.session
        assert session is not None
        session.ended_at = datetime.now()
        self.session = None
        self._absent_since = None

        duration = now - (self._started_monotonic or now)
        self._started_monotonic = None

        # Too short: discard without saving, and tell the engine to clean up any
        # audio/partial file it has been writing.
        if duration < self.min_duration:
            logger.info(
                "Meeting discarded (%.0fs < %.0fs minimum): %s",
                duration, self.min_duration, session.meeting_name,
            )
            try:
                self.engine.discard()
            except Exception as e:
                logger.error("Engine discard failed: %s", e)
            return MeetingEvent(kind="discarded", session=session)

        try:
            transcript = self.engine.stop()
        except Exception as e:
            logger.error("Engine stop failed: %s", e)
            transcript = ""

        path = None
        try:
            if getattr(self.engine, "produces_own_file", False):
                path = getattr(self.engine, "last_path", None)
            else:
                path = self.saver(session, transcript)
            logger.info("Transcript saved: %s", path)
        except Exception as e:
            logger.error("Failed to save transcript: %s", e)
        return MeetingEvent(kind="saved", session=session, path=path)

    def force_stop(self, now: Optional[float] = None) -> Optional[MeetingEvent]:
        """Finalise an in-progress session immediately (e.g. daemon shutdown)."""
        if self.session is None:
            return None
        if now is None:
            now = time.monotonic()
        # Skip the min-duration guard on an explicit stop so we never silently
        # drop a real meeting just because shutdown came early.
        session = self.session
        session.ended_at = datetime.now()
        self.session = None
        self._started_monotonic = None
        try:
            transcript = self.engine.stop()
        except Exception as e:
            logger.error("Engine stop failed on force_stop: %s", e)
            transcript = ""
        path = None
        try:
            if getattr(self.engine, "produces_own_file", False):
                path = getattr(self.engine, "last_path", None)
            else:
                path = self.saver(session, transcript)
            logger.info("Transcript saved on shutdown: %s", path)
        except Exception as e:
            logger.error("Failed to save transcript on shutdown: %s", e)
        return MeetingEvent(kind="saved", session=session, path=path)

    @property
    def in_meeting(self) -> bool:
        return self.session is not None


# ======================================================================
# macOS signal gathering (lazy PyObjC; not exercised on non-macOS)
# ======================================================================

def get_running_bundle_ids() -> List[str]:
    """Bundle IDs of currently-running apps, via NSWorkspace.

    Returns [] on any failure so detection degrades gracefully.
    """
    try:
        from AppKit import NSWorkspace  # lazy import (mirrors utils.py)
        ws = NSWorkspace.sharedWorkspace()
        ids = []
        for app in ws.runningApplications():
            bid = app.bundleIdentifier()
            if bid:
                ids.append(str(bid))
        return ids
    except Exception as e:
        logger.debug("get_running_bundle_ids failed: %s", e)
        return []


_mic_signal_warned = False


def is_microphone_active() -> Optional[bool]:
    """Whether the default input device is currently in use by *any* process.

    Reads Core Audio's kAudioDevicePropertyDeviceIsRunningSomewhere on the
    default input device via a direct ctypes call (more predictable than the
    PyObjC bridge across OS/version combinations). Returns None if the signal
    can't be read, so detection falls back to the known-app heuristic — and
    manual recording never depends on this at all.
    """
    global _mic_signal_warned
    try:
        import ctypes

        class _AOPA(ctypes.Structure):  # AudioObjectPropertyAddress
            _fields_ = [("mSelector", ctypes.c_uint32),
                        ("mScope", ctypes.c_uint32),
                        ("mElement", ctypes.c_uint32)]

        ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        get = ca.AudioObjectGetPropertyData
        get.restype = ctypes.c_int32  # OSStatus
        get.argtypes = [ctypes.c_uint32, ctypes.POINTER(_AOPA), ctypes.c_uint32,
                        ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]

        def _fourcc(code: str) -> int:
            return (ord(code[0]) << 24) | (ord(code[1]) << 16) | (ord(code[2]) << 8) | ord(code[3])

        SYSTEM_OBJECT = 1
        SCOPE_GLOBAL = _fourcc("glob")
        DEFAULT_INPUT = _fourcc("dIn ")             # kAudioHardwarePropertyDefaultInputDevice
        RUNNING_SOMEWHERE = _fourcc("gone")         # kAudioDevicePropertyDeviceIsRunningSomewhere

        def _read_u32(obj_id: int, selector: int) -> Optional[int]:
            addr = _AOPA(selector, SCOPE_GLOBAL, 0)
            out = ctypes.c_uint32(0)
            size = ctypes.c_uint32(4)
            status = get(obj_id, ctypes.byref(addr), 0, None, ctypes.byref(size), ctypes.byref(out))
            return out.value if status == 0 else None

        device_id = _read_u32(SYSTEM_OBJECT, DEFAULT_INPUT)
        if not device_id:
            return None
        running = _read_u32(device_id, RUNNING_SOMEWHERE)
        return None if running is None else bool(running)
    except Exception as e:
        # Any failure → unknown; log once (not every poll) and fall back.
        if not _mic_signal_warned:
            logger.info(
                "Microphone-activity signal unavailable (%s); auto-detection will "
                "rely on known meeting apps, and manual recording still works.", e)
            _mic_signal_warned = True
        return None


# ======================================================================
# Threaded service used by the daemon
# ======================================================================

class MeetingService:
    """Supports manual recording in a daemon thread.

    Manual recording (manual_start / manual_stop) lets the user capture any
    meeting from the UI — no auto-detection, no misleading false positives.
    """

    def __init__(self, on_event: Optional[Callable[[MeetingEvent], None]] = None):
        self._on_event = on_event
        self._engine: Optional[TranscriptionEngine] = None
        self._saver: Optional[Callable] = None
        self._engine_kind: Optional[str] = None
        self._lock = threading.Lock()
        self._manual_session: Optional[MeetingSession] = None
        self._processing = False  # True while a manual stop is transcribing

    # -- introspection for IPC ----------------------------------------------
    def status(self) -> dict:
        with self._lock:
            manual = self._manual_session is not None
            name = self._manual_session.meeting_name if manual else None
            processing = self._processing
        return {
            "enabled": Config.meetings_enabled(),
            "engine": Config.meeting_engine(),
            "debug": Config.meeting_debug(),
            "in_meeting": manual,
            "manual_recording": manual,
            "processing": processing,
            "current_meeting": name,
        }

    def _ensure_engine(self):
        """(Re)build the engine if the configured engine changed.

        Never rebuilds while a recording is in progress.
        """
        kind = Config.meeting_engine()
        if self._engine is not None and kind == self._engine_kind:
            return
        if self._manual_session is not None:
            return
        self._engine = build_engine(kind)
        self._saver = lambda s, t: save_transcript(s, t, Config.MEETINGS_DIR)
        self._engine_kind = kind

    # -- manual recording ----------------------------------------------------
    def manual_start(self, name: Optional[str] = None) -> dict:
        """Start recording immediately."""
        with self._lock:
            if self._manual_session is not None:
                return {"recording": True, "already": True}
            self._ensure_engine()
            session = MeetingSession(
                app_name=name or "Manual recording",
                meeting_name=name or "Manual recording",
                started_at=datetime.now(),
                engine_name=self._engine.name if self._engine else "none",
            )
            try:
                if self._engine:
                    self._engine.start(session)
            except Exception as e:
                logger.error("Manual engine start failed: %s", e)
            self._manual_session = session
        logger.info("Manual recording started: %s", session.meeting_name)
        self._emit(MeetingEvent(kind="started", session=session))
        return {"recording": True}

    def manual_stop(self) -> dict:
        """Stop manual recording; transcription runs in the background."""
        with self._lock:
            session = self._manual_session
            engine = self._engine
            saver = self._saver
            if session is None:
                return {"recording": False}
            self._manual_session = None
            self._processing = True
        threading.Thread(
            target=self._finalize_manual, args=(session, engine, saver), daemon=True
        ).start()
        return {"recording": False, "processing": True}

    def _finalize_manual(self, session, engine, saver) -> Optional[MeetingEvent]:
        """Stop the engine, transcribe, and save. Runs off the request thread."""
        try:
            text = ""
            try:
                text = engine.stop() if engine else ""
            except Exception as e:
                logger.error("Manual engine stop failed: %s", e)
            session.ended_at = datetime.now()
            path = None
            try:
                if engine is not None and getattr(engine, "produces_own_file", False):
                    path = getattr(engine, "last_path", None)
                elif saver:
                    path = saver(session, text)
                logger.info("Manual transcript saved: %s", path)
            except Exception as e:
                logger.error("Failed to save manual transcript: %s", e)
            event = MeetingEvent(kind="saved", session=session, path=path)
            self._emit(event)
            return event
        finally:
            with self._lock:
                self._processing = False

    def run(self, is_running: Callable[[], bool]) -> None:
        """Main loop. Exits when ``is_running()`` returns False."""
        logger.info("Meeting service thread started")
        while is_running():
            try:
                if self._manual_session is not None or self._processing:
                    time.sleep(Config.MEETING_POLL_INTERVAL)
                    continue
                # Idle — no auto-detection; wait for manual commands or shutdown.
                time.sleep(Config.MEETING_POLL_INTERVAL)
            except Exception as e:
                logger.error("Error in meeting service loop: %s", e)

        # Shutdown: finalise any in-progress manual session so we never lose it.
        try:
            if self._manual_session is not None:
                self._finalize_manual(self._manual_session, self._engine, self._saver)
                self._manual_session = None
        except Exception as e:
            logger.error("Error finalising meeting on shutdown: %s", e)
        logger.info("Meeting service thread stopped")

    def _emit(self, event: Optional[MeetingEvent]) -> None:
        if event is None:
            return
        if self._on_event:
            try:
                self._on_event(event)
            except Exception as e:
                logger.error("Meeting event handler failed: %s", e)


def rename_transcript(old_name: str, new_meeting_name: str) -> dict:
    """Rename a saved transcript file.

    Preserves the timestamp from the original filename and builds a new
    filename from the given meeting name.  Returns the updated metadata or
    raises on error.
    """
    directory = Config.MEETINGS_DIR
    base = directory.resolve()
    safe_old = (base / os.path.basename(old_name)).resolve()
    if safe_old.parent != base or safe_old.suffix != ".txt" or not safe_old.is_file():
        raise ValueError("Transcript not found")

    # Parse the timestamp from the original filename (first 16 chars: "YYYY-MM-DD HH-MM")
    stem = safe_old.stem  # e.g. "2026-07-15 09-30 Engineering Standup"
    timestamp_part = stem[:16]  # "2026-07-15 09-30"
    new_filename = f"{timestamp_part} {sanitize_meeting_name(new_meeting_name)}.txt"
    new_path = _unique_path(directory, new_filename)

    safe_old.rename(new_path)
    stat = new_path.stat()
    return {
        "name": new_path.name,
        "path": str(new_path),
        "size": stat.st_size,
        "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
    }


def list_saved_transcripts(limit: int = 25) -> List[dict]:
    """Return metadata for the most recent saved transcripts."""
    directory = Config.MEETINGS_DIR
    try:
        if not directory.exists():
            return []
        files = sorted(
            (p for p in directory.glob("*.txt")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError as e:
        logger.error("Could not list transcripts: %s", e)
        return []

    debug_dir = Config.MEETINGS_DEBUG_DIR
    out = []
    for p in files[:limit]:
        try:
            stat = p.stat()
            try:
                has_debug = (debug_dir / p.stem).is_dir()
            except OSError:
                has_debug = False
            out.append({
                "name": p.name,
                "path": str(p),
                "size": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                "debug": has_debug,
            })
        except OSError:
            continue
    return out
