"""
Utility functions for clipboard handling, image processing, and shell hook management
"""

import hashlib
import logging
import os
import re
import shlex
from pathlib import Path
from io import BytesIO
from typing import Optional, Tuple, List

from .config import Config

logger = logging.getLogger(__name__)

try:
    from PIL import Image
except ImportError:
    Image = None


def hash_image(image_data: bytes) -> str:
    """Generate SHA256 hash of image data"""
    return hashlib.sha256(image_data).hexdigest()


def save_image(image_data: bytes, save_dir: Path, max_size: int = 50 * 1024 * 1024) -> Optional[Tuple[str, str]]:
    """
    Save image data to disk
    
    Args:
        image_data: Raw image data bytes
        save_dir: Directory to save image to
        max_size: Maximum allowed image size in bytes
        
    Returns:
        Tuple of (relative_path, content_hash) or None if failed
    """
    if len(image_data) > max_size:
        logger.warning(f"Image size ({len(image_data)}) exceeds limit ({max_size})")
        return None
    
    content_hash = hash_image(image_data)
    filename = f"{content_hash}.png"
    filepath = save_dir / filename
    
    # If already exists, just return it
    if filepath.exists():
        logger.debug(f"Image already cached: {filename}")
        return (filename, content_hash)
    
    try:
        save_dir.mkdir(parents=True, exist_ok=True)
        
        # Try to optimize image if PIL is available
        if Image:
            try:
                img = Image.open(BytesIO(image_data))
                # Convert to RGB if necessary (remove alpha channel)
                if img.mode in ('RGBA', 'LA', 'P'):
                    rgb_img = Image.new('RGB', img.size, (255, 255, 255))
                    rgb_img.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
                    img = rgb_img
                
                # Save as PNG
                img.save(filepath, 'PNG', quality=85)
                logger.debug(f"Saved and optimized image: {filename}")
            except Exception as e:
                logger.warning(f"Could not optimize image, saving raw: {e}")
                filepath.write_bytes(image_data)
        else:
            filepath.write_bytes(image_data)
        
        # Set restrictive permissions
        os.chmod(filepath, 0o600)
        
        return (filename, content_hash)
        
    except Exception as e:
        logger.error(f"Error saving image: {e}")
        return None


def get_clipboard_text() -> Optional[str]:
    """
    Get current clipboard text content
    
    Returns:
        Clipboard text or None if not available
    """
    try:
        from AppKit import NSPasteboard, NSStringPboardType
        
        pasteboard = NSPasteboard.generalPasteboard()
        clipboard_data = pasteboard.stringForType_(NSStringPboardType)
        
        if clipboard_data:
            return str(clipboard_data)
        return None
    except Exception as e:
        logger.error(f"Error reading clipboard text: {e}")
        return None


def get_clipboard_image() -> Optional[bytes]:
    """
    Get current clipboard image content
    
    Returns:
        Image data as bytes or None if not available
    """
    try:
        from AppKit import NSPasteboard, NSTIFFPboardType
        import AppKit
        
        pasteboard = NSPasteboard.generalPasteboard()
        
        # Try different image types
        for image_type in [NSTIFFPboardType, 'public.png', 'public.jpeg']:
            image_data = pasteboard.dataForType_(image_type)
            if image_data:
                return bytes(image_data)
        
        return None
    except Exception as e:
        logger.debug(f"Error reading clipboard image: {e}")
        return None


def get_clipboard_change_count() -> int:
    """
    Get the current clipboard change count (monotonic counter)
    
    This is used to detect when clipboard content changes
    """
    try:
        from AppKit import NSPasteboard
        
        pasteboard = NSPasteboard.generalPasteboard()
        return pasteboard.changeCount()
    except Exception as e:
        logger.error(f"Error getting clipboard change count: {e}")
        return 0


# --- Shell hook management ---

SHELL_HOOK_MARKER_START = "# >>> clipboardcop command capture"
SHELL_HOOK_MARKER_END = "# <<< clipboardcop command capture"

ZSH_HOOK_CODE = f"""\
{SHELL_HOOK_MARKER_START}
if [ -n "${{ZSH_VERSION:-}}" ] && [ -n "${{PS1:-}}" ] && [ -t 0 ]; then
    autoload -Uz add-zsh-hook 2>/dev/null || true
    __clipcop_log="${{HOME}}/.clipboardcop/commands/commands.log"
    mkdir -p "${{__clipcop_log%/*}}" 2>/dev/null || true
    __clipcop_preexec() {{ __clipcop_cmd="$1"; __clipcop_cwd="$PWD"; }}
    __clipcop_precmd() {{
        local ec=$?
        [ -z "${{__clipcop_cmd:-}}" ] && return
        {{ printf '%s|%s|%s|' "$(date +%s)" "${{__clipcop_cwd:-unknown}}" "$ec"
           printf '%s' "${{__clipcop_cmd:-}}" | xxd -p | tr -d '\\n'
           printf '\\n'
        }} >> "$__clipcop_log" 2>/dev/null || true
        __clipcop_cmd=
    }}
    add-zsh-hook preexec __clipcop_preexec 2>/dev/null || true
    add-zsh-hook precmd __clipcop_precmd 2>/dev/null || true
fi
{SHELL_HOOK_MARKER_END}"""

BASH_HOOK_CODE = f"""\
{SHELL_HOOK_MARKER_START}
if [ -n "${{BASH_VERSION:-}}" ] && [ -n "${{PS1:-}}" ] && [ -t 0 ]; then
    __clipcop_log="${{HOME}}/.clipboardcop/commands/commands.log"
    mkdir -p "${{__clipcop_log%/*}}" 2>/dev/null || true
    __clipcop_preexec() {{ __clipcop_cmd="$BASH_COMMAND"; __clipcop_cwd="$PWD"; }}
    trap '__clipcop_preexec' DEBUG 2>/dev/null || true
    __clipcop_precmd() {{
        local ec=$?
        [ -z "${{__clipcop_cmd:-}}" ] && return
        {{ printf '%s|%s|%s|' "$(date +%s)" "${{__clipcop_cwd:-unknown}}" "$ec"
           printf '%s' "${{__clipcop_cmd:-}}" | xxd -p | tr -d '\\n'
           printf '\\n'
        }} >> "$__clipcop_log" 2>/dev/null || true
        __clipcop_cmd=
    }}
    PROMPT_COMMAND="__clipcop_precmd;${{PROMPT_COMMAND:-}}"
fi
{SHELL_HOOK_MARKER_END}"""


def get_shell_rc_path() -> Optional[Path]:
    """Detect the user's shell rc file based on $SHELL"""
    shell = os.environ.get("SHELL", "")
    home = Path.home()
    if "zsh" in shell:
        return home / ".zshrc"
    elif "bash" in shell:
        return home / ".bash_profile"
    return home / ".zshrc"  # default for macOS


def get_shell_type() -> str:
    """Return 'zsh' or 'bash' based on $SHELL"""
    shell = os.environ.get("SHELL", "")
    if "bash" in shell:
        return "bash"
    return "zsh"


def install_shell_hook(rc_path: Optional[Path] = None) -> Tuple[bool, str]:
    """
    Install the command capture shell hook into the user's rc file.
    
    Returns:
        (success, message)
    """
    if rc_path is None:
        rc_path = get_shell_rc_path()

    hook_code = ZSH_HOOK_CODE if "zsh" in str(rc_path) else BASH_HOOK_CODE

    if rc_path.exists():
        existing = rc_path.read_text()
        if SHELL_HOOK_MARKER_START in existing:
            return False, f"Hook already installed in {rc_path}"

    try:
        rc_path.parent.mkdir(parents=True, exist_ok=True)
        with open(rc_path, 'a') as f:
            if rc_path.exists() and rc_path.stat().st_size > 0:
                f.write('\n')
            f.write('\n')
            f.write(hook_code)
            f.write('\n')
        os.chmod(rc_path, 0o600)
        return True, f"Hook installed in {rc_path}"
    except Exception as e:
        return False, f"Failed to install hook: {e}"


def uninstall_shell_hook(rc_path: Optional[Path] = None) -> Tuple[bool, str]:
    """
    Remove the command capture shell hook from the user's rc file.
    
    Returns:
        (success, message)
    """
    if rc_path is None:
        rc_path = get_shell_rc_path()

    if not rc_path.exists():
        return False, f"{rc_path} does not exist"

    try:
        lines = rc_path.read_text().splitlines(keepends=True)
        in_hook = False
        new_lines = []
        removed = False
        for line in lines:
            if SHELL_HOOK_MARKER_START in line:
                in_hook = True
                removed = True
                continue
            if SHELL_HOOK_MARKER_END in line:
                in_hook = False
                continue
            if not in_hook:
                new_lines.append(line)

        if removed:
            rc_path.write_text(''.join(new_lines))
            return True, f"Hook removed from {rc_path}"
        return False, f"No hook found in {rc_path}"
    except Exception as e:
        return False, f"Failed to uninstall hook: {e}"


def check_shell_hook_status(rc_path: Optional[Path] = None) -> dict:
    """
    Check if the shell hook is installed and provide details.
    
    Returns:
        dict with 'installed', 'rc_path', 'shell', 'hook_lines'
    """
    if rc_path is None:
        rc_path = get_shell_rc_path()

    result = {
        'installed': False,
        'rc_path': str(rc_path),
        'shell': get_shell_type(),
        'hook_lines': 0,
    }

    if not rc_path.exists():
        return result

    content = rc_path.read_text()
    if SHELL_HOOK_MARKER_START in content and SHELL_HOOK_MARKER_END in content:
        result['installed'] = True
        start = content.index(SHELL_HOOK_MARKER_START)
        end = content.index(SHELL_HOOK_MARKER_END) + len(SHELL_HOOK_MARKER_END)
        result['hook_lines'] = content[start:end].count('\n')

    return result


# --- Command log parsing ---

def parse_command_log_line(line: str) -> Optional[dict]:
    """
    Parse a single line from the command log file.
    
    Format: <epoch_seconds>|<cwd>|<exit_code>|<command_hex>
    Where command_hex is the command text hex-encoded via xxd -p
    
    Returns:
        dict with keys: ts, cwd, exit_code, cmd or None if invalid
    """
    line = line.strip()
    if not line:
        return None

    # Split into exactly 4 parts: ts, cwd, exit_code, hex_cmd
    # Use maxsplit=3 since cwd might contain '|' (rare but possible)
    parts = line.split('|', 3)
    if len(parts) != 4:
        logger.debug(f"Malformed command log line (expected 4 parts, got {len(parts)})")
        return None

    ts_str, cwd, exit_str, hex_cmd = parts

    # Parse timestamp
    try:
        ts = int(ts_str)
    except ValueError:
        logger.debug(f"Invalid timestamp in command log: {ts_str}")
        return None

    # Parse exit code
    try:
        exit_code = int(exit_str)
    except ValueError:
        exit_code = -1

    # Decode hex command
    try:
        cmd_bytes = bytes.fromhex(hex_cmd)
        command_text = cmd_bytes.decode('utf-8')
    except (ValueError, UnicodeDecodeError) as e:
        logger.debug(f"Failed to decode hex command: {e}")
        return None

    if not command_text:
        return None

    return {
        'ts': ts,
        'cwd': cwd,
        'exit_code': exit_code,
        'cmd': command_text,
    }


def should_skip_command(command_text: str) -> bool:
    """
    Check if a command should be skipped (contains sensitive information).
    
    Uses the patterns from Config.COMMAND_SKIP_PATTERNS.
    """
    for pattern in Config.COMMAND_SKIP_PATTERNS:
        if re.search(pattern, command_text, re.IGNORECASE):
            logger.debug(f"Skipping command matching pattern: {pattern}")
            return True
    return False


def read_command_log_lines(log_path: Path, offset: int = 0) -> Tuple[List[dict], int]:
    """
    Read new command log lines from a given byte offset.
    
    Returns:
        (parsed_entries, new_offset)
    """
    if not log_path.exists():
        return [], 0

    try:
        file_size = log_path.stat().st_size
        if file_size <= offset:
            return [], file_size

        with open(log_path, 'rb') as f:
            f.seek(offset)
            data = f.read()

        if not data:
            return [], file_size

        text = data.decode('utf-8', errors='replace')
        lines = text.splitlines()

        entries = []
        for line in lines:
            parsed = parse_command_log_line(line)
            if parsed:
                entries.append(parsed)

        return entries, file_size

    except Exception as e:
        logger.error(f"Error reading command log: {e}")
        return [], offset


def truncate_command_log(log_path: Path) -> bool:
    """
    Truncate the command log file to zero length.
    Only safe when the daemon is the sole reader and we've processed
    everything up to the current file size.
    """
    try:
        log_path.write_text('')
        return True
    except Exception as e:
        logger.error(f"Error truncating command log: {e}")
        return False
