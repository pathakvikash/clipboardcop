"""
Command-line interface for ClipboardCop
"""

import sys
import os
import json
import time
import plistlib
import logging
import subprocess
from pathlib import Path
from typing import Optional

import click

from .config import Config
from .ipc import DaemonClient
from . import daemon as daemon_module
from . import utils

logger = logging.getLogger(__name__)


class DaemonManager:
    """Manages daemon lifecycle and interaction"""
    
    def __init__(self):
        self.client = DaemonClient(Config.SOCKET_PATH)
    
    def is_running(self) -> bool:
        """Check if daemon is running"""
        if not Config.PID_FILE.exists():
            return False
        
        try:
            pid = int(Config.PID_FILE.read_text().strip())
            os.kill(pid, 0)  # Signal 0 doesn't kill, just checks if process exists
            return True
        except (ValueError, ProcessLookupError):
            return False
    
    def get_pid(self) -> Optional[int]:
        """Get daemon PID if running"""
        if not Config.PID_FILE.exists():
            return None
        
        try:
            pid = int(Config.PID_FILE.read_text().strip())
            os.kill(pid, 0)
            return pid
        except (ValueError, ProcessLookupError):
            return None
    
    def start(self) -> bool:
        """Start the daemon"""
        if self.is_running():
            click.secho("✓ Daemon is already running", fg='yellow')
            return True
        
        try:
            Config.ensure_directories()
            
            # Create launchd plist if not using launchd
            # For direct execution: spawn daemon subprocess
            daemon_process = subprocess.Popen(
                [sys.executable, '-m', 'clipboardcop.daemon'],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True  # Detach from parent process
            )
            
            # Give daemon time to start
            time.sleep(1)
            
            if self.is_running():
                click.secho("✓ Daemon started successfully", fg='green')
                return True
            else:
                click.secho("✗ Daemon failed to start", fg='red')
                return False
                
        except Exception as e:
            click.secho(f"✗ Error starting daemon: {e}", fg='red')
            return False
    
    def stop(self) -> bool:
        """Stop the daemon"""
        pid = self.get_pid()
        if not pid:
            click.secho("✗ Daemon is not running", fg='yellow')
            return True
        
        try:
            os.kill(pid, 15)  # SIGTERM
            time.sleep(1)
            
            # Check if process still exists
            try:
                os.kill(pid, 0)
                os.kill(pid, 9)  # SIGKILL if still running
                time.sleep(0.5)
            except ProcessLookupError:
                pass
            
            if not self.is_running():
                click.secho("✓ Daemon stopped successfully", fg='green')
                return True
            else:
                click.secho("✗ Failed to stop daemon", fg='red')
                return False
                
        except Exception as e:
            click.secho(f"✗ Error stopping daemon: {e}", fg='red')
            return False
    
    def get_status(self) -> dict:
        """Get daemon status"""
        if not self.is_running():
            return {'running': False}
        
        response = self.client.send_command('status')
        if response:
            return {
                'running': True,
                'pid': response.get('pid'),
                'status': response.get('status')
            }
        return {'running': False}
    
    def get_statistics(self) -> dict:
        """Get daemon statistics"""
        if not self.is_running():
            return {}
        
        response = self.client.send_command('stats')
        return response or {}
    
    def list_entries(self, limit: int = 10, content_type: Optional[str] = None) -> dict:
        """List recent clipboard entries"""
        if not self.is_running():
            return {}
        
        data = {'limit': limit}
        if content_type:
            data['type'] = content_type
        
        response = self.client.send_command('list', data)
        return response or {}
    
    def delete_entries(self, entry_id: Optional[int] = None, 
                      content_type: Optional[str] = None, 
                      delete_all: bool = False) -> dict:
        """Delete clipboard entries"""
        data = {}
        if entry_id:
            data['id'] = entry_id
        if content_type:
            data['type'] = content_type
        if delete_all:
            data['delete_all'] = True
        
        response = self.client.send_command('delete', data)
        return response or {}


@click.group()
def cli():
    """ClipboardCop - Clipboard monitoring daemon for macOS"""
    pass


@cli.command()
def start():
    """Start the clipboard monitoring daemon"""
    manager = DaemonManager()
    manager.start()


@cli.command()
def stop():
    """Stop the clipboard monitoring daemon"""
    manager = DaemonManager()
    manager.stop()


@cli.command()
def status():
    """Show daemon status"""
    manager = DaemonManager()
    status_info = manager.get_status()
    
    if status_info.get('running'):
        click.secho("✓ Daemon is running", fg='green')
        click.echo(f"  PID: {status_info.get('pid')}")
        click.echo(f"  Status: {status_info.get('status')}")
    else:
        click.secho("✗ Daemon is not running", fg='red')


@cli.command()
def stats():
    """Show clipboard statistics"""
    manager = DaemonManager()
    
    if not manager.is_running():
        click.secho("✗ Daemon is not running. Start it with: clipboardcop start", fg='red')
        return
    
    stats = manager.get_statistics()
    
    if not stats:
        click.secho("✗ Failed to retrieve statistics", fg='red')
        return
    
    click.echo("\nClipboard Statistics:")
    click.echo(f"  Total entries: {stats.get('total_entries', 0)}")
    click.echo(f"  Text entries: {stats.get('text_entries', 0)}")
    click.echo(f"  Image entries: {stats.get('image_entries', 0)}")
    click.echo(f"  Total size: {stats.get('total_size_mb', 0):.2f} MB")


@cli.group()
def shell():
    """Manage shell command capture hook"""
    pass


@shell.command()
@click.option('--rc-file', type=click.Path(), help='Custom rc file path')
def install(rc_file):
    """Install command capture hook into ~/.zshrc or ~/.bash_profile"""
    rc_path = Path(rc_file) if rc_file else None
    success, message = utils.install_shell_hook(rc_path)
    if success:
        click.secho(f"✓ {message}", fg='green')
        click.echo("\nOpen a new terminal or run: source ~/.zshrc")
        click.echo("Commands will be captured from that point on.")
        click.secho("\n⚠  Commands containing passwords, tokens, and secrets are automatically filtered.", fg='yellow')
        click.secho("⚠  Review captured commands periodically with: clipboardcop commands list", fg='yellow')
    else:
        click.secho(f"✗ {message}", fg='red')


@shell.command()
@click.option('--rc-file', type=click.Path(), help='Custom rc file path')
def uninstall(rc_file):
    """Remove command capture hook from rc file"""
    rc_path = Path(rc_file) if rc_file else None
    success, message = utils.uninstall_shell_hook(rc_path)
    if success:
        click.secho(f"✓ {message}", fg='green')
    else:
        click.secho(f"✗ {message}", fg='red')


@shell.command()
@click.option('--rc-file', type=click.Path(), help='Custom rc file path')
def status(rc_file):
    """Check if shell capture hook is installed"""
    rc_path = Path(rc_file) if rc_file else None
    info = utils.check_shell_hook_status(rc_path)
    click.echo(f"  Shell:      {info['shell']}")
    click.echo(f"  RC file:    {info['rc_path']}")
    if info['installed']:
        click.secho(f"  Hook:       ✓ Installed ({info['hook_lines']} lines)", fg='green')
    else:
        click.secho(f"  Hook:       ✗ Not installed", fg='red')


@cli.group()
def commands():
    """Browse and manage captured commands"""
    pass


@commands.command()
@click.option('-l', '--limit', default=25, help='Number of commands to show')
@click.option('-s', '--sort', type=click.Choice(['last_run', 'frequency']),
              default='last_run', help='Sort by last run or frequency')
def list(limit, sort):
    """List recent captured commands (merged, with run counts)"""
    manager = DaemonManager()

    if not manager.is_running():
        click.secho("✗ Daemon is not running. Start it with: clipboardcop start", fg='red')
        return

    result = manager.client.send_command('commands_list', {
        'limit': limit,
        'sort_by': sort,
    })

    if not result or 'error' in result:
        click.secho(f"✗ Error: {result.get('error', 'No response')}", fg='red')
        return

    entries = result.get('entries', [])
    if not entries:
        click.echo("No commands captured yet.")
        click.echo("Install the shell hook first: clipboardcop shell install")
        return

    click.echo(f"\nCaptured Commands (showing {len(entries)}):\n")

    for i, entry in enumerate(entries, 1):
        exit_char = "✓" if entry.get('exit_code') == 0 else f"✗({entry.get('exit_code', '?')})"
        click.echo(f"{i}. [{exit_char}] x{entry.get('run_count', 1)}  {entry.get('command', '')}")
        click.echo(f"   Last: {entry.get('last_run', '')}  CWD: {entry.get('working_dir', '')}")
        click.echo()


@commands.command()
def stats():
    """Show command capture statistics"""
    manager = DaemonManager()

    if not manager.is_running():
        click.secho("✗ Daemon is not running. Start it with: clipboardcop start", fg='red')
        return

    result = manager.client.send_command('commands_stats')

    if not result or 'error' in result:
        click.secho(f"✗ Error: {result.get('error', 'No response')}", fg='red')
        return

    click.echo("\nCommand Capture Statistics:")
    click.echo(f"  Unique commands:  {result.get('total_unique_commands', 0)}")
    click.echo(f"  Total runs:       {result.get('total_runs', 0)}")
    click.echo(f"  Single-run cmds:  {result.get('single_run_commands', 0)}")
    click.echo(f"  Successful (exit 0): {result.get('zero_exit_commands', 0)}")
    click.echo(f"  Failed (exit ≠ 0):   {result.get('error_commands', 0)}")


@commands.command()
@click.option('-i', '--id', type=int, help='Delete specific command by ID')
@click.option('--all', is_flag=True, help='Delete all commands')
@click.confirmation_option(prompt='Are you sure? This cannot be undone.')
def delete(id, all):
    """Delete captured command entries"""
    manager = DaemonManager()

    if not manager.is_running():
        click.secho("✗ Daemon is not running. Start it with: clipboardcop start", fg='red')
        return

    result = manager.client.send_command('commands_delete', {
        'id': id,
        'delete_all': all,
    })

    if 'error' in result:
        click.secho(f"✗ Error: {result['error']}", fg='red')
        return

    deleted_count = result.get('deleted', 0)
    if deleted_count > 0:
        click.secho(f"✓ Deleted {deleted_count} command entry/entries", fg='green')
    else:
        click.secho("✓ No entries deleted", fg='yellow')


@commands.command()
@click.argument('query')
@click.option('-l', '--limit', default=25, help='Number of results')
def search(query, limit):
    """Search captured commands by text"""
    manager = DaemonManager()

    if not manager.is_running():
        click.secho("✗ Daemon is not running. Start it with: clipboardcop start", fg='red')
        return

    result = manager.client.send_command('commands_search', {
        'query': query,
        'limit': limit,
    })

    if not result or 'error' in result:
        click.secho(f"✗ Error: {result.get('error', 'No response')}", fg='red')
        return

    entries = result.get('entries', [])
    if not entries:
        click.echo(f"No commands matching '{query}'")
        return

    click.echo(f"\nCommands matching '{query}' (showing {len(entries)}):\n")
    for i, entry in enumerate(entries, 1):
        exit_char = "✓" if entry.get('exit_code') == 0 else f"✗({entry.get('exit_code', '?')})"
        click.echo(f"{i}. [{exit_char}] x{entry.get('run_count', 1)}  {entry.get('command', '')}")
        click.echo(f"   Last: {entry.get('last_run', '')}")
        click.echo()


@cli.command()
@click.argument('entry_id', type=int)
def pin(entry_id):
    """Toggle pin on a clipboard entry (pinned items stay at top)"""
    manager = DaemonManager()
    if not manager.is_running():
        click.secho("✗ Daemon is not running. Start it with: clipboardcop start", fg='red')
        return
    result = manager.client.send_command('pin_entry', {'id': entry_id})
    if 'error' in result:
        click.secho(f"✗ {result['error']}", fg='red')
        return
    if result.get('pinned'):
        click.secho(f"✓ Pinned entry {entry_id}", fg='green')
    else:
        click.secho(f"○ Unpinned entry {entry_id}", fg='yellow')


@commands.command()
@click.argument('entry_id', type=int)
def pin(entry_id):
    """Toggle pin on a command entry (pinned items stay at top)"""
    manager = DaemonManager()
    if not manager.is_running():
        click.secho("✗ Daemon is not running. Start it with: clipboardcop start", fg='red')
        return
    result = manager.client.send_command('pin_command', {'id': entry_id})
    if 'error' in result:
        click.secho(f"✗ {result['error']}", fg='red')
        return
    if result.get('pinned'):
        click.secho(f"✓ Pinned command {entry_id}", fg='green')
    else:
        click.secho(f"○ Unpinned command {entry_id}", fg='yellow')


@cli.group()
def meetings():
    """Auto-transcribe meetings and huddles (opt-in)"""
    pass


@meetings.command(name='enable')
def meetings_enable():
    """Turn on meeting auto-detection (a running daemon picks it up live)."""
    Config.ensure_directories()
    try:
        Config.MEETINGS_FLAG_FILE.write_text("enabled\n")
        os.chmod(Config.MEETINGS_FLAG_FILE, 0o600)
    except Exception as e:
        click.secho(f"✗ Could not enable: {e}", fg='red')
        return
    click.secho("✓ Meeting transcription enabled", fg='green')
    click.echo(f"  Engine:      {Config.meeting_engine()}")
    click.echo(f"  Transcripts: {Config.MEETINGS_DIR}")
    if Config.meeting_engine() == 'none':
        click.secho(
            "\n⚠  No transcription engine is configured yet: meetings are detected "
            "and logged, but audio is not transcribed.", fg='yellow')
    click.echo("\nA running daemon activates this within a few seconds. "
               "Otherwise start it with: clipboardcop start")


@meetings.command(name='disable')
def meetings_disable():
    """Turn off meeting auto-detection."""
    try:
        if Config.MEETINGS_FLAG_FILE.exists():
            Config.MEETINGS_FLAG_FILE.unlink()
    except Exception as e:
        click.secho(f"✗ Could not disable: {e}", fg='red')
        return
    click.secho("✓ Meeting transcription disabled", fg='green')


@meetings.command(name='status')
def meetings_status():
    """Show whether meeting transcription is active."""
    manager = DaemonManager()
    if manager.is_running():
        result = manager.client.send_command('meetings_status') or {}
    else:
        result = {
            'enabled': Config.meetings_enabled(),
            'engine': Config.meeting_engine(),
            'in_meeting': False,
            'current_meeting': None,
        }
    click.echo(f"  Enabled:     {'yes' if result.get('enabled') else 'no'}")
    click.echo(f"  Engine:      {result.get('engine', 'none')}")
    click.echo(f"  In meeting:  {'yes' if result.get('in_meeting') else 'no'}")
    if result.get('current_meeting'):
        click.echo(f"  Current:     {result.get('current_meeting')}")
    click.echo(f"  Diagnostics: {'on' if Config.meeting_debug() else 'off'}")
    click.echo(f"  Transcripts: {Config.MEETINGS_DIR}")


@meetings.command(name='list')
@click.option('-l', '--limit', default=25, help='Number of transcripts to show')
def meetings_list(limit):
    """List saved meeting transcripts."""
    from . import meetings as meetings_mod
    items = meetings_mod.list_saved_transcripts(limit=limit)
    if not items:
        click.echo("No meeting transcripts yet.")
        click.echo(f"(Transcripts are saved to: {Config.MEETINGS_DIR})")
        return
    click.echo(f"\nMeeting transcripts (showing {len(items)}):\n")
    for i, it in enumerate(items, 1):
        click.echo(f"{i}. {it['name']}")
        click.echo(f"   {it['size']} bytes  ·  {it['path']}")
        click.echo()


@meetings.command(name='doctor')
def meetings_doctor():
    """Check meeting-transcription dependencies (AudioTee, mic, Whisper backend)."""
    from . import meeting_engine
    env = meeting_engine.check_environment()

    def mark(ok):
        return click.style("✓", fg='green') if ok else click.style("✗", fg='red')

    click.echo("\nMeeting transcription environment:\n")
    click.echo(f"  {mark(env['audiotee'])} AudioTee binary (far-end / system audio)")
    click.echo(f"  {mark(env['sounddevice'])} sounddevice (microphone)")
    click.echo(f"  {mark(env['numpy'])} numpy (audio conversion)")
    backends = env['whisper_backends']
    click.echo(f"  {mark(bool(backends))} Whisper backend: "
               f"{', '.join(backends) if backends else 'none installed'}")
    click.echo()
    if env['ready']:
        click.secho("Ready. Turn it on with:", fg='green')
        click.echo("  clipboardcop meetings enable")
        click.echo("  CLIPBOARDCOP_MEETING_ENGINE=whisper clipboardcop start")
    else:
        click.secho("Not ready yet:", fg='yellow')
        if not env['audiotee']:
            click.echo("  • AudioTee:  https://github.com/makeusabrew/audiotee "
                       "(install, then grant Screen Recording permission)")
        if not backends:
            click.echo("  • Whisper:   pip install mlx-whisper   (Apple Silicon)"
                       "   OR   pip install faster-whisper")
        if not env['sounddevice'] or not env['numpy']:
            click.echo("  • Python:    pip install -r requirements-meetings.txt")


@meetings.command(name='engine')
@click.argument('name', type=click.Choice(['none', 'whisper']))
def meetings_engine(name):
    """Set the transcription engine: 'none' (detect only) or 'whisper' (transcribe)."""
    try:
        Config.set_meeting_engine(name)
    except Exception as e:
        click.secho(f"✗ Could not set engine: {e}", fg='red')
        return
    click.secho(f"✓ Meeting engine set to '{name}'", fg='green')
    if name == 'whisper':
        click.echo("Confirm dependencies are installed:  clipboardcop meetings doctor")
        click.echo("Install them if needed:              ./install-meetings.sh")


@meetings.command(name='probe')
@click.option('-s', '--seconds', default=3.0, help='How long to sample (seconds)')
def meetings_probe(seconds):
    """Check whether system (far-end) audio is actually being captured.

    Play some audio first (a YouTube video, music), then run this. If it reports
    silence while audio is playing, macOS has not granted the system-audio
    recording permission to the process — see the guidance it prints.
    """
    from . import meeting_engine
    click.echo("Sampling system audio via AudioTee — make sure something is playing…")
    r = meeting_engine.probe_far_end_capture(seconds=seconds)
    if r.get("error"):
        click.secho(f"✗ {r['error']}", fg='red')
        if r['error'].startswith('audiotee not installed'):
            click.echo("  Install it: ./install-meetings.sh  (or see MEETINGS.md)")
        return
    click.echo(f"  Captured {r['bytes']} bytes, peak amplitude {r['peak']}")
    if r.get("silent") or r.get("peak", 0) == 0:
        click.secho("\n✗ System audio is SILENT — the far end won't be transcribed.", fg='red')
        click.echo("Most likely: the system-audio recording permission isn't granted to")
        click.echo("the process that launched this (terminal or launchd). To fix:")
        click.echo("  • Run this from the built-in Terminal.app once (it prompts), OR")
        click.echo("  • System Settings → Privacy & Security → Screen Recording, enable")
        click.echo("    your terminal app (iTerm/Terminal) or whatever launches the daemon,")
        click.echo("    then fully quit and reopen it and start the daemon again.")
    else:
        click.secho("\n✓ System audio is being captured.", fg='green')
    tail = (r.get("stderr") or "").strip()
    if tail:
        click.echo("\nAudioTee said:\n  " + tail.replace("\n", "\n  "))


@meetings.command(name='debug')
@click.argument('state', type=click.Choice(['on', 'off', 'status']), default='status')
def meetings_debug(state):
    """Keep captured audio + raw model output per meeting (diagnose bad transcripts).

    When on, each recorded meeting also saves a folder under
    <meetings>/debug/ with playable WAVs of exactly what was captured plus the
    model's raw output — so you can tell whether a bad transcript is an
    audio-capture problem or a model problem.
    """
    if state == 'status':
        on = Config.meeting_debug()
        click.echo(f"  Diagnostic mode: {'on' if on else 'off'}")
        click.echo(f"  Bundles:         {Config.MEETINGS_DEBUG_DIR}")
        if not on:
            click.echo("\nTurn it on with:  clipboardcop meetings debug on")
        return
    try:
        Config.set_meeting_debug(state == 'on')
    except Exception as e:
        click.secho(f"✗ Could not update diagnostic mode: {e}", fg='red')
        return
    if state == 'on':
        click.secho("✓ Diagnostic mode ON", fg='green')
        click.echo(f"  Each meeting now also saves captured audio + raw model output to:")
        click.echo(f"  {Config.MEETINGS_DEBUG_DIR}")
        click.echo("  Open <side>.captured.wav to hear what was captured; read README.txt.")
        click.echo("  A running daemon applies this to the next meeting.")
    else:
        click.secho("✓ Diagnostic mode OFF", fg='green')


@cli.command()
@click.option('-l', '--limit', default=10, help='Number of entries to show')
@click.option('-t', '--type', type=click.Choice(['text', 'image']), help='Filter by type')
def list(limit, type):
    """List recent clipboard entries"""
    manager = DaemonManager()
    
    if not manager.is_running():
        click.secho("✗ Daemon is not running. Start it with: clipboardcop start", fg='red')
        return
    
    result = manager.list_entries(limit=limit, content_type=type)
    
    if 'error' in result:
        click.secho(f"✗ Error: {result['error']}", fg='red')
        return
    
    entries = result.get('entries', [])
    
    if not entries:
        click.echo("No clipboard entries found")
        return
    
    click.echo(f"\nRecent Clipboard Entries (showing {len(entries)}):\n")
    
    for i, entry in enumerate(entries, 1):
        entry_type = entry.get('type', 'unknown')
        timestamp = entry.get('timestamp', 'unknown')
        size = entry.get('size', 0)
        
        if entry_type == 'text':
            preview = entry.get('preview', '')
            click.echo(f"{i}. [TEXT] {timestamp}")
            click.echo(f"   Size: {size} bytes")
            click.echo(f"   Content: {preview}")
        else:
            image_path = entry.get('image_path', 'unknown')
            click.echo(f"{i}. [IMAGE] {timestamp}")
            click.echo(f"   Size: {size} bytes")
            click.echo(f"   File: {image_path}")
        
        click.echo()


@cli.command()
def logs():
    """Show daemon logs"""
    if not Config.DAEMON_LOG_FILE.exists():
        click.secho("✗ No logs found", fg='yellow')
        return
    
    try:
        # Show last 50 lines
        log_content = Config.DAEMON_LOG_FILE.read_text()
        lines = log_content.split('\n')
        recent_lines = lines[-50:]
        
        click.echo("Recent daemon logs:\n")
        for line in recent_lines:
            if line.strip():
                click.echo(line)
    except Exception as e:
        click.secho(f"✗ Error reading logs: {e}", fg='red')


@cli.command()
@click.option('-i', '--id', type=int, default=None, help='Delete specific entry by ID')
@click.option('-t', '--type', type=click.Choice(['text', 'image']), default=None, help='Delete all entries of type')
@click.option('--all', is_flag=True, help='Delete all entries (use with caution!)')
@click.confirmation_option(prompt='Are you sure you want to delete? This cannot be undone.')
def delete(id, type, all):
    """Delete clipboard entries"""
    manager = DaemonManager()
    
    if not manager.is_running():
        click.secho("✗ Daemon is not running. Start it with: clipboardcop start", fg='red')
        return
    
    result = manager.delete_entries(entry_id=id, content_type=type, delete_all=all)
    
    if 'error' in result:
        click.secho(f"✗ Error: {result['error']}", fg='red')
        return
    
    deleted_count = result.get('deleted', 0)
    if deleted_count > 0:
        click.secho(f"✓ Deleted {deleted_count} entry/entries", fg='green')
    else:
        click.secho("✓ No entries deleted", fg='yellow')


@cli.command()
def setup_launchd():
    """Setup launchd LaunchAgent for automatic startup (requires manual configuration)"""
    click.echo("\n=== LaunchAgent Setup Instructions ===\n")
    click.echo("To enable automatic startup at login, follow these steps:\n")
    
    click.echo("1. Create LaunchAgent plist file:")
    click.echo(f"   mkdir -p '{Config.LAUNCH_AGENT_DIR}'")
    click.echo(f"   cd '{Config.LAUNCH_AGENT_DIR}'\n")
    
    click.echo("2. Create the plist file (see examples/launchd_template.plist)")
    click.echo(f"   Name: {Config.LAUNCH_AGENT_PLIST}\n")
    
    click.echo("3. Update the plist with the correct Python executable path:")
    click.echo("   which python3  # Find your Python path\n")
    
    click.echo("4. Load the agent:")
    click.echo(f"   launchctl load '{Config.LAUNCH_AGENT_PLIST}'\n")
    
    click.echo("5. Verify it's loaded:")
    click.echo(f"   launchctl list | grep {Config.LAUNCH_AGENT_NAME}\n")
    
    click.echo("To unload:")
    click.echo(f"   launchctl unload '{Config.LAUNCH_AGENT_PLIST}'\n")


@cli.command()
def daemon_run():
    """Run the daemon (internal use - called by launchd or start command)"""
    d = daemon_module.ClipboardDaemon()
    d.run()


@cli.command()
@click.option('--host', default='127.0.0.1', help='Host to bind web server to')
@click.option('--port', default=8000, help='Port to run web server on (default 8000)')
@click.option('--ollama-url', default='http://localhost:11434', help='Ollama API URL')
def web(host, port, ollama_url):
    """Start the web UI (default: http://localhost:8000)"""
    try:
        from .web import ClipboardCopWeb

        click.echo("Starting ClipboardCop web UI...")
        click.echo(f"Open your browser to: http://{host}:{port}")
        click.echo(f"Ollama endpoint: {ollama_url}")
        # macOS AirPlay Receiver owns 5000/7000 and returns HTTP 403.
        if port in (5000, 7000):
            click.secho(
                "\n⚠  On macOS, AirPlay Receiver uses ports 5000 and 7000 and will return a 403.\n"
                "   Use a different port (e.g. clipboardcop web --port 8000), or disable AirPlay\n"
                "   Receiver in System Settings → General → AirDrop & Handoff.",
                fg='yellow')
        click.echo("\nPress Ctrl+C to stop\n")

        web_app = ClipboardCopWeb(host=host, port=port, ollama_url=ollama_url)
        web_app.run(debug=False)

    except ImportError:
        click.secho("✗ Flask is not installed. Install with: pip install flask flask-cors", fg='red')
    except OSError as e:
        click.secho(f"✗ Could not bind to {host}:{port} ({e}).", fg='red')
        click.secho("  The port may already be in use — try another: clipboardcop web --port 8080", fg='yellow')
    except Exception as e:
        click.secho(f"✗ Error starting web UI: {e}", fg='red')


if __name__ == '__main__':
    cli()
