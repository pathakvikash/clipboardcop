"""
Configuration and path management for ClipboardCop
"""

import os
from pathlib import Path
from typing import Optional

class Config:
    """Configuration and file paths"""
    
    # Base directory
    APP_NAME = "clipboardcop"
    HOME_DIR = Path.home()
    APP_DIR = HOME_DIR / f".{APP_NAME}"
    
    # Database
    DB_DIR = APP_DIR / "db"
    DB_PATH = DB_DIR / "clipboard.db"
    
    # Image storage
    IMAGES_DIR = APP_DIR / "images"
    
    # Logs
    LOG_DIR = APP_DIR / "logs"
    DAEMON_LOG_FILE = LOG_DIR / "daemon.log"
    CLI_LOG_FILE = LOG_DIR / "cli.log"
    
    # Socket for IPC
    SOCKET_DIR = APP_DIR / "run"
    SOCKET_PATH = SOCKET_DIR / "daemon.sock"
    PID_FILE = SOCKET_DIR / "daemon.pid"
    
    # LaunchAgent
    LAUNCH_AGENT_DIR = HOME_DIR / "Library" / "LaunchAgents"
    LAUNCH_AGENT_NAME = f"com.local.{APP_NAME}"
    LAUNCH_AGENT_PLIST = LAUNCH_AGENT_DIR / f"{LAUNCH_AGENT_NAME}.plist"
    
    # Daemon settings
    CLIPBOARD_POLL_INTERVAL = 1.0  # seconds
    DB_CLEANUP_INTERVAL = 3600  # seconds (1 hour)
    MAX_CLIPBOARD_HISTORY = 10000  # max entries to keep
    
    # Image settings
    MAX_IMAGE_SIZE = 50 * 1024 * 1024  # 50 MB
    IMAGE_QUALITY = 85  # PNG quality if needed

    # Command capture settings
    COMMANDS_DIR = APP_DIR / "commands"
    COMMANDS_LOG = COMMANDS_DIR / "commands.log"
    COMMANDS_OFFSET_FILE = SOCKET_DIR / "commands_offset"
    COMMAND_POLL_INTERVAL = 2.0  # seconds
    MAX_COMMAND_HISTORY = 50000  # max unique commands to keep
    COMMANDS_LOG_MAX_SIZE = 10 * 1024 * 1024  # 10 MB before truncation

    # Sensitive command patterns (case-insensitive, matched against command text)
    COMMAND_SKIP_PATTERNS = [
        r'^export\s+\w+=(PASSWORD|SECRET|TOKEN|KEY|API_KEY|ACCESS_KEY|SECRET_KEY|PASSWD|PRIVATE_KEY)',
        r'\b(PASSWORD|SECRET|TOKEN|API_KEY|ACCESS_KEY|SECRET_KEY)\s*=\s*[\'\"]?\S+',
        r'\b(aws\s+s3|\bcp\b|\bmv\b|\brsync\b|\bscp\b|\brclone\b).*--password\b',
        r'curl\s+.*(-u\s+\w+:\w+|--user\s+\w+:\w+)',
        r'psql\s+.*password\s*=\s*\w+',
        r'mysql\s+.*-p\w+',
        r'pg_dump\s+.*--password',
        r'openssl\s+(passwd|enc|genrsa).*',
        r'chmod\s+777\s+.*\.ssh',
        r'pip(3)?\s+install.*(--password|-p)\s+\S+',
    ]

    # ------------------------------------------------------------------
    # Meeting transcription (opt-in feature; OFF by default)
    # ------------------------------------------------------------------
    # The feature stays completely dormant unless the user opts in, either by
    # creating the flag file (`clipboardcop meetings enable`) or by setting the
    # env var. This keeps the daemon's existing behaviour unchanged for anyone
    # who does not turn it on.
    MEETINGS_ENV_VAR = "CLIPBOARDCOP_MEETINGS"
    MEETINGS_DIR = APP_DIR / "meetings"                    # transcripts (.txt) live here
    MEETINGS_DEBUG_DIR = MEETINGS_DIR / "debug"            # per-meeting diagnostic bundles
    MEETINGS_FLAG_FILE = SOCKET_DIR / "meetings.enabled"   # presence = enabled
    MEETINGS_ENGINE_FILE = SOCKET_DIR / "meetings.engine"  # persisted engine choice
    MEETINGS_MODEL_FILE = SOCKET_DIR / "meetings.model"    # persisted whisper model id
    MEETINGS_DEBUG_FILE = SOCKET_DIR / "meetings.debug"    # presence = keep raw audio + model output

    # Diagnostic mode: when on, each recorded meeting also keeps the raw audio we
    # captured (as playable WAVs) and the model's raw output, so you can tell
    # whether a bad transcript is an audio-capture problem or a model problem.
    MEETING_DEBUG_ENV_VAR = "CLIPBOARDCOP_MEETING_DEBUG"

    # Detection / session tuning (seconds)
    MEETING_POLL_INTERVAL = 3.0      # how often we check system state
    MEETING_START_DEBOUNCE = 3.0     # sustained "in meeting" before a session starts
    MEETING_END_GRACE = 12.0         # sustained "no meeting" before a session ends
    MEETING_MIN_DURATION = 20.0      # sessions shorter than this are discarded

    # Transcription engine: "none" = detect + log session only (no audio).
    # Real engines (e.g. a native capture helper) plug in without touching the
    # detector/state-machine/storage code.
    MEETING_ENGINE_ENV_VAR = "CLIPBOARDCOP_MEETING_ENGINE"
    # Default to whisper so transcription works out of the box once enabled.
    # If no Whisper backend is installed, the engine degrades safely to detect-only.
    MEETING_ENGINE_DEFAULT = "whisper"

    # Bundle IDs that indicate a call -> friendly name used in the filename.
    MEETING_APPS = {
        "us.zoom.xos": "Zoom",
        "com.tinyspeck.slackmacgap": "Slack",
        "com.microsoft.teams": "Microsoft Teams",
        "com.microsoft.teams2": "Microsoft Teams",
        "com.hnc.Discord": "Discord",
        "com.cisco.webexmeetingsapp": "Webex",
        "com.webex.meetingmanager": "Webex",
        "com.apple.FaceTime": "FaceTime",
        "com.google.Chrome": "Google Meet",
        "com.apple.Safari": "Google Meet",
        "company.thebrowser.Browser": "Google Meet",  # Arc
    }
    # Subset that, when merely running, is a strong enough signal to imply a
    # live call even when the microphone-activity signal is unavailable.
    # Everyday apps that sit open all day (Slack, Discord, browsers) are
    # deliberately excluded here to avoid false positives.
    MEETING_APPS_STRICT = {
        "us.zoom.xos",
        "com.cisco.webexmeetingsapp",
        "com.webex.meetingmanager",
        "com.apple.FaceTime",
    }

    @staticmethod
    def meetings_enabled() -> bool:
        """True only if the user has opted into meeting transcription."""
        if os.environ.get(Config.MEETINGS_ENV_VAR, "").lower() in ("1", "true", "yes", "on"):
            return True
        try:
            return Config.MEETINGS_FLAG_FILE.exists()
        except OSError:
            return False

    @staticmethod
    def meeting_engine() -> str:
        """Configured transcription engine: env var > persisted file > default."""
        env = os.environ.get(Config.MEETING_ENGINE_ENV_VAR)
        if env:
            return env
        try:
            if Config.MEETINGS_ENGINE_FILE.exists():
                value = Config.MEETINGS_ENGINE_FILE.read_text().strip()
                if value:
                    return value
        except OSError:
            pass
        return Config.MEETING_ENGINE_DEFAULT

    @staticmethod
    def set_meeting_engine(engine: str) -> None:
        """Persist the transcription engine choice (a running daemon picks it up)."""
        Config.ensure_directories()
        Config.MEETINGS_ENGINE_FILE.write_text((engine or "none").strip() + "\n")
        os.chmod(Config.MEETINGS_ENGINE_FILE, 0o600)

    @staticmethod
    def meeting_model() -> str:
        """Persisted Whisper model id: env > file > '' (empty = auto-select)."""
        env = os.environ.get("CLIPBOARDCOP_WHISPER_MODEL")
        if env:
            return env
        try:
            if Config.MEETINGS_MODEL_FILE.exists():
                value = Config.MEETINGS_MODEL_FILE.read_text().strip()
                if value:
                    return value
        except OSError:
            pass
        return ""

    @staticmethod
    def set_meeting_model(model: str) -> None:
        """Persist the Whisper model id ('' clears it → auto-select)."""
        Config.ensure_directories()
        Config.MEETINGS_MODEL_FILE.write_text((model or "").strip() + "\n")
        os.chmod(Config.MEETINGS_MODEL_FILE, 0o600)

    @staticmethod
    def meeting_debug() -> bool:
        """True if diagnostic mode is on (keep captured audio + raw model output).

        Precedence: env var (explicit on/off) > persisted flag file > off.
        """
        env = os.environ.get(Config.MEETING_DEBUG_ENV_VAR, "").lower()
        if env in ("1", "true", "yes", "on"):
            return True
        if env in ("0", "false", "no", "off"):
            return False
        try:
            return Config.MEETINGS_DEBUG_FILE.exists()
        except OSError:
            return False

    @staticmethod
    def set_meeting_debug(on: bool) -> None:
        """Persist diagnostic mode (a running daemon picks it up on the next meeting)."""
        Config.ensure_directories()
        if on:
            Config.MEETINGS_DEBUG_FILE.write_text("1\n")
            os.chmod(Config.MEETINGS_DEBUG_FILE, 0o600)
        else:
            try:
                Config.MEETINGS_DEBUG_FILE.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def ensure_directories() -> None:
        """Create necessary directories"""
        for directory in [
            Config.APP_DIR,
            Config.DB_DIR,
            Config.IMAGES_DIR,
            Config.LOG_DIR,
            Config.SOCKET_DIR,
            Config.COMMANDS_DIR,
            Config.MEETINGS_DIR,
        ]:
            directory.mkdir(parents=True, exist_ok=True)
            # Set restrictive permissions
            os.chmod(directory, 0o700)
    
    @staticmethod
    def get_daemon_executable_path() -> Optional[Path]:
        """Get path to daemon executable"""
        # Try to find daemon.py in the same directory as this config
        current_dir = Path(__file__).parent
        daemon_py = current_dir / "daemon.py"
        if daemon_py.exists():
            return daemon_py
        return None
