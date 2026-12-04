"""
Background daemon process for clipboard monitoring
This runs continuously and captures clipboard changes
"""

import os
import sys
import time
import signal
import logging
import threading
import socket
from pathlib import Path
from typing import Optional

from .config import Config
from .db import Database
from .ipc import DaemonServer
from . import utils
from . import meetings as meetings_mod


class ClipboardDaemon:
    """Main daemon for monitoring clipboard"""
    
    def __init__(self):
        self.running = False
        self.last_change_count = 0
        self.db = None
        self.ipc_server = None
        self.ipc_socket = None
        self.cmd_log_offset = 0
        self.meeting_service = None

        # Setup logging
        self._setup_logging()
        self.logger = logging.getLogger(__name__)
        self.logger.info("ClipboardDaemon initialized")
    
    def _setup_logging(self) -> None:
        """Configure logging"""
        Config.ensure_directories()
        
        log_file = Config.DAEMON_LOG_FILE
        log_file.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(log_file.parent, 0o700)
        
        formatter = logging.Formatter(
            '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
        )
        
        file_handler = logging.FileHandler(log_file)
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(formatter)
        
        # Also log to console initially
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(formatter)
        
        root_logger = logging.getLogger()
        root_logger.setLevel(logging.DEBUG)
        root_logger.addHandler(file_handler)
        root_logger.addHandler(console_handler)
    
    def _setup_signal_handlers(self) -> None:
        """Setup signal handlers for graceful shutdown"""
        def handle_signal(signum, frame):
            self.logger.info(f"Received signal {signum}, shutting down...")
            self.running = False
        
        signal.signal(signal.SIGTERM, handle_signal)
        signal.signal(signal.SIGINT, handle_signal)
    
    def _write_pid_file(self) -> None:
        """Write PID file for daemon tracking"""
        Config.ensure_directories()
        try:
            Config.PID_FILE.write_text(str(os.getpid()))
            os.chmod(Config.PID_FILE, 0o600)
            self.logger.info(f"Wrote PID file: {Config.PID_FILE}")
        except Exception as e:
            self.logger.error(f"Error writing PID file: {e}")
    
    def _cleanup_pid_file(self) -> None:
        """Remove PID file on shutdown"""
        try:
            if Config.PID_FILE.exists():
                Config.PID_FILE.unlink()
        except Exception as e:
            self.logger.error(f"Error removing PID file: {e}")
    
    def _init_database(self) -> None:
        """Initialize database connection"""
        try:
            self.db = Database(Config.DB_PATH)
            self.logger.info("Database initialized")
        except Exception as e:
            self.logger.error(f"Error initializing database: {e}")
            sys.exit(1)
    
    def _init_ipc_server(self) -> None:
        """Initialize IPC server"""
        try:
            Config.ensure_directories()
            self.ipc_server = DaemonServer(Config.SOCKET_PATH)
            
            # Register command handlers
            self.ipc_server.register_handler('status', self._handle_status)
            self.ipc_server.register_handler('stats', self._handle_stats)
            self.ipc_server.register_handler('list', self._handle_list)
            self.ipc_server.register_handler('delete', self._handle_delete)
            self.ipc_server.register_handler('stop', self._handle_stop)
            self.ipc_server.register_handler('commands_list', self._handle_commands_list)
            self.ipc_server.register_handler('commands_stats', self._handle_commands_stats)
            self.ipc_server.register_handler('commands_delete', self._handle_commands_delete)
            self.ipc_server.register_handler('commands_search', self._handle_commands_search)
            self.ipc_server.register_handler('pin_entry', self._handle_pin_entry)
            self.ipc_server.register_handler('pin_command', self._handle_pin_command)
            self.ipc_server.register_handler('meetings_status', self._handle_meetings_status)
            self.ipc_server.register_handler('meetings_list', self._handle_meetings_list)
            self.ipc_server.register_handler('meetings_record_start', self._handle_meetings_record_start)
            self.ipc_server.register_handler('meetings_record_stop', self._handle_meetings_record_stop)
            self.ipc_server.register_handler('meetings_probe', self._handle_meetings_probe)

            self.ipc_socket = self.ipc_server.start()
            self.logger.info("IPC server initialized")
        except Exception as e:
            self.logger.error(f"Error initializing IPC server: {e}")
            sys.exit(1)
    
    def _handle_status(self, data: dict) -> dict:
        """Handle status request from CLI"""
        return {
            'status': 'running' if self.running else 'stopped',
            'pid': os.getpid()
        }
    
    def _handle_stats(self, data: dict) -> dict:
        """Handle statistics request from CLI"""
        if self.db:
            return self.db.get_statistics()
        return {'error': 'Database not available'}
    
    def _handle_list(self, data: dict) -> dict:
        """Handle list entries request from CLI"""
        if not self.db:
            return {'error': 'Database not available'}
        
        limit = data.get('limit', 10)
        content_type = data.get('type')  # 'text', 'image', or None
        
        entries = self.db.get_recent_entries(limit=limit, content_type=content_type)
        
        result = {
            'entries': []
        }
        
        for entry in entries:
            entry_dict = {
                'id': entry.id,
                'timestamp': entry.timestamp.isoformat() if entry.timestamp else None,
                'type': entry.content_type,
                'size': entry.content_size,
            }
            
            if entry.content_type == 'text':
                # Limit text preview to 100 chars
                preview = entry.text_content[:100] if entry.text_content else ""
                if len(entry.text_content or "") > 100:
                    preview += "..."
                entry_dict['preview'] = preview
            else:
                entry_dict['image_path'] = entry.image_path
            
            result['entries'].append(entry_dict)
        
        return result
    
    def _handle_delete(self, data: dict) -> dict:
        """Handle delete entries request from CLI"""
        if not self.db:
            return {'error': 'Database not available'}
        
        deleted_count = 0
        
        # Delete all entries
        if data.get('delete_all'):
            deleted_count = self.db.delete_all()
            self.logger.info(f"Deleted all {deleted_count} entries")
        
        # Delete specific entry by ID
        elif 'id' in data:
            entry_id = data.get('id')
            if self.db.delete_by_id(entry_id):
                deleted_count = 1
                self.logger.info(f"Deleted entry ID {entry_id}")
        
        # Delete all entries of specific type
        elif data.get('type'):
            content_type = data.get('type')
            if content_type not in ('text', 'image'):
                return {'error': f'Invalid content type: {content_type}'}
            deleted_count = self.db.delete_by_type(content_type)
            self.logger.info(f"Deleted {deleted_count} {content_type} entries")
        
        else:
            return {'error': 'No delete operation specified'}
        
        return {'deleted': deleted_count}
    
    def _handle_stop(self, data: dict) -> dict:
        """Handle stop request"""
        self.logger.info("Received stop command via IPC")
        self.running = False
        return {'status': 'stopped', 'message': 'Daemon shutting down'}
    
    def _handle_commands_list(self, data: dict) -> dict:
        """Handle list commands request from CLI"""
        if not self.db:
            return {'error': 'Database not available'}

        limit = data.get('limit', 25)
        sort_by = data.get('sort_by', 'last_run')

        entries = self.db.get_recent_commands(limit=limit, sort_by=sort_by)

        result = {'entries': []}
        for entry in entries:
            result['entries'].append({
                'id': entry.id,
                'command': entry.command_text,
                'run_count': entry.run_count,
                'exit_code': entry.exit_code,
                'working_dir': entry.working_dir,
                'first_run': entry.first_run_at.isoformat() if entry.first_run_at else None,
                'last_run': entry.last_run_at.isoformat() if entry.last_run_at else None,
            })

        return result

    def _handle_commands_stats(self, data: dict) -> dict:
        """Handle command statistics request"""
        if not self.db:
            return {'error': 'Database not available'}
        return self.db.get_command_statistics()

    def _handle_commands_delete(self, data: dict) -> dict:
        """Handle delete command entries request"""
        if not self.db:
            return {'error': 'Database not available'}

        deleted_count = 0

        if data.get('delete_all'):
            deleted_count = self.db.delete_all_commands()
            self.logger.info(f"Deleted all {deleted_count} command entries")
        elif 'id' in data:
            entry_id = data.get('id')
            if self.db.delete_command_by_id(entry_id):
                deleted_count = 1
                self.logger.info(f"Deleted command entry ID {entry_id}")
        else:
            return {'error': 'No delete operation specified'}

        return {'deleted': deleted_count}

    def _handle_commands_search(self, data: dict) -> dict:
        """Handle search commands request"""
        if not self.db:
            return {'error': 'Database not available'}

        query = data.get('query', '')
        limit = data.get('limit', 25)

        if not query:
            return {'error': 'No search query provided'}

        entries = self.db.search_commands(query, limit=limit)

        result = {'entries': []}
        for entry in entries:
            result['entries'].append({
                'id': entry.id,
                'command': entry.command_text,
                'run_count': entry.run_count,
                'exit_code': entry.exit_code,
                'working_dir': entry.working_dir,
                'first_run': entry.first_run_at.isoformat() if entry.first_run_at else None,
                'last_run': entry.last_run_at.isoformat() if entry.last_run_at else None,
            })

        return result

    def _handle_pin_entry(self, data: dict) -> dict:
        """Handle pin/unpin entry request from CLI"""
        if not self.db:
            return {'error': 'Database not available'}
        entry_id = data.get('id')
        if not entry_id:
            return {'error': 'No entry ID provided'}
        new_state = self.db.toggle_pin_entry(entry_id)
        if new_state is None:
            return {'error': f'Entry {entry_id} not found'}
        return {'success': True, 'pinned': new_state}

    def _handle_pin_command(self, data: dict) -> dict:
        """Handle pin/unpin command request from CLI"""
        if not self.db:
            return {'error': 'Database not available'}
        entry_id = data.get('id')
        if not entry_id:
            return {'error': 'No command ID provided'}
        new_state = self.db.toggle_pin_command(entry_id)
        if new_state is None:
            return {'error': f'Command {entry_id} not found'}
        return {'success': True, 'pinned': new_state}

    def _handle_meetings_status(self, data: dict) -> dict:
        """Handle meeting-status request from CLI"""
        if self.meeting_service:
            return self.meeting_service.status()
        return {
            'enabled': Config.meetings_enabled(),
            'engine': Config.meeting_engine(),
            'in_meeting': False,
            'current_meeting': None,
        }

    def _handle_meetings_list(self, data: dict) -> dict:
        """Handle list-transcripts request from CLI"""
        limit = data.get('limit', 25)
        return {'transcripts': meetings_mod.list_saved_transcripts(limit=limit)}

    def _handle_meetings_record_start(self, data: dict) -> dict:
        """Start a manual recording session"""
        if not self.meeting_service:
            return {'error': 'Meeting service not available'}
        return self.meeting_service.manual_start(data.get('name'))

    def _handle_meetings_record_stop(self, data: dict) -> dict:
        """Stop a manual recording session (transcription runs in background)"""
        if not self.meeting_service:
            return {'error': 'Meeting service not available'}
        return self.meeting_service.manual_stop()

    def _handle_meetings_probe(self, data: dict) -> dict:
        """Test far-end (system) audio capture from inside the daemon.

        Runs in the same process that captures during a real meeting, so the
        macOS system-audio permission result reflects what recording will see.
        """
        from . import meeting_engine
        seconds = float(data.get('seconds', 3.0))
        result = meeting_engine.probe_far_end_capture(seconds=seconds)
        result['source'] = 'daemon'
        return result

    def _on_meeting_event(self, event) -> None:
        """React to meeting lifecycle events (log; hook for auto-open later)."""
        try:
            if event.kind == 'started':
                self.logger.info(f"Meeting recording started: {event.session.meeting_name}")
            elif event.kind == 'saved' and event.path:
                self.logger.info(f"Meeting transcript saved: {event.path}")
            elif event.kind == 'discarded':
                self.logger.info(f"Short meeting discarded: {event.session.meeting_name}")
        except Exception as e:
            self.logger.error(f"Meeting event handling failed: {e}")

    def _poll_clipboard(self) -> None:
        """
        Poll clipboard for changes
        
        This runs in a separate thread and monitors clipboard content
        """
        self.logger.info("Starting clipboard polling thread")
        self.last_change_count = utils.get_clipboard_change_count()
        last_cleanup = time.time()
        
        while self.running:
            try:
                # Check for clipboard changes
                current_count = utils.get_clipboard_change_count()
                
                if current_count != self.last_change_count:
                    self.logger.debug(f"Clipboard changed (count: {current_count})")
                    self._process_clipboard_change()
                    self.last_change_count = current_count
                
                # Periodically clean up old entries
                current_time = time.time()
                if current_time - last_cleanup > Config.DB_CLEANUP_INTERVAL:
                    self.db.delete_old_entries(Config.MAX_CLIPBOARD_HISTORY)
                    last_cleanup = current_time
                
                time.sleep(Config.CLIPBOARD_POLL_INTERVAL)
                
            except Exception as e:
                self.logger.error(f"Error in clipboard polling: {e}")
                time.sleep(Config.CLIPBOARD_POLL_INTERVAL)
    
    def _process_clipboard_change(self) -> None:
        """Process a clipboard change event"""
        try:
            # Try to get image first (images are less common)
            image_data = utils.get_clipboard_image()
            if image_data:
                self._handle_image_clipboard(image_data)
                return
            
            # Then try text
            text_data = utils.get_clipboard_text()
            if text_data:
                self._handle_text_clipboard(text_data)
                return
            
            self.logger.debug("Clipboard changed but no text or image found")
        except Exception as e:
            self.logger.error(f"Error processing clipboard change: {e}")
    
    def _handle_text_clipboard(self, text: str) -> None:
        """Handle text clipboard content"""
        if not text or len(text) == 0:
            return
        
        try:
            # Don't store very large text (potential system memory artifacts)
            if len(text) > 1024 * 1024:  # 1 MB limit
                self.logger.warning(f"Clipboard text too large ({len(text)} bytes), skipping")
                return
            
            entry_id = self.db.add_text_entry(text)
            if entry_id:
                self.logger.info(f"Stored text clipboard entry (ID: {entry_id}, size: {len(text)})")
            else:
                self.logger.debug("Duplicate text content")
        except Exception as e:
            self.logger.error(f"Error handling text clipboard: {e}")
    
    def _handle_image_clipboard(self, image_data: bytes) -> None:
        """Handle image clipboard content"""
        try:
            result = utils.save_image(image_data, Config.IMAGES_DIR, Config.MAX_IMAGE_SIZE)
            if result:
                filename, content_hash = result
                entry_id = self.db.add_image_entry(
                    filename,
                    content_hash,
                    len(image_data)
                )
                if entry_id:
                    self.logger.info(f"Stored image clipboard entry (ID: {entry_id}, file: {filename})")
                else:
                    self.logger.debug("Duplicate image content")
            else:
                self.logger.warning("Could not save image")
        except Exception as e:
            self.logger.error(f"Error handling image clipboard: {e}")
    
    def _load_cmd_offset(self) -> None:
        """Load the last-read byte offset for command log"""
        try:
            if Config.COMMANDS_OFFSET_FILE.exists():
                self.cmd_log_offset = int(Config.COMMANDS_OFFSET_FILE.read_text().strip())
        except (ValueError, OSError):
            self.cmd_log_offset = 0

    def _save_cmd_offset(self) -> None:
        """Save the current byte offset for command log"""
        try:
            Config.COMMANDS_OFFSET_FILE.parent.mkdir(parents=True, exist_ok=True)
            Config.COMMANDS_OFFSET_FILE.write_text(str(self.cmd_log_offset))
            os.chmod(Config.COMMANDS_OFFSET_FILE, 0o600)
        except Exception as e:
            self.logger.error(f"Error saving command offset: {e}")

    def _poll_commands(self) -> None:
        """
        Poll the command log file for new entries and store them.
        
        Runs in a separate thread. Tracks byte offset to avoid
        re-processing old entries.
        """
        self.logger.info("Starting command polling thread")
        self._load_cmd_offset()
        last_cleanup = time.time()

        # Ensure commands log directory exists
        Config.COMMANDS_DIR.mkdir(parents=True, exist_ok=True)

        while self.running:
            try:
                entries, new_offset = utils.read_command_log_lines(
                    Config.COMMANDS_LOG, self.cmd_log_offset
                )

                for entry in entries:
                    try:
                        # Skip sensitive commands
                        if utils.should_skip_command(entry['cmd']):
                            continue

                        self.db.add_or_merge_command(
                            command_text=entry['cmd'],
                            exit_code=entry['exit_code'],
                            working_dir=entry['cwd'],
                        )
                    except Exception as e:
                        self.logger.error(f"Error storing command: {e}")

                if entries:
                    self.cmd_log_offset = new_offset
                    self._save_cmd_offset()
                    self.logger.debug(f"Processed {len(entries)} command(s)")

                # Periodically check if log file is too large
                current_time = time.time()
                if current_time - last_cleanup > Config.DB_CLEANUP_INTERVAL:
                    # Clean old command entries
                    self.db.delete_old_commands(Config.MAX_COMMAND_HISTORY)

                    # Truncate log file if too large
                    if Config.COMMANDS_LOG.exists() and \
                       Config.COMMANDS_LOG.stat().st_size > Config.COMMANDS_LOG_MAX_SIZE:
                        self.logger.info("Truncating command log file")
                        utils.truncate_command_log(Config.COMMANDS_LOG)
                        self.cmd_log_offset = 0
                        self._save_cmd_offset()

                    last_cleanup = current_time

                time.sleep(Config.COMMAND_POLL_INTERVAL)

            except Exception as e:
                self.logger.error(f"Error in command polling: {e}")
                time.sleep(Config.COMMAND_POLL_INTERVAL)

    def _run_ipc_server(self) -> None:
        """
        Run IPC server in a separate thread
        
        This listens for commands from the CLI
        """
        self.logger.info("Starting IPC server thread")
        
        while self.running:
            try:
                # Set a timeout so we can check self.running periodically
                self.ipc_socket.settimeout(1.0)
                try:
                    conn, addr = self.ipc_socket.accept()
                    # Handle in a thread to avoid blocking
                    thread = threading.Thread(
                        target=self.ipc_server.handle_connection,
                        args=(conn, addr),
                        daemon=True
                    )
                    thread.start()
                except socket.timeout:
                    continue
            except Exception as e:
                self.logger.error(f"Error in IPC server: {e}")
                time.sleep(1)
    
    def run(self) -> None:
        """Main daemon run loop"""
        try:
            self._setup_signal_handlers()
            self._write_pid_file()
            self._init_database()
            self._init_ipc_server()
            
            self.running = True
            self.logger.info("ClipboardDaemon started")
            
            # Start clipboard polling thread
            clipboard_thread = threading.Thread(
                target=self._poll_clipboard,
                daemon=False
            )
            clipboard_thread.start()

            # Start command polling thread
            command_thread = threading.Thread(
                target=self._poll_commands,
                daemon=False
            )
            command_thread.start()

            # Start meeting transcription thread (opt-in; stays dormant unless
            # the user enables it). Guarded so any failure here can never take
            # down the core clipboard/command daemon.
            try:
                self.meeting_service = meetings_mod.MeetingService(
                    on_event=self._on_meeting_event
                )
                meeting_thread = threading.Thread(
                    target=self.meeting_service.run,
                    args=(lambda: self.running,),
                    daemon=False,
                )
                meeting_thread.start()
            except Exception as e:
                self.logger.error(f"Could not start meeting service: {e}")

            # Start IPC server thread
            ipc_thread = threading.Thread(
                target=self._run_ipc_server,
                daemon=False
            )
            ipc_thread.start()
            
            # Main thread waits for shutdown signal
            clipboard_thread.join()
            
        except KeyboardInterrupt:
            self.logger.info("Interrupted by user")
        except Exception as e:
            self.logger.error(f"Fatal error: {e}")
        finally:
            self.running = False
            self._cleanup_pid_file()
            self.logger.info("ClipboardDaemon stopped")


def main():
    """Entry point for daemon"""
    daemon = ClipboardDaemon()
    daemon.run()


if __name__ == '__main__':
    main()
