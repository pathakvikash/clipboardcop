# Integration Guide: Daemon + CLI + Database + LaunchAgent

This document explains how all components of ClipboardCop work together.

## System Overview

```
┌──────────────────────────────────────────────────────────────────────────┐
│                           USER'S COMPUTER                                │
├──────────────────────────────────────────────────────────────────────────┤
│                                                                          │
│  ┌────────────────────────────────────────────────────────────────────┐ │
│  │                     LaunchAgent (launchd)                         │ │
│  │ ├─ Watches ~/Library/LaunchAgents/com.local.clipboardcop.plist  │ │
│  │ ├─ Auto-starts daemon at login                                  │ │
│  │ └─ Auto-restarts if daemon crashes                              │ │
│  └─────────────┬──────────────────────────────────────────────────── │ │
│                │                                                    │ │
│         ┌──────▼──────────────────────────────────────┐            │ │
│         │   Daemon Process (Python)                  │            │ │
│         │ ~/.clipboardcop/run/daemon.pid             │            │ │
│         │ ─────────────────────────────────────────  │            │ │
│         │ • Monitors clipboard (polling thread)      │            │ │
│         │ • Stores text & images (to database)       │            │ │
│         │ • Listens on socket (IPC thread)           │            │ │
│         │ • Logs all activity                        │            │ │
│         └──────┬──────────────────────────┬───────────┘            │ │
│                │                          │                       │ │
│         ┌──────▼──────────┐       ┌──────▼──────────┐            │ │
│         │   Database      │       │   IPC Socket    │            │ │
│         │   (SQLite)      │       │ (Unix domain)   │            │ │
│         │ clipboard.db    │       │ daemon.sock     │            │ │
│         └─────────────────┘       └────────┬────────┘            │ │
│                │                           │                    │ │
│         ┌──────▼──────────┐               │                    │ │
│         │  Image Storage  │               │                    │ │
│         │  *.png files    │        ┌──────▼──────────────────┐ │ │
│         └─────────────────┘        │  CLI Process (Python)  │ │ │
│                                    │  $ clipboardcop ...    │ │ │
│                                    │ ──────────────────────  │ │ │
│                                    │ • Sends commands       │ │ │
│                                    │ • Gets status          │ │ │
│                                    │ • Displays results     │ │ │
│                                    └────────────────────────┘ │ │
│  └──────────────────────────────────────────────────────────────┘ │
│                                                                    │
└────────────────────────────────────────────────────────────────────┘
```

## Component Interactions

### 1. System Startup → LaunchAgent → Daemon

```
User logs in
    ↓
launchd reads:
    ~/.Library/LaunchAgents/com.local.clipboardcop.plist
    ├─ Label: com.local.clipboardcop
    ├─ RunAtLoad: true
    └─ KeepAlive: true
    ↓
launchctl registers the service
    ↓
Executes:
    /usr/local/bin/python3 -m clipboardcop.daemon
    ↓
Daemon starts (PID written to ~/.clipboardcop/run/daemon.pid)
    ↓
Daemon initializes:
    1. Setup logging
    2. Create directories
    3. Initialize database
    4. Create IPC socket
    5. Start polling thread
    6. Start IPC server thread
    ↓
Daemon ready (listening on socket, monitoring clipboard)
```

### 2. Clipboard Change Detection → Processing → Storage

```
System Clipboard
    │
    │ (user copies text or image)
    │
    ▼
Daemon polling thread wakes up every 1 second:
    NSPasteboard.generalPasteboard().changeCount()
    ├─ Returns monotonic counter
    └─ Compares with last known value
    │
    ├─ No change? → Sleep 1 second
    │
    └─ Change detected!
        ↓
        1. Try to get image:
           NSPasteboard.dataForType_(NSTIFFPboardType)
           ├─ Success? → Go to Image Handler
           └─ Fail? → Try next step
        
        2. Try to get text:
           NSPasteboard.stringForType_(NSStringPboardType)
           ├─ Success? → Go to Text Handler
           └─ Fail? → Skip this change
        
        ▼
        TEXT HANDLER:
        ├─ Validate size (< 1 MB)
        ├─ Calculate SHA256 hash
        ├─ Insert into database
        │  ├─ If duplicate hash → skip
        │  └─ If new → store and log
        └─ Return to polling
        
        IMAGE HANDLER:
        ├─ Validate size (< 50 MB)
        ├─ Save to PNG file (~/.clipboardcop/images/)
        ├─ Calculate SHA256 hash
        ├─ Insert database entry
        │  ├─ If duplicate hash → skip
        │  └─ If new → store and log
        └─ Return to polling

Background cleanup (every 1 hour):
    ├─ Delete old entries (keep 10,000 most recent)
    ├─ Log cleanup results
    └─ Return to polling
```

### 3. CLI Command → Socket → Daemon → Response

```
User types: $ clipboardcop status
    ↓
Click CLI handler:
    @cli.command() status()
    ↓
    Creates DaemonManager
    ├─ Calls manager.get_status()
    └─ Calls manager.is_running()
    ↓
    DaemonManager checks:
    ├─ Read ~/.clipboardcop/run/daemon.pid
    ├─ Send signal 0 to process (check if alive)
    └─ If alive: Try socket connection
    ↓
    DaemonClient.send_command('status', {})
    ├─ Create Unix domain socket
    ├─ Connect to ~/.clipboardcop/run/daemon.sock
    └─ Send JSON: {"command": "status", "data": {}}
    ↓
    Daemon IPC server receives:
    ├─ Accept connection
    ├─ Parse JSON command
    ├─ Call handler: _handle_status()
    └─ Returns: {"running": true, "pid": 12345}
    ↓
    Socket response sent back to CLI
    ├─ CLI receives and parses JSON
    └─ Display: "✓ Daemon is running, PID: 12345"
    ↓
User sees output
```

## Detailed Workflow Examples

### Example 1: User Copies Text

```
Timeline:
─────────────────────────────────────────────────────

T=0s
User copies "hello world" in an application
    ↓ (system clipboard updated)
    
T=1s (next polling cycle)
Daemon polling thread wakes up
    changeCount = 5 (was 4)
    → Content changed!
    ↓
Get text: "hello world"
    ↓
Calculate hash: 
    SHA256("hello world") = "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9"
    ↓
Check if exists in database:
    SELECT * FROM clipboard_entries 
    WHERE content_hash = 'b94d27b9...'
    → No result (new entry)
    ↓
Insert record:
    INSERT INTO clipboard_entries 
    (content_type, content_hash, content_size, text_content)
    VALUES ('text', 'b94d27b9...', 11, 'hello world')
    ✓ Success
    ↓
Log: "Stored text clipboard entry (ID: 1, size: 11)"
    ↓
Update last_change_count = 5
    ↓
Continue polling...

T=2s
User copies same text again "hello world"
    changeCount = 6 (was 5)
    → Content changed!
    ↓
Get text: "hello world"
    ↓
Calculate hash: same as before 'b94d27b9...'
    ↓
Insert record:
    INSERT INTO clipboard_entries ... 
    VALUES ('text', 'b94d27b9...', 11, 'hello world')
    ✗ UNIQUE constraint violation (duplicate hash)
    ↓
Log: "Duplicate text content (hash: b94d27b9...)"
    ↓
Don't create new entry (deduplication works!)
    ↓
Continue polling...
```

### Example 2: User Runs CLI Command

```
Timeline:
─────────────────────────────────────────────────────

T=0s
Daemon running (PID 12345, listening on socket)

User types: $ clipboardcop list --limit 5
    ↓
CLI loads Click framework
    @cli.command() list()
    ├─ limit = 5
    └─ content_type = None
    ↓
DaemonManager.list_entries(limit=5, content_type=None)
    ├─ Check: is daemon running?
    ├─ Call DaemonClient.send_command('list', 
                                      {'limit': 5, 'type': None})
    ↓
DaemonClient creates socket connection:
    ├─ socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    ├─ connect(~/.clipboardcop/run/daemon.sock)
    ├─ Send: {"command": "list", "data": {"limit": 5}}
    ├─ (settimeout: 5 seconds)
    └─ Read response
    ↓
Daemon IPC server receives:
    ├─ Accept connection
    ├─ Read JSON from socket
    ├─ Parse: command="list", data={"limit": 5}
    ├─ Call handler: _handle_list({"limit": 5})
    ↓
Handler executes:
    ├─ database.get_recent_entries(limit=5, content_type=None)
    ├─ Query: SELECT * FROM clipboard_entries 
              ORDER BY timestamp DESC LIMIT 5
    ├─ Build response array:
    │  [
    │    {
    │      "id": 1,
    │      "timestamp": "2024-06-04T10:30:00",
    │      "type": "text",
    │      "size": 11,
    │      "preview": "hello world"
    │    },
    │    ...
    │  ]
    ├─ Format as JSON
    └─ Send back: {"entries": [...]}
    ↓
CLI receives response
    ├─ Parse JSON
    ├─ Format for display
    └─ Print to terminal:
        Recent Clipboard Entries (showing 5):

        1. [TEXT] 2024-06-04 10:30:00
           Size: 11 bytes
           Content: hello world

        2. [IMAGE] 2024-06-04 10:25:15
           Size: 245632 bytes
           File: abc123def456.png
        
        ...

User sees formatted output
```

## Data Flow Diagram

### Text Entry Flow:
```
Clipboard
    │ (text copied)
    │
    ▼
Polling Thread
    │ changeCount() changed
    │
    ▼
get_clipboard_text()
    │ (via pyobjc NSPasteboard)
    │
    ▼
Validate:
    ├─ Not empty?
    ├─ Size < 1MB?
    └─ Valid UTF-8?
    │
    ▼
Hash Content
    │ SHA256("content") → hash
    │
    ▼
Database:
    ├─ Check if exists (by hash)
    ├─ If exists → skip (dedup)
    └─ If new → INSERT
        │ content_type = 'text'
        │ content_hash = <hash>
        │ text_content = <content>
        │
        ▼
    Entry Stored ✓
    Logged
    Indexed
```

### Image Entry Flow:
```
Clipboard
    │ (image copied)
    │
    ▼
Polling Thread
    │ changeCount() changed
    │
    ▼
get_clipboard_image()
    │ (via pyobjc NSPasteboard)
    │
    ▼
save_image():
    ├─ Validate size < 50MB
    ├─ Open with PIL
    ├─ Convert format if needed
    ├─ Save as PNG
    ├─ Calculate SHA256 of file
    └─ Set permissions 0600
        │
        ▼
    Image Saved to ~/.clipboardcop/images/
    filename = <hash>.png
    │
    ▼
Database:
    ├─ Check if exists (by hash)
    ├─ If exists → skip (dedup)
    └─ If new → INSERT
        │ content_type = 'image'
        │ content_hash = <hash>
        │ image_path = '<hash>.png'
        │
        ▼
    Entry Stored ✓
    Logged
    Indexed
```

## Security & Privacy Flow

```
User's Clipboard Data
    ↓
Captured by daemon process
    ↓
Stored with restrictions:
    ├─ File permissions: 0600 (user only)
    ├─ Directory permissions: 0700 (user only)
    └─ Database encrypted: NO (user controls)
    ↓
IPC Communication:
    ├─ Medium: Unix domain socket (local only)
    ├─ Format: JSON (plain text)
    ├─ Security: Socket permissions 0600
    └─ Transport: Not encrypted (local system)
    ↓
Accessed by:
    ├─ Owner user only (via CLI commands)
    ├─ launchd system daemon (management)
    └─ NO other processes/users
    ↓
Cleanup:
    ├─ Old entries deleted automatically
    ├─ Images can be manually deleted
    └─ Database can be wiped by user
    ↓
User retains full control
```

## Configuration Changes Flow

```
Edit ~/.clipboardcop/config.py:
    ├─ CLIPBOARD_POLL_INTERVAL = 0.5
    ├─ MAX_CLIPBOARD_HISTORY = 5000
    └─ MAX_IMAGE_SIZE = 100MB
    ↓
Stop daemon: $ clipboardcop stop
    ├─ Sends SIGTERM to process
    ├─ Daemon shuts down cleanly
    └─ PID file deleted
    ↓
Start daemon: $ clipboardcop start
    ├─ Spawns new process
    ├─ Reads config.py (new values loaded)
    └─ Continues with new settings
    ↓
New polling interval: 0.5s (faster)
New retention: 5000 entries (smaller DB)
New image limit: 100MB (larger images)
```

## Error Handling Integration

```
Daemon encounters error:
    ├─ Exception raised
    └─ Caught in try/except block
        ↓
    Log error with context:
        logger.error(f"Error: {e}")
        ↓
    Daemon continues running (resilience)
    ↓
    Some operations may fail:
        ├─ Image save failed → skip this clipboard
        ├─ Database full → delete old entries
        ├─ Socket error → continue polling
        └─ Permission denied → log and skip
        ↓
    CLI queries status:
        → Returns "running" even with errors
        ↓
    User checks logs for issues:
        $ clipboardcop logs
        ↓
        [2024-06-04 10:30:00] ERROR: Image too large
        [2024-06-04 10:31:00] INFO: Stored text entry
        ...
        ↓
    User can investigate and fix
```

---

This integration guide shows how all components work together to create a seamless, reliable clipboard monitoring system that:
- Automatically starts at login (LaunchAgent)
- Continuously captures clipboard content (Daemon)
- Stores efficiently (SQLite + deduplication)
- Responds to user commands (CLI via socket IPC)
- Recovers from errors gracefully
