"""
Flask web application for ClipboardCop
Provides a web UI for managing clipboard entries and AI-powered summaries
"""

import logging
import json
import os
import signal
import subprocess
import sys
import threading
import subprocess
import time
import uuid
import requests
from datetime import datetime, timedelta
from pathlib import Path

from flask import Flask, render_template, jsonify, request
from flask_cors import CORS

from ..config import Config
from ..db import Database
from ..ipc import DaemonClient
from ..ai import OllamaAnalyzer, get_daily_summary, get_weekly_summary
from .. import meetings as meetings_mod
from .. import meeting_engine
from .. import connectors

logger = logging.getLogger(__name__)


def _get_process_resources(pid: int) -> dict:
    """Get CPU/memory usage for a process via ps (macOS compatible)"""
    try:
        result = subprocess.run(
            ['ps', '-p', str(pid), '-o', '%cpu= ,%mem= ,rss= ,vsize='],
            capture_output=True, text=True, timeout=3
        )
        if result.returncode != 0 or not result.stdout.strip():
            return {}

        parts = result.stdout.strip().split()
        if len(parts) < 4:
            return {}

        rss_kb = int(float(parts[2])) if parts[2] else 0
        vsize_kb = int(float(parts[3])) if parts[3] else 0
        cpu = float(parts[0]) if parts[0] else 0.0
        mem = float(parts[1]) if parts[1] else 0.0

        return {
            'cpu_percent': cpu,
            'mem_percent': mem,
            'rss_mb': round(rss_kb / 1024, 1),
            'vsize_mb': round(vsize_kb / 1024, 1),
        }
    except Exception:
        return {}


class ClipboardCopWeb:
    """Flask web application for ClipboardCop"""
    
    def __init__(self, host: str = "127.0.0.1", port: int = 8000,
                 ollama_url: str = "http://localhost:11434"):
        self.host = host
        self.port = port
        self.ollama_url = ollama_url
        
        # Initialize Flask app
        template_dir = Path(__file__).parent / "templates"
        static_dir = Path(__file__).parent / "static"
        
        self.app = Flask(
            __name__,
            template_folder=str(template_dir),
            static_folder=str(static_dir)
        )
        
        # Enable CORS
        CORS(self.app)
        
        # Initialize database
        self.db = Database(Config.DB_PATH)
        self.daemon_client = DaemonClient(Config.SOCKET_PATH)
        self.ai_analyzer = OllamaAnalyzer(ollama_url)
        
        # In-memory store for async AI analysis sessions
        self.analysis_sessions = {}
        
        # Register routes
        self._register_routes()
        
        logger.info(f"ClipboardCop web app initialized on {host}:{port}")
    
    # --- Async AI analysis helpers ---
    
    def _create_session(self, session_type: str, initial_data: dict) -> str:
        """Create an analysis session and return its ID"""
        session_id = str(uuid.uuid4())
        self.analysis_sessions[session_id] = {
            'status': 'pending',
            'type': session_type,
            'data': initial_data,
            'result': None,
            'error': None,
        }
        return session_id
    
    def _start_ai_task(self, session_id: str, func, *args, **kwargs):
        """Run an AI function in a background thread and update the session"""
        def task():
            try:
                self.analysis_sessions[session_id]['status'] = 'running'
                result = func(*args, **kwargs)
                self.analysis_sessions[session_id]['status'] = 'completed'
                self.analysis_sessions[session_id]['result'] = result
            except Exception as e:
                logger.error(f"AI task error for session {session_id}: {e}")
                self.analysis_sessions[session_id]['status'] = 'error'
                self.analysis_sessions[session_id]['error'] = str(e)
        
        thread = threading.Thread(target=task, daemon=True)
        thread.start()
    
    # --- Route registration ---
    
    def _register_routes(self):
        """Register all Flask routes"""
        
        # HTML routes
        @self.app.route('/')
        def index():
            """Main dashboard"""
            return render_template('index.html')
        
        # API routes - Daemon Control
        @self.app.route('/api/daemon/status', methods=['GET'])
        def daemon_status():
            """Get daemon status with resource usage"""
            pid = None
            try:
                response = self.daemon_client.send_command('status')
                if response:
                    pid = response.get('pid')
            except Exception:
                pass

            if not pid:
                try:
                    if Config.PID_FILE.exists():
                        pid = int(Config.PID_FILE.read_text().strip())
                        os.kill(pid, 0)
                except (ValueError, ProcessLookupError, OSError):
                    if Config.PID_FILE.exists():
                        try:
                            Config.PID_FILE.unlink()
                        except Exception:
                            pass
                    return jsonify({'running': False})

            resources = _get_process_resources(pid)
            return jsonify({
                'running': True,
                'pid': pid,
                'status': 'running',
                'resources': resources,
            })
        
        @self.app.route('/api/daemon/start', methods=['POST'])
        def daemon_start():
            """Start daemon as subprocess (same as CLI)"""
            try:
                # Check if already running via PID file
                if Config.PID_FILE.exists():
                    try:
                        pid = int(Config.PID_FILE.read_text().strip())
                        os.kill(pid, 0)
                        return jsonify({
                            'success': True,
                            'already_running': True,
                            'pid': pid,
                            'message': f'Daemon is already running (PID: {pid})'
                        })
                    except (ValueError, ProcessLookupError):
                        Config.PID_FILE.unlink(missing_ok=True)

                Config.ensure_directories()
                subprocess.Popen(
                    [sys.executable, '-m', 'clipboardcop.daemon'],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True
                )
                time.sleep(1.5)

                # Verify it started
                running = False
                pid = None
                if Config.PID_FILE.exists():
                    try:
                        pid = int(Config.PID_FILE.read_text().strip())
                        os.kill(pid, 0)
                        running = True
                    except Exception:
                        pass

                if running:
                    return jsonify({
                        'success': True,
                        'already_running': False,
                        'pid': pid,
                        'message': f'Daemon started (PID: {pid})'
                    })
                else:
                    return jsonify({'success': False, 'error': 'Daemon failed to start'}), 500
            except Exception as e:
                logger.error(f"Error starting daemon: {e}")
                return jsonify({'error': str(e)}), 500
        
        @self.app.route('/api/daemon/stop', methods=['POST'])
        def daemon_stop():
            """Stop daemon via PID file (same as CLI)"""
            try:
                if not Config.PID_FILE.exists():
                    return jsonify({
                        'success': True,
                        'already_stopped': True,
                        'message': 'Daemon is not running'
                    })

                pid = int(Config.PID_FILE.read_text().strip())
                os.kill(pid, signal.SIGTERM)
                time.sleep(1)

                # Clean up PID file if process is gone
                cleaned = False
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    Config.PID_FILE.unlink(missing_ok=True)
                    cleaned = True

                if cleaned:
                    return jsonify({
                        'success': True,
                        'already_stopped': False,
                        'pid': pid,
                        'message': f'Daemon stopped (PID: {pid})'
                    })
                else:
                    return jsonify({
                        'success': True,
                        'already_stopped': False,
                        'pid': pid,
                        'message': 'Daemon is stopping...'
                    })
            except Exception as e:
                logger.error(f"Error stopping daemon: {e}")
                return jsonify({'error': str(e)}), 500

        # API routes - Meetings (auto-transcription feature)
        @self.app.route('/api/meetings/status', methods=['GET'])
        def meetings_status_api():
            """Daemon + subsystem status and meeting dependency readiness."""
            daemon_running = False
            pid = None
            try:
                resp = self.daemon_client.send_command('status')
                if resp and resp.get('pid'):
                    pid = resp.get('pid')
                    daemon_running = True
            except Exception:
                pass
            if not daemon_running and Config.PID_FILE.exists():
                try:
                    pid = int(Config.PID_FILE.read_text().strip())
                    os.kill(pid, 0)
                    daemon_running = True
                except (ValueError, ProcessLookupError, OSError):
                    daemon_running = False

            meeting_state = None
            try:
                meeting_state = self.daemon_client.send_command('meetings_status')
            except Exception:
                meeting_state = None
            if not meeting_state:
                meeting_state = {
                    'engine': Config.meeting_engine(),
                    'in_meeting': False,
                    'current_meeting': None,
                }

            subsystems = [
                {'name': 'Clipboard monitor', 'running': daemon_running},
                {'name': 'Command capture', 'running': daemon_running},
                {'name': 'Meeting transcription', 'running': daemon_running},
            ]

            try:
                environment = meeting_engine.check_environment()
            except Exception:
                environment = {}

            return jsonify({
                'daemon_running': daemon_running,
                'pid': pid,
                'subsystems': subsystems,
                'engine': meeting_state.get('engine', 'none'),
                'debug': bool(meeting_state.get('debug', Config.meeting_debug())),
                'in_meeting': bool(meeting_state.get('in_meeting')),
                'manual_recording': bool(meeting_state.get('manual_recording')),
                'processing': bool(meeting_state.get('processing')),
                'current_meeting': meeting_state.get('current_meeting'),
                'environment': environment,
                'transcripts_dir': str(Config.MEETINGS_DIR),
                'debug_dir': str(Config.MEETINGS_DEBUG_DIR),
            })

        @self.app.route('/api/meetings/mic-test', methods=['GET'])
        def meetings_mic_test_api():
            """Test if microphone is accessible (permission check)."""
            try:
                available = meeting_engine.test_mic_access()
                return jsonify({'available': available})
            except Exception as e:
                logger.error(f"Error testing mic: {e}")
                return jsonify({'available': False})

        @self.app.route('/api/meetings/engine', methods=['POST'])
        def meetings_engine_api():
            """Set the transcription engine ('none' or 'whisper'); daemon picks it up live."""
            try:
                data = request.get_json(silent=True) or {}
                engine = (data.get('engine') or 'none').strip()
                if engine not in ('none', 'whisper'):
                    return jsonify({'error': f'Unknown engine: {engine}'}), 400
                Config.set_meeting_engine(engine)
                return jsonify({'success': True, 'engine': engine})
            except Exception as e:
                logger.error(f"Error setting meeting engine: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/debug', methods=['POST'])
        def meetings_debug_api():
            """Toggle diagnostic mode (keep captured audio + raw model output)."""
            try:
                data = request.get_json(silent=True) or {}
                enabled = bool(data.get('enabled'))
                Config.set_meeting_debug(enabled)
                return jsonify({'success': True, 'debug': enabled,
                                'debug_dir': str(Config.MEETINGS_DEBUG_DIR)})
            except Exception as e:
                logger.error(f"Error setting diagnostic mode: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/probe', methods=['POST'])
        def meetings_probe_api():
            """Test whether far-end (system) audio is actually being captured.

            Prefers the daemon (the process that records during a meeting), so
            the permission result reflects reality; falls back to the web
            process if the daemon isn't running.
            """
            data = request.get_json(silent=True) or {}
            try:
                seconds = float(data.get('seconds', 3))
            except (TypeError, ValueError):
                seconds = 3.0
            try:
                resp = self.daemon_client.send_command(
                    'meetings_probe', {'seconds': seconds}, timeout=seconds + 5)
            except Exception:
                resp = None
            if resp and 'ran' in resp:
                return jsonify(resp)
            # Fallback: run in the web process (still useful; flag the caveat).
            try:
                result = meeting_engine.probe_far_end_capture(seconds=seconds)
                result['source'] = 'web'
                result['note'] = ('Daemon not running — tested the web-server process. '
                                  'Start the daemon and re-run for an accurate result.')
                return jsonify(result)
            except Exception as e:
                logger.error(f"Error probing system audio: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/open-permission-settings', methods=['POST'])
        def meetings_open_permission_settings_api():
            """Open the macOS Screen Recording privacy pane (system-audio permission)."""
            if sys.platform != 'darwin':
                return jsonify({'error': 'Only available on macOS'}), 400
            try:
                subprocess.Popen([
                    'open',
                    'x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture',
                ])
                return jsonify({'success': True})
            except Exception as e:
                logger.error(f"Error opening permission settings: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/models', methods=['GET'])
        def meetings_models_api():
            """List known Whisper models with download status + the current choice."""
            try:
                models = meeting_engine.whisper_models_status()
                current = Config.meeting_model() or meeting_engine.default_whisper_model()
                return jsonify({'models': models, 'current': current})
            except Exception as e:
                logger.error(f"Error listing models: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/model', methods=['POST'])
        def meetings_model_api():
            """Set the Whisper model (used on the next transcription)."""
            try:
                data = request.get_json(silent=True) or {}
                model = (data.get('model') or '').strip()
                valid = {m['id'] for m in meeting_engine.WHISPER_MODELS}
                if model and model not in valid:
                    return jsonify({'error': f'Unknown model: {model}'}), 400
                Config.set_meeting_model(model)
                return jsonify({'success': True, 'model': model or 'auto'})
            except Exception as e:
                logger.error(f"Error setting model: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/models/download', methods=['POST'])
        def meetings_model_download_api():
            """Download a Whisper model so it's cached and ready."""
            try:
                data = request.get_json(silent=True) or {}
                model_id = (data.get('model') or '').strip()
                valid = {m['id'] for m in meeting_engine.WHISPER_MODELS}
                if not model_id or model_id not in valid:
                    return jsonify({'error': f'Unknown model: {model_id}'}), 400
                if meeting_engine.is_model_cached(model_id):
                    return jsonify({'success': True, 'message': 'Already downloaded'})
                ok = meeting_engine.download_model(model_id)
                if ok:
                    return jsonify({'success': True, 'message': f'Model {model_id} downloaded'})
                return jsonify({'error': f'Failed to download {model_id}'}), 500
            except Exception as e:
                logger.error(f"Error downloading model: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/models/delete', methods=['POST'])
        def meetings_model_delete_api():
            """Remove a cached Whisper model from local disk."""
            try:
                data = request.get_json(silent=True) or {}
                model_id = (data.get('model') or '').strip()
                valid = {m['id'] for m in meeting_engine.WHISPER_MODELS}
                if not model_id or model_id not in valid:
                    return jsonify({'error': f'Unknown model: {model_id}'}), 400
                if not meeting_engine.is_model_cached(model_id):
                    return jsonify({'success': True, 'message': 'Not cached'})
                ok = meeting_engine.delete_model(model_id)
                if ok:
                    return jsonify({'success': True, 'message': f'Model {model_id} deleted'})
                return jsonify({'error': f'Failed to delete {model_id}'}), 500
            except Exception as e:
                logger.error(f"Error deleting model: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/record/start', methods=['POST'])
        def meetings_record_start_api():
            """Start a manual recording (independent of auto-detection)."""
            data = request.get_json(silent=True) or {}
            resp = self.daemon_client.send_command(
                'meetings_record_start', {'name': data.get('name')})
            if resp is None:
                return jsonify({'error': 'Daemon is not running — start it first.'}), 400
            return jsonify(resp)

        @self.app.route('/api/meetings/record/stop', methods=['POST'])
        def meetings_record_stop_api():
            """Stop manual recording; transcription runs in the background."""
            resp = self.daemon_client.send_command('meetings_record_stop')
            if resp is None:
                return jsonify({'error': 'Daemon is not running.'}), 400
            return jsonify(resp)

        @self.app.route('/api/meetings/transcripts', methods=['GET'])
        def meetings_transcripts_api():
            limit = request.args.get('limit', 50, type=int)
            try:
                return jsonify({'transcripts': meetings_mod.list_saved_transcripts(limit=limit)})
            except Exception as e:
                logger.error(f"Error listing transcripts: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/transcripts/<path:name>', methods=['GET'])
        def meetings_transcript_content_api(name):
            """Return one transcript's content, guarding against path traversal."""
            try:
                base = Config.MEETINGS_DIR.resolve()
                # Only the basename, only .txt, and it must resolve inside base.
                safe = (base / os.path.basename(name)).resolve()
                if safe.parent != base or safe.suffix != '.txt' or not safe.is_file():
                    return jsonify({'error': 'Transcript not found'}), 404
                content = safe.read_text(encoding='utf-8', errors='replace')
                return jsonify({'name': safe.name, 'content': content})
            except Exception as e:
                logger.error(f"Error reading transcript: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/transcripts/<path:name>', methods=['DELETE'])
        def meetings_transcript_delete_api(name):
            """Delete one transcript file, guarding against path traversal."""
            try:
                base = Config.MEETINGS_DIR.resolve()
                safe = (base / os.path.basename(name)).resolve()
                if safe.parent != base or safe.suffix != '.txt' or not safe.is_file():
                    return jsonify({'error': 'Transcript not found'}), 404
                safe.unlink()
                return jsonify({'success': True})
            except Exception as e:
                logger.error(f"Error deleting transcript: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/transcripts/<path:name>/rename', methods=['POST'])
        def meetings_transcript_rename_api(name):
            """Rename a transcript file (preserves the original timestamp)."""
            try:
                data = request.get_json(silent=True) or {}
                new_name = (data.get('name') or '').strip()
                if not new_name:
                    return jsonify({'error': 'New name is required'}), 400
                result = meetings_mod.rename_transcript(name, new_name)
                return jsonify({'success': True, 'transcript': result})
            except ValueError as e:
                return jsonify({'error': str(e)}), 404
            except Exception as e:
                logger.error(f"Error renaming transcript: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/debug-bundle/<path:name>', methods=['GET'])
        def meetings_debug_bundle_api(name):
            """List the diagnostic-bundle files for a transcript (matched by stem)."""
            try:
                base = Config.MEETINGS_DEBUG_DIR.resolve()
                stem = os.path.splitext(os.path.basename(name))[0]
                bundle = (base / stem).resolve()
                if bundle.parent != base or not bundle.is_dir():
                    return jsonify({'exists': False, 'files': []})
                files = []
                for p in sorted(bundle.iterdir()):
                    if p.is_file() and p.suffix in ('.wav', '.txt'):
                        files.append({
                            'name': p.name,
                            'size': p.stat().st_size,
                            'kind': 'audio' if p.suffix == '.wav' else 'text',
                        })
                return jsonify({'exists': True, 'bundle': stem, 'files': files})
            except Exception as e:
                logger.error(f"Error listing debug bundle: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/meetings/debug-bundle/<path:bundle>/file/<path:filename>',
                        methods=['GET'])
        def meetings_debug_file_api(bundle, filename):
            """Serve one file from a diagnostic bundle (audio/wav or text)."""
            from flask import send_file
            try:
                base = Config.MEETINGS_DEBUG_DIR.resolve()
                bdir = (base / os.path.basename(bundle)).resolve()
                if bdir.parent != base or not bdir.is_dir():
                    return jsonify({'error': 'Not found'}), 404
                safe = (bdir / os.path.basename(filename)).resolve()
                if (safe.parent != bdir or safe.suffix not in ('.wav', '.txt')
                        or not safe.is_file()):
                    return jsonify({'error': 'Not found'}), 404
                mime = 'audio/wav' if safe.suffix == '.wav' else 'text/plain'
                return send_file(str(safe), mimetype=mime)
            except Exception as e:
                logger.error(f"Error serving debug file: {e}")
                return jsonify({'error': str(e)}), 500

        # API routes - Entries
        @self.app.route('/api/entries', methods=['GET'])
        def get_entries():
            """Get clipboard entries"""
            try:
                limit = request.args.get('limit', 50, type=int)
                content_type = request.args.get('type', None)
                pinned_filter = request.args.get('pinned', 'all')
                sort = request.args.get('sort', 'date')

                pinned_param = None
                if pinned_filter == 'pinned':
                    pinned_param = 1
                elif pinned_filter == 'unpinned':
                    pinned_param = 0
                
                entries = self.db.get_recent_entries(limit=limit, content_type=content_type,
                                                     pinned=pinned_param, sort_by=sort)
                
                result = []
                for entry in entries:
                    entry_dict = {
                        'id': entry.id,
                        'timestamp': entry.timestamp.isoformat() if entry.timestamp else None,
                        'type': entry.content_type,
                        'size': entry.content_size,
                        'size_kb': round(entry.content_size / 1024, 2),
                        'pinned': bool(entry.pinned),
                    }
                    
                    if entry.content_type == 'text':
                        entry_dict['preview'] = entry.text_content[:200] if entry.text_content else ""
                        entry_dict['content'] = entry.text_content
                    else:
                        entry_dict['image_path'] = entry.image_path
                        entry_dict['image_url'] = f"/api/images/{entry.image_path}" if entry.image_path else None
                    
                    result.append(entry_dict)
                
                return jsonify({
                    'entries': result,
                    'count': len(result),
                    'total_available': self.db.get_statistics()['total_entries']
                })
            except Exception as e:
                logger.error(f"Error retrieving entries: {e}")
                return jsonify({'error': str(e)}), 500
        
        @self.app.route('/api/entries/search', methods=['GET'])
        def search_entries():
            """Search clipboard entries by text"""
            try:
                query = request.args.get('q', '')
                limit = request.args.get('limit', 50, type=int)
                content_type = request.args.get('type', None)
                pinned_filter = request.args.get('pinned', 'all')
                sort = request.args.get('sort', 'date')

                if not query:
                    return jsonify({'entries': [], 'count': 0})

                pinned_param = None
                if pinned_filter == 'pinned':
                    pinned_param = 1
                elif pinned_filter == 'unpinned':
                    pinned_param = 0

                entries = self.db.search_entries(query, limit=limit, content_type=content_type,
                                                 pinned=pinned_param, sort_by=sort)
                result = []
                for entry in entries:
                    entry_dict = {
                        'id': entry.id,
                        'timestamp': entry.timestamp.isoformat() if entry.timestamp else None,
                        'type': entry.content_type,
                        'size': entry.content_size,
                        'size_kb': round(entry.content_size / 1024, 2),
                        'pinned': bool(entry.pinned),
                    }
                    if entry.content_type == 'text':
                        entry_dict['preview'] = entry.text_content[:200] if entry.text_content else ""
                        entry_dict['content'] = entry.text_content
                    else:
                        entry_dict['image_path'] = entry.image_path
                        entry_dict['image_url'] = f"/api/images/{entry.image_path}" if entry.image_path else None
                    result.append(entry_dict)

                return jsonify({'entries': result, 'count': len(result)})
            except Exception as e:
                logger.error(f"Error searching entries: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/entries/<int:entry_id>', methods=['GET'])
        def get_entry(entry_id):
            """Get single entry"""
            try:
                entry = self.db.get_entry_by_id(entry_id)
                if not entry:
                    return jsonify({'error': f'Entry {entry_id} not found'}), 404
                result = {
                    'id': entry.id,
                    'timestamp': entry.timestamp.isoformat() if entry.timestamp else None,
                    'type': entry.content_type,
                    'size': entry.content_size,
                    'size_kb': round(entry.content_size / 1024, 2),
                    'pinned': bool(entry.pinned),
                }
                if entry.content_type == 'text':
                    result['preview'] = entry.text_content[:200] if entry.text_content else ""
                    result['content'] = entry.text_content
                else:
                    result['image_path'] = entry.image_path
                    result['image_url'] = f"/api/images/{entry.image_path}" if entry.image_path else None
                    result['content'] = f"[Image: {entry.image_path}]"
                return jsonify(result)
            except Exception as e:
                logger.error(f"Error retrieving entry: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/images/<path:filename>', methods=['GET'])
        def serve_image(filename):
            """Serve a saved clipboard image/file."""
            from flask import send_file, abort
            import os
            import mimetypes
            try:
                from pathlib import Path
                safe = Path(Config.IMAGES_DIR).resolve() / os.path.basename(filename)
                safe = safe.resolve()
                if not str(safe).startswith(str(Config.IMAGES_DIR.resolve())):
                    return jsonify({'error': 'Invalid path'}), 403
                if not safe.is_file():
                    return jsonify({'error': 'File not found'}), 404
                mime, _ = mimetypes.guess_type(str(safe))
                return send_file(str(safe), mimetype=mime or 'application/octet-stream')
            except Exception as e:
                logger.error(f"Error serving image: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/entries/<int:entry_id>', methods=['DELETE'])
        def delete_entry(entry_id):
            """Delete specific entry"""
            try:
                success = self.db.delete_by_id(entry_id)
                if success:
                    return jsonify({'success': True, 'message': f'Entry {entry_id} deleted'})
                else:
                    return jsonify({'error': f'Entry {entry_id} not found'}), 404
            except Exception as e:
                logger.error(f"Error deleting entry: {e}")
                return jsonify({'error': str(e)}), 500
        
        @self.app.route('/api/entries/<int:entry_id>/pin', methods=['POST'])
        def toggle_pin_entry(entry_id):
            """Toggle pin state for a clipboard entry"""
            try:
                new_state = self.db.toggle_pin_entry(entry_id)
                if new_state is None:
                    return jsonify({'error': f'Entry {entry_id} not found'}), 404
                return jsonify({'success': True, 'pinned': new_state})
            except Exception as e:
                logger.error(f"Error toggling pin for entry {entry_id}: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/entries/by-type/<content_type>', methods=['DELETE'])
        def delete_by_type(content_type):
            """Delete all entries of type"""
            try:
                if content_type not in ('text', 'image'):
                    return jsonify({'error': f'Invalid type: {content_type}'}), 400
                
                deleted = self.db.delete_by_type(content_type)
                return jsonify({'success': True, 'deleted': deleted})
            except Exception as e:
                logger.error(f"Error deleting entries: {e}")
                return jsonify({'error': str(e)}), 500
        
        @self.app.route('/api/entries/clear-all', methods=['DELETE'])
        def clear_all_entries():
            """Clear all entries"""
            try:
                deleted = self.db.delete_all()
                return jsonify({'success': True, 'deleted': deleted})
            except Exception as e:
                logger.error(f"Error deleting entries: {e}")
                return jsonify({'error': str(e)}), 500
        
        # API routes - Commands
        @self.app.route('/api/commands', methods=['GET'])
        def get_commands():
            """Get captured commands"""
            try:
                limit = request.args.get('limit', 50, type=int)
                sort_by = request.args.get('sort', 'last_run')
                pinned_filter = request.args.get('pinned', 'all')

                pinned_param = None
                if pinned_filter == 'pinned':
                    pinned_param = 1
                elif pinned_filter == 'unpinned':
                    pinned_param = 0

                entries = self.db.get_recent_commands(limit=limit, sort_by=sort_by, pinned=pinned_param)

                result = []
                for entry in entries:
                    result.append({
                        'id': entry.id,
                        'command': entry.command_text,
                        'run_count': entry.run_count,
                        'exit_code': entry.exit_code,
                        'working_dir': entry.working_dir,
                        'first_run': entry.first_run_at.isoformat() if entry.first_run_at else None,
                        'last_run': entry.last_run_at.isoformat() if entry.last_run_at else None,
                        'pinned': bool(entry.pinned),
                    })

                return jsonify({
                    'entries': result,
                    'count': len(result),
                })
            except Exception as e:
                logger.error(f"Error retrieving commands: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/commands/search', methods=['GET'])
        def search_commands():
            """Search commands by text"""
            try:
                query = request.args.get('q', '')
                limit = request.args.get('limit', 50, type=int)
                pinned_filter = request.args.get('pinned', 'all')
                sort_by = request.args.get('sort', 'last_run')

                if not query:
                    return jsonify({'entries': [], 'count': 0})

                pinned_param = None
                if pinned_filter == 'pinned':
                    pinned_param = 1
                elif pinned_filter == 'unpinned':
                    pinned_param = 0

                entries = self.db.search_commands(query, limit=limit, pinned=pinned_param, sort_by=sort_by)
                result = []
                for entry in entries:
                    result.append({
                        'id': entry.id,
                        'command': entry.command_text,
                        'run_count': entry.run_count,
                        'exit_code': entry.exit_code,
                        'working_dir': entry.working_dir,
                        'first_run': entry.first_run_at.isoformat() if entry.first_run_at else None,
                        'last_run': entry.last_run_at.isoformat() if entry.last_run_at else None,
                        'pinned': bool(entry.pinned),
                    })

                return jsonify({'entries': result, 'count': len(result)})
            except Exception as e:
                logger.error(f"Error searching commands: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/commands/<int:entry_id>/pin', methods=['POST'])
        def toggle_pin_command(entry_id):
            """Toggle pin state for a command entry"""
            try:
                new_state = self.db.toggle_pin_command(entry_id)
                if new_state is None:
                    return jsonify({'error': f'Command {entry_id} not found'}), 404
                return jsonify({'success': True, 'pinned': new_state})
            except Exception as e:
                logger.error(f"Error toggling pin for command {entry_id}: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/commands/stats', methods=['GET'])
        def get_command_stats():
            """Get command capture statistics"""
            try:
                return jsonify(self.db.get_command_statistics())
            except Exception as e:
                logger.error(f"Error getting command stats: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/commands/<int:entry_id>', methods=['DELETE'])
        def delete_command(entry_id):
            """Delete specific command entry"""
            try:
                success = self.db.delete_command_by_id(entry_id)
                if success:
                    return jsonify({'success': True, 'message': f'Command {entry_id} deleted'})
                return jsonify({'error': f'Command {entry_id} not found'}), 404
            except Exception as e:
                logger.error(f"Error deleting command: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/commands/clear-all', methods=['DELETE'])
        def clear_all_commands():
            """Delete all commands"""
            try:
                deleted = self.db.delete_all_commands()
                return jsonify({'success': True, 'deleted': deleted})
            except Exception as e:
                logger.error(f"Error deleting all commands: {e}")
                return jsonify({'error': str(e)}), 500

        # API routes - Statistics
        @self.app.route('/api/stats', methods=['GET'])
        def get_stats():
            """Get statistics"""
            try:
                stats = self.db.get_statistics()
                return jsonify(stats)
            except Exception as e:
                logger.error(f"Error getting stats: {e}")
                return jsonify({'error': str(e)}), 500
        
        @self.app.route('/api/db/info', methods=['GET'])
        def db_info():
            """Get database file information"""
            try:
                db_path = Config.DB_PATH
                size_bytes = db_path.stat().st_size if db_path.exists() else 0
                return jsonify({
                    'path': str(db_path),
                    'size_bytes': size_bytes,
                    'size_kb': round(size_bytes / 1024, 2),
                    'size_mb': round(size_bytes / (1024 * 1024), 2),
                    'exists': db_path.exists()
                })
            except Exception as e:
                logger.error(f"Error getting db info: {e}")
                return jsonify({'error': str(e)}), 500
        
        # API routes - AI Summaries
        @self.app.route('/api/ollama/status', methods=['GET'])
        def ollama_status():
            """Check if Ollama is available"""
            available = self.ai_analyzer.is_available()
            
            error_msg = None
            try:
                response = requests.get(
                    f"{self.ai_analyzer.ollama_url}/api/tags",
                    timeout=5
                )
                if response.status_code == 200:
                    data = response.json()
                    models = [m.get('name') for m in data.get('models', [])]
                else:
                    models = []
            except Exception as e:
                models = []
                error_msg = f"Connection error: {type(e).__name__}: {str(e)}"
            
            return jsonify({
                'available': available,
                'model': self.ai_analyzer.model,
                'url': self.ai_analyzer.ollama_url,
                'models': models,
                'error': error_msg
            })
        
        @self.app.route('/api/ollama/config', methods=['POST'])
        def ollama_update_config():
            """Update Ollama configuration at runtime"""
            try:
                data = request.get_json() or {}
                
                if 'url' in data and data['url']:
                    self.ai_analyzer.ollama_url = data['url']
                    self.ollama_url = data['url']
                
                if 'model' in data and data['model']:
                    self.ai_analyzer.model = data['model']
                
                logger.info(f"Ollama config updated: URL={self.ai_analyzer.ollama_url}, Model={self.ai_analyzer.model}")
                
                available = self.ai_analyzer.is_available()
                
                return jsonify({
                    'success': True,
                    'available': available,
                    'model': self.ai_analyzer.model,
                    'url': self.ai_analyzer.ollama_url
                })
            except Exception as e:
                logger.error(f"Error updating Ollama config: {e}")
                return jsonify({'error': str(e)}), 500
        
        @self.app.route('/api/ollama/debug', methods=['GET'])
        def ollama_debug():
            """Debug endpoint for Ollama issues"""
            debug_info = {
                'ollama_url': self.ai_analyzer.ollama_url,
                'model': self.ai_analyzer.model,
                'timeout': self.ai_analyzer.timeout,
                'service_running': False,
                'models_available': [],
                'errors': []
            }
            
            try:
                response = requests.get(
                    f"{self.ai_analyzer.ollama_url}/api/tags",
                    timeout=5
                )
                if response.status_code == 200:
                    debug_info['service_running'] = True
                    data = response.json()
                    debug_info['models_available'] = [m.get('name') for m in data.get('models', [])]
            except requests.exceptions.Timeout:
                debug_info['errors'].append(f"Timeout connecting to {self.ai_analyzer.ollama_url}")
            except requests.exceptions.ConnectionError as e:
                debug_info['errors'].append(f"Connection refused: {self.ai_analyzer.ollama_url}")
                debug_info['errors'].append("Make sure Ollama is running: 'ollama serve'")
            except Exception as e:
                debug_info['errors'].append(f"{type(e).__name__}: {str(e)}")
            
            if self.ai_analyzer.model not in debug_info['models_available']:
                if debug_info['models_available']:
                    debug_info['errors'].append(
                        f"Model '{self.ai_analyzer.model}' not found. "
                        f"Available: {', '.join(debug_info['models_available'])}"
                    )
                else:
                    debug_info['errors'].append(
                        f"No models available. Run: ollama pull {self.ai_analyzer.model}"
                    )
            
            return jsonify(debug_info)
        
        # --- Async AI summary endpoints ---
        
        @self.app.route('/api/summary/status/<session_id>', methods=['GET'])
        def get_analysis_status(session_id):
            """Poll the status of an async AI analysis session"""
            session = self.analysis_sessions.get(session_id)
            if not session:
                return jsonify({'error': 'Session not found'}), 404
            
            response = {
                'status': session['status'],
                'type': session['type'],
            }
            if session['status'] == 'completed' and session['result']:
                response['result'] = session['result']
            if session['status'] == 'error':
                response['error'] = session.get('error')
            
            return jsonify(response)
        
        @self.app.route('/api/summary/daily/<date_str>', methods=['GET'])
        def daily_summary(date_str):
            """Get daily summary - returns stats immediately, AI runs async"""
            try:
                entries = self.db.get_entries_for_date(date_str)
                ollama_available = self.ai_analyzer.is_available()
                
                result = {
                    'date': date_str,
                    'session_id': None,
                    'entry_count': len(entries),
                    'text_entries': sum(1 for e in entries if e.content_type == 'text'),
                    'image_entries': sum(1 for e in entries if e.content_type == 'image'),
                    'total_size_kb': round(sum(e.content_size for e in entries) / 1024, 2),
                    'ollama_available': ollama_available,
                    'ai_summary': None,
                }
                
                if ollama_available and entries:
                    session_id = self._create_session('daily_summary', result)
                    result['session_id'] = session_id
                    self._start_ai_task(
                        session_id,
                        self.ai_analyzer.analyze_daily_activity,
                        entries
                    )
                    logger.info(f"Started daily summary session {session_id}")
                
                return jsonify(result)
            except Exception as e:
                logger.error(f"Error getting daily summary: {e}")
                return jsonify({'error': str(e)}), 500
        
        @self.app.route('/api/summary/weekly/<end_date_str>', methods=['GET'])
        def weekly_summary(end_date_str):
            """Get weekly summary - returns stats immediately, AI runs async"""
            try:
                days = request.args.get('days', 7, type=int)
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d')
                start_date = end_date - timedelta(days=days)
                
                all_entries = []
                for i in range(days + 1):
                    current_date = start_date + timedelta(days=i)
                    entries = self.db.get_entries_for_date(current_date.strftime('%Y-%m-%d'))
                    all_entries.extend(entries)
                
                ollama_available = self.ai_analyzer.is_available()
                
                result = {
                    'start_date': start_date.strftime('%Y-%m-%d'),
                    'end_date': end_date_str,
                    'session_id': None,
                    'entry_count': len(all_entries),
                    'text_entries': sum(1 for e in all_entries if e.content_type == 'text'),
                    'image_entries': sum(1 for e in all_entries if e.content_type == 'image'),
                    'total_size_kb': round(sum(e.content_size for e in all_entries) / 1024, 2),
                    'ollama_available': ollama_available,
                    'ai_summary': None,
                }
                
                if ollama_available and all_entries:
                    session_id = self._create_session('weekly_summary', result)
                    result['session_id'] = session_id
                    self._start_ai_task(
                        session_id,
                        self.ai_analyzer.analyze_weekly_activity,
                        all_entries
                    )
                    logger.info(f"Started weekly summary session {session_id}")
                
                return jsonify(result)
            except Exception as e:
                logger.error(f"Error getting weekly summary: {e}")
                return jsonify({'error': str(e)}), 500
        
        @self.app.route('/api/summary/analyze', methods=['POST'])
        def analyze_entries():
            """Analyze selected entries - runs AI async"""
            try:
                data = request.get_json()
                limit = data.get('limit', 20)
                
                entries = self.db.get_recent_entries(limit=limit)
                ollama_available = self.ai_analyzer.is_available()
                
                result = {
                    'session_id': None,
                    'entries_analyzed': len(entries),
                    'ollama_available': ollama_available,
                    'summary': None,
                }
                
                if ollama_available and entries:
                    session_id = self._create_session('analyze', result)
                    result['session_id'] = session_id
                    self._start_ai_task(
                        session_id,
                        self.ai_analyzer.summarize_entries,
                        entries
                    )
                    logger.info(f"Started analyze session {session_id}")
                
                return jsonify(result)
            except Exception as e:
                logger.error(f"Error analyzing entries: {e}")
                return jsonify({'error': str(e)}), 500
        
        @self.app.route('/api/summary/explain', methods=['POST'])
        def explain_content():
            """Explain clipboard content - runs AI async"""
            try:
                data = request.get_json()
                content = data.get('content', '')
                content_type = data.get('type', 'text')
                ollama_available = self.ai_analyzer.is_available()
                
                result = {
                    'session_id': None,
                    'ollama_available': ollama_available,
                    'explanation': None,
                }
                
                if ollama_available and content:
                    session_id = self._create_session('explain', result)
                    result['session_id'] = session_id
                    self._start_ai_task(
                        session_id,
                        self.ai_analyzer.explain_content,
                        content, content_type
                    )
                    logger.info(f"Started explain session {session_id}")

                return jsonify(result)
            except Exception as e:
                logger.error(f"Error explaining content: {e}")
                return jsonify({'error': str(e)}), 500

        # --- Pluggable context connectors + chat ---

        @self.app.route('/api/connectors', methods=['GET'])
        def list_connectors_api():
            """List every registered context connector (clipboard, commands, …).

            New connectors appear here automatically once registered, so the UI
            never hard-codes the set of context sources.
            """
            return jsonify({'connectors': [
                {'id': c.id, 'label': c.label, 'description': c.description,
                 'supports_items': c.supports_items}
                for c in connectors.list_connectors()
            ]})

        @self.app.route('/api/connectors/<cid>/items', methods=['GET'])
        def connector_items_api(cid):
            """List selectable items for one connector (for the picker)."""
            connector = connectors.get_connector(cid)
            if not connector:
                return jsonify({'error': f'Unknown connector: {cid}'}), 404
            try:
                limit = request.args.get('limit', 50, type=int)
                items = connector.list_items(connectors.ConnectorDeps(db=self.db), limit=limit)
                return jsonify({'items': [
                    {'id': i.id, 'label': i.label, 'sublabel': i.sublabel} for i in items]})
            except Exception as e:
                logger.error(f"Error listing items for connector {cid}: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/chat', methods=['POST'])
        def chat_api():
            """Ask the LLM a question, grounded in any connector's context.

            Body: {connector?, params?, question, history?}. Runs async via the
            shared session infra; poll /api/summary/status/<session_id>.
            """
            try:
                data = request.get_json(silent=True) or {}
                cid = (data.get('connector') or '').strip()
                question = (data.get('question') or '').strip()
                params = data.get('params') or {}
                history = data.get('history') or []
                if not question:
                    return jsonify({'error': 'A question is required'}), 400

                ollama_available = self.ai_analyzer.is_available()
                result = {
                    'session_id': None,
                    'ollama_available': ollama_available,
                    'connector': cid or None,
                    'context_title': None,
                }
                if not ollama_available:
                    return jsonify(result)

                context = None
                if cid:
                    connector = connectors.get_connector(cid)
                    if not connector:
                        return jsonify({'error': f'Unknown connector: {cid}'}), 400
                    context = connector.build_context(
                        connectors.ConnectorDeps(db=self.db), params)

                ctitle = context.title if context else None
                ctext = context.text if context else None
                result['context_title'] = ctitle

                session_id = self._create_session('chat', {'context_title': ctitle})
                result['session_id'] = session_id
                self._start_ai_task(
                    session_id, self.ai_analyzer.chat, question, ctitle, ctext, history)
                logger.info(f"Started chat session {session_id} (connector={cid or 'none'})")
                return jsonify(result)
            except Exception as e:
                logger.error(f"Error starting chat: {e}")
                return jsonify({'error': str(e)}), 500

        @self.app.route('/api/summarize', methods=['POST'])
        def summarize_api():
            """Summarize any connector's context (clipboard, commands, meetings).

            Body: {connector, params?}. Runs async via the shared session infra;
            poll /api/summary/status/<session_id>.
            """
            try:
                data = request.get_json(silent=True) or {}
                cid = (data.get('connector') or '').strip()
                params = data.get('params') or {}
                if not cid:
                    return jsonify({'error': 'A connector is required'}), 400
                connector = connectors.get_connector(cid)
                if not connector:
                    return jsonify({'error': f'Unknown connector: {cid}'}), 400

                ollama_available = self.ai_analyzer.is_available()
                result = {
                    'session_id': None,
                    'ollama_available': ollama_available,
                    'connector': cid,
                    'context_title': None,
                }
                if not ollama_available:
                    return jsonify(result)

                context = connector.build_context(
                    connectors.ConnectorDeps(db=self.db), params)
                result['context_title'] = context.title

                session_id = self._create_session('summarize', {'context_title': context.title})
                result['session_id'] = session_id
                self._start_ai_task(
                    session_id, self.ai_analyzer.summarize_context, context.title, context.text)
                logger.info(f"Started summarize session {session_id} (connector={cid})")
                return jsonify(result)
            except Exception as e:
                logger.error(f"Error starting summarize: {e}")
                return jsonify({'error': str(e)}), 500

    def run(self, debug: bool = False):
        """Run the Flask app"""
        self.app.run(host=self.host, port=self.port, debug=debug)


def create_app(host: str = "127.0.0.1", port: int = 8000,
               ollama_url: str = "http://localhost:11434") -> Flask:
    """Create and return Flask app"""
    web = ClipboardCopWeb(host=host, port=port, ollama_url=ollama_url)
    return web.app


if __name__ == '__main__':
    web = ClipboardCopWeb()
    web.run(debug=True)
