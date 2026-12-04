# Operations & Maintenance Guide

## System Administration

### Installation on Multiple Macs

```bash
# For each Mac:
cd ~/Downloads
git clone <repo-url> clipboardcop
cd clipboardcop
./install.sh

# Or with Homebrew (if packaged):
brew install clipboardcop
```

### Managing the Service

#### Check Service Status

```bash
# Is daemon running?
clipboardcop status

# System-level check
launchctl list | grep clipboardcop

# Check PID
cat ~/.clipboardcop/run/daemon.pid
```

#### Control Service

```bash
# Start (if using launchctl)
launchctl start com.local.clipboardcop
# OR
clipboardcop start

# Stop
clipboardcop stop
# OR
launchctl stop com.local.clipboardcop

# Restart
clipboardcop stop && clipboardcop start
```

#### View Service Logs

```bash
# Daemon logs
tail -f ~/.clipboardcop/logs/daemon.log

# LaunchAgent logs
tail -f ~/.clipboardcop/logs/launchd-*.log

# Recent logs (last 50 lines)
clipboardcop logs

# Search logs for errors
grep ERROR ~/.clipboardcop/logs/daemon.log
```

### Database Management

#### Monitor Database Size

```bash
# Get database statistics
clipboardcop stats

# File size
ls -lh ~/.clipboardcop/db/clipboard.db

# Total size including images
du -sh ~/.clipboardcop/
```

#### Clean Up Database

```bash
# Manual cleanup (via Python)
python3 << 'EOF'
from clipboardcop.config import Config
from clipboardcop.db import Database

db = Database(Config.DB_PATH)
deleted = db.delete_old_entries(keep_count=5000)
print(f"Deleted {deleted} entries")
EOF

# Or delete database entirely (will rebuild)
rm ~/.clipboardcop/db/clipboard.db
clipboardcop stop && clipboardcop start
```

#### Export Data

```bash
# Export all text entries
sqlite3 ~/.clipboardcop/db/clipboard.db << 'EOF'
.mode csv
.output clipboard_export.csv
SELECT timestamp, content_type, content_size, text_content FROM clipboard_entries;
EOF

# Export statistics
sqlite3 ~/.clipboardcop/db/clipboard.db << 'EOF'
SELECT
  COUNT(*) as total,
  SUM(CASE WHEN content_type='text' THEN 1 ELSE 0 END) as text_entries,
  SUM(CASE WHEN content_type='image' THEN 1 ELSE 0 END) as image_entries,
  ROUND(SUM(content_size) / 1024.0 / 1024.0, 2) as size_mb
FROM clipboard_entries;
EOF
```

### Performance Tuning

#### Reduce CPU Usage

```bash
# Increase polling interval (default: 1 second)
# Edit config.py:
CLIPBOARD_POLL_INTERVAL = 2.0  # Check every 2 seconds

# Then restart daemon
clipboardcop stop && clipboardcop start
```

#### Reduce Memory Usage

```bash
# Reduce database retention
# Edit config.py:
MAX_CLIPBOARD_HISTORY = 5000  # Keep fewer entries

# Clean up
rm ~/.clipboardcop/db/clipboard.db
clipboardcop stop && clipboardcop start
```

#### Improve Storage Efficiency

```bash
# Cleanup old images (>30 days)
find ~/.clipboardcop/images/ -mtime +30 -delete

# Vacuum database (optimize)
sqlite3 ~/.clipboardcop/db/clipboard.db "VACUUM;"
```

### Troubleshooting

#### Daemon Not Starting

```bash
# 1. Check if already running
clipboardcop status

# 2. Check logs for errors
clipboardcop logs | head -20

# 3. Try manual run
python3 -m clipboardcop.daemon

# 4. Check permissions
ls -la ~/.clipboardcop/
chmod 0700 ~/.clipboardcop/ ~/.clipboardcop/*/

# 5. Check Python installation
python3 --version
python3 -c "import pyobjc; print(pyobjc.__version__)"
```

#### Daemon Crashes Frequently

```bash
# 1. Check recent logs for pattern
grep ERROR ~/.clipboardcop/logs/daemon.log | tail -20

# 2. Check if out of disk space
df -h ~/.clipboardcop/

# 3. Check launchd retry count
launchctl list com.local.clipboardcop

# 4. Increase throttle interval in plist
# Edit ~/Library/LaunchAgents/com.local.clipboardcop.plist
# Change ThrottleInterval from 10 to 60
```

#### CLI Commands Hanging

```bash
# 1. Check if daemon socket exists
ls -la ~/.clipboardcop/run/daemon.sock

# 2. Try restarting daemon
clipboardcop stop && clipboardcop start

# 3. Check if daemon process is zombie
ps aux | grep clipboardcop

# 4. Kill stale socket
rm ~/.clipboardcop/run/daemon.sock
clipboardcop stop && clipboardcop start
```

#### High CPU Usage

```bash
# 1. Check activity monitor
# Activity Monitor.app → search "daemon"

# 2. Check polling interval
grep CLIPBOARD_POLL_INTERVAL ~/.../config.py

# 3. Increase interval (reduce frequency)
# Edit config.py: CLIPBOARD_POLL_INTERVAL = 5.0

# 4. Check for clipboard activity
# Is something repeatedly copying to clipboard?
# Stop that application
```

### Monitoring

#### Set Up Monitoring

```bash
# Create monitoring script
cat > ~/monitor_clipboardcop.sh << 'EOF'
#!/bin/bash

while true; do
    if ! clipboardcop status > /dev/null 2>&1; then
        echo "$(date): ClipboardCop is down!"
        # Send alert (email, Slack, etc.)
        # mail -s "Alert" admin@example.com

        # Auto-restart
        clipboardcop start
    fi

    sleep 300  # Check every 5 minutes
done
EOF

chmod +x ~/monitor_clipboardcop.sh

# Run in background
nohup ~/monitor_clipboardcop.sh > ~/clipboardcop_monitor.log 2>&1 &
```

#### System Log Integration

```bash
# Check macOS system log
log show --predicate 'process == "launchd"' | grep clipboardcop

# Real-time monitoring
log stream --predicate 'process == "launchd"' | grep clipboardcop
```

### Security Audits

#### Check File Permissions

```bash
# Should all be 0700 (directories) or 0600 (files)
find ~/.clipboardcop -type d -exec ls -ld {} \;
find ~/.clipboardcop -type f -exec ls -l {} \;

# Fix if needed
chmod 0700 ~/.clipboardcop ~/.clipboardcop/*
chmod 0600 ~/.clipboardcop/db/*.db
chmod 0600 ~/.clipboardcop/images/*.png
chmod 0600 ~/.clipboardcop/run/*
chmod 0600 ~/.clipboardcop/logs/*
```

#### Check Socket Security

```bash
# Socket should be owned by you, 0600
ls -la ~/.clipboardcop/run/daemon.sock

# Expected output:
# srw------- user group ... daemon.sock
```

#### Verify No External Access

```bash
# Check if socket accessible to other users
sudo -u otheruser cat ~/.clipboardcop/run/daemon.sock
# Should fail with "Permission denied"
```

### Backup & Recovery

#### Backup Clipboard History

```bash
# Full backup
tar -czf ~/clipboardcop_backup_$(date +%Y%m%d).tar.gz ~/.clipboardcop/

# Backup database only
cp ~/.clipboardcop/db/clipboard.db ~/clipboard_backup.db

# Backup to external drive
cp -r ~/.clipboardcop/ /Volumes/BackupDrive/
```

#### Restore from Backup

```bash
# Stop daemon
clipboardcop stop

# Restore files
tar -xzf ~/clipboardcop_backup_20240604.tar.gz

# Start daemon
clipboardcop start
```

#### Emergency Recovery

```bash
# If database is corrupted:
rm ~/.clipboardcop/db/clipboard.db
clipboardcop stop && clipboardcop start
# Daemon will create new database

# If all config is corrupted:
rm -rf ~/.clipboardcop/
clipboardcop start
# Fresh start with defaults
```

### Updates & Upgrades

#### Update ClipboardCop

```bash
# Stop the service
clipboardcop stop

# Update package
pip install --upgrade clipboardcop

# Or if using development mode
cd ~/clipboardcop
git pull origin main
pip install -e .

# Start service
clipboardcop start

# Verify
clipboardcop status
```

#### Database Migration

```bash
# Current version uses SQLite schema v1
# If upgrading requires schema changes:

# 1. Backup current database
cp ~/.clipboardcop/db/clipboard.db ~/clipboard_backup.db

# 2. Stop daemon
clipboardcop stop

# 3. Run migration script (if provided)
python3 -m clipboardcop.migrate --from v1 --to v2

# 4. Start daemon
clipboardcop start

# 5. Verify data
clipboardcop stats
```

### Metrics Collection

#### Extract Performance Metrics

```bash
# Database query performance
python3 << 'EOF'
from clipboardcop.config import Config
from clipboardcop.db import Database
import time

db = Database(Config.DB_PATH)

start = time.time()
entries = db.get_recent_entries(limit=1000)
duration = time.time() - start

print(f"Query time: {duration*1000:.2f}ms")
print(f"Entries returned: {len(entries)}")
EOF

# Process resource usage
ps aux | grep "clipboardcop.daemon"

# Network (none expected)
lsof -i | grep clipboardcop  # Should be empty

# Memory
ps -o rss= -p $(pgrep -f "clipboardcop.daemon")
```

## Deployment Strategies

### Small Team Deployment

```bash
# 1. Manual on each Mac
for mac in mac1 mac2 mac3; do
    ssh $mac 'cd ~; git clone <url>; cd clipboardcop; ./install.sh'
done

# 2. Deploy configuration
for mac in mac1 mac2 mac3; do
    scp config_override.py $mac:~/.clipboardcop/
done
```

### MDM Deployment (Enterprise)

```bash
# 1. Create package
./build_installer.sh  # Creates .pkg

# 2. Deploy via MDM
# Upload to MDM console
# Set to auto-install on all Macs

# 3. Verify deployment
# Check in MDM dashboard
```

### Container Deployment (Testing)

```bash
# Create Docker image for testing
docker run -it python:3.9 bash
pip install -r requirements.txt
python3 -m clipboardcop.daemon
# Note: Clipboard integration won't work in container
```

---

This operations guide covers:

- Daily management tasks
- Troubleshooting common issues
- Performance optimization
- Security best practices
- Backup and recovery
- Deployment strategies
