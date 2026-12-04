# ClipboardCop

A macOS clipboard monitoring daemon that continuously captures clipboard content (text and images) and stores it in a local SQLite database.

## Quick start

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt && pip install -e .
clipboardcop start      # start the daemon
clipboardcop list       # recent clipboard entries
clipboardcop web        # local web UI
```

Optional meeting transcription: run `./install-meetings.sh` (see `MEETINGS.md`).

## Features

- **Continuous Monitoring**: Runs as a background daemon, monitoring clipboard changes in real-time
- **Text & Image Capture**: Stores both text and image clipboard content
- **SQLite Storage**: Efficient local database with full history
- **Image Optimization**: Automatically saves images as optimized PNG files
- **Deduplication**: Content-hash based deduplication to avoid redundant storage
- **CLI Interface**: Easy-to-use command-line interface for control
- **LaunchAgent Integration**: Integrates with macOS launchd for automatic startup
- **IPC Communication**: Unix domain socket-based communication between CLI and daemon
- **Security**: Restrictive file permissions (0600/0700) for privacy
- **Comprehensive Logging**: Detailed logs for debugging and monitoring

## UI

The web UI (`clipboardcop web`) is a sidebar app with seven sections: Overview, Clipboard, Commands, Meetings, Summaries, Chat and Settings. It has light and dark themes (follows the system, toggle in the sidebar), uses an inline icon set, works offline, and is keyboard accessible (skip link, labelled controls, reduced-motion support). Feature-to-endpoint map: [`docs/ui-inventory.md`](docs/ui-inventory.md).

| Light | Dark |
|---|---|
| ![Overview](docs/ui/overview-light.png) | ![Overview](docs/ui/overview-dark.png) |
| ![Clipboard](docs/ui/clipboard-light.png) | ![Clipboard](docs/ui/clipboard-dark.png) |
| ![Commands](docs/ui/commands-light.png) | ![Commands](docs/ui/commands-dark.png) |
| ![Meetings](docs/ui/meetings-light.png) | ![Meetings](docs/ui/meetings-dark.png) |
| ![Summaries](docs/ui/summaries-light.png) | ![Summaries](docs/ui/summaries-dark.png) |
| ![Chat](docs/ui/chat-light.png) | ![Chat](docs/ui/chat-dark.png) |
| ![Settings](docs/ui/settings-light.png) | ![Settings](docs/ui/settings-dark.png) |

At about 900 px wide the sidebar collapses to icons: ![Meetings at 900 px](docs/ui/meetings-900px.png)

Screenshots were rendered against stub API data, not a live daemon.

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    macOS Clipboard                          │
└────────────────────────┬────────────────────────────────────┘
                         │
                         │ (polled every 1 second)
                         ↓
┌─────────────────────────────────────────────────────────────┐
│             ClipboardDaemon (background process)            │
│                                                             │
│  • Monitors clipboard via NSPasteboard                     │
│  • Detects content changes via changeCount()              │
│  • Processes text and image content                       │
│  • Stores in SQLite database                              │
│  • Listens on Unix domain socket (IPC)                    │
└─────────────────────────────────────────────────────────────┘
         ↑                           ↓
         │ (Unix socket)             │ (SQLite)
         │                           ↓
    ┌────┴──────────────┐   ┌──────────────────┐
    │  CLI Interface    │   │  SQLite Database │
    │  (clipboardcop)   │   │  & Images        │
    │                  │   │  ~/.clipboardcop/ │
    │  • start         │   └──────────────────┘
    │  • stop          │
    │  • status        │
    │  • stats         │
    │  • list          │
    │  • logs          │
    └──────────────────┘
```

### Key Design Decisions

#### 1. LaunchAgent (Not LaunchDaemon)
- **Why**: Clipboard is user-session-specific
- **Runs as**: User process with GUI access
- **Location**: `~/Library/LaunchAgents/`
- **Advantages**: User-specific, no elevated privileges, respects privacy settings

#### 2. Separate Daemon Process
- **Why**: Isolation from CLI for reliability
- **Communication**: Unix domain socket (IPC)
- **Benefits**: 
  - Daemon continues running after CLI exits
  - CLI can query daemon status without affecting it
  - Clean separation of concerns

#### 3. Content Hashing (SHA256)
- **Why**: Deduplication of clipboard entries
- **Method**: Hash both text and image content
- **Benefit**: Prevents storing duplicate content

#### 4. Image Handling
- Saves images as PNG files in `~/.clipboardcop/images/`
- Optional optimization using PIL/Pillow
- Automatic caching (if same image copied again, not stored twice)

## Project Structure

```
clipboardcop/
├── clipboardcop/
│   ├── __init__.py              # Package init & logging setup
│   ├── cli.py                   # Click CLI interface
│   ├── daemon.py                # Main daemon process
│   ├── config.py                # Configuration & file paths
│   ├── ipc.py                   # IPC client/server (Unix socket)
│   ├── utils.py                 # Utility functions (clipboard, images)
│   └── db/
│       ├── __init__.py
│       └── database.py          # SQLite operations
├── setup.py                     # Package setup
├── requirements.txt             # Dependencies
├── README.md                    # This file
└── examples/
    └── launchd_template.plist   # LaunchAgent template
```

## Installation

### Prerequisites

- macOS 10.13 or later
- Python 3.8 or later
- pip

### Steps

1. **Clone or download the repository**
   ```bash
   cd /path/to/clipboardcop
   ```

2. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```
   
   Or with pip:
   ```bash
   pip install click pyobjc Pillow
   ```

3. **Install in development mode**
   ```bash
   pip install -e .
   ```
   
   Or install normally:
   ```bash
   pip install .
   ```

### Usage

#### Basic Commands

```bash
# Start the daemon
clipboardcop start

# Check if daemon is running
clipboardcop status

# Stop the daemon
clipboardcop stop

# View statistics
clipboardcop stats

# List recent clipboard entries
clipboardcop list

# Show daemon logs
clipboardcop logs
```

#### Options

```bash
# List entries with custom limit
clipboardcop list --limit 20

# List only text entries
clipboardcop list --type text

# List only image entries
clipboardcop list --type image
```

### Setup LaunchAgent (Automatic Startup)

To have ClipboardCop start automatically at login:

1. **Get setup instructions**
   ```bash
   clipboardcop setup-launchd
   ```

2. **Create LaunchAgent plist**
   ```bash
   mkdir -p ~/Library/LaunchAgents
   cp examples/launchd_template.plist ~/Library/LaunchAgents/com.local.clipboardcop.plist
   ```

3. **Edit the plist file** and update:
   - `Program`: Path to clipboardcop executable (find with `which clipboardcop`)
   - `StandardOutPath`: Update USERNAME in paths
   - `StandardErrorPath`: Update USERNAME in paths

4. **Load the agent**
   ```bash
   launchctl load ~/Library/LaunchAgents/com.local.clipboardcop.plist
   ```

5. **Verify it's running**
   ```bash
   launchctl list | grep clipboardcop
   clipboardcop status
   ```

To unload:
```bash
launchctl unload ~/Library/LaunchAgents/com.local.clipboardcop.plist
```

## AudioTee (meeting transcription, optional)

Capturing the other participants' audio uses [AudioTee](https://github.com/makeusabrew/audiotee), a separate Swift project that is not included in this repository. `./install-meetings.sh` clones and builds it for you (needs the Xcode Command Line Tools). To do it by hand:

```bash
git clone https://github.com/makeusabrew/audiotee.git audiotee
cd audiotee && swift build -c release
sudo cp .build/release/audiotee /usr/local/bin/
```

Without AudioTee you can still transcribe your own side via the microphone.

## Database Schema

### `clipboard_entries` Table

```sql
CREATE TABLE clipboard_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    content_type TEXT NOT NULL CHECK(content_type IN ('text', 'image')),
    content_hash TEXT UNIQUE NOT NULL,           -- SHA256 hash
    content_size INTEGER,                         -- Size in bytes
    text_content TEXT,                            -- NULL for images
    image_path TEXT,                              -- Relative path for images
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Indices for efficient queries
CREATE INDEX idx_timestamp ON clipboard_entries(timestamp DESC);
CREATE INDEX idx_content_hash ON clipboard_entries(content_hash);
CREATE INDEX idx_content_type ON clipboard_entries(content_type);
```

## Configuration

All configuration is in `clipboardcop/config.py`:

```python
# Directories
~/.clipboardcop/                    # Main app directory
~/.clipboardcop/db/                 # Database
~/.clipboardcop/images/             # Stored images
~/.clipboardcop/logs/               # Log files
~/.clipboardcop/run/                # Runtime files (socket, PID)

# Daemon settings
CLIPBOARD_POLL_INTERVAL = 1.0       # Poll every 1 second
DB_CLEANUP_INTERVAL = 3600          # Cleanup every 1 hour
MAX_CLIPBOARD_HISTORY = 10000       # Keep last 10000 entries

# Image settings
MAX_IMAGE_SIZE = 50 * 1024 * 1024   # 50 MB limit
IMAGE_QUALITY = 85                  # PNG quality
```

## Performance Considerations

### Polling Strategy
- **Interval**: 1 second (configurable)
- **Method**: NSPasteboard.changeCount() - efficient counter-based detection
- **Impact**: Minimal CPU usage (~0.1% when idle)

### Storage
- **Database**: SQLite with indices for fast queries
- **Images**: Stored as PNG files (not in database BLOB)
- **Cleanup**: Automatic deletion of entries older than 1 hour (configurable)
- **History**: Keeps last 10,000 entries by default

### Memory
- **Daemon**: ~20-50 MB typical
- **Clipboard polling**: Async operations
- **IPC**: Event-driven via socket

## Security & Privacy Considerations

### File Permissions
```
~/.clipboardcop/           0700  (rwx------)  User only
~/.clipboardcop/db/        0700
~/.clipboardcop/images/    0700
~/.clipboardcop/logs/      0700
~/.clipboardcop/run/       0700
clipboard.db               0600  (rw-------)
*.png (images)             0600
daemon.pid                 0600
daemon.sock                0600
```

### Privacy
- **No Cloud Sync**: All data stored locally
- **No External Logging**: Logs stored locally only
- **Clipboard Content**: User owns all captured data
- **No PII Filtering**: User is responsible for sensitive data

### Security Best Practices
1. **Run as user**: LaunchAgent runs as current user (not root/system)
2. **Local socket**: IPC uses Unix domain socket (not network)
3. **File permissions**: All files are user-only readable/writable
4. **No plaintext secrets**: Sensitive content NOT logged
5. **Input validation**: Clipboard content validated before storage

### Potential Issues
1. **Clipboard Monitoring**: Some apps may block clipboard access
2. **Image Size**: Large images (>50MB) are skipped
3. **Performance**: Heavy clipboard usage may increase CPU/memory
4. **Privacy**: User should be aware of what data is being captured

## Troubleshooting

### Daemon won't start
```bash
# Check logs
clipboardcop logs

# Manually run daemon to see errors
python3 -m clipboardcop.daemon

# Check permissions
ls -la ~/.clipboardcop/
```

### Daemon not capturing content
1. Check if running: `clipboardcop status`
2. Check logs: `clipboardcop logs | tail -20`
3. Verify clipboard access in System Preferences
4. Try: `clipboardcop stop && clipboardcop start`

### LaunchAgent not loading
```bash
# Check for errors
launchctl load -F ~/Library/LaunchAgents/com.local.clipboardcop.plist

# Verify plist syntax
plutil -lint ~/Library/LaunchAgents/com.local.clipboardcop.plist

# Check stdout/stderr logs
tail ~/.clipboardcop/logs/launchd-*.log
```

### High CPU Usage
- Increase `CLIPBOARD_POLL_INTERVAL` in config (default 1 second)
- Reduce `MAX_CLIPBOARD_HISTORY` to clean up more aggressively
- Check if something is continuously copying to clipboard

### Database Growing Too Large
- Manually clean old entries: Check `database.delete_old_entries()`
- Reduce `MAX_CLIPBOARD_HISTORY` setting
- Clear database: `rm ~/.clipboardcop/db/clipboard.db` (and restart daemon)

## Development

### Running Tests
```bash
# Add to project when you create tests
pytest tests/
```

### Adding Features
1. **New CLI commands**: Edit `clipboardcop/cli.py`
2. **New IPC handlers**: Edit `clipboardcop/daemon.py` (register_handler)
3. **Database schema changes**: Update `clipboardcop/db/database.py`
4. **Configuration**: Update `clipboardcop/config.py`

### Debugging
Enable debug logging in `clipboardcop/config.py`:
```python
# Change to DEBUG level
logger.setLevel(logging.DEBUG)
```

Or in code:
```bash
# Run daemon in foreground with debug
PYTHONUNBUFFERED=1 python3 -m clipboardcop.daemon
```

## Dependencies

- **click**: CLI framework
- **pyobjc**: macOS integration (NSPasteboard, Cocoa APIs)
- **Pillow**: Image processing and optimization

## License

MIT License - see the `LICENSE` file.

## Contributing

Contributions welcome! Please:
1. Fork the repository
2. Create a feature branch
3. Submit a pull request

## Future Enhancements

- [ ] Search functionality
- [ ] Clipboard synchronization across devices
- [ ] Automatic backup/export
- [ ] Encryption for sensitive data
- [ ] Custom filtering rules
- [ ] Notification on clipboard changes
- [ ] Time-based statistics
- [ ] Integration with Alfred/Raycast

## Known Limitations

1. **System Preferences**: Some apps may block clipboard access
2. **Image Format**: Only common formats supported (TIFF, PNG, JPEG)
3. **Large Content**: Text >1MB and images >50MB skipped
4. **Performance**: Heavy clipboard usage may increase resource usage
5. **macOS Only**: Designed specifically for macOS (requires pyobjc)

## Disclaimer

This application monitors your clipboard and stores the content locally. Users are responsible for:
- Being aware of what data is being captured
- Protecting their computer from unauthorized access
- Managing their stored clipboard history
- Complying with privacy laws and regulations

## Support

For issues, questions, or suggestions:
- Check the Troubleshooting section above
- Review logs: `clipboardcop logs`
- Open an issue on GitHub

---

**ClipboardCop** - Keep your clipboard history safe and organized.
