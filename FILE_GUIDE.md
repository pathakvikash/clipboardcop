# File Structure & Purpose Guide

## Project Root Files

### Documentation Files

| File                                     | Purpose                                                                         | Audience              |
| ---------------------------------------- | ------------------------------------------------------------------------------- | --------------------- |
| [README.md](README.md)                   | Complete user documentation with features, installation, usage, troubleshooting | Users                 |
| [QUICKSTART.md](QUICKSTART.md)           | 5-minute quick start guide with basic commands                                  | New users             |
| [ARCHITECTURE.md](ARCHITECTURE.md)       | Detailed architecture, design decisions, technical deep-dive                    | Developers            |
| [INTEGRATION.md](INTEGRATION.md)         | Component interaction flows, data flow diagrams, detailed workflows             | Developers/Architects |
| [OPERATIONS.md](OPERATIONS.md)           | System administration, monitoring, maintenance, troubleshooting                 | Administrators        |
| [PROJECT_SUMMARY.md](PROJECT_SUMMARY.md) | Implementation summary, metrics, testing recommendations                        | Project managers      |

### Package Configuration Files

| File                                 | Purpose                                                  |
| ------------------------------------ | -------------------------------------------------------- |
| [setup.py](setup.py)                 | Python package configuration, dependencies, entry points |
| [requirements.txt](requirements.txt) | Direct pip dependencies (click, pyobjc, Pillow)          |
| [install.sh](install.sh)             | Automated installation script for quick setup            |

---

## Source Code: `clipboardcop/` Package

### Core Modules

#### [clipboardcop/**init**.py](clipboardcop/__init__.py)

- Package initialization
- Logging configuration
- Version information
- **Lines**: ~20

#### [clipboardcop/**main**.py](clipboardcop/__main__.py)

- Entry point for running daemon as module
- Allows: `python3 -m clipboardcop.daemon`
- **Lines**: ~8

#### [clipboardcop/cli.py](clipboardcop/cli.py)

**Primary responsibility: User command-line interface**

- Click CLI framework setup
- 7 Commands implemented:
  - `start` - Start daemon
  - `stop` - Stop daemon
  - `status` - Show status
  - `stats` - Show statistics
  - `list` - List entries
  - `logs` - View logs
  - `setup-launchd` - Setup instructions
- `DaemonManager` class for daemon control
- Options: --limit, --type
- **Lines**: ~300+

#### [clipboardcop/daemon.py](clipboardcop/daemon.py)

**Primary responsibility: Background clipboard monitoring**

- `ClipboardDaemon` class (main daemon logic)
- Implements 3 threads:
  1. Main thread - signal handling, initialization
  2. Polling thread - clipboard monitoring
  3. IPC thread - socket communication
- Key methods:
  - `_poll_clipboard()` - Monitor for changes
  - `_process_clipboard_change()` - Detect content
  - `_handle_text_clipboard()` - Store text
  - `_handle_image_clipboard()` - Store images
  - `_run_ipc_server()` - Listen for CLI commands
- IPC handlers:
  - `_handle_status()` - Return daemon status
  - `_handle_stats()` - Return statistics
  - `_handle_list()` - Return entry list
- Logging to `~/.clipboardcop/logs/daemon.log`
- **Lines**: ~450+

#### [clipboardcop/config.py](clipboardcop/config.py)

**Primary responsibility: Configuration and file paths**

- `Config` class with all settings:
  - Directory paths
  - Polling interval (1 second)
  - Retention settings (10K entries)
  - Image limits (50MB max)
- Methods:
  - `ensure_directories()` - Create with permissions
  - `get_daemon_executable_path()` - Find daemon
- All paths use `~/.clipboardcop/` structure
- **Lines**: ~100+

#### [clipboardcop/ipc.py](clipboardcop/ipc.py)

**Primary responsibility: Inter-process communication**

- `DaemonClient` class - CLI to daemon communication
  - `send_command()` - Send JSON command via socket
  - Timeout: 5 seconds
- `DaemonServer` class - Daemon socket server
  - `start()` - Start listening
  - `register_handler()` - Register command handlers
  - `handle_connection()` - Handle single connection
- Protocol: JSON over Unix domain socket
- Permissions: 0600 (user-only)
- **Lines**: ~150+

#### [clipboardcop/utils.py](clipboardcop/utils.py)

**Primary responsibility: Utility functions**

- **Clipboard Access** (via pyobjc):
  - `get_clipboard_text()` - Get text from clipboard
  - `get_clipboard_image()` - Get image from clipboard
  - `get_clipboard_change_count()` - Detect changes
- **Image Processing**:
  - `save_image()` - Save image with optimization
  - `hash_image()` - SHA256 hash of image
- **Utilities**:
  - `hash_content()` - SHA256 hash of text
- Optional PIL/Pillow integration for image optimization
- **Lines**: ~150+

### Database Module: `clipboardcop/db/`

#### [clipboardcop/db/**init**.py](clipboardcop/db/__init__.py)

- Module exports: `Database`, `ClipboardEntry`
- **Lines**: ~5

#### [clipboardcop/db/database.py](clipboardcop/db/database.py)

**Primary responsibility: SQLite database operations**

- `ClipboardEntry` dataclass - Represents entry
- `Database` class:
  - `__init__()` - Initialize database
  - `_init_db()` - Create schema with indices
  - **Text operations**:
    - `add_text_entry()` - Store text (with dedup)
  - **Image operations**:
    - `add_image_entry()` - Store image reference
  - **Query operations**:
    - `get_recent_entries()` - Query with filters
    - `get_entry_by_hash()` - Lookup by hash
    - `get_statistics()` - Database stats
  - **Maintenance**:
    - `delete_old_entries()` - Cleanup old data
  - **Utilities**:
    - `_hash_content()` - Internal hashing
- Schema:
  - `clipboard_entries` table
  - 3 indices (timestamp, hash, type)
- Permissions: 0600 (user-only)
- **Lines**: ~350+

---

## Examples Directory: `examples/`

#### [examples/launchd_template.plist](examples/launchd_template.plist)

**Purpose: LaunchAgent configuration template**

- XML plist format
- Key settings:
  - Label: `com.local.clipboardcop`
  - Program: Python executable
  - RunAtLoad: true (start at login)
  - KeepAlive: true (auto-restart)
  - ThrottleInterval: 10 (restart delay)
- Instructions in comments
- Must be customized with:
  - Python executable path
  - Log file paths (update USERNAME)
- Location: `~/Library/LaunchAgents/`
- **Lines**: ~40

---

## Architecture Components Map

### Control Flow

```
User Input (Terminal)
    ↓
cli.py (Click commands)
    ↓
DaemonManager (control daemon)
    ↓
ipc.py (DaemonClient - send command)
    ↓
Unix Socket (~/.clipboardcop/run/daemon.sock)
    ↓
daemon.py (DaemonServer - receive)
    ↓
IPC Handlers (_handle_*)
    ↓
Database queries
    ↓
Response back through socket
    ↓
CLI Display to user
```

### Data Flow

```
System Clipboard
    ↓
daemon.py polling thread
    ↓
utils.py (get_clipboard_text/image)
    ↓
Validation & hashing
    ↓
database.py operations
    ↓
SQLite storage
    ↓
Logged to daemon.log
```

---

## File Size Summary

| Component      | Lines      | Purpose               |
| -------------- | ---------- | --------------------- |
| daemon.py      | 450+       | Core daemon logic     |
| cli.py         | 300+       | User interface        |
| database.py    | 350+       | Data persistence      |
| ipc.py         | 150+       | Process communication |
| utils.py       | 150+       | Utility functions     |
| config.py      | 100+       | Configuration         |
| **Total Code** | **~1500+** |                       |
| Documentation  | ~5000      | Guides & reference    |

---

## Key Design Patterns Used

### 1. **Manager Pattern** (cli.py)

- `DaemonManager` encapsulates daemon control
- Provides: start, stop, status, stats, list

### 2. **Server/Client Pattern** (ipc.py)

- `DaemonServer` - listens on socket
- `DaemonClient` - connects and sends commands
- Request/response via JSON

### 3. **Repository Pattern** (database.py)

- `Database` class abstracts SQLite operations
- Methods for add/get/delete/stats
- Shields daemon from direct SQL

### 4. **Configuration Pattern** (config.py)

- Centralized `Config` class
- All paths and settings in one place
- Easy to customize

### 5. **Thread Model** (daemon.py)

- Separate threads for concerns:
  - Polling (clipboard)
  - IPC (network)
  - Main (lifecycle)

---

## Dependencies & Imports

### External Dependencies

- **click** (8.0+) - CLI framework
- **pyobjc** (8.0+) - macOS integration (NSPasteboard)
- **Pillow** (9.0+) - Image optimization (optional)

### Standard Library Usage

- `sqlite3` - Database
- `socket` - Unix domain sockets
- `threading` - Thread management
- `logging` - Event logging
- `json` - IPC protocol
- `hashlib` - Content hashing
- `os`, `pathlib` - File system

### macOS Specific

- `AppKit.NSPasteboard` - Clipboard access
- `launchd` - Service management

---

## Configuration Touch Points

### To Customize:

1. **Polling interval**: `config.py` - `CLIPBOARD_POLL_INTERVAL`
2. **Retention**: `config.py` - `MAX_CLIPBOARD_HISTORY`
3. **Image limit**: `config.py` - `MAX_IMAGE_SIZE`
4. **Log level**: `cli.py` / `daemon.py` - logging configuration
5. **LaunchAgent**: `examples/launchd_template.plist` - auto-start settings

---

## Testing Entry Points

### Unit Test Targets

- `database.py` - Database operations
- `utils.py` - Clipboard/image functions
- `config.py` - Configuration loading
- `ipc.py` - Socket communication

### Integration Test Targets

- `daemon.py` - Full daemon lifecycle
- `cli.py` - CLI commands
- Clipboard capture end-to-end
- Database persistence

---

## Deployment Checklist

- [ ] Python 3.8+ installed
- [ ] Dependencies: `pip install -r requirements.txt`
- [ ] Install: `pip install -e .` or `./install.sh`
- [ ] Verify: `clipboardcop status`
- [ ] Start: `clipboardcop start`
- [ ] Test: `clipboardcop list`
- [ ] AutoStart: `clipboardcop setup-launchd` (optional)

---

This file structure provides:

- **Clarity**: Each module has clear responsibility
- **Separation of concerns**: CLI, daemon, database, IPC separate
- **Maintainability**: Easy to find and modify components
- **Extensibility**: Add features without affecting others
- **Testability**: Each component can be tested independently
